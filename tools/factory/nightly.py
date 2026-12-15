"""The nightly runner: heavy checks on each fleet repo's main, one at a time under the exclusive gate.

    factory nightly run [--scheduled] [--dry-run] [--only repo[:check]]

A night: take the store's lock; (scheduled) skip outside the window or when tonight already ran;
per repo, fetch origin/main into `<worktrees>/nightly-<repo>` (reset hard, cleaned, venv kept) and
sync its environment; run every check through `<gate> --exclusive timeout ...`, pausing between
checks so a session waiting on the gate goes first; read each check's output into observations and
metric points (the readers below); reconcile them into signals (signals.py); write the run record
`<store>/runs/<night>.json`; keep the output of the last `keep_nights` nights.

Readers (config `reader`):
  pytest          FAILED/ERROR node ids of the short summary (`make -C` dirs prefixed); options:
                  coverage = path of a coverage JSON report (its total becomes a metric)
  clean-identity  the clean-identity kit's records against the accepted baseline, compared by the
                  kit's own differences(); options: records, kit, seed (first baseline)
  real-emit       the real-emit kit's SUMMARY.txt steps and MISSING counts; options: work
  peaks           the peaks kit's run lines; options: log
"""

from __future__ import annotations

import fcntl
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from . import config as _config
from . import signals, state, timing
from .signals import SEVERE, WARN, Observation, Point

TOOLS = Path(__file__).resolve().parents[1]
NIGHT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(-\d+)?$")
MANY = 20


# ---------------------------------------------------------------- helpers


PLACEHOLDERS = ("tree", "out")
_PLACEHOLDER = re.compile(r"(?<!\$)\{(\w+)\}")  # {name}, but not bash's ${NAME}


def template(text: str, tree: Path, out: Path) -> str:
    return text.replace("{tree}", str(tree)).replace("{out}", str(out))


def problems(n: _config.Nightly) -> list[str]:
    """What `factory check` reports about the nightly section."""
    out = []
    if not (n.gate.is_file() and os.access(n.gate, os.X_OK)):
        out.append(f"nightly gate is not an executable file: {n.gate}")
    for r in n.repos:
        if not (r.path / ".git").exists():
            out.append(f"nightly repo {r.name}: {r.path} is not a git checkout")
    for c in n.checks:
        for text in [c.command, *c.options.values()]:
            for name in _PLACEHOLDER.findall(text):
                if name not in PLACEHOLDERS:
                    out.append(f"nightly check {c.key}: unknown placeholder {{{name}}} (known: {{tree}}, {{out}})")
    return out


def opt_path(check: _config.NightlyCheck, name: str, tree: Path, out: Path) -> Path | None:
    v = check.options.get(name)
    return Path(os.path.expandvars(template(v, tree, out))).expanduser() if v else None


def _wall(text: str) -> float | None:
    """`h:mm:ss`, `m:ss.ss` (as /usr/bin/time prints) in seconds."""
    try:
        parts = [float(x) for x in text.split(":")]
    except ValueError:
        return None
    s = 0.0
    for p in parts:
        s = s * 60 + p
    return s


def _thp(text: str) -> str | None:
    m = re.search(r"\[(\w+)\]", text or "")
    return m.group(1) if m else (text or None)


def _tail(text: str, n: int = 15) -> str:
    return "\n".join(text.splitlines()[-n:])


def _fp(*parts: str) -> str:
    return hashlib.sha1("\n".join(parts).encode()).hexdigest()[:12]


@dataclass
class Result:
    """What a reader made of one check's output."""
    observations: list[Observation] = field(default_factory=list)
    points: list[Point] = field(default_factory=list)
    exports: list[dict] = field(default_factory=list)  # timing-log "export" lines (without parent)
    complete: bool = True                               # its problems not seen again may close
    summary: str = ""


@dataclass
class Ctx:
    check: _config.NightlyCheck
    tree: Path
    out: Path
    log: str
    exit: int
    store: Path

    def obs(self, subject, severity, cls, title, detail="", **kw) -> Observation:
        return Observation(self.check.repo, self.check.name, subject, severity, cls, title, detail, **kw)


# ---------------------------------------------------------------- readers


_SUMMARY = re.compile(r"^(FAILED|ERROR) (\S+)")
_ENTER = re.compile(r"^make\[\d+\]: Entering directory '([^']+)'")
_LEAVE = re.compile(r"^make\[\d+\]: Leaving directory")


def read_pytest(c: Ctx) -> Result:
    res = Result()
    failures: dict[str, str] = {}
    dirs: list[Path] = []
    for line in c.log.splitlines():
        if m := _ENTER.match(line):
            dirs.append(Path(m.group(1)))
        elif _LEAVE.match(line) and dirs:
            dirs.pop()
        elif m := _SUMMARY.match(line):
            node = m.group(2)
            if dirs and dirs[-1] != c.tree:
                try:
                    node = f"{dirs[-1].relative_to(c.tree)}/{node}"
                except ValueError:
                    pass
            failures.setdefault(node, line[:300])
    if len(failures) > MANY:
        nodes = sorted(failures)
        res.observations.append(c.obs("many failures", SEVERE, "correctness",
                                      f"{len(nodes)} tests fail on main",
                                      "\n".join(nodes[:MANY]) + f"\n... and {len(nodes) - MANY} more",
                                      fingerprint=_fp(*nodes)))
    else:
        for node, line in sorted(failures.items()):
            res.observations.append(c.obs(node, SEVERE, "correctness", f"fails on main: {node}", line))
    if c.exit != 0 and not failures:
        res.observations.append(c.obs(f"exit {c.exit}", SEVERE, "failure",
                                      f"exited {c.exit} with no failing test named", _tail(c.log)))
    cov = opt_path(c.check, "coverage", c.tree, c.out)
    if cov:
        try:
            pct = json.loads(cov.read_text())["totals"]["percent_covered"]
            res.points.append(Point(c.check.repo, c.check.name, "coverage", "coverage_pct", float(pct)))
            res.summary = f"coverage {pct:.2f}%"
        except (OSError, ValueError, KeyError, TypeError):
            if c.exit == 0:
                res.observations.append(c.obs("coverage report", WARN, "failure",
                                              f"no coverage report at {cov}"))
    res.summary = f"{len(failures)} failing" + (f", {res.summary}" if res.summary else "")
    return res


_CI_LINE = re.compile(r"^(?P<world>[^\s/]+)/(?P<config>\S+) (?P<status>captured|match|DIFFERS) exit=(?P<exit>\d+)"
                      r".*? peak_kB=(?P<peak>\d+).*? wall=(?P<wall>\S+) thp='(?P<thp>[^']*)'")
_CI_FAIL = re.compile(r"^(?P<world>[^\s/]+)/(?P<config>\S+): kit exit (?P<code>\d+)")


def _load_kit_module(path: Path):
    """The kit's own module, read only: no bytecode is written into the kit's folder."""
    spec = importlib.util.spec_from_file_location(f"_kit_{path.stem}", path)
    mod = importlib.util.module_from_spec(spec)
    old = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = old
    return mod


def baseline_dir(store: Path, check: _config.NightlyCheck) -> Path:
    return store / "baselines" / check.repo / check.name


def read_clean_identity(c: Ctx) -> Result:
    res = Result()
    records = opt_path(c.check, "records", c.tree, c.out)
    kit = opt_path(c.check, "kit", c.tree, c.out)
    seed = opt_path(c.check, "seed", c.tree, c.out)
    base = baseline_dir(c.store, c.check)
    notes = []
    if not any(base.glob("*.json")) and seed and seed.is_dir():
        base.mkdir(parents=True, exist_ok=True)
        for f in sorted(seed.glob("*.json")):
            shutil.copyfile(f, base / f.name)
        notes.append(f"baseline seeded from {seed}")
    differences = _load_kit_module(kit / "clean_identity.py").differences

    for line in c.log.splitlines():
        if m := _CI_LINE.match(line):
            res.exports.append({"world": m["world"], "config": m["config"], "exit": int(m["exit"]),
                                "wall_s": _wall(m["wall"]), "max_proc_rss_kb": int(m["peak"]),
                                "thp": _thp(m["thp"])})
    failed = {(m["world"], m["config"]): int(m["code"]) for line in c.log.splitlines() if (m := _CI_FAIL.match(line))}
    for (w, cf), code in sorted(failed.items()):
        res.observations.append(c.obs(f"{w}/{cf}", SEVERE, "failure", f"{w}/{cf}: the export did not finish (kit exit {code})",
                                      "\n".join(l for l in c.log.splitlines() if l.startswith(f"{w}/"))[-1500:]))
    tonight = {f.name: f for f in sorted(records.glob("*.json"))} if records and records.is_dir() else {}
    matched = adopted = 0
    for name, f in tonight.items():
        rec = json.loads(f.read_text())
        subject = f"{rec['world']}/{rec['config']}"
        if (rec["world"], rec["config"]) in failed:
            continue
        b = base / name
        if not b.exists():
            base.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, b)
            adopted += 1
            continue
        found = differences(json.loads(b.read_text()), rec)
        if found:
            res.observations.append(c.obs(subject, SEVERE, "correctness",
                                          f"clean export moved: {subject} ({len(found)} difference{'s' if len(found) > 1 else ''})",
                                          "\n".join(found[:20]), fingerprint=_fp(*found), accept={"copy": [str(f), str(b)]}))
        else:
            matched += 1
    if c.exit == 0 or tonight:
        for b in sorted(base.glob("*.json")):
            if b.name not in tonight:
                rec = json.loads(b.read_text())
                subject = f"{rec['world']}/{rec['config']}"
                if (rec["world"], rec["config"]) not in failed:
                    res.observations.append(c.obs(subject, WARN, "correctness", f"{subject}: in the baseline, not exported tonight",
                                                  "a published config removed from main, or a world the kit skipped",
                                                  accept={"remove": str(b)}))
    if c.exit != 0 and not failed and not res.observations:
        res.observations.append(c.obs(f"exit {c.exit}", SEVERE, "failure", f"the kit exited {c.exit}", _tail(c.log)))
    for e in res.exports:
        sub = f"export {e['world']}/{e['config']}"
        ok = e["exit"] == 0
        res.points += [Point(c.check.repo, c.check.name, sub, "wall_s", e["wall_s"], ok),
                       Point(c.check.repo, c.check.name, sub, "peak_kb", e["max_proc_rss_kb"], ok)]
    res.summary = "; ".join(notes + [f"{matched} match", f"{len(res.observations)} problem(s)"]
                            + ([f"{adopted} new config(s) adopted into the baseline"] if adopted else []))
    return res


_STEP = re.compile(r"^(\d+ [^:]+): exit=(\d+)$")
_MISSING = re.compile(r"(\d+) MISSING")


def read_real_emit(c: Ctx) -> Result:
    res = Result()
    work = opt_path(c.check, "work", c.tree, c.out)
    try:
        summary = (work / "SUMMARY.txt").read_text()
    except (OSError, TypeError):
        summary = ""
    steps = [(m.group(1), int(m.group(2))) for line in summary.splitlines() if (m := _STEP.match(line))]
    for step, code in steps:
        if code != 0:
            res.observations.append(c.obs(step, SEVERE, "correctness", f"real-emit step failed: {step} (exit {code})",
                                          _step_detail(work, step)))
    for log in sorted(work.glob("checks-*.log")) if work and work.is_dir() else []:
        bundle = log.stem.removeprefix("checks-")
        for line in log.read_text().splitlines():
            m = _MISSING.search(line)
            if m and int(m.group(1)) > 0:
                res.observations.append(c.obs(f"MISSING {bundle}", SEVERE, "correctness",
                                              f"real emit: {m.group(1)} defects MISSING ({bundle})", line.strip()))
                break
    for tsv in sorted(work.glob("x-*/runs.tsv")) if work and work.is_dir() else []:
        bundle = tsv.parent.name.removeprefix("x-")
        for line in tsv.read_text().splitlines():
            f = line.split("\t")
            if len(f) < 5 or not f[2].isdigit():
                continue
            e = {"world": c.check.options.get("world", c.check.name), "config": f"{bundle}/{f[0]}",
                 "exit": int(f[1]) if f[1].lstrip("-").isdigit() else None, "wall_s": _wall(f[3]),
                 "max_proc_rss_kb": int(f[2]), "thp": _thp(f[4])}
            res.exports.append(e)
            sub = f"export {bundle}/{f[0]}"
            res.points += [Point(c.check.repo, c.check.name, sub, "wall_s", e["wall_s"], e["exit"] == 0),
                           Point(c.check.repo, c.check.name, sub, "peak_kb", e["max_proc_rss_kb"], e["exit"] == 0)]
    if c.exit != 0 and not res.observations:
        res.observations.append(c.obs(f"exit {c.exit}", SEVERE, "failure", f"real_emit.sh exited {c.exit}",
                                      _tail(summary or c.log)))
    res.summary = f"{sum(1 for _, x in steps if x == 0)}/{len(steps)} steps pass"
    return res


def _step_detail(work: Path, step: str) -> str:
    """The failing step's own log lines that name a non-zero exit, plus its tail."""
    n, _, rest = step.partition(" ")
    kind, _, which = rest.partition(" ")
    name = {"corrupt": "corrupt.log", "export": f"x-{which}.log", "checks": f"checks-{which}.log",
            "determinism": f"det-{which}.log", "peaks": "peaks.log"}.get(kind)
    try:
        text = (work / name).read_text() if name else ""
    except OSError:
        return ""
    # each failing "<name>: exit=N" line with the indented lines under it (what it found)
    out, keep = [], False
    for line in text.splitlines():
        if line[:1] not in (" ", "\t"):
            keep = bool(re.search(r"exit=[1-9]", line))
        if keep:
            out.append(line)
    return "\n".join(out[:40]) if out else "\n".join(text.splitlines()[-10:])


def read_peaks(c: Ctx) -> Result:
    res = Result()
    log = opt_path(c.check, "log", c.tree, c.out)
    try:
        text = log.read_text()
    except (OSError, AttributeError):
        text = ""
    for line in text.splitlines():
        if line.startswith("#"):
            continue
        f = line.split("\t")
        if len(f) < 7:
            continue
        world, export, _run, code, peak, wall, thp_ = f[:7]
        ok = code == "0" and peak.isdigit()
        e = {"world": world, "config": export, "exit": int(code) if code.lstrip("-").isdigit() else None,
             "wall_s": _wall(wall), "max_proc_rss_kb": int(peak) if peak.isdigit() else None, "thp": _thp(thp_)}
        res.exports.append(e)
        if not ok:
            res.observations.append(c.obs(f"{world}/{export}", SEVERE, "failure",
                                          f"export {world}/{export} exited {code}", line))
        sub = f"export {world}/{export}"
        if e["wall_s"] is not None:
            res.points.append(Point(c.check.repo, c.check.name, sub, "wall_s", e["wall_s"], ok))
        if e["max_proc_rss_kb"] is not None:
            res.points.append(Point(c.check.repo, c.check.name, sub, "peak_kb", e["max_proc_rss_kb"], ok))
    if c.exit != 0 and not res.observations:
        res.observations.append(c.obs(f"exit {c.exit}", SEVERE, "failure", f"peaks.sh exited {c.exit}", _tail(c.log)))
    res.summary = f"{len(res.exports)} export(s) timed"
    return res


READERS = {"pytest": read_pytest, "clean-identity": read_clean_identity, "real-emit": read_real_emit,
           "peaks": read_peaks}
assert set(READERS) == set(_config.READERS)


# ---------------------------------------------------------------- the night


class Busy(Exception):
    pass


def _now() -> datetime:
    return datetime.now()


def in_window(n: _config.Nightly, now: datetime) -> bool:
    t = now.strftime("%H:%M")
    if n.at <= n.latest_start:
        return n.at <= t <= n.latest_start
    return t >= n.at or t <= n.latest_start  # a window across midnight


def runs_dir(store: Path) -> Path:
    return store / "runs"


def night_id(store: Path, now: datetime) -> str:
    day = now.strftime("%Y-%m-%d")
    n, nid = 1, day
    while (runs_dir(store) / f"{nid}.json").exists():
        n += 1
        nid = f"{day}-{n}"
    return nid


def last_run(store: Path) -> dict | None:
    d = runs_dir(store)
    if not d.is_dir():
        return None
    recs = [r for f in d.glob("*.json") if (r := state.read_json(f)) and r.get("status") != "dry-run"]
    return max(recs, key=lambda r: r.get("start") or 0) if recs else None


def _git(*args, cwd: Path, timeout=300) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=timeout)


class Night:
    def __init__(self, cfg: _config.Config, *, scheduled=False, dry_run=False, only: str | None = None,
                 out=print, now: datetime | None = None, sleep=time.sleep):
        if cfg.nightly is None:
            raise _config.ConfigError(f"{cfg.path}: no [nightly] section")
        self.cfg, self.n = cfg, cfg.nightly
        self.scheduled, self.dry_run, self.only = scheduled, dry_run, only
        self.say, self.sleep = out, sleep
        self.now = now or _now()
        self.store = self.n.store

    # -- selection
    def checks(self) -> list[_config.NightlyCheck]:
        if not self.only:
            return list(self.n.checks)
        repo, _, name = self.only.partition(":")
        return [c for c in self.n.checks if c.repo == repo and (not name or c.name == name)]

    def tree(self, repo: str) -> Path:
        return self.n.worktrees / f"nightly-{repo}"

    def gate_argv(self, check: _config.NightlyCheck, tree: Path, out: Path) -> list[str]:
        secs = max(1, round(check.timeout_min * 60))
        return [str(self.n.gate), "--exclusive", "timeout", "-k", "60", f"{secs}s",
                "bash", "-c", template(check.command, tree, out)]

    # -- the night
    def run(self) -> dict:
        self.store.mkdir(parents=True, exist_ok=True)
        lock = os.open(self.store / "nightly.lock", os.O_CREAT | os.O_RDWR, 0o644)
        try:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Busy("a night is already running") from None
            return self._run()
        finally:
            os.close(lock)

    def _run(self) -> dict:
        repos = sorted({c.repo for c in self.checks()}, key=[r.name for r in self.n.repos].index)
        rec = {"night": None, "start": time.time(), "end": None, "status": None, "scheduled": self.scheduled,
               "thp": timing.thp(), "repos": {}, "checks": [], "signals": {}, "reason": None}
        if self.dry_run:
            return self._dry(rec, repos)
        if self.scheduled:
            day = self.now.strftime("%Y-%m-%d")
            if (runs_dir(self.store) / f"{day}.json").exists():
                self.say(f"nightly: {day} already ran; nothing to do")
                return {"status": "already-ran", "night": day}
            if not in_window(self.n, self.now):
                rec.update(night=night_id(self.store, self.now), status="skipped", end=time.time(),
                           reason=f"started at {self.now:%H:%M}, outside {self.n.at}-{self.n.latest_start}")
                self._write(rec)
                self.say(f"nightly: skipped ({rec['reason']})")
                return rec
        rec["night"] = night_id(self.store, self.now)
        night_dir = self.store / "nights" / rec["night"]
        night_dir.mkdir(parents=True, exist_ok=True)
        rec["dir"] = str(night_dir)
        self._write(rec)  # a night in progress is visible as one with no end

        observations: list[Observation] = []
        points: list[Point] = []
        complete: set[tuple[str, str]] = set()
        ready = {}
        for name in repos:
            info, obs = self._prepare(self.n.repo(name), night_dir)
            rec["repos"][name] = info
            observations += obs
            ready[name] = info.get("ready", False)
            if info.get("synced"):
                complete.add((name, "setup"))
            self._write(rec)

        first = True
        for check in self.checks():
            if not ready[check.repo]:
                rec["checks"].append({"repo": check.repo, "check": check.name, "skipped": "setup failed"})
                continue
            if not first and self.n.yield_s > 0:
                self.sleep(self.n.yield_s)  # a session waiting on the gate takes it between our checks
            first = False
            entry, res = self._check(check, night_dir)
            rec["checks"].append(entry)
            observations += res.observations
            points += res.points
            if res.complete:
                complete.add((check.repo, check.name))
            self._write(rec)

        rec["signals"] = signals.reconcile(self.store, rec["night"], observations, points, complete,
                                           signals.Params.from_nightly(self.n))
        ran = [c for c in rec["checks"] if "exit" in c]
        failed = [c for c in rec["checks"] if c.get("exit") != 0]
        rec["status"] = "pass" if ran and not failed and not observations else "fail"
        rec["end"] = time.time()
        rec["untriaged"] = len(signals.untriaged(self.store))
        self._write(rec)
        self._prune()
        self.say(f"nightly {rec['night']}: {rec['status']}, {len(ran) - len([c for c in ran if c['exit'] != 0])}/"
                 f"{len(rec['checks'])} checks exit 0, {sum(len(v) for v in rec['signals'].values())} signal change(s),"
                 f" {(rec['end'] - rec['start']) / 60:.0f} min")
        return rec

    def _dry(self, rec: dict, repos: list[str]) -> dict:
        rec.update(night="(dry run)", status="dry-run")
        for name in repos:
            r = self.n.repo(name)
            t = self.tree(name)
            self.say(f"[{name}] git -C {r.path} fetch -q origin main")
            self.say(f"[{name}] {'reset' if t.exists() else 'create'} {t} at origin/main (detached; clean -ffdx -e .venv)")
            self.say(f"[{name}] (cd {t} && {r.sync})" if r.sync else f"[{name}] no sync")
        for i, c in enumerate(self.checks()):
            out = self.store / "nights" / "<night>" / f"{c.repo}-{c.name}"
            if i and self.n.yield_s:
                self.say(f"  (pause {self.n.yield_s:g} s for sessions waiting on the gate)")
            self.say(f"[{c.repo}:{c.name}] reader={c.reader} timeout={c.timeout_min:g} min, cwd {self.tree(c.repo)}")
            self.say("    " + " ".join(_q(a) for a in self.gate_argv(c, self.tree(c.repo), out)))
        return rec

    def _write(self, rec: dict) -> None:
        state.write_json(runs_dir(self.store) / f"{rec['night']}.json", rec)

    def _prepare(self, repo: _config.NightlyRepo, night_dir: Path) -> tuple[dict, list[Observation]]:
        t = self.tree(repo.name)
        info: dict = {"tree": str(t), "fetched": False, "ready": False, "synced": False}
        obs: list[Observation] = []
        log = night_dir / f"{repo.name}-setup.log"

        def o(subject, severity, title, detail):
            obs.append(Observation(repo.name, "setup", subject, severity, "infra", title, detail))

        f = _git("fetch", "-q", "origin", "main", cwd=repo.path)
        info["fetched"] = f.returncode == 0
        if not info["fetched"]:
            o("fetch", WARN, "git fetch failed: the night ran on the last fetched origin/main", f.stderr[-1500:])
        _git("worktree", "prune", cwd=repo.path)
        if not t.exists():
            steps = [_git("worktree", "add", "-q", "--detach", str(t), "origin/main", cwd=repo.path)]
        else:
            steps = [_git("checkout", "-q", "--detach", "--force", "origin/main", cwd=t),
                     _git("reset", "-q", "--hard", "origin/main", cwd=t),
                     _git("clean", "-q", "-ffdx", "-e", ".venv", cwd=t)]
        bad = [s for s in steps if s.returncode != 0]
        if bad:
            o("worktree", SEVERE, f"could not reset {t} to origin/main", "\n".join(s.stderr for s in bad)[-1500:])
            return info, obs
        info["commit"] = _git("rev-parse", "HEAD", cwd=t).stdout.strip()
        if repo.sync:
            t0 = time.time()
            with open(log, "w") as fh:
                try:
                    s = subprocess.run(["bash", "-c", repo.sync], cwd=t, stdout=fh, stderr=subprocess.STDOUT,
                                       timeout=1800)
                    code = s.returncode
                except subprocess.TimeoutExpired:
                    code = 124
            info.update(sync_exit=code, sync_s=round(time.time() - t0, 1))
            if code != 0:
                o("sync", SEVERE, f"environment sync failed ({repo.sync}, exit {code}): no check ran",
                  _tail(log.read_text()))
                return info, obs
        info["synced"] = info["ready"] = True
        self.say(f"nightly [{repo.name}] at {info['commit'][:10]}{'' if info['fetched'] else ' (fetch failed)'}")
        return info, obs

    def _check(self, check: _config.NightlyCheck, night_dir: Path) -> tuple[dict, Result]:
        tree = self.tree(check.repo)
        out = night_dir / f"{check.repo}-{check.name}"
        out.mkdir(parents=True, exist_ok=True)
        tid = uuid.uuid4().hex[:16]
        env = {**os.environ, "GATE_SERIES": f"nightly {check.repo} {check.name}", "FACTORY_TIMING_ID": tid,
               "FACTORY_KIT": str(TOOLS)}
        env.pop("GATE", None)
        log_path = out / "log.txt"
        self.say(f"nightly [{check.key}] starting (timeout {check.timeout_min:g} min)")
        t0 = time.time()
        with open(log_path, "w") as fh:
            p = subprocess.run(self.gate_argv(check, tree, out), cwd=tree, env=env, stdout=fh,
                               stderr=subprocess.STDOUT)
        t1 = time.time()
        line = next((r for r in reversed(timing.read(self.cfg.timing_log)) if r.get("id") == tid), None)
        wall = line["wall_s"] if line else round(t1 - t0, 1)
        timed_out = p.returncode == 124 or (p.returncode == 137 and wall >= check.timeout_min * 60)
        entry = {"repo": check.repo, "check": check.name, "reader": check.reader, "exit": p.returncode,
                 "timed_out": timed_out, "wall_s": wall, "wait_s": line.get("wait_s") if line else None,
                 "peak_rss_kb": line.get("peak_rss_kb") if line else None,
                 "max_proc_rss_kb": line.get("max_proc_rss_kb") if line else None,
                 "thp": line.get("thp") if line else timing.thp(), "log": str(log_path), "timing_id": tid}
        text = timing.last_attempt(log_path.read_text(errors="replace"))
        ctx = Ctx(check, tree, out, text, p.returncode, self.store)
        try:
            res = READERS[check.reader](ctx)
        except Exception as exc:  # a reader that cannot read is a failure of the check, not of the night
            res = Result([ctx.obs("reader", SEVERE, "failure", f"the {check.reader} reader failed: {type(exc).__name__}: {exc}",
                                  _tail(text))], complete=False)
        if timed_out:
            res.observations.append(ctx.obs("timeout", SEVERE, "timeout",
                                            f"timed out after {check.timeout_min:g} min", _tail(text)))
            res.complete = False
        ok = p.returncode == 0
        if line:
            res.points += [Point(check.repo, check.name, "check", "wall_s", wall, ok)]
            if line.get("peak_rss_kb"):
                res.points.append(Point(check.repo, check.name, "check", "peak_kb", line["peak_rss_kb"], ok))
        commit = _git("rev-parse", "HEAD", cwd=tree).stdout.strip() or None
        exports = [{"v": 1, "kind": "export", "id": uuid.uuid4().hex[:16], "source": "nightly",
                    "series": f"nightly {check.repo} {check.name} {e['world']}/{e['config']}",
                    "repo": check.repo, "commit": commit, "start": t0, "parent": tid, **e} for e in res.exports]
        timing.append(self.cfg.timing_log, exports)
        entry.update(summary=res.summary, problems=len(res.observations), exports=len(exports))
        self.say(f"nightly [{check.key}] exit {p.returncode}{' (timed out)' if timed_out else ''}, "
                 f"{wall / 60:.1f} min, {res.summary}")
        return entry, res

    def _prune(self) -> None:
        d = self.store / "nights"
        nights = sorted((p for p in d.iterdir() if p.is_dir() and NIGHT_RE.match(p.name)), key=lambda p: p.name)
        for p in nights[:-self.n.keep_nights] if self.n.keep_nights > 0 else nights:
            if p.parent.resolve() == d.resolve():
                shutil.rmtree(p)


def _q(a: str) -> str:
    import shlex
    return shlex.quote(a)


# ---------------------------------------------------------------- the timer


def unit_files(cfg: _config.Config) -> dict[str, str]:
    n = cfg.nightly
    # A fixed PATH, not the installing shell's (editor and Windows entries come and go):
    # uv in ~/.local/bin; git, make, rsync, flock and timeout in /usr/bin.
    path = f"{Path.home()}/.local/bin:/usr/local/bin:/usr/bin:/bin"
    return {
        "factory-nightly.service": f"""[Unit]
Description=Factory nightly heavy checks ({cfg.name})

[Service]
Type=oneshot
WorkingDirectory={TOOLS}
Environment=PATH={path}
Environment=FACTORY_CONFIG={cfg.path}
ExecStart={sys.executable} -m factory nightly run --scheduled
TimeoutStartSec=6h
""",
        "factory-nightly.timer": f"""[Unit]
Description=Factory nightly heavy checks at {n.at} ({cfg.name})

[Timer]
OnCalendar=*-*-* {n.at}:00
Persistent=true

[Install]
WantedBy=timers.target
""",
    }
