"""`python3 -m factory <command>` (run from tools/, or with tools/ on PYTHONPATH).

  status    problems, running sessions (attention first), open asks, plan progress
  check     validate the config and guard patterns; report hook failures (exit 1 if any)
  watch     block until something needs control, then print only that (for a background task)
  listening whether each controlled plan's control hears of an answer at once, since when, or why not
  inbox     owner answers control has not picked up yet
  ask       register a question for the owner: JSON from a file or stdin, or flags; --about an entry, filled from it and from
            what a comparison found; --replace an earlier one
  asks      the questions and where each stands (open, answered, picked up, ruled); show or withdraw one
  answer    answer a question: an option, words, or both
  ui        serve the status page on localhost
  snapshot  the whole state as JSON (what the page reads)
  quiet     the owner needs the machine: on, off, status (the gate reads it; running suites finish)
  timings   each timing-log series (repo + command + mode, or GATE_SERIES) against its rolling median; --pytest, --slowest REPO
  remote    a heavy command at this commit on another machine: run, wait, stop, status
  nightly   run the nightly heavy checks (run, plan = dry run, install-timer; review = the reviews' log)
  signals   the nightly's signals; triage them (dismiss, watch, promote)

  entry     what landed, broke or was promised, and the steps ahead, in plain words, as it happens (check, add, set,
            withdraw, list)
  copy      the old copies of datasets a promise will be compared with (list, remove)
  data      old data against new: what is not settled (list, show, settle), compare one by hand, and the two gates: may a plan
            close, may a release go out (check); what readers have now (released)
  brief     the owner's brief, written from the entries: have one written (write, status), what the owner has read (read),
            the store (check, add, list, show)

Control's procedures (each takes --dry-run; a session's plan comes from its record):
  record        append a ruling to the plan's DECISIONS.md; set Items rows' status
  report        a session's last "Control session:" text (read only)
  orient        where a plan stands: its files, Status, Items, watchers, inbox, sessions, the other plans' sessions
  wake          control's wake: orient with the inbox marked seen, each changed session's whole report, the next
                watcher; writes the plan's wake stamp
  finding       a vault finding printed whole, Log included (read only)
  launch        start a worker session in tmux: base brief + identity line, the plan recorded
  handover      control's own end: a fresh control session takes the plan over
  relaunch      at HANDOFF READY <sha>: push as a backup, stop, close, launch the next session
  end           stop a worker session whose work is over, close its status file and its record
  check-goldens a session's golden moves judged against the sprint's allowed file (read only)
  land          at READY FOR ACCEPT <sha>: checks, push, PR, CI or local gates, merge, clean up
"""

from __future__ import annotations

import argparse
import contextlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from dataclasses import asdict
from typing import NamedTuple

from . import (asking, briefs, comparing, config, copies, entries, gates, goldens, handover, landing, launching, links, listening, orient, plans, procedures,
               pytest_runs, questions, records, remote, report, signals, state, surprises, timing, trying, waking, words, writer)


class PlanArgError(Exception):
    pass


def plan_arg(cfg: config.Config, name: str | None) -> plans.Plan | None:
    """The plan `--plan` names (short name, slug or unique slug prefix), or None without --plan."""
    if name is None:
        return None
    try:
        return cfg.plan(name)
    except plans.PlanError as exc:
        raise PlanArgError(str(exc)) from None


def snapshot(cfg: config.Config, all_sessions: bool = False, screens: bool = True,
             plan: plans.Plan | None = None) -> dict:
    """The whole state; with `plan`, only that plan's sessions, asks, rulings and progress."""
    now = time.time()
    sess = state.sessions(cfg, now, screens=screens)
    if plan is not None:
        sess = [s for s in sess if s.plan == plan.short_name]
    shown = sess if all_sessions else [s for s in sess if state.is_current(s, now)]
    pl = cfg.active_plans()
    rulings = state.decisions(cfg, limit=10**6)
    controlled = cfg.controlled_plans()
    if plan is not None:
        pl = [p for p in pl if p.slug == plan.slug]
        rulings = [d for d in rulings if d.get("plan") == plan.short_name]
        controlled = [p for p in controlled if p.slug == plan.slug]
    decided = rulings + [
        {**entry, "source": p.title} for p in pl for entry in p.log
    ]
    decided.sort(key=lambda d: d["at"], reverse=True)
    asks = state.open_asks(cfg, sess)
    if plan is not None:
        asks = [a for a in asks if a["plan"] == plan.short_name]
    running = records.running_workers(cfg) if controlled else []
    return {
        "project": cfg.name,
        "now": now,
        "problems": state.check(cfg),
        "quiet": state.quiet(),
        "sessions": [{**state.session_dict(s), "running": state.is_running(s), "link": links.of(s.beat)} for s in shown],
        "hidden_sessions": len(sess) - len(shown),
        "asks": asks,
        "plan": plan.short_name if plan else None,
        "controlled": [orient.plan_view(cfg, p, sess, running, asks, rulings, now) for p in controlled],
        "decisions": decided[:80],
        "plans": [
            {**{k: v for k, v in asdict(p).items() if k not in ("log", "status_text")}, "fraction": p.fraction,
             "sections": [{**asdict(s), "fraction": s.fraction} for s in p.sections]}
            for p in pl
        ],
        "policy": str(cfg.policy) if cfg.policy else None,
        "nightly": nightly_snapshot(cfg),
        "timings": timings_snapshot(cfg),
    }


def timings_snapshot(cfg: config.Config) -> dict:
    """The timing log's series and the ones drifting past the nightly's drift_pct (as `factory timings`) by more
    than its floors (as the nightly's signals: a rise under 2 s or 64 MB never counts). Read as the log stands:
    the page writes nothing, so orphans are left for the next gate or `timings` to fold."""
    n = cfg.nightly
    window, drift = (n.window, n.drift_pct) if n else (10, 20.0)
    floor_s, floor_kb = (n.floor_wall_s, n.floor_peak_mb * 1024) if n else (2.0, 64 * 1024.0)
    rows = timing.report_rows(timing.read(cfg.timing_log, fold=False), window, drift) if cfg.timing_log else []

    def past(pct, last, median, floor):
        return pct is not None and pct > drift and last - median >= floor

    shown = [r for r in rows if r["drift"] and (
        past(r["wall_change_pct"], r["last_wall_s"] or 0, r["median_wall_s"] or 0, floor_s)
        or past(r["peak_change_pct"], r["last_peak_kb"] or 0, r["median_peak_kb"] or 0, floor_kb))]
    return {"series": len(rows), "drift_pct": drift, "window": window, "drift": shown}


def nightly_snapshot(cfg: config.Config) -> dict | None:
    """The last night's run and the signals not closed, for status and the page."""
    if cfg.nightly is None:
        return None
    from .nightly import last_run

    store = cfg.nightly.store
    last = last_run(store)
    if last:
        checks = last.get("checks", [])
        last = {k: last.get(k) for k in ("night", "start", "end", "status", "reason", "thp", "untriaged")} | {
            "checks": len(checks), "passed": sum(1 for c in checks if c.get("exit") == 0),
            "max_peak_kb": max((c.get("peak_rss_kb") or 0 for c in checks), default=0) or None,
            "failed": [f"{c['repo']}:{c['check']}" for c in checks if c.get("exit") not in (0, None)],
            "triaged": _triaged_failures(last, checks, signals.load_all(store))}
    live = [s for s in signals.load_all(store) if s["state"] != "closed"]
    live.sort(key=lambda s: (s["state"] != signals.UNTRIAGED, s["severity"] != signals.SEVERE, s["first_night"]))
    return {"last": last, "signals": live, "untriaged": sum(1 for s in live if s["state"] == signals.UNTRIAGED)}


def _triaged_failures(last: dict, checks: list[dict], sigs: list[dict]) -> list[str]:
    """Each check with a problem in a failed night and no untriaged signal for it, with what became of
    its signals: "forge:real-emit-nhs (2 watched)". A timing signal is not the failure's."""
    if last["status"] != "fail":
        return []
    states = {(c["repo"], c["check"]): [] for c in checks if c.get("exit") not in (0, None) or c.get("problems")}
    for s in sigs:
        if s["last_night"] == last["night"] and s["cls"] not in ("timing", "coverage"):
            states.setdefault((s["key"]["repo"], s["key"]["check"]), []).append(s["state"])
    return [f"{repo}:{check} ({', '.join(f'{found.count(x)} {x}' for x in sorted(set(found))) or 'no signal'})"
            for (repo, check), found in states.items() if signals.UNTRIAGED not in found]


def _ago(ts: float | None, now: float) -> str:
    if not ts:
        return "-"
    m = (now - ts) / 60
    return f"{m:.0f}m" if m < 120 else f"{m / 60:.1f}h" if m < 2880 else f"{m / 1440:.0f}d"


def _machine(quiet: dict | None, now: float) -> str:
    if quiet is None:
        return "full use"
    return f"QUIET for {_ago(quiet['since'], now)} (new gates: one parallel suite at a time, 6 workers)"


def cmd_quiet(cfg, args) -> int:
    if args.action != "status":
        state.set_quiet(args.action == "on")
    print(f"machine: {_machine(state.quiet(), time.time())}")
    return 0


def cmd_status(cfg, args) -> int:
    snap = snapshot(cfg, args.all, screens=not args.no_screens, plan=plan_arg(cfg, args.plan))
    if args.json:
        print(json.dumps(snap, indent=1, default=str))
        return 0
    now = snap["now"]
    order = lambda s: (s["liveness"] not in state.ATTENTION, -(s["status_mtime"] or 0))
    print(f"factory {snap['project']}" + (f", plan {snap['plan']}" if snap["plan"] else ""))
    print(f"machine: {_machine(snap['quiet'], now)}")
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
        name = s["name"] + (f" [{s['plan']}]" if s["plan"] and not snap["plan"] else "")
        print(f" {flag} {name:<24} {s['liveness']:<13} {s['detail'] if s['stopped'] else s['detail'][:60]}")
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
    if snap["controlled"]:
        print("\ncontrol")
        for p in snap["controlled"]:
            print(f" {_listening_line(p['listening'])}")
    open_asks = [a for a in snap["asks"] if not a["answered"]]
    print(f"\ndecisions needed: {len(open_asks)}")
    for a in open_asks:
        print(f"   [{a['id']}] {a['session']}: {a['question'] if a['form'] == questions.FULL else a['question'][:140]}")
        for line in questions.short_lines(a):
            print(f"       {line}")
    nightly = snap.get("nightly")
    if nightly:
        print("\nnightly")
        last = nightly["last"]
        if not last:
            print("   no night has run yet")
        elif last["status"] == "skipped":
            print(f"   {last['night']}: skipped ({last['reason']})")
        else:
            mins = f"{(last['end'] - last['start']) / 60:.0f} min" if last.get("end") else "running"
            peak = f", max peak {last['max_peak_kb'] / 1048576:.1f} GiB (THP {last['thp']})" if last.get("max_peak_kb") else ""
            failed = f"; failed: {', '.join(last['failed'])}" if last["failed"] else ""
            print(f"   {last['night']}: {last['status'] or 'running'}, {last['passed']}/{last['checks']} checks exit 0, {mins}{peak}{failed}")
            if last["triaged"]:
                print(f"   failed with no untriaged signal: {', '.join(last['triaged'])}")
        open_ = [x for x in nightly["signals"] if x["state"] == signals.UNTRIAGED]
        print(f"   untriaged signals: {len(open_)}" + ("" if not open_ else "   (python3 -m factory signals)"))
        for x in open_[:5]:
            print(f" {'!' if x['severity'] == signals.SEVERE else ' '} {signals.format_signal(x)[:150]}")
        if len(open_) > 5:
            print(f"   ... and {len(open_) - 5} more")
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
    folders, files = cfg.status_folders(), cfg.decision_files()
    of_plans = lambda xs: sum(1 for _, p in xs if p)
    print(f"  {len(cfg.guard)} guard rules, {len(folders)} status folders ({of_plans(folders)} of plans), "
          f"{len(files)} decisions files ({of_plans(files)} of plans), {len(cfg.controlled_plans())} controlled plans")
    for pr in problems:
        print(f" ! {pr}")
    print("  ok" if not problems else f"  {len(problems)} problem(s)")
    return 1 if problems else 0


def cmd_watch(cfg, args) -> int:
    """Return when a session newly needs attention, goes idle, ends a turn with a new report (also while something of its
    own still runs), or the owner answers and no listener tells control. A session that another worker leads is left to
    that one, unless it waits for the owner. With --plan, only that plan's sessions and answers (factory problems always). Without --timeout it waits for as
    long as it takes. Control sessions are never watched: their own turn ending would wake them."""
    plan = plan_arg(cfg, args.plan)
    short = plan.short_name if plan else None
    deadline = None if args.timeout is None else time.time() + args.timeout * 60

    def view(cfg):
        sess = state.sessions(cfg, screens=True)
        led = state.led(sess)
        return {s.name: Seen(s.liveness, s.detail, _long_background(s), s.name in led,
                             report.last_key(s.beat) if state.is_running(s) else None) for s in sess
                if (s.in_tmux or s.beat) and (s.beat or {}).get("role") != "control"
                and (short is None or s.plan == short)}

    reg = state.register_watcher(cfg, short)
    try:
        code = _watch(cfg, args, short, deadline, view)
        for name in _told_plans(cfg.fresh(), short):
            state.close_gap(cfg, name)  # it watched, and ended as it should: a watcher missing from here on is a new gap
        return code
    finally:
        reg.unlink(missing_ok=True)


def _told_plans(cfg, short: str | None) -> list[str]:
    """The plans whose control this watcher's end wakes: of its own, or of every one, those its Claude process holds."""
    claude = state.claude_pid()
    return [p for p in ([short] if short else [p.short_name for p in cfg.controlled_plans()])
            if state.wakes_control(cfg, p, *claude)]


def _long_background(s) -> str | None:
    """The key of the background command that makes a session "long tool", None for any other state."""
    if s.liveness != "long tool" or not s.background:
        return None
    cmd, started = s.background
    return f"{s.name} {started:.0f} {cmd}"


LONG_BACKGROUND_KEEP_S = 7 * 86400


class Seen(NamedTuple):
    """One look of the watcher at a session."""
    live: str | None = None
    detail: str | None = None
    long_key: str | None = None
    led: bool = False
    report: str | None = None  # report.last_key


def _heard(cfg, short: str | None, names, before: dict) -> dict[str, str | None]:
    """The report of each session that control has: what the plan's last wake printed (read at every look, since a wake
    may run beside the watcher). Before any wake, and for a watcher of every plan, whose end names no wake that would
    settle another control's report: what stood there when the watcher began."""
    last = state.read_json(cfg.wakes_dir / f"{short}.json") if short else None
    return {name: (last.get("sessions", {}).get(name) or {}).get("heard") if last else before.get(name, Seen()).report
            for name in names}


def _watch(cfg, args, short, deadline, view) -> int:
    before = first = view(cfg)
    claude = state.claude_pid()
    held = bool(short) and state.wakes_control(cfg, short, *claude)
    seen_answers = {a["id"] for a in state.inbox(cfg, plan=short)}
    problems_before = set(state.check(cfg))
    woken = state.read_json(cfg.long_background_file) or {}
    while True:  # one look after the first pause, however short the timeout
        time.sleep(args.interval)
        if claude[0] and not state.pid_alive(*claude):
            return 0  # nobody is left to be woken
        if held and (why := state.not_its_control(cfg, short)):
            print(f"this watcher ends: {why}")
            return 0
        cfg = cfg.fresh()
        now_view = view(cfg)
        changes, long_keys, heard = [], [], _heard(cfg, short, now_view, first)
        for name, (live, detail, key, led, rep) in now_view.items():
            old = before.get(name, Seen()).live
            if led and live not in state.OWNERS:
                continue
            told = key in woken  # it woke once for this background command already
            if not told and live != old and (live in state.ATTENTION or live in ("idle", "ended")):
                changes.append(f"{name}: {old or 'new'} -> {live} ({detail})")
                if key:
                    long_keys.append(key)
            elif rep and rep != heard[name]:
                changes.append(f"{name}: a new report ({live}: {detail})")
        for name in before.keys() - now_view.keys():
            if not before[name].led:
                changes.append(f"{name}: gone")
        new_problems = [pr for pr in state.check(cfg) if pr not in problems_before]
        changes += [f"problem: {pr}" for pr in new_problems]
        problems_before.update(new_problems)
        new_answers = [a for a in state.inbox(cfg, plan=short)
                       if a["id"] not in seen_answers and listening.left_to_watcher(cfg, a)]
        changes += [f"answer for {a['session']}: {a['answer']} (from {questions.origin(a)})" for a in new_answers]
        if changes:
            if long_keys:
                now = time.time()
                woken = {k: t for k, t in woken.items() if now - t < LONG_BACKGROUND_KEEP_S}
                state.write_json(cfg.long_background_file, {**woken, **{k: now for k in long_keys}})
            listening.note_rung(cfg, new_answers, *claude, time.time())
            print("\n".join(changes))
            woke = _told_plans(cfg, short)
            for plan in woke:
                state.stamp_woke(cfg, plan)
            for plan in woke:  # the last line names control's next command (the watch guard holds it to it)
                print(f"next: factory wake --plan {plan}")
            return 0
        before = now_view
        if deadline is not None and time.time() >= deadline:
            break
    print(f"no change in {args.timeout:g} min")
    return 0


def cmd_listening(cfg, args) -> int:
    """Whether control listens, per controlled plan. It reads no screen, so a page may ask it often."""
    plan = plan_arg(cfg, args.plan)
    views = [listening.view(cfg, p.short_name) for p in ([plan] if plan else cfg.controlled_plans())]
    if args.json:
        print(json.dumps(views, indent=1))
        return 0
    for v in views:
        print(_listening_line(v))
    if not views:
        print("no plan is controlled")
    return 0


def _listening_line(v: dict) -> str:
    return f"{' ' if v['listening'] or v['reason'] == 'busy' else '!'} {v['plan']:<12} {listening.in_words(v)}"


def cmd_inbox(cfg, args) -> int:
    plan = plan_arg(cfg, args.plan)
    of = plan.short_name if plan else None
    if args.mark_seen:
        for name in sorted({a["plan"] for a in state.inbox(cfg, plan=of) if a.get("plan")}):
            if why := state.not_its_control(cfg, name):
                print(f"inbox --mark-seen: {why}", file=sys.stderr)
                return 1
    items = state.inbox(cfg, mark_seen=args.mark_seen, plan=of)
    if args.json:
        print(json.dumps(items, indent=1))
    else:
        for a in items:
            print(f"[{a['id']}] {a['session']}: {a['answer']}\n    asked: {a['ask']}\n    from: {questions.origin(a)}")
        if not items:
            print("inbox empty")
    return 0


def _json_input(path: str) -> dict:
    """The JSON object in the file `path`, or on stdin for "-"."""
    try:
        data = _json_file(path)
    except ValueError as exc:
        raise state.AskError(f"--file: {exc}") from None
    if not isinstance(data, dict):
        raise state.AskError("--file: must hold one JSON object")
    return data


def _ask_plan(cfg, sess, session: str, named: str | None) -> str | None:
    """A question's plan: its session's (a control's, from its name), else the one named; two that differ refuse."""
    plan = plan_arg(cfg, named)
    own = next((s.plan for s in sess if s.name == session), None)
    if own is None and session.startswith(state.CONTROL_PREFIX):
        own = session[len(state.CONTROL_PREFIX):]
    if plan and own and own != plan.short_name:
        raise state.AskError(f"session {session} belongs to plan {own}, not {plan.short_name}")
    return plan.short_name if plan else own


def cmd_ask(cfg, args) -> int:
    flags = {"--question": args.question, "--option": args.option, "--recommendation": args.recommendation,
             "--impact": args.impact}
    given = [f for f, value in flags.items() if value is not None]
    if (args.file or args.about) and given:
        print(f"ask: {', '.join(given)}: with --file the question is in the file", file=sys.stderr)
        return 2
    if (args.key or args.draft) and not args.about:
        print("ask: --key and --draft go with --about", file=sys.stderr)
        return 2
    if not args.file and not args.about and not args.question:
        print("ask: give --file (JSON; - for stdin), or --question", file=sys.stderr)
        return 2
    with asking.lock(cfg) if args.about else contextlib.nullcontext():
        return _ask(cfg, args)


def _ask(cfg, args) -> int:
    full, draft = bool(args.file or args.about), None
    try:
        content = _json_input(args.file) if args.file else {} if args.about else {
            "question": args.question, "options": args.option or [], "recommendation": args.recommendation or "",
            "impact": args.impact or ""}
        named = {}
        for key in ("session", "plan"):
            named[key] = content.pop(key, None) or getattr(args, key)
            if getattr(args, key) not in (None, named[key]):
                raise state.AskError(f"{key}: the file says {named[key]}, --{key} {getattr(args, key)}")
        if not all(x is None or isinstance(x, str) for x in named.values()):
            raise state.AskError("session and plan must be texts")
        if args.about:
            draft = asking.draft(cfg, args.about, content, args.key, named["session"], args.replace)
            content, whose = draft.question, draft.entry["plan"]
            named["session"] = named["session"] or f"{state.CONTROL_PREFIX}{whose}"
            if named["plan"] and plan_arg(cfg, named["plan"]).short_name != whose:
                raise state.AskError(f"plan: {draft.entry['id']} is of plan {whose}")
            named["plan"] = whose
        if not named["session"]:
            raise state.AskError("session: missing; give --session (control of plan P is control-P)")
        sess = state.sessions(cfg, screens=False)
        plan = _ask_plan(cfg, sess, named["session"], named["plan"])
        bad = words.halves({**content, "session": named["session"]})
        if full:
            bad += questions.problems(content, cfg.brief_words, draft.as_found if draft else ())
            bad += asking.check(cfg, draft) if draft else []
            if plan is None:
                bad.append("plan: missing, so an answer would reach no control; give --plan")
            elif not bad:
                bad += entries.road_faults(cfg, content, plan)
                stored = questions.to_store(content)
                bad += trying.not_there(stored["try"]) if "try" in stored else []
        if args.draft:  # what --file takes, to be worded and given back
            print(json.dumps({**content, "entry": draft.fields}, indent=1, ensure_ascii=False))
            print("".join(f"still wrong: {b}\n" for b in bad), end="", file=sys.stderr)
            return 0
        if bad:
            raise state.AskError("not registered:\n" + "\n".join(f"  {b}" for b in bad), problems=bad)
        if full:
            content = stored
            if not content.get("recommended_by") and not state.is_control(cfg, named["session"]):
                content["recommended_by"] = named["session"]
        if draft:
            content["about"] = draft.about
        i = state.register_ask(cfg, sess, content, named["session"], plan, draft.replace if draft else args.replace)
        if draft:
            asking.name_it(cfg, draft, i)
    except (state.AskError, PlanArgError, entries.EntryError, comparing.CompareError, surprises.StoreError, copies.CopyError,
            briefs.BriefError, plans.PlanError) as exc:
        return _ask_refused("ask", exc, args.json)
    v = state.find_ask(cfg, sess, i)
    if v["state"] == questions.PICKED_UP:
        print(f"ask: already asked and answered, and the answer was picked up: {v['answer']['text']}", file=sys.stderr)
    print(json.dumps(v, indent=1) if args.json else i)
    return 0


def _ask_refused(cmd: str, exc: Exception, as_json: bool) -> int:
    """Say why `ask`, `asks` or `answer` refused; as JSON in the shape of every refusal, with the question's state."""
    if as_json:
        print(json.dumps({"ok": False, "problems": getattr(exc, "problems", [str(exc)]),
                          "state": getattr(exc, "state", None)}, indent=1))
    else:
        print(f"{cmd}: {exc}", file=sys.stderr)
    return 1


def cmd_asks(cfg, args) -> int:
    if (args.action == "list") != (args.id is None):
        print(f"asks: {'list takes no id' if args.id else args.action + ' needs the id of a question'}", file=sys.stderr)
        return 2
    if args.action == "withdraw" and not (args.reason or "").strip():
        print("asks: withdraw needs --reason: the owner sees why the question is gone", file=sys.stderr)
        return 2
    try:
        plan = plan_arg(cfg, args.plan)
        short = plan.short_name if plan else None
        sess = state.sessions(cfg, screens=False)
        if args.action == "withdraw":
            i = state.withdraw_ask(cfg, sess, args.id, short, args.reason.strip())
            print(json.dumps(state.find_ask(cfg, sess, i), indent=1) if args.json else f"withdrawn {i}")
            return 0
        if args.action == "show":
            v = state.find_ask(cfg, sess, args.id, short)
            print(json.dumps(v, indent=1) if args.json else "\n".join([f"{v['state']}", *_ask_lines(v)]))
            return 0
    except (state.AskError, PlanArgError) as exc:
        return _ask_refused("asks", exc, args.json)
    unsettled = questions.UNSETTLED
    found = [v for v in state.asks(cfg, sess, past=args.all)
             if (short is None or v["plan"] == short) and (args.all or v["state"] in unsettled)]
    if args.json:
        print(json.dumps(found, indent=1))
        return 0
    for name in (*unsettled, questions.RULED, questions.WITHDRAWN, questions.REPLACED):
        group = [v for v in found if v["state"] == name]
        if group:
            print(f"{name.replace('_', ' ')}: {len(group)}")
            print("\n".join(line for v in group for line in _ask_lines(v)))
    if not found:
        print("no questions" + ("" if args.all else " open, answered or waiting for a ruling"))
    return 0


def _ask_lines(v: dict) -> list[str]:
    about = ", ".join(x for x in (v["session"], v["plan"] and f"plan {v['plan']}", v["weight"],
                                  v["created"] and f"asked {_ago(v['created'], time.time())} ago") if x)
    return [f"  [{v['id']}] {v['question']}  ({about})", *(f"      {line}" for line in questions.lines(v))]


def cmd_answer(cfg, args) -> int:
    if args.file and (args.text is not None or args.option is not None):
        print("answer: with --file the option and the words are in the file", file=sys.stderr)
        return 2
    try:
        plan = plan_arg(cfg, args.plan)
        by = state.calling_session(cfg)
        if args.source == questions.OWNER_PAGE and by:
            raise state.AskError(f"--from {questions.OWNER_PAGE}: this runs inside a Claude session ({by}), which is not"
                                 " the owner's page; leave --from out, or start the page's host outside any session")
        given = _json_input(args.file) if args.file else {"option": args.option, "words": args.text}
        unknown = sorted(set(given) - {"option", "words"})
        if unknown:
            raise state.AskError(f"{', '.join(unknown)}: an answer has an option and words")
        if not all(x is None or isinstance(x, str) for x in given.values()):
            raise state.AskError("the option and the words must be texts")
        sess = state.sessions(cfg, screens=False)
        rec = state.answer_ask(cfg, sess, args.id, plan.short_name if plan else None, given.get("words") or "",
                               given.get("option"), args.source, by)
    except (state.AskError, PlanArgError) as exc:
        return _ask_refused("answer", exc, args.json)
    print(json.dumps(state.find_ask(cfg, sess, rec["id"]), indent=1) if args.json else f"answered {rec['id']}")
    return 0


def cmd_timings(cfg, args) -> int:
    if args.pytest or args.slowest:
        return _pytest_timings(cfg, args)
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


def _pytest_timings(cfg, args) -> int:
    lines = timing.read(cfg.timing_log)
    if args.slowest:
        window = args.window or 20
        rows, n = pytest_runs.slowest_rows(lines, args.slowest, window)
        if args.json:
            print(json.dumps(rows, indent=1))
        elif not rows:
            print(f"no pytest sessions of {args.slowest} in {cfg.timing_log}")
        else:
            print(f"the slowest tests of {args.slowest} over its last {n} pytest sessions (of up to {window}),"
                  " from the slowest tests each session recorded")
            print(pytest_runs.format_slowest(rows))
        return 0
    rows = pytest_runs.branch_rows(lines, args.repo)
    if args.json:
        print(json.dumps(rows, indent=1))
    elif not rows:
        print(f"no pytest sessions or gate runs in {cfg.timing_log}")
    else:
        print(f"timing log {cfg.timing_log}: wall time per branch, overlaps counted once; pytest includes the"
              " sessions inside gate runs, either is pytest or gated")
        print(pytest_runs.format_branches(rows))
    return 0


def _need_nightly(cfg) -> bool:
    if cfg.nightly is None:
        print(f"factory: {cfg.path} has no [nightly] section", file=sys.stderr)
        return False
    return True


def cmd_nightly(cfg, args) -> int:
    from . import nightly

    if not _need_nightly(cfg):
        return 2
    if args.action == "review":
        from . import review
        print(review.show(cfg.nightly.store, nights=args.nights, as_json=args.json))
        return 0
    if args.action == "install-timer":
        units = nightly.unit_files(cfg)
        if args.print:
            for name, text in units.items():
                print(f"# ~/.config/systemd/user/{name}\n{text}")
            return 0
        d = Path("~/.config/systemd/user").expanduser()
        d.mkdir(parents=True, exist_ok=True)
        for name, text in units.items():
            (d / name).write_text(text)
            print(f"wrote {d / name}")
        for cmd in (["systemctl", "--user", "daemon-reload"],
                    ["systemctl", "--user", "enable", "--now", "factory-nightly.timer"]):
            r = subprocess.run(cmd, capture_output=True, text=True)
            print(f"{' '.join(cmd)}: exit {r.returncode} {r.stderr.strip()}")
            if r.returncode:
                return 1
        return 0
    try:
        rec = nightly.Night(cfg, scheduled=args.scheduled, dry_run=args.action == "plan" or args.dry_run,
                            only=args.only).run()
    except nightly.Busy as exc:
        print(f"nightly: {exc}")
        return 0 if args.scheduled else 1
    return 0 if rec.get("status") in ("pass", "dry-run", "skipped", "already-ran") else 1


def cmd_signals(cfg, args) -> int:
    if not _need_nightly(cfg):
        return 2
    store = cfg.nightly.store
    if args.action in ("dismiss", "watch", "promote"):
        state_ = {"dismiss": "dismissed", "watch": "watched", "promote": "promoted"}[args.action]
        try:
            sig = signals.triage(store, args.id, state_, reason=args.reason or "", note=args.note)
        except signals.TriageError as exc:
            print(f"signals: {exc}", file=sys.stderr)
            return 1
        print(f"{state_}: {signals.format_signal(sig)}")
        if sig.get("accept") and state_ == "dismissed":
            print(f"   accepted as the new normal: {sig['accept']}")
        return 0
    if args.action == "show":
        sig = signals.get(store, args.id)
        if sig is None:
            print(f"signals: no single signal matches {args.id!r}", file=sys.stderr)
            return 1
        print(json.dumps(sig, indent=1))
        return 0
    sigs = signals.load_all(store)
    shown = sigs if args.all else [s for s in sigs if s["state"] != "closed"]
    if args.json:
        print(json.dumps(shown, indent=1))
        return 0
    open_ = [s for s in shown if s["state"] == signals.UNTRIAGED]
    print(f"nightly signals in {store}: {signals.summary_line(open_)}")
    for group, label in ((signals.UNTRIAGED, "untriaged"), ("watched", "watched"), ("promoted", "promoted"),
                         ("dismissed", "dismissed"), ("closed", "closed")):
        items = [s for s in shown if s["state"] == group]
        if items:
            print(f"\n{label}")
            for s in sorted(items, key=lambda s: (s["severity"] != signals.SEVERE, s["first_night"])):
                print(f"  {signals.format_signal(s)}")
                if group == signals.UNTRIAGED and s.get("detail"):
                    for line in s["detail"].splitlines()[:3]:
                        print(f"        {line[:140]}")
    if open_:
        print("\ntriage: signals dismiss <id> --reason R | watch <id> | promote <id> --note <vault slug>"
              " (write the finding with /note first); signals show <id> for the whole record")
    return 0


def cmd_report(cfg, args) -> int:
    try:
        res = records.resolve(cfg, args.name)
    except records.SessionError as exc:
        print(f"report: {exc}", file=sys.stderr)
        return 1
    rep = report.find(cfg, args.name, res.worktree)
    if rep is None:
        print(f"report: no report from {args.name} (no \"{report.MARK}\" text in its transcript)")
        return 1
    print(f"{rep.transcript}\n{rep.at}\n{rep.text}")
    return 0


NOTE_CLI = Path(__file__).resolve().parents[2] / ".claude" / "skills" / "note" / "cli.py"
"""The note CLI of the kit's own repo (as the note CLI loads the kit beside it, design C1)."""


def cmd_finding(cfg, args) -> int:
    """A vault note printed whole, found by the note CLI's `path` (slug or unique prefix), in the vault the plans
    are read from."""
    if not cfg.vault:
        print(f"finding: {cfg.path} names no vault ([plans] vault): findings are read from the plans' vault",
              file=sys.stderr)
        return 2
    r = subprocess.run([sys.executable, str(NOTE_CLI), "--vault", cfg.vault, "--vault-path", str(cfg.vault_path),
                        "path", args.slug], capture_output=True, text=True, cwd=NOTE_CLI.parent, timeout=60)
    if r.returncode != 0:
        print(f"finding: {(r.stderr or r.stdout).strip()}", file=sys.stderr)
        return 1
    path = Path(r.stdout.strip().splitlines()[-1])
    print(f"{path}\n")
    print(path.read_text().rstrip())
    return 0


def cmd_check_goldens(cfg, args) -> int:
    try:
        res = records.resolve(cfg, args.name)
    except records.SessionError as exc:
        print(f"check-goldens: {exc}", file=sys.stderr)
        return 2
    result = goldens.check(res, Path(args.allowed).expanduser() if args.allowed else None)
    print("\n".join(result.lines))
    return result.code


def _json_file(name: str):
    """The JSON in a file, or on stdin for `-`; ValueError says what is wrong."""
    try:
        return json.loads(sys.stdin.read() if name == "-" else Path(name).expanduser().read_text())
    except OSError as exc:
        raise ValueError(f"{name}: {exc.strerror}") from None
    except ValueError as exc:
        raise ValueError(f"{'stdin' if name == '-' else name} is not JSON: {exc}") from None


def _refused(what: str, problems: list[str], as_json: bool) -> int:
    if as_json:
        print(json.dumps({"ok": False, "problems": problems}, indent=1))
    else:
        print(f"{what} REFUSED:\n" + "\n".join(f"  {p}" for p in problems), file=sys.stderr)
    return 1


def cmd_entry(cfg, args) -> int:
    try:
        plan = plan_arg(cfg, getattr(args, "plan", None))
        short = plan.short_name if plan else None
        if args.action == "list":
            since = briefs.unread_from(cfg) if args.unread else briefs.when(args.since) if args.since else None
            found = entries.select(cfg, since, since is not None if args.unread else args.open, args.kind, short)
            if args.unread:
                found = {"since": since and since.isoformat(timespec="seconds"), **found}
            if args.json:
                print(json.dumps(found, indent=1))
                return 0
            print("\n".join(map(entries.as_text, found["entries"])) or "no entries")
            if found["waiting"]:
                print("\nwaiting for their landing:")
                print("\n".join(map(entries.as_text, found["waiting"])))
            return 0
        if args.action == "check":
            entries.check(cfg, _json_file(args.file), short)
            print(json.dumps({"ok": True, "problems": []}) if args.json else "ok: nothing is stored")
            return 0
        if args.action == "add":
            e, done = entries.add(cfg, _json_file(args.file), short, args.after), "stored"
        elif args.action == "set":
            patch = _json_file(args.file) if args.file else {}
            if args.state and isinstance(patch, dict):
                patch["state"] = args.state
            if not patch and not args.source and args.after is None:
                raise ValueError("give --file, --state, --source or --after")
            e, done = entries.change(cfg, args.id, patch, args.source, args.after), "set"
        else:
            e, done = entries.withdraw(cfg, args.id, args.reason), "withdrawn"
    except entries.EntryError as exc:
        return _refused(f"entry {args.action}", exc.problems, args.json)
    except (ValueError, PlanArgError, briefs.BriefError) as exc:
        return _refused(f"entry {args.action}", [str(exc)], args.json)
    print(json.dumps({"ok": True, "entry": e}, indent=1) if args.json else f"{done}: {entries.as_text(e)}")
    return 0


def cmd_copy(cfg, args) -> int:
    try:
        if args.action == "remove":
            r = entries.remove_copy(cfg, args.id)
            print(json.dumps({"ok": True, "copy": r}, indent=1) if args.json else f"removed {r['id']}; its record stays")
            return 0
        found = entries.kept_copies(cfg)
    except entries.EntryError as exc:
        return _refused(f"copy {args.action}", exc.problems, args.json)
    except (copies.CopyError, briefs.BriefError, OSError) as exc:
        return _refused(f"copy {args.action}", [str(exc)], args.json)
    if args.json:
        print(json.dumps(found, indent=1))
        return 0
    for c in found:
        print(f"{c['id']}  {c['bytes'] / 1e6:,.1f} MB  taken {c['taken'][:16].replace('T', ' ')} from {c['from']}"
              + ("  MISSING" if c["missing"] else ""))
        print("\n".join([*(f"    {h['entry']}: {h['waits_for'] or 'done with it'}" for h in c["held_by"]),
                         *([f"    readers have it: it went out with {c['readers_have']}"] if c["readers_have"] else [])])
              or "    no promise holds it")
        if c["free"]:
            print(f"    may go: factory copy remove {c['id']}")
    print(f"{len(found)} copies, {sum(c['bytes'] for c in found) / 1e6:,.1f} MB" if found else "no copies")
    return 0


def cmd_data(cfg, args) -> int:
    say = (lambda line: print(line, file=sys.stderr)) if args.json else print
    try:
        out = _data(cfg, args, say)
    except entries.EntryError as exc:
        return _refused(f"data {args.action}", exc.problems, args.json)
    except (comparing.CompareError, gates.GateError, copies.CopyError, surprises.StoreError, briefs.BriefError, plans.PlanError,
            ValueError, OSError) as exc:
        return _refused(f"data {args.action}", [str(exc)], args.json)
    code, given, lines = out
    print(json.dumps(given, indent=1) if args.json else "\n".join(lines))
    return code


def _data(cfg, args, say) -> tuple[int, object, list[str]]:
    """The exit code, what `--json` prints and the lines for a reader."""
    if args.action == "list":
        plan = plan_arg(cfg, args.plan)
        found = comparing.overview(cfg, plan.short_name if plan else None, args.all)
        return 0, found, comparing.overview_lines(found) or ["nothing about data is open"]
    if args.action == "show":
        k = comparing.find(cfg, args.wanted)
        if args.patch:
            patch = comparing.proposal(cfg, args.patch)
            return 0, patch, [json.dumps(patch, indent=1, ensure_ascii=False)]
        return 0, k, comparing.result_lines(cfg, k)
    if args.action == "compare":
        k, another = comparing.compare(cfg, args.dataset, Path(args.new).expanduser().absolute(), "hand")
        return 0, k, [*comparing.result_lines(cfg, k), *([] if another else ["the same as was found before"])]
    if args.action == "settle":
        e = entries.explain(cfg, args.entry, args.key, args.because, args.ask, state.calling_session(cfg))
        return 0, {"ok": True, "entry": e}, [f"settled: {entries.as_text(e)}"]
    if args.action == "released":
        now = gates.released(cfg, args.tag, args.pack)
        return 0, {"ok": True, **now}, [f"readers have {now['tag']}: {', '.join(sorted(now['sets']))}"]
    if args.release:
        rec = gates.check_release(cfg, args.release, args.pack, args.ask, say)
        return _answer(f"release {rec['tag']}", rec["reasons"], rec["ok"], rec["owner"])
    if args.pack:
        raise ValueError("packs are for --release")
    short = gates.plan_name(cfg, args.plan)
    said = gates.let_close(cfg, short, args.ask) if args.ask else None
    reasons = said["reasons"] if said else [text for _, text in gates.closing_left(cfg, short)]
    return _answer(f"plan {short}", reasons, bool(said) or not reasons or not cfg.comparison or cfg.comparison.close == "warn", said)


def _answer(what: str, reasons: list[str], ok: bool, said: dict | None) -> tuple[int, object, list[str]]:
    """A gate's yes or no, with its reasons either way."""
    how = f" by the owner's word ({said['ask']}, from {said['from']}): {said['word']}" if said else ", with a warning" if ok and reasons else ""
    return 0 if ok else 1, {"ok": ok, "problems": reasons, "owner": said and {k: said[k] for k in ("ask", "word", "from")}}, [
        f"{'YES' if ok else 'NO'}: {what}{how}", *(f"  {r}" for r in reasons)]


def cmd_brief(cfg, args) -> int:
    try:
        if args.action == "list":
            found = [briefs.summary(cfg, n, briefs.load(cfg, n)) for n in briefs.names(cfg)]
            if args.json:
                print(json.dumps(found, indent=1))
            else:
                print("\n".join(f"{b['name']}  {'read  ' if b['read_at'] else 'unread'}  {b['headline']}" for b in found)
                      or "no briefs")
            return 0
        if args.action == "show":
            name = args.brief or next(iter(briefs.names(cfg)), None)
            if name is None:
                raise briefs.BriefError("no brief is stored")
            stored = re.fullmatch(r"\d{4}-\d\d-\d\dT\d{4}", name)
            b = briefs.load(cfg, name) if stored else _json_file(name)
            if args.json:
                print(json.dumps(b, indent=1))
                return 0
            bad = [] if stored else briefs.faults(cfg, b)
            if bad:
                return _refused("brief show", bad, False)
            print(briefs.text(b), end="")
            return 0
        b = _json_file(args.brief)
        bad, landed = briefs.check(cfg, b)
        if bad:
            return _refused(f"brief {args.action}", bad, args.json)
        warnings = briefs.warnings(cfg, b)
        name = briefs.add(cfg, b) if args.action == "add" else None
    except (briefs.BriefError, ValueError) as exc:
        return _refused(f"brief {args.action}", [str(exc)], args.json)
    if args.json:
        print(json.dumps({"ok": True, **({"name": name} if name else {"problems": []}), "warnings": warnings,
                          "landings": landed}, indent=1))
    else:
        print(f"{f'stored {name}' if name else 'ok'}: {len(b['decisions'])} decisions, {len(b['promises'])} promises, "
              f"all {landed} landings told")
        print("".join(f"  warning: {w}\n" for w in warnings), end="")
    return 0


def cmd_brief_write(cfg, args) -> int:
    """`brief write` and `brief status`: exit 0 also when the last one failed, since the question was answered."""
    try:
        job = writer.start(cfg) if args.action == "write" else writer.status(cfg)
    except (writer.Refused, briefs.BriefError, entries.EntryError, OSError, ValueError) as exc:
        return _refused("brief write", [str(exc)], args.json)
    if args.json:
        print(json.dumps(job, indent=1))
        return 0
    says = {"none": "no brief was asked for yet", "asked": f"asked {job['asked_at']}: the kit gathers the records",
            "writing": f"asked {job['asked_at']}: being written", "ready": f"ready: {job['brief']} (factory brief show "
            f"{job['brief']})", "failed": f"FAILED (asked {job['asked_at']}): {job['why']}"}[job["state"]]
    print(("one is at work already, and no second was started; " if job.get("started") is False else "") + says)
    return 0


def cmd_brief_read(cfg, args) -> int:
    try:
        if by := state.calling_session(cfg):
            raise briefs.BriefError(f"this runs inside a Claude session ({by}); only the owner says what they have read, on "
                                    "their page or in a terminal of their own")
        at = briefs.mark(cfg, args.brief, not args.undo)
    except (briefs.BriefError, OSError) as exc:
        return _refused("brief read", [str(exc)], args.json)
    print(json.dumps({"ok": True, "name": args.brief, "read_at": at}, indent=1) if args.json else
          f"{args.brief}: {f'read {at}' if at else 'unread'}")
    return 0


def cmd_ui(cfg, args) -> int:
    from .server import serve

    serve(cfg, args.host, args.port)
    return 0


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="factory", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", help="project factory.toml (default: $FACTORY_CONFIG or ~/.config/factory.json)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("status")
    p.add_argument("--json", action="store_true")
    p.add_argument("--all", action="store_true", help="include sessions untouched for 2+ days")
    p.add_argument("--no-screens", action="store_true", help="skip tmux screen checks")
    p.add_argument("--plan", help="only this plan: short name, slug or unique slug prefix")
    p.set_defaults(fn=cmd_status)

    p = sub.add_parser("check")
    p.set_defaults(fn=cmd_check)

    p = sub.add_parser("snapshot")
    p.add_argument("--all", action="store_true")
    p.set_defaults(fn=lambda c, a: print(json.dumps(snapshot(c, a.all), indent=1, default=str)) or 0)

    p = sub.add_parser("watch")
    p.add_argument("--timeout", type=float, help="minutes (default: until something changes)")
    p.add_argument("--interval", type=float, default=20, help="seconds between checks")
    p.add_argument("--plan", help="only this plan: short name, slug or unique slug prefix")
    p.set_defaults(fn=cmd_watch)

    p = sub.add_parser("listening")
    p.add_argument("--json", action="store_true")
    p.add_argument("--plan", help="only this plan: short name, slug or unique slug prefix")
    p.set_defaults(fn=cmd_listening)

    p = sub.add_parser("inbox")
    p.add_argument("--mark-seen", action="store_true")
    p.add_argument("--plan", help="only this plan: short name, slug or unique slug prefix")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_inbox)

    p = sub.add_parser("ask", help="register a question for the owner")
    p.add_argument("--file", help="the question as JSON (docs/factory.md § Questions for the owner); - for stdin")
    p.add_argument("--session", help="the session that asks; control of plan P is control-P")
    p.add_argument("--plan", help="the question's plan: short name, slug or unique slug prefix")
    p.add_argument("--about", metavar="ENTRY", help="a promise that waits for the owner's word, or the problem that tells what no promise states: the "
                                                    "question is filled from it and from what the comparison found, and the entry names it")
    p.add_argument("--key", action="append", default=[], help="with --about: a surprise it asks about (default: every one told under the promise)")
    p.add_argument("--draft", action="store_true", help="with --about: print the filled question for --file, and store nothing")
    p.add_argument("--replace", metavar="ID", help="the earlier question this one takes the place of")
    p.add_argument("--json", action="store_true", help="print the question instead of its id")
    p.add_argument("--question", help="the short form, without --file")
    p.add_argument("--option", action="append")
    p.add_argument("--recommendation")
    p.add_argument("--impact")
    p.set_defaults(fn=cmd_ask)

    p = sub.add_parser("asks", help="the questions for the owner and where each stands")
    p.add_argument("action", nargs="?", default="list", choices=["list", "show", "withdraw"])
    p.add_argument("id", nargs="?")
    p.add_argument("--plan", help="only this plan: short name, slug or unique slug prefix")
    p.add_argument("--all", action="store_true", help="list settled questions too (ruled, withdrawn, replaced)")
    p.add_argument("--reason", help="withdraw: why, for the owner")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_asks)

    p = sub.add_parser("answer", help="answer a question for the owner")
    p.add_argument("id")
    p.add_argument("text", nargs="?", help="the owner's own words")
    p.add_argument("--option", metavar="ID", help="the option chosen")
    p.add_argument("--file", help='the answer as JSON, {"option": ..., "words": ...}; - for stdin')
    p.add_argument("--from", dest="source", default=questions.COMMAND_LINE,
                   choices=[questions.COMMAND_LINE, questions.OWNER_PAGE],
                   help="owner-page: only for the page's host; refused inside a Claude session")
    p.add_argument("--plan", help="only this plan: short name, slug or unique slug prefix")
    p.add_argument("--json", action="store_true", help="print the answered question, or why it was refused")
    p.set_defaults(fn=cmd_answer)

    p = sub.add_parser("quiet")
    p.add_argument("action", nargs="?", default="status", choices=["on", "off", "status"])
    p.set_defaults(fn=cmd_quiet)

    p = sub.add_parser("timings")
    p.add_argument("--window", type=int, help="earlier successful runs in the median (default: nightly.window or 10)")
    p.add_argument("--kind", choices=["run", "export"])
    p.add_argument("--repo")
    p.add_argument("--json", action="store_true")
    view = p.add_mutually_exclusive_group()
    view.add_argument("--pytest", action="store_true",
                      help="per branch: wall time in pytest sessions beside the gated time")
    view.add_argument("--slowest", metavar="REPO",
                      help="the slowest tests over REPO's last --window pytest sessions (default 20)")
    p.set_defaults(fn=cmd_timings)

    p = sub.add_parser("nightly")
    p.add_argument("action", choices=["run", "plan", "install-timer", "review"])
    p.add_argument("--scheduled", action="store_true", help="the timer's run: window and once-per-night rules apply")
    p.add_argument("--dry-run", action="store_true", help="print what would run; run nothing")
    p.add_argument("--only", help="repo or repo:check")
    p.add_argument("--print", action="store_true", help="install-timer: print the unit files only")
    p.add_argument("--nights", type=int, default=14, help="review: how many nights back (default 14)")
    p.add_argument("--json", action="store_true", help="review: the log entries as JSON")
    p.set_defaults(fn=cmd_nightly)

    p = sub.add_parser("signals")
    p.add_argument("action", nargs="?", default="list", choices=["list", "show", "dismiss", "watch", "promote"])
    p.add_argument("id", nargs="?")
    p.add_argument("--reason")
    p.add_argument("--note", help="promote: the vault note (finding) slug")
    p.add_argument("--all", action="store_true", help="list closed signals too")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_signals)

    p = sub.add_parser("record", help="append a DECISIONS line; set Items rows' status (all or nothing)")
    p.add_argument("text", nargs="?", help="the ruling, one line")
    p.add_argument("--plan", help="short name, slug or unique slug prefix (needed when several plans are controlled)")
    p.add_argument("--ask", action="append", default=[], metavar="ID", help="a question this ruling settles")
    p.add_argument("--item", action="append", default=[], help="an Items id; give --status after it")
    p.add_argument("--status", action="append", default=[], choices=list(plans.ITEM_STATUSES))
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(fn=lambda c, a: procedures.record(c, a.plan, a.text, a.item, a.status, a.dry_run, a.ask))

    p = sub.add_parser("report", help="a session's last \"Control session:\" text")
    p.add_argument("name")
    p.set_defaults(fn=cmd_report)

    p = sub.add_parser("orient", help="where a plan stands, for control starting or waking (read only)")
    p.add_argument("--plan", help="short name, slug or unique slug prefix (needed when several plans are controlled)")
    p.add_argument("--mark-seen", action="store_true", help="mark the plan's inbox answers as seen")
    p.set_defaults(fn=lambda c, a: orient.orient(c, a.plan, a.mark_seen))

    p = sub.add_parser("wake", help="control's wake: inbox marked seen, each changed session's whole report, the next "
                                    "watcher; writes the plan's wake stamp")
    p.add_argument("--plan", help="short name, slug or unique slug prefix (needed when several plans are controlled)")
    p.add_argument("--dry-run", action="store_true", help="write no wake stamp and mark no answer seen")
    p.set_defaults(fn=lambda c, a: waking.wake(c, a.plan, a.dry_run))

    p = sub.add_parser("finding", help="a vault finding printed whole, Log included (read only)")
    p.add_argument("slug", help="the note's slug or a unique prefix of it")
    p.set_defaults(fn=cmd_finding)

    p = sub.add_parser("launch", help="start a worker session for a plan in a worktree")
    p.add_argument("name")
    p.add_argument("worktree")
    p.add_argument("brief", help="the sprint's base brief; a relative path is relative to the plan's control folder")
    p.add_argument("--plan", help="short name, slug or unique slug prefix (needed when several plans are controlled)")
    p.add_argument("--model", help="instead of the one in [launch] command")
    p.add_argument("--effort", choices=launching.EFFORTS, help="instead of the one in [launch] command")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(fn=lambda c, a: launching.launch(c, a.plan, a.name, a.worktree, a.brief, a.dry_run, a.model, a.effort))

    p = sub.add_parser("end", help="stop a worker session whose work is over, close its status file and its record")
    p.add_argument("name")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(fn=lambda c, a: launching.end(c, a.name, a.dry_run))

    p = sub.add_parser("relaunch", help="at HANDOFF READY <sha>: the next session continues in the same worktree")
    p.add_argument("name")
    p.add_argument("sha")
    p.add_argument("--name", dest="new_name", help="the next session's name (default: the last letter or number moved on)")
    p.add_argument("--note", action="append", default=[], help="a line for the next session's continuation")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(fn=lambda c, a: launching.relaunch(c, a.name, a.sha, a.new_name, a.note, a.dry_run))

    p = sub.add_parser("remote", help="heavy commands on another machine ([[machines]])")
    acts = p.add_subparsers(dest="action", required=True)
    a = acts.add_parser("run", help="run a command at this worktree's commit there; its output and exit code come here")
    a.add_argument("--on", metavar="MACHINE", help="which one (needed when several are configured)")
    a.add_argument("--exclusive", dest="gate", action="append_const", const="--exclusive", default=[],
                   help="nothing else beside it there")
    a.add_argument("--parallel", dest="gate", action="append_const", const="--parallel", help="count it as a parallel suite")
    a.add_argument("cmd", nargs="*", metavar="-- COMMAND")
    a.set_defaults(fn=lambda c, x: remote.run(c, x.on, x.gate, x.cmd))
    a = acts.add_parser("wait", help="pick a run up again: its output from the start, its exit code")
    a.add_argument("id")
    a.set_defaults(fn=lambda c, x: remote.wait(c, x.id))
    a = acts.add_parser("stop", help="stop a run there")
    a.add_argument("id")
    a.set_defaults(fn=lambda c, x: remote.stop(c, x.id))
    a = acts.add_parser("status", help="whether each machine answers, and what runs there (exit 1 when one does not answer)")
    a.add_argument("--json", action="store_true")
    a.set_defaults(fn=lambda c, x: remote.status(c, x.json))

    p = sub.add_parser("handover", help="control's own end: a fresh control session in tmux takes the plan over")
    p.add_argument("--plan", help="short name, slug or unique slug prefix (needed when several plans are controlled)")
    p.add_argument("--note", action="append", default=[], help="what the next control must know and no file says")
    p.add_argument("--override", metavar="REASON", help="hand over though the last handover was less than an hour ago")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(fn=lambda c, a: handover.handover(c, a.plan, a.note, a.override, a.dry_run))

    p = sub.add_parser("check-goldens", help="a session's golden moves against its sprint's allowed moves")
    p.add_argument("name")
    p.add_argument("--allowed", help="the allowed file (default: <plan control>/allowed/<branch>.toml)")
    p.set_defaults(fn=cmd_check_goldens)

    p = sub.add_parser("land", help="at READY FOR ACCEPT <sha>: merge the session's branch and clean up")
    p.add_argument("name")
    p.add_argument("sha")
    p.add_argument("--title", required=True, help="the PR's title, in plain words")
    p.add_argument("--override", help="land despite a failed golden check or a missing local gate run; recorded")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(fn=lambda c, a: landing.land(c, a.name, a.sha, a.title, a.override, a.dry_run))

    p = sub.add_parser("entry", help="what landed, broke or was promised, and each step ahead: one plain-word entry each")
    act = p.add_subparsers(dest="action", required=True)
    a = act.add_parser("add", help="check and store one entry")
    a.add_argument("file", nargs="?", default="-", help="its JSON (default: stdin)")
    a.add_argument("--plan", help="when several plans are controlled and the entry names neither plan nor landing")
    y = act.add_parser("check", help="every fault add would name; stores nothing and copies nothing")
    y.add_argument("file", nargs="?", default="-", help="its JSON (default: stdin)")
    y.add_argument("--plan", help="as for add")
    b = act.add_parser("set", help="change a problem, promise or step, or correct an entry")
    b.add_argument("id", help="the entry's id or a unique prefix")
    b.add_argument("--file", help="JSON of the fields to replace (null removes one); - for stdin")
    b.add_argument("--state")
    b.add_argument("--source", action="append", default=[], help="a source to add; landing:<session>: the change "
                                                                 "waits for that landing")
    for x in (a, b):
        x.add_argument("--after", metavar="ID", help="a step's place on the road: straight after this step, or `start` "
                                                     "(default: a new one comes last)")
    c = act.add_parser("withdraw", help="take back an entry that should not be there")
    c.add_argument("id", help="the entry's id or a unique prefix")
    c.add_argument("reason")
    d = act.add_parser("list", help="newest first; --since and --open add up")
    g = d.add_mutually_exclusive_group()
    g.add_argument("--since", help="what became true or changed from this time on (2026-01-31T07:30, local)")
    g.add_argument("--unread", action="store_true", help="what no brief the owner has read covers, and what is still open")
    d.add_argument("--open", action="store_true", help="what is still open, whatever its age")
    d.add_argument("--kind", choices=list(entries.FIELDS))
    d.add_argument("--plan", help="only this plan: short name, slug or unique slug prefix")
    for x in (a, y, b, c, d):
        x.add_argument("--json", action="store_true")
        x.set_defaults(fn=cmd_entry)

    p = sub.add_parser("copy", help="the old copies of datasets that promises hold")
    act = p.add_subparsers(dest="action", required=True)
    a = act.add_parser("list", help="each copy, who holds it and what it waits for")
    b = act.add_parser("remove", help="remove a copy no promise needs any more")
    b.add_argument("id")
    for x in (a, b):
        x.add_argument("--json", action="store_true")
        x.set_defaults(fn=cmd_copy)

    p = sub.add_parser("data", help="old data against new: what was found, what is not settled, and the two gates")
    act = p.add_subparsers(dest="action", required=True)
    a = act.add_parser("list", help="per dataset: what is not settled and since when, and which promises wait for what")
    a.add_argument("--plan", help="only this plan's and nobody's: short name, slug or unique slug prefix")
    a.add_argument("--all", action="store_true", help="the datasets with nothing open too")
    b = act.add_parser("show", help="one result, with the key of each surprise")
    b.add_argument("wanted", metavar="DATASET|ID", help="the newest result of a dataset, or one by its id")
    b.add_argument("--patch", metavar="ENTRY", help="the fields it proposes for this promise, for factory entry set ENTRY --file -")
    c = act.add_parser("compare", help="compare one now, by hand, with the promises that landed")
    c.add_argument("dataset")
    c.add_argument("--new", required=True, metavar="DIR", help="the folder of the data as it is now")
    d = act.add_parser("settle", help="say why surprises are right as they are, on the entry they are told under")
    d.add_argument("entry", help="the promise; where none states it, the problem you wrote for it")
    d.add_argument("key", nargs="*", help="each surprise; none is needed with the --ask that the promise itself names")
    how = d.add_mutually_exclusive_group(required=True)
    how.add_argument("--because", metavar="WHY", help="the reason, in plain words")
    how.add_argument("--ask", metavar="ID", help="the owner accepted it: the question they answered and you ruled on")
    e = act.add_parser("check", help="may this plan close, may this release go out: yes or no, with the reasons (exit 1: no)")
    what = e.add_mutually_exclusive_group(required=True)
    what.add_argument("--plan")
    what.add_argument("--release", metavar="TAG")
    e.add_argument("pack", nargs="*", help="with --release: each pack that goes out, <dataset>.tar.gz or NAME=PATH")
    e.add_argument("--ask", metavar="ID", help="the owner lets it through as it is: the question they answered")
    f = act.add_parser("released", help="a release is out: what readers have from now on")
    f.add_argument("tag")
    f.add_argument("pack", nargs="+", help="as for check")
    for x in (a, b, c, d, e, f):
        x.add_argument("--json", action="store_true")
        x.set_defaults(fn=cmd_data)

    p = sub.add_parser("brief", help="the owner's brief, written from the entries")
    act = p.add_subparsers(dest="action", required=True)
    for name, about, needs in (("check", "every fault of a brief, its period's landings among them", None),
                               ("add", "check a brief and store it by the time it was written", None),
                               ("list", "the stored briefs, newest first", False),
                               ("show", "a brief as text (default: the newest)", "?")):
        x = act.add_parser(name, help=about)
        if needs is not False:
            x.add_argument("brief", nargs=needs, help="a stored brief's name or a file (-: stdin)" if needs else
                           "its JSON file (-: stdin)")
        x.add_argument("--json", action="store_true")
        x.set_defaults(fn=cmd_brief)
    for name, about in (("write", "have a fresh Claude Code session write one; answers at once, one at a time"),
                        ("status", "where the last one asked for stands: none, asked, writing, ready, failed")):
        x = act.add_parser(name, help=about)
        x.add_argument("--json", action="store_true")
        x.set_defaults(fn=cmd_brief_write)
    x = act.add_parser("read", help="the owner has read this brief: what it covers leaves, but for what is open")
    x.add_argument("brief", help="a stored brief's name")
    x.add_argument("--undo", action="store_true", help="take it back")
    x.add_argument("--json", action="store_true")
    x.set_defaults(fn=cmd_brief_read)

    p = sub.add_parser("ui")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.set_defaults(fn=cmd_ui)

    return ap


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        cfg = config.load(args.config)
    except config.ConfigError as exc:
        print(f"factory: {exc}", file=sys.stderr)
        return 2
    try:
        return args.fn(cfg, args)
    except PlanArgError as exc:
        print(f"factory {args.cmd}: --plan: {exc}", file=sys.stderr)
        return 2
