"""`python3 -m factory <command>` (run from tools/, or with tools/ on PYTHONPATH).

  status    problems, running sessions (attention first), open asks, plan progress
  check     validate the config and guard patterns; report hook failures (exit 1 if any)
  watch     block until something needs control, then print only that (for a background task)
  inbox     owner answers control has not picked up yet
  ask       raise a structured decision for the owner (question, options, recommendation, impact)
  answer    answer an open ask from the command line
  ui        serve the status page on localhost
  snapshot  the whole state as JSON (what the page reads)
  timings   each timing-log series (repo + command) against its rolling median
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict

from . import config, plans, state, timing


def snapshot(cfg: config.Config, all_sessions: bool = False, screens: bool = True) -> dict:
    now = time.time()
    sess = state.sessions(cfg, now, screens=screens)
    shown = sess if all_sessions else [s for s in sess if state.is_current(s, now)]
    pl = plans.load(cfg.plans_dir, cfg.plan_statuses)
    decided = state.decisions(cfg, limit=10**6) + [
        {**entry, "source": p.title} for p in pl for entry in p.log
    ]
    decided.sort(key=lambda d: d["at"], reverse=True)
    return {
        "project": cfg.name,
        "now": now,
        "problems": state.check(cfg),
        "sessions": [{**state.session_dict(s), "running": state.is_running(s)} for s in shown],
        "hidden_sessions": len(sess) - len(shown),
        "asks": state.open_asks(cfg, sess),
        "decisions": decided[:80],
        "plans": [
            {**{k: v for k, v in asdict(p).items() if k != "log"}, "fraction": p.fraction,
             "sections": [{**asdict(s), "fraction": s.fraction} for s in p.sections]}
            for p in pl
        ],
        "policy": str(cfg.policy) if cfg.policy else None,
    }


def _ago(ts: float | None, now: float) -> str:
    if not ts:
        return "-"
    m = (now - ts) / 60
    return f"{m:.0f}m" if m < 120 else f"{m / 60:.1f}h" if m < 2880 else f"{m / 1440:.0f}d"


def cmd_status(cfg, args) -> int:
    snap = snapshot(cfg, args.all, screens=not args.no_screens)
    if args.json:
        print(json.dumps(snap, indent=1, default=str))
        return 0
    now = snap["now"]
    order = lambda s: (s["liveness"] not in state.ATTENTION, -(s["status_mtime"] or 0))
    print(f"factory {snap['project']}")
    if snap["problems"]:
        print("\nPROBLEMS")
        for pr in snap["problems"]:
            print(f" ! {pr}")
    active = [s for s in snap["sessions"] if s["running"] or s["liveness"] in state.ATTENTION]
    finished = [s for s in snap["sessions"] if s not in active]
    print("\nsessions")
    if not active:
        print("   none running")
    for s in sorted(active, key=order):
        st = s["status"]
        flag = "!" if s["liveness"] in state.ATTENTION else " "
        print(f" {flag} {s['name']:<24} {s['liveness']:<13} {s['detail'][:60]}")
        if st.get("phase"):
            print(f"     phase: {st['phase'][:100]}   (status {_ago(s['status_mtime'], now)} old)")
        if st.get("waiting on"):
            print(f"     waiting on: {st['waiting on'][:100]}")
    if finished and args.all:
        print("   finished:")
        for s in finished:
            print(f"     {s['name']:<24} {(s['status'].get('phase') or '')[:70]}  ({_ago(s['status_mtime'], now)} ago)")
    elif finished or snap["hidden_sessions"]:
        print(f"   ({len(finished) + snap['hidden_sessions']} finished sessions; --all lists them)")
    open_asks = [a for a in snap["asks"] if not a["answered"]]
    print(f"\ndecisions needed: {len(open_asks)}")
    for a in open_asks:
        print(f"   [{a['id']}] {a['session']}: {a['question'][:140]}")
    print("\nplans")
    for p in snap["plans"]:
        pct = "  –" if p["fraction"] is None else f"{p['fraction'] * 100:3.0f}%"
        print(f"   {pct:>4}  {p['title'][:90]}")
        ready = [i["id"] for i in p["items"] if i["ready"]]
        if ready:
            print(f"         ready: {', '.join(ready)}")
    return 0


def cmd_check(cfg, args) -> int:
    problems = state.check(cfg)
    print(f"factory {cfg.name}: {cfg.path}")
    print(f"  {len(cfg.guard)} guard rules, {len(cfg.status_dirs)} status folders, {len(cfg.decisions)} decisions files")
    for pr in problems:
        print(f" ! {pr}")
    print("  ok" if not problems else f"  {len(problems)} problem(s)")
    return 1 if problems else 0


def cmd_watch(cfg, args) -> int:
    """Return when a session newly needs attention, goes idle, or the owner answers."""
    deadline = time.time() + args.timeout * 60

    def view():
        sess = state.sessions(cfg, screens=True)
        return {s.name: (s.liveness, s.detail) for s in sess if s.in_tmux or s.beat}

    before = view()
    seen_answers = {a["id"] for a in state.inbox(cfg)}
    problems_before = set(state.check(cfg))
    while time.time() < deadline:
        time.sleep(args.interval)
        now_view = view()
        changes = []
        for name, (live, detail) in now_view.items():
            old = before.get(name, (None, None))[0]
            if live != old and (live in state.ATTENTION or live in ("idle", "ended")):
                changes.append(f"{name}: {old or 'new'} -> {live} ({detail})")
        for name in before.keys() - now_view.keys():
            changes.append(f"{name}: gone")
        new_problems = [pr for pr in state.check(cfg) if pr not in problems_before]
        changes += [f"problem: {pr}" for pr in new_problems]
        problems_before.update(new_problems)
        new_answers = [a for a in state.inbox(cfg) if a["id"] not in seen_answers]
        changes += [f"answer for {a['session']}: {a['answer']}" for a in new_answers]
        if changes:
            print("\n".join(changes))
            return 0
        before = now_view
    print(f"no change in {args.timeout:g} min")
    return 0


def cmd_inbox(cfg, args) -> int:
    items = state.inbox(cfg, mark_seen=args.mark_seen)
    if args.json:
        print(json.dumps(items, indent=1))
    else:
        for a in items:
            print(f"[{a['id']}] {a['session']}: {a['answer']}\n    asked: {a['ask']}")
        if not items:
            print("inbox empty")
    return 0


def cmd_ask(cfg, args) -> int:
    ask = {
        "session": args.session, "question": args.question, "options": args.option or [],
        "recommendation": args.recommendation or "", "impact": args.impact or "",
        "created": time.time(),
    }
    ask["id"] = state.ask_id(args.session, args.question)
    state.write_json(cfg.asks_dir / f"{ask['id']}.json", ask)  # same ask twice: same file
    print(ask["id"])
    return 0


def cmd_answer(cfg, args) -> int:
    asks = state.open_asks(cfg, state.sessions(cfg, screens=False))
    match = [a for a in asks if a["id"].startswith(args.id)]
    if len(match) != 1:
        print(f"no single open ask matches {args.id!r}", file=sys.stderr)
        return 1
    state.write_answer(cfg, match[0], args.text)
    print(f"answered {match[0]['id']}")
    return 0


def cmd_timings(cfg, args) -> int:
    n = cfg.nightly
    window = args.window or (n.window if n else 10)
    drift = n.drift_pct if n else 20.0
    rows = timing.report_rows(timing.read(cfg.timing_log), window, drift, args.kind, args.repo)
    if args.json:
        print(json.dumps(rows, indent=1))
    elif not rows:
        print(f"no timing lines in {cfg.timing_log}")
    else:
        print(f"timing log {cfg.timing_log}: last run against the median of up to {window} earlier successful runs")
        print(timing.format_report(rows))
    return 0


def cmd_ui(cfg, args) -> int:
    from .server import serve

    serve(cfg, args.host, args.port)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="factory", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", help="project factory.toml (default: $FACTORY_CONFIG or ~/.config/factory.json)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("status")
    p.add_argument("--json", action="store_true")
    p.add_argument("--all", action="store_true", help="include sessions untouched for 2+ days")
    p.add_argument("--no-screens", action="store_true", help="skip tmux screen checks")
    p.set_defaults(fn=cmd_status)

    p = sub.add_parser("check")
    p.set_defaults(fn=cmd_check)

    p = sub.add_parser("snapshot")
    p.add_argument("--all", action="store_true")
    p.set_defaults(fn=lambda c, a: print(json.dumps(snapshot(c, a.all), indent=1, default=str)) or 0)

    p = sub.add_parser("watch")
    p.add_argument("--timeout", type=float, default=30, help="minutes (default 30)")
    p.add_argument("--interval", type=float, default=20, help="seconds between checks")
    p.set_defaults(fn=cmd_watch)

    p = sub.add_parser("inbox")
    p.add_argument("--mark-seen", action="store_true")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_inbox)

    p = sub.add_parser("ask")
    p.add_argument("--session", required=True)
    p.add_argument("--question", required=True)
    p.add_argument("--option", action="append")
    p.add_argument("--recommendation")
    p.add_argument("--impact")
    p.set_defaults(fn=cmd_ask)

    p = sub.add_parser("answer")
    p.add_argument("id")
    p.add_argument("text")
    p.set_defaults(fn=cmd_answer)

    p = sub.add_parser("timings")
    p.add_argument("--window", type=int, help="earlier successful runs in the median (default: nightly.window or 10)")
    p.add_argument("--kind", choices=["run", "export", "test"])
    p.add_argument("--repo")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_timings)

    p = sub.add_parser("ui")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.set_defaults(fn=cmd_ui)

    args = ap.parse_args(argv)
    try:
        cfg = config.load(args.config)
    except config.ConfigError as exc:
        print(f"factory: {exc}", file=sys.stderr)
        return 2
    return args.fn(cfg, args)
