"""`factory wake [--plan P] [--dry-run]`: one command for control's wake (design control-scripts D11, amended
2026-12-20).

It prints what `orient --plan P --mark-seen` shows (the plan's inbox answers, now marked picked up, and its open
asks), then each session of P whose liveness or report changed since the last wake, with its whole latest report
and its status file's phase, waiting on and ask, then the exact command for the next watcher. Sessions that another
worker started and leads are only named, unless one waits for the owner. It writes the plan's
wake stamp (`<state_dir>/wakes/<P>.json`), which the watch guard compares with the woke stamp of the watcher and the
listener. Read only otherwise; `--dry-run` writes no stamp and marks nothing seen. In a session that is not the plan's
control while another one is, it refuses.
"""

from __future__ import annotations

import time
from datetime import datetime

from . import handover, orient, plans, records, report, state
from .config import Config

BUSY = ("working", "in tool", "background")
"""Liveness a busy session moves between from one tool call to the next: one state for "changed"."""


def _kind(liveness: str) -> str:
    return "busy" if liveness in BUSY else liveness


def _hhmm(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%H:%M")


def wake(cfg: Config, plan_name: str | None, dry_run: bool) -> int:
    found = cfg.controlled_plans()
    if plan_name is None and len(found) != 1:
        print("\n".join(orient.listing(found) if found else ["no plan is controlled (a plan note with an active "
                                                                "status and a control field)"]))
        return 2
    try:
        plan = cfg.plan(plan_name)
    except plans.PlanError as exc:
        print(f"wake: {exc}")
        return 2
    if not dry_run and (why := state.not_its_control(cfg, plan.short_name)):
        print(f"wake: {why}")
        return 1
    print("\n".join(lines(cfg, plan, dry_run)))
    return 0


def lines(cfg: Config, plan: plans.Plan, dry_run: bool, now: float | None = None) -> list[str]:
    now = time.time() if now is None else now
    short = plan.short_name
    stamp_path = cfg.wakes_dir / f"{short}.json"
    last = state.read_json(stamp_path)
    out = orient.lines(cfg, plan, mark_seen=not dry_run, now=now)

    running = records.running_workers(cfg)
    everyone = state.sessions(cfg, now, screens=True)
    mine = orient.sessions_of(cfg, short, everyone, running, now)
    led = [s for s in mine if s.name in state.led(everyone) and s.liveness not in state.OWNERS]
    mine = [s for s in mine if s not in led]
    before = (last or {}).get("sessions", {})
    seen: dict[str, dict] = {}
    changed, unchanged = [], []
    for s in mine:
        v = orient.session_view(cfg, s, running)
        heard = report.last_key(s.beat)  # first: what comes in between rings again rather than never
        rep = report.find(cfg, s.name, v["worktree"] or "/nonexistent")
        now_seen = {"liveness": _kind(s.liveness), "report": report.key(rep)}
        seen[s.name] = {**now_seen, "heard": heard}
        old = {k: v for k, v in before[s.name].items() if k != "heard"} if s.name in before else None
        if old == now_seen:
            unchanged.append(s.name)
        else:
            changed.append((s, rep, old, now_seen))

    out.append("=" * 100)
    if last:
        out.append(f"since the last wake ({_hhmm(last['at'])}, {orient._ago(now - last['at'])} ago): "
                   f"{len(changed)} session(s) changed")
    else:
        out.append(f"no wake recorded for {short} yet: every session is shown ({len(changed)})")
    for s, rep, old, new in changed:
        what = []
        if (old or {}).get("liveness") != new["liveness"]:
            what.append(f"{old['liveness'] if old else 'new'} -> {s.liveness}")
        what.append("a new report" if (old or {}).get("report") != new["report"] else "no new report")
        out += ["", f"== {s.name} ({s.liveness}; {s.detail if s.stopped else s.detail[:80]}): {', '.join(what)}"]
        if s.status:
            age = orient._ago(now - s.status_mtime) if s.status_mtime else "?"
            out.append(f"   status ({age} old):")
            out += [f"   {k}: {s.status.get(k) or '-'}" for k in ("phase", "waiting on", "ask")]
        else:
            out.append("   status: no status file")
        if rep is None:
            out.append("   report: none yet")
        elif old and old.get("report") == new["report"]:
            out.append(f"   report: the same as at the last wake ({report.first_line(rep)[:120]}); "
                       f"`factory report {s.name}` prints it again")
        else:
            out += [f"   report, whole ({rep.at}, {rep.transcript}):", "", rep.text.rstrip(), ""]
    gone = sorted(set(before) - set(seen) - {s.name for s in led})
    if gone:
        out += ["", "no longer listed (closed or gone since the last wake): " + ", ".join(gone)]
    if unchanged:
        out += ["", "unchanged since the last wake: " + ", ".join(unchanged)]

    if led:
        out += ["", "left to the session that started them: " +
                ", ".join(f"{s.name} ({s.liveness}; {s.lead})" for s in led)]

    if told := handover.wake_line(cfg, short):
        out += ["", told]
    if state.live_watchers(cfg, short):
        out += ["", "next watcher: one runs already"]
    elif any(r.plan == short for r in running):
        out += ["", "next watcher: start it as a background task (the Bash tool's run_in_background, never with &):",
                *orient.watch_commands(short)]
    else:
        out += ["", f"next watcher: none is needed, no worker of {short} runs"]
    if dry_run:
        out.append("dry run: no wake stamp written, no answer marked seen")
    else:
        state.write_json(stamp_path, {"at": now, "sessions": seen})
        out.append(f"wake stamp written ({_hhmm(now)})")
    return out
