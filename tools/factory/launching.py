"""`factory launch`, `factory relaunch` and `factory end` (design control-scripts D3, D6, D8; replaces launch.sh,
forge-control/launch.sh and the hand-run relaunch).

The opening prompt is the sprint's base brief, then a relaunched session's continuation, then the
identity line. A relaunch pushes the branch as a backup, stops the old session, closes its status
file, writes the continuation and launches the next session in the same worktree; it is resumable.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import tempfile
import time
from pathlib import Path

from . import plans, procedures, records, report, state
from .config import Config, Repo
from .steps import DONE, WAITING, Failed, Procedure, Step, sh

CLAUDE_JSON = Path(os.environ.get("FACTORY_CLAUDE_JSON", "~/.claude.json")).expanduser()


# ---------------------------------------------------------------- MCP servers off (mcp_off.py, unchanged)


def mcp_off(target: Path, source: Path, cfg_file: Path | None = None) -> str:
    """Copy the main checkout's disabled MCP servers onto the worktree's entry in ~/.claude.json.

    Claude Code turns MCP servers off per folder path, and nothing committed to git can do it, so a new
    worktree loads them all. Live sessions also write the file, so the write is atomic and read back; a
    write lost to a concurrent writer is retried. Raises Failed when the list does not hold."""
    cfg_file = cfg_file or CLAUDE_JSON
    target_s, source_s = os.path.realpath(target), os.path.realpath(source)
    for attempt in range(5):
        try:
            data = json.loads(cfg_file.read_text())
        except (OSError, ValueError) as exc:
            raise Failed(f"cannot read {cfg_file}: {exc}") from None
        projects = data.setdefault("projects", {})
        want = projects.get(source_s, {}).get("disabledMcpServers") or []
        if not want:
            raise Failed(f"{source_s} turns no MCP server off; nothing to copy")
        entry = projects.setdefault(target_s, {})
        have = entry.get("disabledMcpServers") or []
        missing = [s for s in want if s not in have]
        if not missing:
            return f"{len(have)} servers off ({', '.join(have)})"
        entry["disabledMcpServers"] = have + missing
        fd, tmp = tempfile.mkstemp(dir=cfg_file.parent, prefix=f".{cfg_file.name}.mcp_off.")
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(data, f, indent=2)
                f.write("\n")
            os.chmod(tmp, cfg_file.stat().st_mode & 0o777)
            os.replace(tmp, cfg_file)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        time.sleep(0.5 * (attempt + 1))  # let a concurrent writer show itself, then read back
    raise Failed(f"{target_s}: the list did not hold after 5 writes")


# ---------------------------------------------------------------- the launch steps


def _home(p: Path | str) -> str:
    s, home = str(p), str(Path.home())
    return "~" + s[len(home):] if s == home or s.startswith(home + "/") else s


EFFORTS = ("low", "medium", "high", "xhigh", "max")


def identity_line(cfg: Config, plan: plans.Plan, name: str, lead: str | None = None) -> str:
    rules = f"{_home(cfg.policy)} says" if cfg.policy else "your brief says"
    line = (f"Your session name is {name}, for plan {plan.short_name}. Keep "
            f"{_home(plan.control / 'status' / f'{name}.md')} current as {rules}.")
    if lead:
        line += (f" Session {lead} started you and you report to it, in the file your brief names; a \"{report.MARK}\" "
                 "message is not yours to send.")
    return line


def claude_command(cfg: Config, exe: str | None, model: str | None, effort: str | None) -> list[str]:
    """[launch] command with its program found, and `model` and `effort` in place of its own."""
    args = list(cfg.launch.command[1:])
    for flag, value in (("--model", model), ("--effort", effort)):
        if value is None:
            continue
        if flag in args:
            at = args.index(flag)
            del args[at:at + 2]
        args = [a for a in args if not a.startswith(f"{flag}=")] + [flag, value]
    return [exe or cfg.launch.command[0], *args]


def caller_worker(cfg: Config, plan: plans.Plan) -> str | None:
    """The worker session of this plan that runs this command; None for control and everybody else."""
    if os.environ.get("FACTORY_ROLE") != "worker" or os.environ.get("FACTORY_PLAN") != plan.short_name:
        return None
    ident = state.identify(cfg, None)
    return ident.name if ident else None


def prompt(brief: Path, continuation: Path | None, ident: str) -> str:
    parts = [brief.read_text().rstrip("\n")]
    if continuation is not None:
        parts.append(continuation.read_text().rstrip("\n"))
    return "\n\n".join(parts + [ident]) + "\n"


def launch_checks(p: Procedure, cfg: Config, repo: Repo | None, name: str, brief: Path) -> str | None:
    """The checks every launch makes; returns the claude executable's path when found."""
    exe = None
    if p.check(cfg.launch is not None, "[launch] is configured" if cfg.launch else "[launch] is not configured"):
        exe = shutil.which(cfg.launch.command[0])
        p.check(exe is not None, f"launch command {cfg.launch.command[0]}: {exe or 'not found on PATH'}")
    p.check(brief.is_file(), f"base brief {brief}" + ("" if brief.is_file() else " does not exist"))
    if repo is not None and repo.system_prompt is not None:
        sp = repo.system_prompt
        p.check(sp.is_file(), f"{repo.name}'s system prompt {sp}" + ("" if sp.is_file() else " does not exist"))
    session = f"{cfg.tmux_prefix}{name}"
    alive = records.tmux_alive(session)
    p.check(not alive, f"tmux session {session} " + ("exists" if alive else "does not exist"))
    rec = records.load(cfg, name)
    live = rec is not None and rec.ended is None
    p.check(not live, f"session record {name}: " + ("live (not ended)" if live else "none live"))
    return exe


LOOK_S = 20


def trust_step(cfg: Config, name: str, data: dict) -> Step:
    """Look whether the new session stands at Claude Code's trust question. Trusting a folder is the owner's to decide:
    it is left unanswered, and data["trust"] says that it was asked."""
    session = f"{cfg.tmux_prefix}{name}"
    started = time.time()

    def look():
        for _ in range(LOOK_S):
            if state.asks_trust(state._screen_tail(cfg.tmux_prefix, name)):
                data["trust"] = True
                return "it asks whether to trust its folder; left unanswered"
            if ((state.read_json(cfg.beats_dir / f"{name}.json") or {}).get("at") or 0) >= started:
                return "no: its hooks report"
            time.sleep(1)
        return f"not seen in {LOOK_S} s, and no heartbeat yet: look at its screen"
    return Step(f"trust-{name}", "look whether it asks to trust its folder", f"(in the kit) read {session}'s screen", look)


def started_or_waits(cfg: Config, name: str, code: int, data: dict) -> int:
    """`code`, or WAITING after saying that the owner has to answer the trust question. It looks again: a resumed relaunch
    may come here after the answer."""
    if code != DONE or not data.get("trust") or not state.asks_trust(state._screen_tail(cfg.tmux_prefix, name)):
        return code
    session = f"{cfg.tmux_prefix}{name}"
    print(f"THE OWNER MUST ANSWER: {session} stands at Claude Code's question whether to trust its folder, and does "
          f"nothing until then. In a terminal: tmux attach -t {session} (choose Yes to go on, then Ctrl-b d to leave). "
          "Nobody else answers it, and nothing needs to be launched again.")
    return WAITING


def launch_steps(cfg: Config, plan: plans.Plan, repo: Repo, name: str, worktree: Path, branch: str, brief: Path,
                 continuation: Path | None, exe: str | None, data: dict, lead: str | None = None,
                 model: str | None = None, effort: str | None = None) -> list[Step]:
    session = f"{cfg.tmux_prefix}{name}"
    ident = identity_line(cfg, plan, name, lead)
    claude = claude_command(cfg, exe, model, effort) if cfg.launch else ["<claude>"]
    head = ["tmux", "new-session", "-d", "-s", session, "-e", "FACTORY_ROLE=worker", "-e",
            f"FACTORY_PLAN={plan.short_name}", "-c", str(worktree), "-x", "200", "-y", "50", *claude]
    if repo.system_prompt is not None:  # none: the session runs on Claude's default system prompt
        head += ["--system-prompt-file", str(repo.system_prompt)]
    parts = f"{brief}" + (f" + {continuation}" if continuation else "") + " + the identity line"
    shown = f"{shlex.join(head)} \"<prompt: {parts}>\""

    def turn_off():
        try:
            return mcp_off(worktree, repo.path)
        except Failed as exc:  # as launch.sh: a warning, and the launch goes on
            return f"WARNING: MCP servers stay on in {worktree}: {exc}"

    def keep_pane():
        sh(["tmux", "set-window-option", "-t", f"={session}:", "remain-on-exit", "on"])

    def new_session():
        sh([*head, prompt(brief, continuation, ident)])
        return f"started {session}; {ident}"

    def write_record():
        records.save(cfg, records.Record(
            name=name, plan=plan.short_name, repo=repo.name, worktree=str(worktree), branch=branch,
            brief=str(brief), continuation=str(continuation) if continuation else None, tmux=session,
            started=time.time(), origin="launch", lead=lead, model=model, effort=effort))
        return f"wrote {records.record_path(cfg, name)}"

    return [
        Step(f"mcp-{name}", f"turn {repo.name}'s MCP servers off for {worktree} in {CLAUDE_JSON}",
             f"(in the kit) copy projects[{repo.path}].disabledMcpServers onto projects[{worktree}]", turn_off),
        Step(f"tmux-{name}", f"start {session}", shown, new_session,
             lambda: f"{session} is running" if records.tmux_alive(session) else None),
        Step(f"remain-{name}", "keep its pane after claude exits",
             shlex.join(["tmux", "set-window-option", "-t", f"={session}:", "remain-on-exit", "on"]),
             keep_pane),
        Step(f"record-{name}", f"write the session record (plan {plan.short_name})",
             f"(in the kit) write {records.record_path(cfg, name)}", write_record),
        trust_step(cfg, name, data),
    ]


def resolve_brief(plan: plans.Plan, brief: str) -> Path:
    """A relative brief path is relative to the plan's control folder, where briefs live (D4)."""
    p = Path(os.path.expandvars(brief)).expanduser()
    return p if p.is_absolute() else plan.control / p


def launch(cfg: Config, plan_name: str | None, name: str, worktree: str, brief: str, dry_run: bool,
           model: str | None = None, effort: str | None = None) -> int:
    p = Procedure(f"launch {name}", dry_run)
    try:
        plan = cfg.plan(plan_name)
        p.check(True, f"plan {plan.short_name} ({plan.slug}), control {plan.control}")
    except plans.PlanError as exc:
        p.check(False, f"plan: {exc}")
        return p.refuse()
    wt = Path(worktree).expanduser().resolve()
    repo = records.repo_of(cfg, wt) if wt.is_dir() else None
    p.check(repo is not None, f"worktree {wt} belongs to repo {repo.name}" if repo else
            f"worktree {wt} belongs to no configured repo")
    branch = records.branch_of(wt) if repo else None
    if repo:
        p.check(branch is not None, f"on branch {branch}" if branch else f"{wt} is not on a branch")
    b = resolve_brief(plan, brief)
    exe = launch_checks(p, cfg, repo, name, b)
    lead = caller_worker(cfg, plan)
    if os.environ.get("FACTORY_ROLE") == "worker":
        p.check(lead is not None, f"started by worker {lead}, which looks after it" if lead else
                f"a worker starts sessions of its own plan only, and this one is not known as a session of {plan.short_name}")
    if p.refused:
        return p.refuse()
    return started_or_waits(cfg, name, p.run(launch_steps(cfg, plan, repo, name, wt, branch, b, None, exe, p.data,
                                                          lead, model, effort)), p.data)


# ---------------------------------------------------------------- relaunch


def next_name(name: str) -> str | None:
    """dates-a -> dates-b; scripts-1 -> scripts-2; None when neither applies (z, or no such ending)."""
    if m := re.fullmatch(r"(.*?)(\d+)", name):
        return f"{m.group(1)}{int(m.group(2)) + 1}"
    if re.fullmatch(r".*[a-y]", name):
        return name[:-1] + chr(ord(name[-1]) + 1)
    return None


def continuation_text(name: str, sha: str, branch: str, handoff: Path, notes: list[str]) -> str:
    lines = [
        f"## Continuation (factory relaunch, {time.strftime('%Y-%m-%d %H:%M')})",
        "",
        f"Session {name} stopped at HANDOFF READY {sha[:9]} (commit {sha}); branch {branch} is pushed to origin "
        f"as a backup.",
        f"Start with {_home(handoff)}. Wherever the brief above says where to start or what is done, the HANDOFF wins.",
    ]
    if notes:
        lines += [""] + [f"- {n}" for n in notes]
    return "\n".join(lines) + "\n"


SPRINTS = "docs/sprints/"


def removal_only(wt: Path, main: str, base: str, tip: str) -> tuple[list[str], str, str]:
    """(the commits base..tip, the folder, "") when `base` is an ancestor of `tip` and each of those commits,
    with one parent, only deletes files of one folder docs/sprints/<x>/ that the branch itself added (absent
    at merge-base(main, base); what they delete was there at `base`): the sprint folder's removal at ACCEPT,
    whatever the sprint is called. Else ([], "", why not)."""
    if records.git(wt, "merge-base", "--is-ancestor", base, tip).returncode != 0:
        return [], "", f"{tip[:9]} does not descend from {base[:9]}"
    fork = records.git_out(wt, "merge-base", main, base)
    if not fork:
        return [], "", f"no merge base of {main} and {base[:9]}"
    out = records.git_out(wt, "rev-list", "--reverse", "--parents", f"{base}..{tip}")
    if out is None:
        return [], "", f"git rev-list {base[:9]}..{tip[:9]} failed"
    commits, folder = [], ""
    for line in out.splitlines():
        c, *parents = line.split()
        if len(parents) != 1:
            return [], "", f"{c[:9]} is a merge"
        changes = records.git_out(wt, "diff-tree", "-r", "--no-commit-id", "--name-status", "--no-renames", c)
        if changes is None:
            return [], "", f"git diff-tree {c[:9]} failed"
        if not changes.strip():
            return [], "", f"{c[:9]} changes no file"
        for change in changes.splitlines():
            status, _, path = change.partition("\t")
            if status != "D":
                return [], "", f"{c[:9]} adds or changes {path}"
            parts = path.split("/")
            if not path.startswith(SPRINTS) or len(parts) < 4:
                return [], "", f"{c[:9]} deletes {path}, outside a sprint folder"
            here = "/".join(parts[:3]) + "/"
            if not folder:
                if records.git(wt, "cat-file", "-e", f"{fork}:{here.rstrip('/')}").returncode == 0:
                    return [], "", f"{c[:9]} deletes {path}: {here} was on {main} before the branch ({fork[:9]})"
                folder = here
            elif here != folder:
                return [], "", f"{c[:9]} deletes {path}: a second folder besides {folder}"
        commits.append(c)
    return commits, folder, ""


def tip_checks(p: Procedure, wt: Path, sha: str, main: str | None = None) -> str | None:
    """The full sha when `sha` (7 to 40 hex digits) names the worktree's tip and the worktree is clean.

    With `main` (land only, control 2026-12-19, amended 2026-12-20): the tip may also descend from `sha` by
    commits that only delete files of the sprint folder the branch added (`removal_only`); then
    p.data["tip"] is the tip, p.data["removals"] those commits and p.data["folder"] the folder."""
    if not re.fullmatch(r"[0-9a-f]{7,40}", sha):
        p.check(False, f"{sha!r} is not a commit's sha (7 to 40 hex digits): control names the commit it accepts")
        return None
    full = records.git_out(wt, "rev-parse", "--verify", "--quiet", f"{sha}^{{commit}}")
    tip = records.git_out(wt, "rev-parse", "HEAD")
    ok = full is not None and full == tip
    if ok:
        p.check(True, f"tip is {sha}")
    elif full and tip and main:
        removals, folder, why = removal_only(wt, main, full, tip)
        ok = bool(removals)
        p.check(ok, f"tip {tip[:9]} is {sha} plus only the removal of {folder}, a sprint folder the branch added: "
                f"{', '.join(c[:9] for c in removals)}" if ok else
                f"tip is {tip[:9]}, not {sha}, nor {sha} plus only the removal of a sprint folder the branch added "
                f"({why})")
        if ok:
            p.data.update(tip=tip, removals=removals, folder=folder)
    else:
        p.check(False, f"tip is {(tip or '?')[:12]}, not {sha}")
    dirty = records.git_out(wt, "status", "--porcelain")
    p.check(dirty == "", "worktree is clean" if dirty == "" else
            f"worktree is not clean ({len((dirty or '?').splitlines())} paths changed or untracked)")
    return full if ok else None


def report_check(p: Procedure, cfg: Config, name: str, wt: Path, verdict: str, sha: str) -> report.Report | None:
    """The latest report that gives `verdict <sha>`; the reports after it (a note that the sprint folder is
    removed, a timer's note) are named in the check line, and do not hide it."""
    rep, prefix, later = report.naming(cfg, name, wt, verdict, sha)
    if prefix:
        after = (f"; {len(later)} later report{'s' if len(later) > 1 else ''}, the last ({later[-1].at}): "
                 f"\"{report.first_line(later[-1])[:100]}\"" if later else "")
        p.check(True, f"report ({rep.at}) says {verdict} {prefix}{after}")
    elif not later:
        p.check(False, f"no report from {name} (no \"{report.MARK}\" text)")
    else:
        p.check(False, f"no report says {verdict} {sha[:9]}; the last ({later[-1].at}): "
                f"\"{report.first_line(later[-1])[:100]}\"")
    return rep


def old_session_check(p: Procedure, session: str) -> bool:
    alive = records.tmux_alive(session)
    if alive:
        p.check(records.is_workers(session), f"tmux session {session} is control's (FACTORY_ROLE=worker)"
                if records.is_workers(session) else f"tmux session {session} is not control's: stop it by hand")
    else:
        p.check(True, f"tmux session {session} is not running")
    return alive


def remote_at(wt: Path, branch: str) -> str | None:
    """The origin's commit for the branch, or None when origin has no such branch (read only; asks the
    remote). Failed when the remote cannot be asked: that is not "absent"."""
    r = records.git(wt, "ls-remote", "origin", f"refs/heads/{branch}")
    if r.returncode != 0:
        raise Failed(f"git ls-remote origin refs/heads/{branch} exited {r.returncode}: {r.stderr.strip()[:200]}")
    return r.stdout.split()[0] if r.stdout.strip() else None


def push_step(wt: Path, branch: str, sha: str, title: str) -> Step:
    cmd = ["git", "-C", str(wt), "push", "origin", f"{sha}:refs/heads/{branch}"]

    def push():
        sh(cmd)
        return f"origin/{branch} at {sha[:9]}"
    return Step("push", title, shlex.join(cmd), push,
                lambda: f"origin/{branch} is at {sha[:9]}" if remote_at(wt, branch) == sha else None)


def stop_step(session: str) -> Step:
    cmd = ["tmux", "kill-session", "-t", f"={session}"]

    def stop():
        if not records.is_workers(session):
            raise Failed(f"{session} is not control's (no FACTORY_ROLE=worker); not stopped")
        sh(cmd)
    return Step("stop", f"stop tmux session {session}", shlex.join(cmd), stop,
                lambda: f"{session} is not running" if not records.tmux_alive(session) else None)


def close_step(cfg: Config, res: records.Resolved) -> Step:
    path = res.status_file

    def close():
        records.close_status(path)
        res.record.ended = time.time()
        records.save(cfg, res.record)
    return Step("close", f"close {path.name}: phase done, waiting on nothing, ask none; end the session record",
                f"(in the kit) rewrite {path}; set ended in {records.record_path(cfg, res.record.name)}", close)


def worker_check(p: Procedure, what: str) -> None:
    worker = os.environ.get("FACTORY_ROLE") == "worker"
    p.check(not worker, f"a worker session may not {what} (FACTORY_ROLE=worker)" if worker else "not a worker session")


def end(cfg: Config, name: str, dry_run: bool) -> int:
    """Stop a session whose work is over and close what the kit holds of it. Its worktree and branch stay. A worker
    ends only the sessions it started."""
    p = Procedure(f"end {name}", dry_run)
    try:
        res = records.resolve(cfg, name)
    except records.SessionError as exc:
        p.check(False, str(exc))
        return p.refuse()
    if os.environ.get("FACTORY_ROLE") == "worker":
        me = caller_worker(cfg, res.plan)
        mine = me is not None and res.record.lead == me
        p.check(mine, f"{name} was started by {me}" if mine else f"a worker ends only the sessions it started; {name} "
                f"was started by {res.record.lead or 'control'}")
    p.check(res.record.ended is None, f"session record {name}: " + ("live" if res.record.ended is None else "ended already"))
    old_session_check(p, f"{cfg.tmux_prefix}{name}")
    if left := records.git_out(res.worktree, "status", "--porcelain"):
        p.check(True, f"{len(left.splitlines())} uncommitted path(s) stay in {res.worktree}")
    if p.refused:
        return p.refuse()
    return p.run([stop_step(f"{cfg.tmux_prefix}{name}"), close_step(cfg, res)])


def led_check(p: Procedure, cfg: Config, name: str) -> None:
    """Sessions it started would be left without anybody who reads them."""
    if left := records.led_by(cfg, name):
        p.check(False, f"{name} still has sessions of its own: {', '.join(left)}. It ends them first, or control does: "
                "factory end <name>")


def handoff_check(p: Procedure, handoff: Path, started: float, sha: str) -> None:
    if not handoff.is_file():
        p.check(False, f"{handoff} does not exist: relaunch reads <handoffs>/<branch>/HANDOFF.md, the branch's "
                "name, not the sprint's")
        return
    fresh = handoff.stat().st_mtime > started
    named = any(sha.startswith(t) for t in re.findall(r"\b[0-9a-f]{7,40}\b", handoff.read_text()))
    p.check(fresh and named, f"{handoff} was written after the session started and names {sha[:9]}"
            if fresh and named else f"{handoff} " + ("is older than the session" if not fresh
                                                      else f"names no prefix of {sha[:9]}"))


def relaunch(cfg: Config, name: str, sha: str, new_name: str | None, notes: list[str], dry_run: bool) -> int:
    p = Procedure(f"relaunch {name} at {sha}", dry_run)
    worker_check(p, "relaunch")
    try:
        res = records.resolve(cfg, name)
    except records.SessionError as exc:
        p.check(False, str(exc))
        return p.refuse()
    rec, plan, repo, wt = res.record, res.plan, res.repo, res.worktree
    session = f"{cfg.tmux_prefix}{name}"
    brief = Path(rec.brief)
    handoff = plan.handoffs / rec.branch / "HANDOFF.md"
    resuming = p.open_journal(cfg.state_dir / "relaunches" / f"{name}.json", sha)
    if not resuming:
        p.check(True, f"session {name}: plan {plan.short_name}, {repo.name}, branch {rec.branch}, worktree {wt}"
                + (" (record derived from tmux; saved before the first step)" if res.derived else ""))
        p.key = tip_checks(p, wt, sha) or sha
        report_check(p, cfg, name, wt, "HANDOFF READY", p.key)
        handoff_check(p, handoff, rec.started, p.key)
        p.data["next"] = new_name or next_name(name)
        if p.data["next"] is None:
            p.check(False, f"no next name follows {name}: give --name")
            return p.refuse()
        old_session_check(p, session)
        led_check(p, cfg, name)
        launch_checks(p, cfg, repo, p.data["next"], brief)
        if p.refused:
            return p.refuse()
    elif new_name and new_name != p.data.get("next"):
        p.check(False, f"the relaunch began with next session {p.data.get('next')}, not {new_name}")
        return p.refuse()
    if res.derived:
        p.before_first_step = lambda: records.save(cfg, rec)
    nxt, key = p.data["next"], p.key
    exe = shutil.which(cfg.launch.command[0]) if cfg.launch else None
    cont = plan.control / "briefs" / f"{nxt}.md"

    def write_continuation():
        state.write_text(cont, continuation_text(name, key, rec.branch, handoff, notes))
        return f"wrote {cont}"

    line = f"{name} HANDOFF READY at {key[:9]} (pushed as a backup); {nxt} launched in {wt} from {brief} + {cont}"
    return started_or_waits(cfg, nxt, p.run([
        push_step(wt, rec.branch, key, f"push {rec.branch} to origin as a backup"),
        stop_step(session),
        close_step(cfg, res),
        Step("continuation", f"write {nxt}'s continuation", f"(in the kit) write {cont}", write_continuation),
        *launch_steps(cfg, plan, repo, nxt, wt, rec.branch, brief, cont, exe, p.data, None, rec.model, rec.effort),
        Step("decision", "append the DECISIONS line", f"(in the kit) append to {plan.control / 'DECISIONS.md'}: "
             f"\"{line}\"", lambda: procedures.append_decision(plan, line),
             lambda: "already in DECISIONS.md" if procedures.decision_recorded(plan, f"{name} HANDOFF READY at {key[:9]}")
             else None),
    ]), p.data)
