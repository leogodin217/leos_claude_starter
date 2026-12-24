"""A brief when the owner asks: `factory brief write` starts a fresh Claude Code session that turns the records into one,
`factory brief status` says where it stands (docs/sprints/center/h6-briefs-on-request.md).

The session has no tools. The kit gathers the records, hands them over in one message under a fixed instruction
(writer.md), takes the brief from the reply, holds it to `brief check` and to `held` below, and stores it. What a
page sends reaches none of this: the commands take nothing.

`<state_dir>/writer/` keeps the last one: `job.json`, `records.json` (what it was given), `stream.jsonl` (what Claude Code
said) and `runner.log`.
"""

from __future__ import annotations

import fcntl
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from . import briefs, config, entries, questions, records, state, statements, words
from .config import Config

INSTRUCTION = Path(__file__).with_name("writer.md")
TOOLS = Path(__file__).resolve().parents[1]
LIMIT_S = 15 * 60
"""From the click to the brief."""
FIRST_S = 120
"""Until Claude Code's first sign of life."""
LATE_S = 30
"""Past the limit by this much, a job that still says it is at work is not believed."""
LOCK_S = 10
"""A caller waits no longer for another one; nobody holds the lock for more than a moment unless it is stuck."""
CORRECTIONS = 3
AT_WORK = ("asked", "writing")
KEYS = ("state", "asked_at", "ended_at", "brief", "why")
SETTLED = (questions.RULED, questions.WITHDRAWN, questions.REPLACED)
SAYS = ("headline", *briefs.PARTS, "missing")
"""What of its reply goes into the brief; the kit writes the rest."""


class Failed(Exception):
    """Why there is no brief, in a sentence for the owner."""


class Refused(Exception):
    """Why none can be asked for."""


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")


# ---------------------------------------------------------------- the job


@contextmanager
def _lock(cfg: Config):
    cfg.writer_dir.mkdir(parents=True, exist_ok=True)
    with open(cfg.writer_dir / ".lock", "w") as f:
        for left in reversed(range(LOCK_S * 10)):
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if not left:
                    raise Refused("another writer holds the lock and does not let go: ask again later") from None
                time.sleep(0.1)
        yield


def _job(cfg: Config) -> dict | None:
    return state.read_json(cfg.writer_dir / "job.json")


def _save(cfg: Config, job: dict) -> None:
    state.write_json(cfg.writer_dir / "job.json", job)


def status(cfg: Config) -> dict:
    """Where the last brief that was asked for stands. Worked out, not believed: one that says it is at work, but whose
    process is gone or whose time is up, has failed."""
    job = _job(cfg) or {"state": "none"}
    if job["state"] in AT_WORK:
        if not state.pid_alive(job["pid"], job["pid_started"]):  # first: after a shutdown the time is up too, and is not why
            job = {**job, "state": "failed", "why": "The writer was stopped before it was done. Ask again."}
        elif time.time() > job["deadline"] + LATE_S:
            job = {**job, "state": "failed", "ended_at": _iso(job["deadline"]), "why": _too_long()}
    return {k: job.get(k) for k in KEYS}


def _too_long() -> str:
    return f"The writer was not done after {LIMIT_S // 60} minutes, and was stopped. Ask again."


def _claude(cfg: Config) -> list[str]:
    """Claude Code with the model of [launch], and nothing else of that command: no tools, settings, hooks, servers or
    skills, and nothing kept."""
    if cfg.launch is None:
        raise Refused("the configuration has no [launch] command, which names Claude Code and its model")
    name = cfg.launch.command[0]
    # The owner's own first: the page's host may run with a service's PATH, where another, older one was found.
    exe = shutil.which(name, path=os.pathsep.join([_path(), os.environ.get("PATH", "")]))
    if exe is None:
        raise Refused(f"{name} is not found: Claude Code is not installed here")
    out = ["setpriv", "--pdeathsig", "KILL", exe, "-p", "--restricted", "--tools", "", "--strict-mcp-config",
           "--disable-slash-commands", "--permission-mode", "dontAsk", "--no-session-persistence",
           "--system-prompt-file", str(INSTRUCTION), "--input-format", "stream-json", "--output-format", "stream-json",
           "--verbose"]
    for flag in ("--model", "--effort"):
        if value := config._flag(cfg.launch.command, flag):
            out += [flag, value]
    return out


def _path() -> str:
    return f"{Path.home()}/.local/bin:/usr/local/bin:/usr/bin:/bin"


def start(cfg: Config) -> dict:
    """Start a writer, unless one is at work; where it stands, and whether this call started it."""
    if by := state.calling_session(cfg):
        raise Refused(f"this runs inside a Claude session ({by}); only the owner asks for a brief, on their page or in a "
                      "terminal of their own")
    with _lock(cfg):
        if (now := status(cfg))["state"] in AT_WORK:
            return {**now, "started": False}
        _claude(cfg)
        if _from(cfg) is None:
            raise Refused("there is nothing to write about yet: no entry, no question and no brief is stored")
        _stop_left(_job(cfg))
        at = time.time()
        job = {"id": uuid.uuid4().hex, "state": "asked", "asked_at": _iso(at), "deadline": at + LIMIT_S,
               "ended_at": None, "brief": None, "why": None}
        env = {**os.environ, "FACTORY_CONFIG": str(cfg.path.resolve()),
               "PYTHONPATH": os.pathsep.join(filter(None, [str(TOOLS), os.environ.get("PYTHONPATH")]))}
        with open(cfg.writer_dir / "runner.log", "w") as log:
            p = subprocess.Popen([sys.executable, "-P", "-m", "factory.writer", job["id"]], env=env, cwd=cfg.writer_dir,
                                 stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        _save(cfg, {**job, "pid": p.pid, "pid_started": state.start_time(p.pid)})
        return {**status(cfg), "started": True}


def _stop_left(job: dict | None) -> None:
    """A writer that is stuck past its time; Claude Code dies with it."""
    if job and job["state"] in AT_WORK and state.pid_alive(job["pid"], job["pid_started"]):
        os.kill(job["pid"], signal.SIGKILL)
        for _ in range(100):
            if not state.pid_alive(job["pid"], job["pid_started"]):
                return
            time.sleep(0.05)


def _change(cfg: Config, ident: str, **new) -> None:
    """Change the job, unless another has taken its place."""
    with _lock(cfg):
        job = _job(cfg)
        if job and job["id"] == ident:
            _save(cfg, {**job, **new})


# ---------------------------------------------------------------- the records


def _from(cfg: Config) -> datetime | None:
    """Where the period begins: where what was read ends; before any brief, with the first entry or question."""
    if point := briefs.unread_from(cfg):
        return point
    first = [briefs.when(e["at"]) for e in entries.load_all(cfg)]
    first += [datetime.fromtimestamp(q["created"]).astimezone() for q in _full(cfg).values() if q["created"]]
    return min(first, default=None)


def _full(cfg: Config) -> dict[str, dict]:
    return {i: q for i, q in state.registered(cfg).items() if q["form"] == questions.FULL}


def _fetch(cfg: Config) -> None:
    """What landed, as it is on each told repo's origin now: one landed and not fetched would be in no brief."""
    def one(repo) -> str | None:
        for again in (True, False):
            r = records.git(repo.path, "fetch", "-q", "origin", repo.main)
            if r.returncode == 0:
                return None
            if again:  # another session may hold the lock on the ref
                time.sleep(2)
        return f"{repo.name}: {r.stderr.strip()[-200:]}"

    with ThreadPoolExecutor(8) as pool:
        bad = [b for b in pool.map(one, cfg.told_repos()) if b]
    if bad:
        raise Failed(f"What landed cannot be looked up ({'; '.join(bad)}). Ask again when it can.")


def gather(cfg: Config) -> dict:
    """What the writer is given: every record of the period, and what is open whatever its age."""
    now = datetime.fromtimestamp(int(time.time())).astimezone()  # before the look at what landed: what lands during it comes next time
    _fetch(cfg)
    start = _from(cfg)
    if start is None:
        raise Failed("There is nothing to write about yet: no entry, no question and no brief is stored.")
    period = {"from": start.isoformat(timespec="seconds"), "to": now.isoformat(timespec="seconds")}
    landed, bad = briefs.landings(cfg, {"covers": period})
    if bad:
        raise Failed(f"What landed cannot be read: {'; '.join(bad)}")
    found = entries.select(cfg, since=start, open_too=True, until=now, merged=landed)["entries"]
    asked, last = _full(cfg), _last(cfg)
    sessions = _sessions(cfg)
    ahead = entries.road(cfg, found)
    road = [_step(cfg, e, [s["session"] for s in sessions]) for e in ahead]
    for s in sessions:
        if mine := [r["what"] for r in road if r.get("session") == s["session"]]:
            s["steps"] = mine
    told = [_entry(e, asked) for e in reversed(found) if e not in ahead]
    before = {i for i, at in _told_before(cfg).items() if any(e["id"] == i and briefs.when(e["at"]) < at for e in told)}
    told = [{**e, "told_before": True} if e["id"] in before else e for e in told]
    waiting = [*told, *(last or {}).get("open", {}).get("problems", [])]
    named = {e["ask"] for e in waiting if e.get("state") == "needs_you" and e.get("ask")}
    return {
        "period": period,
        "words": [*words.RECORD_WORDS, *cfg.brief_words],
        "questions": [_question(q) for i, q in asked.items() if q["state"] not in SETTLED or i in named],
        "entries": told,
        "road": road,
        "landings": [{"source": f"pr:{k}", "title": v["title"], "at": _iso(v["at"]),
                      "entries": [e["id"] for e in told if f"pr:{k}" in e["sources"]]}
                     for k, v in sorted(landed.items(), key=lambda x: x[1]["at"])],
        "last_brief": last,
        "sessions": [s for s in sessions if len(s) > 2],  # of one that says nothing and is on no step nobody could tell what it does
    }


def _sessions(cfg: Config) -> list[dict]:
    """The agents at work, each with what its own status file says. One that has finished and was not closed is at no work."""
    return [{"session": s.name, "plan": s.plan, **{k: s.status[k] for k in ("task", "phase", "doing", "waiting on") if s.status.get(k)}}
            for s in state.sessions(cfg, screens=False)
            if state.is_running(s) and not state.is_control(cfg, s.name) and s.status.get("phase", "").split()[:1] != ["done"]]


def _step(cfg: Config, e: dict, running: list[str]) -> dict:
    """A step as the brief's road has it. `session`: who works on it now; one that has ended is not told."""
    who = entries.at_work(cfg, e, running)
    return {"id": e["id"], "entry": e["id"], "plan": e["plan"], "what": e["what"], "state": e["state"],
            **({"session": who} if who else {}), **({"ask": e["ask"]} if "ask" in e else {})}


def _entry(e: dict, asked: dict[str, dict]) -> dict:
    out = {k: v for k, v in e.items() if k not in ("schema", "changes", "written", "on_landing", "data", "stated", "ask_was", "road",
                                             "landed", "settled", "not_accepted")}
    if "data" in e:
        out["statement"] = statements.text(e["data"])
    return _asking(_unmoved(out), asked)


def _unmoved(x: dict) -> dict:
    """A promise that is not done without what moved: one written before `briefs.check` refused that could be told in no brief."""
    return {k: v for k, v in x.items() if k not in ("beyond", "asked")} if x.get("state") in briefs.UNDONE else x


def _asking(x: dict, asked: dict[str, dict]) -> dict:
    """A problem that needs the owner, as a brief can tell it: when no decision can ask its question, it is not started."""
    q = asked.get(x.get("ask"))
    if x.get("state") != "needs_you" or q and q["state"] != questions.WITHDRAWN:
        return x
    return {**x, "state": "not_started", "note_of_the_kit": "it was to wait for the owner's answer, but its question "
            + (f"was withdrawn: {q['closed']['reason']}" if q else "is not one a brief can ask")}


def _question(q: dict) -> dict:
    out = {"ask": q["id"], "state": q["state"], "plan": q["plan"],
           **{k: q[k] for k in questions.FIELDS if k in q and q[k] not in questions.EMPTY}}
    for k in ("answer", "ruling"):
        if q[k]:
            out[k] = q[k]["text"]
    return out


def _newest(cfg: Config) -> dict | None:
    name = next(iter(briefs.names(cfg)), None)
    return briefs.load(cfg, name) if name else None


def _told_before(cfg: Config) -> dict[str, datetime]:
    """The entries the newest stored brief tells, each with that brief's end."""
    b = _newest(cfg)
    return {} if b is None else {i: briefs.when(b["covers"]["to"]) for part in briefs.TELLS for x in b[part]
                                 for i in briefs.told_entries(x) if isinstance(i, str)}


def _last(cfg: Config) -> dict | None:
    """Of the newest stored brief: its open matters that no entry or question carries. A brief written by hand
    may leave out an id or give one twice; then the item gets one here."""
    b = _newest(cfg)
    if b is None:
        return None
    asks = state.registered(cfg)
    of = {d["id"]: questions.current(asks, d["ask"]) for d in b["decisions"] if isinstance(d.get("ask"), str)}

    def asking(p: dict) -> dict:  # its question is registered: the decision that asked it is not carried
        return _asking({**p, "ask": of[p["decision"]]}, _full(cfg)) if p.get("decision") in of else p
    return {"written_at": b["written_at"],
            "open": {"decisions": _with_ids("decision", [d for d in b["decisions"] if not d.get("ask")]),
                     "problems": _with_ids("problem", [asking(p) for p in b["problems"] if p["state"] != "handled" and not p.get("entry")]),
                     "promises": _with_ids("promise", [_unmoved(p) for p in b["promises"] if not p.get("entry")
                                                       and entries.is_open({"kind": "promise", **p})])}}


def _with_ids(what: str, items: list[dict]) -> list[dict]:
    seen, out = set(), []
    for n, x in enumerate(items, 1):
        ident = x.get("id")
        if not isinstance(ident, str) or not ident or ident in seen:
            ident = f"earlier-{what}-{n}"
        seen.add(ident)
        out.append({**x, "id": ident})
    return out


def _filled(said: dict, asked: dict[str, dict], road: list[dict], blocks: dict[str, str], asks: dict[str, str]) -> None:
    """Put in what the kit knows better than the writer. Each registered question goes into the decision that names it, word for
    word: what a button stores must be what the owner reads. The writer adds a name, a letter and facts, and may say otherwise
    why it matters now. Then the road, from the steps; which of them each problem blocks (`blocks`: entry to step); and the question
    whose answer is the owner's word on a promise (`asks`: entry to question), with the decision that asks it."""
    for n, d in enumerate(_list(said.get("decisions"))):
        q = asked.get(d["ask"]) if isinstance(d, dict) and isinstance(d.get("ask"), str) else None
        if q is None:
            continue
        ours = {k: q[k] for k in questions.FIELDS if k in q}
        if "options" in ours:
            added = {o.get("id"): {k: o[k] for k in ("fact", "no_work") if k in o} for o in _dicts(d.get("options")) if isinstance(o.get("id"), str)}
            ours["options"] = [{**added.get(o["id"], {}), **o} for o in ours["options"]]
        own = {k: d[k] for k in ("id", "ask", "short", "letter", "why_now", "because", "evidence", "waiting_costs") if k in d}
        said["decisions"][n] = {**own, **ours, **{k: own[k] for k in ("why_now", "because", "evidence", "waiting_costs") if k in own}}
    ahead, by_ask = {s["id"] for s in road}, {d["ask"]: d.get("id") for d in _dicts(said.get("decisions")) if isinstance(d.get("ask"), str)}
    said["road"] = [{**{k: v for k, v in s.items() if k != "ask"}, **({"decision": by_ask[s["ask"]]} if s.get("ask") in by_ask else {})}
                    for s in road]
    for d in _dicts(said.get("decisions")):
        for x in (d, *_dicts(d.get("options"))):  # a step that was reached since: the work begins now, or belongs nowhere
            spot = {k: i for k, i in x.pop("road").items() if isinstance(i, str) and i in ahead} if isinstance(x.get("road"), dict) else {}
            if "to" in spot:
                x["road"] = spot
    for p in _dicts(said.get("problems")):
        p.pop("road", None)
        if step := next((blocks[i] for i in briefs.told_entries(p) if isinstance(i, str) and blocks.get(i) in ahead), None):
            p["road"] = step
    for p in _dicts(said.get("promises")):
        old, ask = p.pop("decision", None), asks.get(p["entry"]) if isinstance(p.get("entry"), str) else None
        p.pop("ask", None)
        if ask in by_ask:
            p |= {"ask": ask, "decision": by_ask[ask]}
        elif "entry" not in p and old in [d.get("id") for d in _dicts(said.get("decisions"))]:  # one of the last brief, told again
            p["decision"] = old


# ---------------------------------------------------------------- what the writer is held to


def held(b: dict, given: dict, settled: dict) -> list[str]:
    """What is wrong with a brief of the right shape, against the records it was written from: something left out,
    changed or made up. `settled`: the matters of the last brief that the writer says a record settles."""
    by_id = {e["id"]: e for e in given["entries"]}
    last = given["last_brief"] or {"open": {}}
    carried = {part: {c["id"]: c for c in items} for part, items in last["open"].items()}
    landed = {x["source"] for x in given["landings"]}
    bad, told = [], []
    for part in briefs.TELLS:
        ids = [x["id"] for x in b[part] if isinstance(x.get("id"), str)]
        bad += [f"two of {part} have the id {i}" for i in sorted({i for i in ids if ids.count(i) > 1})]
        for x in b[part]:
            mine = [i for i in briefs.told_entries(x) if isinstance(i, str)]
            told += mine
            old = carried.get(part, {}).get(x.get("id")) if isinstance(x.get("id"), str) else None
            found = [f"entry {i} is not among the records given" for i in mine if i not in by_id]
            if not mine and not old and not (part in ("done", "also_landed") and any(
                    isinstance(s, str) and s in landed for s in _list(x.get("sources")))):
                found.append("names no entry, so it is in no record")
            for e in (by_id[i] for i in mine if i in by_id):
                found += _unlike(x, e)
            if old and not mine:
                found += _unlike(x, {**old, "kind": briefs.TELLS[part][0]})
            of = [by_id[i] for i in mine if i in by_id] or [old or {}]
            if part == "problems" and ("left" in x) != any("left" in e for e in of):
                found.append("left: its record says that nothing stays wrong" if "left" in x else
                             f"left: its record says what stays wrong: {next(e['left'] for e in of if 'left' in e)!r}")
            bad += [f"{briefs.named(part, x)}: {f}" for f in found]
    bad += [f"entry {i} ({by_id[i]['kind']}) is told nowhere" for i in by_id if i not in told]
    bad += [f"entry {i} is told twice" for i in sorted({i for i in told if told.count(i) > 1})]

    asked, open_ids = {q["ask"]: q for q in given["questions"]}, carried.get("decisions", {})
    asks = [d.get("ask") for d in b["decisions"]]
    bad += [f"question {i} is asked by {'no decision' if i not in asks else 'two decisions'}" for i in asked if asks.count(i) != 1]
    for d in b["decisions"]:
        found = []
        if d.get("ask") not in [*asked] and (d.get("ask") or d.get("id") not in [*open_ids]):
            found.append("names no question of the records")
        if isinstance(d.get("letter"), str):
            found += questions.letter_faults(d["letter"], [o.get("id") for o in _dicts(d.get("options"))])
        bad += [f"decision {d.get('id')}: {f}" for f in found]

    known = {*by_id, *landed, *asked}
    for part, items in carried.items():
        here = [x.get("id") for x in b[part]]
        name = briefs.NAMES[part]
        bad += [f"{name} {i} of the last brief is still open and is not told: tell it under that id, or name in settled the entry, "
                "landing or question that settles it" for i in items if i not in here and not (
                    isinstance(settled.get(i), str) and settled[i] in known)]
    running = [s["session"] for s in given["sessions"]]
    bad += [f"working_now: no session {w.get('session')} runs" for w in b["working_now"] if w.get("session") not in running]
    at_work = [w.get("session") for w in b["working_now"]]
    bad += [f"working_now: session {s} is told {'nowhere' if s not in at_work else 'twice'}" for s in running if at_work.count(s) != 1]

    copied = {t for _, t in words.shown([given["questions"], given["entries"], given["road"]])}
    said = {k: b.get(k) for k in SAYS}
    numbers = _given_numbers(given)
    return bad + words.clock_faults(said, copied) + [f"{label}: the number {n} is in no record" for label, t in words.shown(said)
                                                     for n in sorted(_numbers(t) - numbers)]


def _unlike(x: dict, e: dict) -> list[str]:
    """Where a problem or promise says something else than its entry, or than the last brief did."""
    same = {"problem": ("state",), "promise": ("state", "proof")}.get(e["kind"], ())
    bad = [f"{k} is {x.get(k)!r}, but its record {e['id']} has {e[k]!r}" for k in same if x.get(k) != e[k]]
    if e["kind"] == "promise":
        row = lambda r: (r.get("what"), r.get("before"), r.get("now"))
        bad += [f"the row {r.get('what')!r} is not as its record has it" for r in _dicts(x.get("rows")) if row(r) not in map(row, e["rows"])]
        for part, says in (("missed", "that something did not come as it said"), ("beyond", "that something else moved")):
            ours, was = next(iter(_dicts([x.get(part)])), {}), e.get(part) or {}
            if bool(ours) != bool(was):
                bad.append(f"{part}: its record says {says}" if was else f"{part}: its record has none")
            bad += [f"{part}: it has a {k} that its record has not" if ours.get(k) else f"{part}: its record has a {k}: {was[k]!r}"
                    for k in ("word", "because") if ours and was and bool(ours.get(k)) != bool(was.get(k))]
        if x.get("nothing_else") and not e.get("nothing_else"):
            bad.append("says that nothing else moved, and its record does not")
    return bad


def _given_numbers(given: dict) -> set[str]:
    """The numbers a brief may use: those in the texts of the records, and the days. Not those of ids, sources and hours: nearly every small
    number is in one of them."""
    texts = (t for k in ("entries", "questions", "road", "landings", "last_brief", "sessions") for label, t in words.shown(given[k], k)
             if not label.endswith((" at", " written_at")))
    days = {t[:10].replace("-", " ") for t in re.findall(r"\d{4}-\d\d-\d\d", json.dumps(given))}
    return set().union(*map(_numbers, texts), *map(_numbers, days), {str(q["decides"]) for q in given["questions"] if "decides" in q})


def _list(x) -> list:
    return x if isinstance(x, list) else []


def _dicts(x) -> list[dict]:
    """The objects of a list the writer gave; what is wrong with the others `brief check` says."""
    return [i for i in _list(x) if isinstance(i, dict)]


def _numbers(text: str) -> set[str]:
    """The numbers in a text, `1,293` and `1293` as one."""
    return {f"{Decimal(n.replace(',', '')).normalize():f}" for n in re.findall(r"\d+(?:,\d{3})*(?:\.\d+)?", text)}


# ---------------------------------------------------------------- Claude Code


class Claude:
    """One session without tools; each `say` is one message and gives the reply."""

    def __init__(self, cfg: Config, deadline: float, on_first=lambda: None):
        room = cfg.writer_dir / "room"  # empty: there is nothing of ours where it runs
        room.mkdir(parents=True, exist_ok=True)
        env = {"HOME": str(Path.home()), "PATH": _path(), "LANG": "C.UTF-8", "USER": os.environ.get("USER", ""),
               "DISABLE_AUTOUPDATER": "1"}
        self.deadline, self.on_first, self.model, self.last = deadline, on_first, None, ""
        self.first_by = time.time() + FIRST_S
        self.log = open(cfg.writer_dir / "stream.jsonl", "w")
        self.lines: queue.Queue = queue.Queue()
        self.p = subprocess.Popen(_claude(cfg), cwd=room, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, errors="replace", start_new_session=True)
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self) -> None:
        try:
            for line in self.p.stdout:
                self.lines.put(line)
                try:
                    self.log.write(line)
                    self.log.flush()
                except OSError:  # a full disk: the log is for looking back, the brief does not need it
                    pass
        finally:
            self.lines.put(None)

    def _write(self, line: str) -> None:
        try:
            self.p.stdin.write(line)
            self.p.stdin.flush()
        except (OSError, ValueError):
            pass  # it has ended: what it said last tells why

    def say(self, text: str) -> str:
        message = {"type": "user", "message": {"role": "user", "content": text}}
        # In a thread: a message larger than the pipe waits for its reader, and one that hangs never reads it.
        threading.Thread(target=self._write, args=(json.dumps(message) + "\n",), daemon=True).start()
        while True:
            d = self._event()
            if d.get("type") == "system" and d.get("subtype") == "init":
                if d.get("tools") != [] or d.get("mcp_servers"):
                    raise Failed("Claude Code started with tools although it was told to have none, so it was stopped. "
                                 "This version of the kit does not fit it.")
                self.model = d.get("model")
            elif d.get("type") == "result":
                if d.get("is_error") or not isinstance(d.get("result"), str):
                    raise Failed(_its_words(str(d.get("result") or d.get("subtype") or "no reason given")))
                if self.model is None:
                    raise Failed("Claude Code did not say which tools it has, so what it wrote was not used.")
                return d["result"]

    def _event(self) -> dict:
        while True:
            until = self.deadline if self.first_by is None else min(self.deadline, self.first_by)
            try:
                if time.time() >= self.deadline:  # also when it never stops talking
                    raise queue.Empty
                line = self.lines.get(timeout=max(0.01, until - time.time()))
            except queue.Empty:
                raise Failed(_too_long() if self.first_by is None or time.time() >= self.deadline else
                             f"Claude Code gave no sign of life for {FIRST_S} seconds. Start “claude” in a terminal: it may be "
                             "asking something.") from None
            if line is None:
                raise Failed(_its_words(self.last or "nothing"))
            try:
                d = json.loads(line)
            except ValueError:
                self.last = line.strip()[-300:] or self.last
                continue
            if isinstance(d, dict):
                if self.first_by is not None:
                    self.first_by = None
                    self.on_first()
                return d

    def close(self) -> None:
        try:
            os.killpg(self.p.pid, signal.SIGKILL)  # what it started too
        except ProcessLookupError:
            pass
        self.p.wait()
        self.reader.join(2)
        for f in (self.p.stdin, self.log, *([] if self.reader.is_alive() else [self.p.stdout])):
            try:
                f.close()
            except OSError:
                pass


def _its_words(said: str) -> str:
    more = " Start “claude” in a terminal and log in, then ask again." if re.search(r"log ?in", said, re.I) else ""
    return f"Claude Code stopped and said: {said.strip()[:300].rstrip('.')}.{more}"


# ---------------------------------------------------------------- the run


def _read_reply(text: str) -> tuple[dict, dict, list[str]]:
    """The parts of the brief in a reply, what it calls settled, and why it cannot be read."""
    try:
        d = json.loads(text[text.index("{"):text.rindex("}") + 1])
    except ValueError as exc:
        return {}, {}, [f"the reply is not one JSON object: {exc}"]
    settled = d.get("settled", {})
    return ({k: d[k] for k in SAYS if k in d}, settled if isinstance(settled, dict) else {},
            [] if isinstance(settled, dict) else ["settled is not an object"])


def write(cfg: Config, ident: str, deadline: float) -> dict:
    """Gather, let it write, and hold it to the records; the brief, not stored yet."""
    given = gather(cfg)
    blocks = {e["id"]: e["road"] for e in entries.load_all(cfg) if "road" in e}
    state.write_json(cfg.writer_dir / "records.json", given)
    claude = Claude(cfg, deadline, lambda: _change(cfg, ident, state="writing"))
    try:
        reply = claude.say(json.dumps(given, indent=1, ensure_ascii=False))
        for left in reversed(range(CORRECTIONS + 1)):
            said, settled, bad = _read_reply(reply)
            _filled(said, {q["ask"]: _full(cfg).get(q["ask"], q) for q in given["questions"]}, given["road"], blocks,
                    {e["id"]: e["ask"] for e in given["entries"] if "ask" in e})
            b = {"schema": briefs.SCHEMA, "written_at": _iso(time.time()),
                 "written_by": f"a fresh Claude Code session ({claude.model}), when the owner asked", "covers": given["period"], **said}
            if not bad:
                bad = briefs.check(cfg, b)[0]
                if not briefs.shape(b):
                    bad += [f for f in held(b, given, settled) if f not in bad]
            if not bad:
                return b
            if _changed(cfg, given):
                raise Failed("A question or an entry was taken back while the brief was being written. Ask again.")
            if not left:
                raise Failed(f"The brief still had {len(bad)} faults after {CORRECTIONS} corrections, so it was not stored. The "
                             f"first: {bad[0]}")
            reply = claude.say("The kit refused the brief:\n" + "\n".join(f"- {f}" for f in bad)
                               + "\n\nCorrect these, keep the rest, and send the whole brief again as one JSON object.")
    finally:
        claude.close()
    raise AssertionError("unreachable")


def _changed(cfg: Config, given: dict) -> bool:
    """A record the writer was given is not one any more, so no correction can make its brief right."""
    there, asked = {e["id"]: e for e in entries.load_all(cfg)}, _full(cfg)
    again = lambda e: e["kind"] == "step" and briefs.is_ahead(there[e["id"]]) and not briefs.is_landing(there[e["id"]])
    closed = lambda q: asked[q]["state"] if q in asked else questions.WITHDRAWN
    return any(e["id"] not in there for e in given["entries"] + given["road"]) or any(map(again, given["entries"])) or any(
        q["state"] not in SETTLED and closed(q["ask"]) in (questions.WITHDRAWN, questions.REPLACED) for q in given["questions"])


def run(cfg: Config, ident: str) -> None:
    """The whole job, in a process of its own. However it ends, the job says so."""
    with _lock(cfg):  # held by `start` until the job is written whole
        job = _job(cfg)
    if not job or job["id"] != ident:
        return
    try:
        b = write(cfg, ident, job["deadline"])
        with _lock(cfg):
            if (_job(cfg) or {}).get("id") != ident:
                return  # the owner has asked again since
            if time.time() > job["deadline"] + LATE_S:  # it was told as failed: the machine slept, or the clock was put right
                raise Failed(_too_long())
            at = briefs.when(b["written_at"]).timestamp()
            while briefs.name_of(b) in briefs.names(cfg):  # one a minute: a brief is named by it
                at += 60
                b["written_at"] = _iso(at)
            _save(cfg, {**_job(cfg), "state": "ready", "brief": briefs.add(cfg, b), "ended_at": _iso(time.time())})
        return
    except Failed as exc:
        why = str(exc)
    except (briefs.BriefError, entries.EntryError, records.SessionError, Refused) as exc:
        why = f"The records cannot be read: {exc}"
    except Exception as exc:
        state.record_error("brief writer", f"{type(exc).__name__}: {exc}")
        _change(cfg, ident, state="failed", ended_at=_iso(time.time()), why=f"The kit itself failed ({type(exc).__name__}: {exc}).")
        raise
    _change(cfg, ident, state="failed", ended_at=_iso(time.time()), why=why)


if __name__ == "__main__":
    run(config.load(), sys.argv[1])
