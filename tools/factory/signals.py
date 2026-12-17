"""Nightly signals on disk: one file per problem, keyed by repo + check + subject.

The nightly runner reports what each check saw (`Observation`s for problems, `Point`s for metrics);
`reconcile` turns a night of them into signals:
- a new problem opens a signal (state `open`: untriaged);
- a problem seen again updates its signal (last night, nights seen, history); a triaged signal also
  reopens when the problem's fingerprint is not the one it was triaged with, or when it has none;
- a problem not seen again, by a check that ran to the end, closes its signal (state `closed`);
- a metric (wall time, peak, coverage) flags against the median of its earlier points, only when the
  move persists or is large; while its signal is open the reference is frozen, so a regression that
  stays does not close itself as the rolling median catches up.

Triage (the owner, in a session) marks a signal `dismissed` (reason kept), `watched` or `promoted`
(with the vault note that records it as a finding). Only `open` signals are untriaged.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import state, timing

SEVERE, WARN = "severe", "warn"
UNTRIAGED = "open"
TRIAGE_STATES = ("dismissed", "watched", "promoted")
HISTORY = 30


@dataclass
class Observation:
    """A problem a check saw tonight."""
    repo: str
    check: str
    subject: str
    severity: str        # severe | warn
    cls: str             # correctness | failure | timeout | infra | ...
    title: str
    detail: str = ""
    fingerprint: str | None = None  # what it reports: a change reopens a triaged signal. None: it cannot
                                    # say what it reports, so it reopens whenever it is seen
    accept: dict | None = None      # what dismissal does: {"copy": [src, dst]} or {"remove": path}


@dataclass
class Point:
    """One night's value of a metric series."""
    repo: str
    check: str
    subject: str         # "check", "export nhs/base.yaml", "coverage"
    metric: str          # wall_s | peak_kb | coverage_pct
    value: float
    ok: bool = True      # a failed run's point never enters a median


@dataclass
class Params:
    window: int = 7
    min_points: int = 3
    drift_pct: float = 20
    persist: int = 3
    large_pct: float = 50
    floor_wall_s: float = 2
    floor_peak_kb: float = 64 * 1024
    coverage_drop_pt: float = 0.5

    @classmethod
    def from_nightly(cls, n) -> "Params":
        return cls(window=n.window, min_points=n.min_points, drift_pct=n.drift_pct, persist=n.persist,
                   large_pct=n.large_pct, floor_wall_s=n.floor_wall_s, floor_peak_kb=n.floor_peak_mb * 1024,
                   coverage_drop_pt=n.coverage_drop_pt)


# ---------------------------------------------------------------- files


def _slug(text: str, n: int = 60) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-")[:n] or "x"


def signal_id(repo: str, check: str, subject: str) -> str:
    h = hashlib.sha1(f"{repo}\0{check}\0{subject}".encode()).hexdigest()[:8]
    return f"{_slug(repo, 24)}--{_slug(check, 32)}--{_slug(subject)}-{h}"


def sig_dir(store: Path) -> Path:
    return store / "signals"


def load_all(store: Path) -> list[dict]:
    d = sig_dir(store)
    out = [s for f in sorted(d.glob("*.json")) if (s := state.read_json(f))] if d.is_dir() else []
    return out


def get(store: Path, sid: str) -> dict | None:
    """A signal by id, or a unique prefix or suffix of it (the 8-character hash `signals` prints)."""
    exact = state.read_json(sig_dir(store) / f"{sid}.json")
    if exact:
        return exact
    match = [s for s in load_all(store) if s["id"].startswith(sid) or s["id"].endswith(sid)]
    return match[0] if len(match) == 1 else None


def save(store: Path, sig: dict) -> None:
    state.write_json(sig_dir(store) / f"{sig['id']}.json", sig)


def untriaged(store: Path) -> list[dict]:
    return [s for s in load_all(store) if s["state"] == UNTRIAGED]


# ---------------------------------------------------------------- metrics


def metrics_path(store: Path) -> Path:
    return store / "metrics.jsonl"


def record_points(store: Path, night: str, points: list[Point]) -> None:
    timing.append(metrics_path(store), [{"night": night, **asdict(p)} for p in points])


def _series_key(p: dict | Point) -> tuple:
    d = p if isinstance(p, dict) else asdict(p)
    return d["repo"], d["check"], d["subject"], d["metric"]


def metric_subject(subject: str, metric: str) -> str:
    return f"{subject} {metric}"


def _history(store: Path) -> dict[tuple, list[dict]]:
    out: dict[tuple, list[dict]] = {}
    try:
        text = metrics_path(store).read_text()
    except OSError:
        return out
    for line in text.splitlines():
        try:
            p = json.loads(line)
        except ValueError:
            continue
        out.setdefault(_series_key(p), []).append(p)
    return out


def _floor(metric: str, prm: Params) -> float:
    return prm.floor_wall_s if metric == "wall_s" else prm.floor_peak_kb if metric == "peak_kb" else 0


def evaluate(points: list[dict], metric: str, prm: Params, reference: float | None) -> dict:
    """Judge the newest point of one series.

    `points` are the series' points since its last acceptance, oldest first, the newest tonight.
    `reference` is the frozen median of an open signal, or None. Returns
    {"verdict": flag|ok|learning|failed, "severity", "reference", "change", "detail"}.
    """
    now = points[-1]
    if not now["ok"]:
        return {"verdict": "failed"}
    good = [p for p in points if p["ok"]]
    if metric == "coverage_pct":
        ref = reference if reference is not None else timing.median([p["value"] for p in good[:-1][-prm.window:]])
        if ref is None or (reference is None and len(good) - 1 < prm.min_points):
            return {"verdict": "learning"}
        drop = ref - now["value"]
        detail = f"coverage {now['value']:.2f}% against {ref:.2f}% ({-drop:+.2f} pt)"
        if drop > prm.coverage_drop_pt:
            return {"verdict": "flag", "severity": WARN, "reference": ref, "change": -drop, "detail": detail}
        return {"verdict": "ok", "detail": detail}

    floor = _floor(metric, prm)

    def rise(value: float, ref: float) -> float | None:
        """The rise in % when it clears the floor, else None."""
        if not ref or value - ref <= floor:
            return None
        return (value - ref) / ref * 100

    def fmt(v):
        return f"{v:.1f}s" if metric == "wall_s" else f"{v / 1048576:.2f} GiB"

    if reference is not None:  # an open signal: judged against the reference it opened with
        r = rise(now["value"], reference)
        detail = f"{fmt(now['value'])} against {fmt(reference)} when it opened" + (f" ({r:+.0f}%)" if r else "")
        if r is not None and r > prm.drift_pct:
            sev = SEVERE if r > prm.large_pct else WARN
            return {"verdict": "flag", "severity": sev, "reference": reference, "change": r, "detail": detail}
        return {"verdict": "ok", "detail": detail}

    before = good[:-1][-prm.window:]
    if len(before) < prm.min_points:
        return {"verdict": "learning"}
    ref = timing.median([p["value"] for p in before])
    r = rise(now["value"], ref)
    if r is not None and r > prm.large_pct:
        return {"verdict": "flag", "severity": SEVERE, "reference": ref, "change": r,
                "detail": f"{fmt(now['value'])} against a median of {fmt(ref)} ({r:+.0f}%, over {prm.large_pct:g}%)"}
    tail, base = good[-prm.persist:], good[:-prm.persist][-prm.window:]
    if len(tail) == prm.persist and len(base) >= prm.min_points:
        bref = timing.median([p["value"] for p in base])
        rises = [rise(p["value"], bref) for p in tail]
        if all(x is not None and x > prm.drift_pct for x in rises):
            return {"verdict": "flag", "severity": WARN, "reference": bref, "change": rises[-1],
                    "detail": f"{fmt(now['value'])} against a median of {fmt(bref)}: above it by more than "
                              f"{prm.drift_pct:g}% for {prm.persist} nights ({', '.join(f'{x:+.0f}%' for x in rises)})"}
    return {"verdict": "ok", "detail": f"{fmt(now['value'])} against a median of {fmt(ref)}"
                                       + (f" ({r:+.0f}%)" if r else "")}


# ---------------------------------------------------------------- reconcile


def _new(obs: Observation, night: str) -> dict:
    return {
        "id": signal_id(obs.repo, obs.check, obs.subject),
        "key": {"repo": obs.repo, "check": obs.check, "subject": obs.subject},
        "severity": obs.severity, "cls": obs.cls, "state": UNTRIAGED, "title": obs.title,
        "detail": obs.detail, "fingerprint": obs.fingerprint, "accept": obs.accept,
        "first_night": night, "last_night": night, "nights": 0, "occurrences": 1, "history": [],
        "reference": None, "triage": None, "closed": None, "created": time.time(),
    }


def _seen(sig: dict, obs: Observation, night: str, value=None) -> None:
    sig.update(severity=obs.severity, title=obs.title, detail=obs.detail, accept=obs.accept,
               last_night=night)
    if not sig["history"] or sig["history"][-1]["night"] != night:
        sig["nights"] += 1
    sig["history"] = [h for h in sig["history"] if h["night"] != night]
    sig["history"].append({"night": night, "value": value, "detail": obs.detail[:500]})
    sig["history"] = sig["history"][-HISTORY:]


def observe(store: Path, night: str, obs: Observation, value=None, reference=None) -> str:
    """Record one problem seen tonight. Returns opened | updated | reopened."""
    sid = signal_id(obs.repo, obs.check, obs.subject)
    sig = state.read_json(sig_dir(store) / f"{sid}.json")
    how = "updated"
    if sig is None:
        sig, how = _new(obs, night), "opened"
    elif sig["state"] == "closed":
        sig.update(state=UNTRIAGED, closed=None, triage=None, occurrences=sig.get("occurrences", 1) + 1,
                   reference=None)
        how = "reopened"
    elif sig["state"] in TRIAGE_STATES and _changed(sig, obs):
        sig.update(state=UNTRIAGED, triage={**(sig["triage"] or {}), "reopened": night})
        how = "reopened"
    if reference is not None and sig.get("reference") is None:
        sig["reference"] = reference
    sig["fingerprint"] = obs.fingerprint
    _seen(sig, obs, night, value)
    save(store, sig)
    return how


def _changed(sig: dict, obs: Observation) -> bool:
    """A triaged signal reopens when what it reports changed since triage, or cannot be compared."""
    if sig["cls"] in ("timing", "coverage"):
        # a new flag after a dismissal is judged on points since the dismissal: a new problem
        return sig["state"] == "dismissed"
    at_triage = (sig.get("triage") or {}).get("fingerprint")
    return obs.fingerprint is None or obs.fingerprint != at_triage


def close(store: Path, sig: dict, night: str, why: str) -> None:
    sig["closed"] = {"night": night, "why": why, "from": sig["state"]}
    sig["state"] = "closed"
    sig["reference"] = None
    save(store, sig)


def accept_night(sig: dict | None) -> str | None:
    if sig and sig["state"] == "dismissed" and sig.get("triage"):
        return sig["triage"].get("night")
    return None


def reconcile(store: Path, night: str, observations: list[Observation], points: list[Point],
              complete: set[tuple[str, str]], prm: Params) -> dict:
    """Apply one night. `complete` holds (repo, check) pairs that ran to the end tonight: only their
    problems that were not seen again close. Returns {opened, updated, reopened, closed: [ids]}."""
    out = {"opened": [], "updated": [], "reopened": [], "closed": []}
    seen: set[str] = set()
    for obs in observations:
        how = observe(store, night, obs)
        sid = signal_id(obs.repo, obs.check, obs.subject)
        out[how].append(sid)
        seen.add(sid)

    record_points(store, night, points)
    history = _history(store)
    for p in points:
        key = _series_key(p)
        subject = metric_subject(p.subject, p.metric)
        sid = signal_id(p.repo, p.check, subject)
        sig = state.read_json(sig_dir(store) / f"{sid}.json")
        since = accept_night(sig)
        pts = [q for q in history.get(key, []) if since is None or q["night"] >= since]
        pts = [q for q in pts if q["night"] <= night]
        live = sig is not None and sig["state"] not in ("closed", "dismissed")
        v = evaluate(pts, p.metric, prm, sig.get("reference") if live else None)
        if v["verdict"] == "flag":
            cls = "coverage" if p.metric == "coverage_pct" else "timing"
            what = {"wall_s": "wall time", "peak_kb": "peak memory", "coverage_pct": "coverage"}[p.metric]
            obs = Observation(p.repo, p.check, subject, v["severity"], cls,
                              f"{p.subject}: {what} {'fell' if cls == 'coverage' else 'rose'} "
                              f"{abs(v['change']):.0f}{' pt' if cls == 'coverage' else '%'}", v["detail"])
            how = observe(store, night, obs, value=p.value, reference=v["reference"])
            out[how].append(sid)
            seen.add(sid)
        elif v["verdict"] == "ok" and live and sid not in seen:
            close(store, sig, night, f"back within its band: {v['detail']}")
            out["closed"].append(sid)
            seen.add(sid)

    for sig in load_all(store):
        k = sig["key"]
        # A dismissed problem that goes away closes too, so its return is untriaged again. Metric
        # signals close only by their own verdict (above); a dismissed one keeps its acceptance night.
        if sig["id"] in seen or sig["state"] == "closed" or sig["cls"] in ("timing", "coverage"):
            continue
        if (k["repo"], k["check"]) in complete:
            close(store, sig, night, "not seen again")
            out["closed"].append(sig["id"])
    return out


# ---------------------------------------------------------------- triage


class TriageError(Exception):
    pass


def triage(store: Path, sid: str, new_state: str, reason: str = "", note: str | None = None,
           night: str | None = None, by: str = "owner") -> dict:
    sig = get(store, sid)
    if sig is None:
        raise TriageError(f"no single signal matches {sid!r}")
    if new_state not in TRIAGE_STATES:
        raise TriageError(f"state must be one of {', '.join(TRIAGE_STATES)}")
    if new_state == "dismissed" and not reason.strip():
        raise TriageError("a dismissal needs --reason")
    if new_state == "promoted" and not (note or "").strip():
        raise TriageError("promote needs --note <vault slug>: write the finding with /note first")
    if new_state == "dismissed" and sig.get("accept") and sig["state"] != "closed":
        _accept(store, sig["accept"])
    sig["triage"] = {"state": new_state, "reason": reason, "note": note, "at": time.time(), "by": by,
                     "night": night or sig["last_night"], "fingerprint": sig.get("fingerprint")}
    if sig["state"] != "closed":
        sig["state"] = new_state
    save(store, sig)
    return sig


def _accept(store: Path, accept: dict) -> None:
    """What a dismissal accepts as the new normal: a record into the baseline, or a baseline removed."""
    root = store.resolve()
    if "copy" in accept:
        src, dst = (Path(p) for p in accept["copy"])
        if root not in dst.resolve().parents:
            raise TriageError(f"refusing to write outside the store: {dst}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
    if "remove" in accept:
        p = Path(accept["remove"])
        if root not in p.resolve().parents:
            raise TriageError(f"refusing to remove outside the store: {p}")
        p.unlink(missing_ok=True)


def summary_line(sigs: list[dict]) -> str:
    severe = sum(1 for s in sigs if s["severity"] == SEVERE)
    repos = sorted({s["key"]["repo"] for s in sigs})
    return (f"{len(sigs)} untriaged signal{'s' if len(sigs) != 1 else ''}"
            + (f" ({severe} severe)" if severe else "") + (f" in {', '.join(repos)}" if repos else ""))


def format_signal(s: dict, now_night: str | None = None) -> str:
    k = s["key"]
    tri = s.get("triage") or {}
    extra = f"  [{s['state']}{': ' + tri['reason'] if tri.get('reason') else ''}{' -> ' + tri['note'] if tri.get('note') else ''}]"
    return (f"{s['severity']:<6} {s['id'][-8:]}  {k['repo']}/{k['check']}: {s['title'][:110]}"
            f"  ({s['nights']} night{'s' if s['nights'] != 1 else ''}, since {s['first_night']})"
            + (extra if s["state"] != UNTRIAGED else ""))
