"""`factory orient [--plan P] [--mark-seen]`: where a plan stands, for a control session starting or waking
(design control-scripts §2; replaces wake.sh and RESUME.md's first steps).

Read only, except that --mark-seen marks the plan's inbox answers as seen. Fleet specifics reach /control
through this output (the kit command, the plan's folder and files), never through the skill.
"""

from __future__ import annotations

import time
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from . import briefs, comparing, copies, entries, gates, links, listening, plans, questions, records, report, state, surprises
from .config import Config, kit_command

def watch_commands(short: str) -> list[str]:
    return [f"  {kit_command(f'watch --plan {short}')}", f"  then at once: {kit_command(f'status --plan {short}')}"]


def _ago(seconds: float) -> str:
    m = seconds / 60
    return f"{m:.0f} min" if m < 120 else f"{m / 60:.1f} h" if m < 2880 else f"{m / 1440:.0f} d"


def _days(age: int | None) -> str:
    return "?" if age is None else f"{age} d"


def _home(p) -> str:
    s, home = str(p), str(Path.home())
    return "~" + s[len(home):] if s == home or s.startswith(home + "/") else s


def last_report(cfg: Config, name: str, worktree: str | None) -> dict | None:
    """The session's last report: its first line (from the mark on) and when, as epoch seconds (None when the
    transcript's timestamp does not parse) and as written."""
    rep = report.find(cfg, name, worktree or "/nonexistent")
    if rep is None:
        return None
    text = rep.text[rep.text.index(report.MARK):] if report.MARK in rep.text else rep.text
    try:
        at = datetime.fromisoformat(rep.at.replace("Z", "+00:00")).timestamp()
    except ValueError:
        at = None
    return {"first": text.splitlines()[0].strip()[:160], "at": at, "at_text": rep.at}


def _report_line(rep: dict | None, now: float) -> str:
    if rep is None:
        return "no report yet"
    age = f"{_ago(now - rep['at'])} ago" if rep["at"] is not None else rep["at_text"] or "at an unknown time"
    return f"last report {age}: {rep['first']}"


def sessions_of(cfg: Config, short: str, sess: list[state.Session], running: list[records.Running],
                now: float) -> list[state.Session]:
    """The plan's sessions control must know of: running in tmux, running per heartbeat, or an open status file
    (phase not done) touched within two days. Control sessions are left out."""
    run_by_name = {r.name: r for r in running}
    mine = []
    for s in sess:
        if (s.beat or {}).get("role") == "control":
            continue
        plan_of = s.plan or (run_by_name[s.name].plan if s.name in run_by_name else None)
        closed = s.status.get("phase", "").split()[:1] == ["done"]  # "done", or "done (accepted at …)"
        if plan_of == short and (s.name in run_by_name or state.is_running(s) or
                                 (s.status and not closed and state.is_current(s, now))):
            mine.append(s)
    return mine


def session_view(cfg: Config, s: state.Session, running: list[records.Running]) -> dict:
    """Where a plan's session works and what it last reported, beside its liveness and status."""
    r = next((x for x in running if x.name == s.name), None)
    rec = state.read_json(records.record_path(cfg, s.name)) or {}
    worktree = (r.worktree if r else "") or rec.get("worktree") or (s.beat or {}).get("cwd") or ""
    return {
        "name": s.name, "liveness": s.liveness, "detail": s.detail, "stopped": s.stopped, "link": links.of(s.beat),
        "where": "tmux running" if r else ("tmux, pane exited" if s.in_tmux else "no tmux session"),
        "worktree": worktree, "branch": (r.branch if r else None) or rec.get("branch"),
        "status": s.status, "status_mtime": s.status_mtime, "beat_at": (s.beat or {}).get("at"),
        "report": last_report(cfg, s.name, worktree),
    }


def plan_view(cfg: Config, plan: plans.Plan, sess: list[state.Session], running: list[records.Running],
              asks: list[dict], rulings: list[dict], now: float) -> dict:
    """One controlled plan as the page shows it: its Status and Items, control, whether it listens for answers, its
    watchers and the running workers nobody watches, its sessions
    (as orient lists them, each with its last report), its finished sessions of the last two days, its open
    asks, the vault's open questions for its repos and its last 20 DECISIONS lines. `sess` is every session, `asks` and `rulings` every plan's."""
    short = plan.short_name
    mine = sessions_of(cfg, short, sess, running, now)
    names = {s.name for s in mine}
    control = next((s for s in sess if s.name == f"{state.CONTROL_PREFIX}{short}"), None)
    finished = [s for s in sess if s.plan == short and s.name not in names and s is not control
                and (s.beat or {}).get("role") != "control" and state.is_current(s, now)]
    watchers = state.live_watchers(cfg, short)
    counts: dict[str, int] = {}
    for i in plan.items:
        counts[i.status or "-"] = counts.get(i.status or "-", 0) + 1
    return {
        "short_name": short, "slug": plan.slug, "title": plan.title, "path": plan.path,
        "control_dir": str(plan.control), "status_text": plan.status_text,
        "fraction": plan.fraction, "counts": counts, "items": [asdict(i) for i in plan.items],
        "doing": [i.id for i in plan.items if i.status.lower() == "doing"],
        "ready": [i.id for i in plan.items if i.ready],
        "control": None if control is None else {
            "liveness": control.liveness, "detail": control.detail, "at": (control.beat or {}).get("at"),
            "link": links.of(control.beat)},
        "listening": listening.view(cfg, short, now),
        "watchers": [{k: w.get(k) for k in ("pid", "plan", "since")} for w in watchers],
        "unwatched": [] if watchers else [r.name for r in running if r.plan == short],
        "sessions": [session_view(cfg, s, running) for s in mine],
        "finished": [{"name": s.name, "phase": s.status.get("phase", ""), "status_mtime": s.status_mtime}
                     for s in finished],
        "asks": [a for a in asks if a["plan"] == short],
        "questions": plans.open_questions(cfg.questions(), plan.repos, now),
        "decisions": [d for d in rulings if d.get("plan") == short and d["source"] != "answer"][:20],
    }


def _repo_name(cfg: Config, worktree: str) -> str:
    if not worktree or not Path(worktree).is_dir():
        return "?"
    repo = records.repo_of(cfg, Path(worktree))
    if repo:
        return repo.name
    common = records.git_out(worktree, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return Path(common).parent.name if common else "?"


def listing(found: list[plans.Plan]) -> list[str]:
    out = [f"{len(found)} controlled plans; orient one with --plan <short name>:"]
    out += [f"  {p.short_name or '-':<12} {p.slug}  (control {_home(p.control)})" for p in found]
    return out


def orient(cfg: Config, plan_name: str | None, mark_seen: bool) -> int:
    """Exit 1 without a word marked as read when another live session is the plan's control."""
    found = cfg.controlled_plans()
    if plan_name is None and len(found) != 1:
        print("\n".join(listing(found) if found else ["no plan is controlled (a plan note with an active status "
                                                         "and a control field)"]))
        return 0 if found else 1
    try:
        plan = cfg.plan(plan_name)
    except plans.PlanError as exc:
        print(f"orient: {exc}")
        return 2
    if mark_seen and (why := state.not_its_control(cfg, plan.short_name)):
        print(f"orient --mark-seen: {why}")
        return 1
    print("\n".join(lines(cfg, plan, mark_seen)))
    return 0


def _copies(cfg: Config, short: str) -> list[str]:
    """The old copies of datasets that this plan may remove now: a brief has told each promise that held one, or none holds
    it any more."""
    try:
        plan_of = {e["id"]: e["plan"] for e in entries.load_all(cfg)}
        open_plans = {p.short_name for p in cfg.controlled_plans()}  # a closed plan's copies are anybody's to remove
        found = [c for c in entries.kept_copies(cfg) if c["free"]
                 and (not (of := {plan_of[h["entry"]] for h in c["held_by"]} & open_plans) or short in of)]
    except (entries.EntryError, copies.CopyError, briefs.BriefError) as exc:
        return [f"old copies: {exc}", ""]
    if not found:
        return []
    return [f"old copies you may remove now: {len(found)} (a brief has told their promises, or no promise holds them)",
            *(f"  {c['bytes'] / 1e6:,.1f} MB  {kit_command('copy remove ' + c['id'])}" for c in found), ""]


def _data(cfg: Config, short: str) -> list[str]:
    """What comparisons of old and new data left for this plan's control to settle, and a release it has to record."""
    try:
        open_, out = comparing.for_control(cfg, short), gates.to_record(cfg)
    except (entries.EntryError, copies.CopyError, surprises.StoreError, briefs.BriefError) as exc:
        return [f"data compared: {exc}", ""]
    if open_:
        out = [*(f"  {line}" for line in open_), *(f"  {line}" for line in out)]
        return [f"data compared, and yours to settle ({kit_command('data show <dataset>')}, then data settle):", *out, ""]
    return [*out, ""] if out else []


def _road(cfg: Config, short: str, running: list[str]) -> list[str]:
    """The plan's steps still ahead, as the owner's brief will have them, and whether somebody works on each."""
    try:
        steps = entries.road(cfg, entries.select(cfg, open_too=True, kind="step", plan=short)["entries"])
    except (entries.EntryError, records.SessionError) as exc:
        return [f"road: {exc}", ""]
    if not steps:
        return [f"road: no step ahead is written, so a brief can show none ({kit_command('entry add')}, kind step)", ""]
    out = [f"road: {len(steps)} steps ahead (put right what is no longer so: {kit_command('entry set <id>')})"]
    for e in steps:
        who = entries.at_work(cfg, e, running)
        by = f" ({who} works on it)" if who else f" ({e['session']} no longer runs)" if "session" in e else ""
        out.append(f"  {e['place']}. {e['state']:<6} {e['what']}{by}  [{e['id']}]")
    return [*out, ""]


def _handover(plan: plans.Plan, now: float) -> str:
    """The note of the control before this one, when it left one."""
    path = plan.control / "HANDOVER.md"
    if not path.is_file():
        return ""
    return f"; {_home(path)} (what the control before you left, {_ago(now - path.stat().st_mtime)} ago)"


def lines(cfg: Config, plan: plans.Plan, mark_seen: bool, now: float | None = None) -> list[str]:
    now = time.time() if now is None else now
    p, short = plan, plan.short_name
    out = [f"plan {short}: {p.title}",
           f"  note     {_home(p.path)}",
           f"  control  {_home(p.control)}",
           f"  read     {_home(p.control / 'STATE.md')} (operating state, the RULES file its sessions follow, the "
           f"next action); the last 40 lines of {_home(p.control / 'DECISIONS.md')}"
           + (f"; {_home(cfg.policy)}" if cfg.policy else "") + "; the plan note (Status and Items)"
           + _handover(p, now),
           f"  kit      {kit_command('<command>')}",
           ""]

    out += ["status", *(f"  {line}" for line in (p.status_text or "(the plan note has no ## Status section)").splitlines()), ""]

    if p.items:
        counts: dict[str, int] = {}
        for i in p.items:
            counts[i.status or "-"] = counts.get(i.status or "-", 0) + 1
        out.append(f"items: {len(p.items)} ({', '.join(f'{k} {v}' for k, v in sorted(counts.items()))})")
        doing = [i for i in p.items if i.status.lower() == "doing"]
        ready = [i for i in p.items if i.ready]
        out += [f"  doing  {i.id}: {i.title[:110]}" for i in doing]
        out += [f"  ready  {i.id}: {i.title[:110]}" for i in ready]
    else:
        out.append("items: none (no ## Items table)")
    out.append("")

    running = records.running_workers(cfg)
    out += _road(cfg, short, [r.name for r in running])
    watchers = state.live_watchers(cfg, short)
    if watchers:
        for w in watchers:
            since = datetime.fromtimestamp(w.get("since", now)).strftime("%H:%M")
            out.append(f"watcher: pid {w['pid']}, {'plan ' + w['plan'] if w.get('plan') else 'every plan'}, since {since}")
    elif any(r.plan == short for r in running):
        out += ["watcher: NONE. Start one as a background task (run_in_background, never with &):",
                *watch_commands(short)]
    else:
        out.append(f"watcher: none, and none is needed: no worker of {short} runs")
    out.append(f"listener: {listening.in_words(listening.view(cfg, short, now))}")
    beat = state.read_json(cfg.beats_dir / f"{state.CONTROL_PREFIX}{short}.json") or {}
    prev = beat.get("previous") or {}
    if prev and prev.get("pid") != beat.get("pid") and state.pid_alive(prev.get("pid"), prev.get("pid_started")):
        out.append(f"older control of {short} still running: pid {prev['pid']} (session {prev.get('session_id')}, "
                   f"in {prev.get('cwd')}); the owner may close it")
    out.append("")

    asks = [a for a in state.asks(cfg, state.sessions(cfg, now, screens=False)) if a["plan"] == short]
    answers = state.inbox(cfg, mark_seen=mark_seen, plan=short)
    out.append(f"inbox: {len(answers)} answer(s) not yet picked up"
               + (" (now marked seen)" if answers and mark_seen else ""))
    out += [f"  [{a['id']}] {a['session']}: {a['answer']}\n      asked: {a['ask']}\n      from: {questions.origin(a)}"
            for a in answers]
    for a in (a for a in asks if a["state"] == questions.OPEN):
        out.append(f"  open ask [{a['id']}] {a['session']}: "
                   f"{a['question'] if a['form'] == questions.FULL else a['question'][:140]}")
        out += [f"      {line}" for line in questions.short_lines(a)]
    for a in (a for a in asks if a["state"] == questions.PICKED_UP and a["form"] != questions.LINE):
        out += [f"  picked up, no ruling yet [{a['id']}] {a['session']}: {a['question']}",
                f"      answer: {a['answer']['text']} (from {questions.origin(a['answer'])})",
                f"      once you ruled: record --plan {short} --ask {a['id']} \"<ruling>\""]
    out += [f"  settled, but still in {a['session']}'s status file [{a['id']}] ({a['state']}): {a['question'][:140]}"
            for a in asks if a["in_status"] and a["state"] in (questions.RULED, questions.WITHDRAWN, questions.REPLACED)]
    out.append("")

    out += _data(cfg, short)
    out += _copies(cfg, short)

    if cfg.vault_path is not None:
        in_vault = plans.open_questions(cfg.questions(), p.repos, now)
        out.append(f"open questions for the owner: {len(in_vault)} in the vault for "
                   f"{', '.join(p.repos) or '(the plan names no repos)'} (answered in one sitting)")
        out += [f"  {_days(q['age_days']):>6}  {q['title'][:110]}  ({q['slug']})" for q in in_vault]
        out.append("")

    mine = sessions_of(cfg, short, state.sessions(cfg, now, screens=False), running, now)
    out.append(f"sessions of {short}: {len(mine)}" + ("" if mine else " (none running or open)"))
    for v in (session_view(cfg, s, running) for s in mine):
        out.append(f"  {v['name']:<20} {v['liveness']} ({v['where']}; {v['detail'] if v['stopped'] else v['detail'][:60]})")
        out.append(f"  {'':<20} {_home(v['worktree']) or '?'}  branch {v['branch'] or '?'}")
        if v["status"].get("phase"):
            out.append(f"  {'':<20} phase: {v['status']['phase'][:120]}")
        out.append(f"  {'':<20} {_report_line(v['report'], now)}")
    out.append("")

    beside = [r for r in running if r.plan != short]
    out.append(f"beside you: {len(beside)} running session(s) of other plans" + ("" if beside else " (none)"))
    out += [f"  {r.name:<20} plan {r.plan or '(none)'}, {_repo_name(cfg, r.worktree)}, branch {r.branch or '?'}"
            for r in beside]
    return out
