"""`factory orient [--plan P] [--mark-seen]`: where a plan stands, for a control session starting or waking
(design control-scripts §2; replaces wake.sh and RESUME.md's first steps).

Read only, except that --mark-seen marks the plan's inbox answers as seen. Fleet specifics reach /control
through this output (the kit command, the plan's folder and files), never through the skill.
"""

from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path

from . import plans, records, report, state
from .config import Config

KIT = Path(__file__).resolve().parent.parent


def kit_command(args: str) -> str:
    return f"cd {KIT} && python3 -m factory {args}"


def _ago(seconds: float) -> str:
    m = seconds / 60
    return f"{m:.0f} min" if m < 120 else f"{m / 60:.1f} h" if m < 2880 else f"{m / 1440:.0f} d"


def _home(p) -> str:
    s, home = str(p), str(Path.home())
    return "~" + s[len(home):] if s == home or s.startswith(home + "/") else s


def section(path: str, title: str) -> str:
    """The text under `## <title>` up to the next `## ` heading, trimmed."""
    out, inside = [], False
    for line in Path(path).read_text().splitlines():
        if line.startswith("## "):
            inside = line[3:].strip().lower() == title.lower()
            continue
        if inside:
            out.append(line)
    return "\n".join(out).strip()


def _report_line(cfg: Config, name: str, worktree: str | None, now: float) -> str:
    rep = report.find(cfg, name, worktree or "/nonexistent")
    if rep is None:
        return "no report yet"
    text = rep.text[rep.text.index(report.MARK):] if report.MARK in rep.text else rep.text
    first = text.splitlines()[0].strip()
    try:
        at = datetime.fromisoformat(rep.at.replace("Z", "+00:00")).timestamp()
        age = f"{_ago(now - at)} ago"
    except ValueError:
        age = rep.at or "at an unknown time"
    return f"last report {age}: {first[:160]}"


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
    found = cfg.controlled_plans()
    if plan_name is None and len(found) != 1:
        print("\n".join(listing(found) if found else ["no plan is controlled (a plan note with an active status "
                                                         "and a control field)"]))
        return 0 if found else 1
    try:
        plan = plans.resolve(cfg.plans_dir, cfg.plan_statuses, plan_name)
    except plans.PlanError as exc:
        print(f"orient: {exc}")
        return 2
    print("\n".join(lines(cfg, plan, mark_seen)))
    return 0


def lines(cfg: Config, plan: plans.Plan, mark_seen: bool, now: float | None = None) -> list[str]:
    now = time.time() if now is None else now
    p, short = plan, plan.short_name
    out = [f"plan {short}: {p.title}",
           f"  note     {_home(p.path)}",
           f"  control  {_home(p.control)}",
           f"  read     {_home(p.control / 'STATE.md')} (operating state, the RULES file its sessions follow, the "
           f"next action); the last 40 lines of {_home(p.control / 'DECISIONS.md')}"
           + (f"; {_home(cfg.policy)}" if cfg.policy else "") + "; the plan note (Status and Items)",
           f"  kit      {kit_command('<command>')}",
           ""]

    status = section(p.path, "Status")
    out += ["status", *(f"  {line}" for line in (status or "(the plan note has no ## Status section)").splitlines()), ""]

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

    watchers = state.live_watchers(cfg, short)
    if watchers:
        for w in watchers:
            since = datetime.fromtimestamp(w.get("since", now)).strftime("%H:%M")
            out.append(f"watcher: pid {w['pid']}, {'plan ' + w['plan'] if w.get('plan') else 'every plan'}, since {since}")
    else:
        out += ["watcher: NONE. Start one as a background task (run_in_background, never with &):",
                f"  {kit_command(f'watch --plan {short} --timeout 60')}",
                f"  then at once: {kit_command(f'status --plan {short}')}"]
    beat = state.read_json(cfg.beats_dir / f"{state.CONTROL_PREFIX}{short}.json") or {}
    prev = beat.get("previous") or {}
    if prev and state.pid_alive(prev.get("pid"), prev.get("pid_started")):
        out.append(f"older control of {short} still running: pid {prev['pid']} (session {prev.get('session_id')}, "
                   f"in {prev.get('cwd')}); the owner may close it")
    out.append("")

    answers = state.inbox(cfg, mark_seen=mark_seen, plan=short)
    out.append(f"inbox: {len(answers)} answer(s) from the owner not yet picked up"
               + (" (now marked seen)" if answers and mark_seen else ""))
    out += [f"  [{a['id']}] {a['session']}: {a['answer']}\n      asked: {a['ask']}" for a in answers]
    asks = [a for a in state.open_asks(cfg, state.sessions(cfg, now, screens=False))
            if a["plan"] == short and not a["answered"]]
    out += [f"  open ask [{a['id']}] {a['session']}: {a['question'][:140]}" for a in asks]
    out.append("")

    running = records.running_workers(cfg)
    run_by_name = {r.name: r for r in running}
    sess = state.sessions(cfg, now, screens=False)
    mine = []
    for s in sess:
        if (s.beat or {}).get("role") == "control":
            continue
        plan_of = s.plan or (run_by_name[s.name].plan if s.name in run_by_name else None)
        closed = s.status.get("phase", "").split()[:1] == ["done"]  # "done", or "done (accepted at …)"
        if plan_of == short and (s.name in run_by_name or state.is_running(s) or
                                 (s.status and not closed and state.is_current(s, now))):
            mine.append(s)
    out.append(f"sessions of {short}: {len(mine)}" + ("" if mine else " (none running or open)"))
    for s in mine:
        rec = state.read_json(records.record_path(cfg, s.name)) or {}
        r = run_by_name.get(s.name)
        worktree = (r.worktree if r else "") or rec.get("worktree") or (s.beat or {}).get("cwd") or ""
        branch = (r.branch if r else None) or rec.get("branch") or "?"
        where = "tmux running" if r else ("tmux, pane exited" if s.in_tmux else "no tmux session")
        out.append(f"  {s.name:<20} {s.liveness} ({where}; {s.detail[:60]})")
        out.append(f"  {'':<20} {_home(worktree) or '?'}  branch {branch}")
        if s.status.get("phase"):
            out.append(f"  {'':<20} phase: {s.status['phase'][:120]}")
        out.append(f"  {'':<20} {_report_line(cfg, s.name, worktree, now)}")
    out.append("")

    beside = [r for r in running if r.plan != short]
    out.append(f"beside you: {len(beside)} running session(s) of other plans" + ("" if beside else " (none)"))
    out += [f"  {r.name:<20} plan {r.plan or '(none)'}, {_repo_name(cfg, r.worktree)}, branch {r.branch or '?'}"
            for r in beside]
    return out
