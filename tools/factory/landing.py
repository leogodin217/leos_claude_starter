"""`factory land <name> <sha> --title T [--override REASON]` (design control-scripts D8; the merge routine).

At READY FOR ACCEPT <sha>: every check first (the tip, the report, the golden check, the main checkout,
and for a repo with ci = "local" a passing run of each of its land_gates at exactly <sha> in the timing
log, an entry that names the landing, and a statement for each published dataset it changes), then push, open or reuse the PR, wait for CI (ci = "required":
every check of the PR), merge, pull main, put the PR's number in the entries, stop the session, close its status
file, remove the worktree, delete the remote branch, one DECISIONS line. Resumable: a re-run continues from the
journal. CI still pending after ci_wait_min exits 3; re-run to resume.
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess
import time
from pathlib import Path

from . import entries, goldens, procedures, records, report
from .config import Config, Machine
from .launching import close_step, led_check, old_session_check, push_step, remote_at, report_check, stop_step, tip_checks, worker_check
from .steps import Failed, Procedure, Step, Waiting, sh

CI_POLL_S = 30.0
FAILED_STATES = {"FAILURE", "ERROR", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE"}
"""Check states that stop a landing, whatever bucket gh puts them in."""


def read_checks(checks: list[dict], summary: str) -> tuple[str, str]:
    """Every check of the PR, as `gh pr checks --json name,state,bucket,workflow` lists them: ("pass", what passed)
    or ("pending", what still runs). Raises Failed naming each check that failed or was cancelled, at once, even while
    others still run. A skipped check did not run (a job whose `if:` left it out) and stops nothing; the summary check
    itself must pass."""
    def name(c: dict) -> str:
        return f"{c.get('name', '?')!r}" + (f" ({c['workflow']})" if c.get("workflow") else "")

    failed = [c for c in checks if c.get("bucket") in ("fail", "cancel") or c.get("state") in FAILED_STATES]
    if failed:
        raise Failed(f"CI check{'s' if len(failed) > 1 else ''} failed: "
                     + ", ".join(f"{name(c)}: {c.get('bucket')} ({c.get('state')})" for c in failed))
    pending = [c for c in checks if c.get("bucket") not in ("pass", "skipping")]
    if pending:
        return "pending", ", ".join(f"{c.get('name', '?')} {c.get('bucket')}" for c in pending)
    mine = [c for c in checks if c.get("name") == summary]
    if not mine:
        raise Failed(f"CI check {summary!r} is missing: {', '.join(c.get('name', '?') for c in checks)} "
                     "finished without it")
    if mine[0].get("bucket") != "pass":
        raise Failed(f"CI check {summary!r}: {mine[0].get('bucket')} ({mine[0].get('state')})")
    skipped = [c for c in checks if c.get("bucket") == "skipping"]
    passed = len(checks) - len(skipped)
    return "pass", (f"{summary} and every other check: {passed} pass"
                    + (f", {len(skipped)} skipped ({', '.join(name(c) for c in skipped)})" if skipped else ""))


def passing_run(log: Path | None, series: str, sha: str, machines: list[Machine] = ()) -> dict | None:
    """The latest timing-log run of `series` at exactly `sha` that exited 0 and was not killed, on this machine or on one of
    `machines` whose passes count (`lands`).

    Reads the log as it is: a dry run writes nothing, so orphans are not folded here."""
    lands = {None, *(m.name for m in machines if m.lands)}
    best = None
    try:
        text = log.read_text() if log else ""
    except OSError:
        return None
    for line in text.splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if (r.get("kind") == "run" and r.get("series") == series and r.get("commit") == sha and r.get("exit") == 0
                and r.get("host") in lands
                and not r.get("killed") and not r.get("crash")):
            if best is None or (r.get("end") or 0) > (best.get("end") or 0):
                best = r
    return best


def describe_run(series: str, r: dict) -> str:
    mins = f"{(r.get('wall_s') or 0) / 60:.0f} min"
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(r["end"])) if r.get("end") else "?"
    return f"{series} at {r['commit'][:9]}: {mins}, {when}" + (f", on {r['host']}" if r.get("host") else "")


def _pr_number(text: str) -> int:
    m = re.search(r"/pull/(\d+)", text)
    if not m:
        raise Failed(f"gh pr create gave no PR URL: {text.strip()[:200]}")
    return int(m.group(1))


def _gh_json(args: list[str], cwd: Path):
    out = sh(["gh", *args], cwd=cwd)
    try:
        return json.loads(out)
    except ValueError:
        raise Failed(f"gh {' '.join(args)} did not give JSON: {out.strip()[:200]}") from None


def land(cfg: Config, name: str, sha: str, title: str, override: str | None, dry_run: bool) -> int:
    p = Procedure(f"land {name} at {sha}", dry_run)
    worker_check(p, "land")
    if not title.strip():
        p.check(False, "--title is empty")
    try:
        res = records.resolve(cfg, name)
    except records.SessionError as exc:
        p.check(False, str(exc))
        return p.refuse()
    rec, plan, repo, wt = res.record, res.plan, res.repo, res.worktree
    main, session = repo.path, f"{cfg.tmux_prefix}{name}"
    resuming = p.open_journal(cfg.state_dir / "landings" / f"{name}.json", sha)
    rep = None
    if not resuming:
        p.check(True, f"session {name}: plan {plan.short_name}, {repo.name} (ci {repo.ci}), branch {rec.branch}, "
                f"worktree {wt}" + (" (record derived from tmux; saved before the first step)" if res.derived else ""))
        p.key = tip_checks(p, wt, sha, main=repo.main) or sha
        rep = report_check(p, cfg, name, wt, "READY FOR ACCEPT", p.key)
        led_check(p, cfg, name)
        overridden = []
        g = goldens.check(res)
        if g.code == 0:
            p.check(True, f"check-goldens: {g.summary}")
        elif override:
            overridden.append("golden check")
            p.check(True, f"check-goldens exit {g.code}, OVERRIDDEN ({override}): " + _golden_failure(g))
        else:
            p.check(False, f"check-goldens exit {g.code}: {_golden_failure(g)} (see factory check-goldens {name})")
        on = records.branch_of(main)
        dirty = records.git_out(main, "status", "--porcelain")
        p.check(on == repo.main and dirty == "", f"main checkout {main} is on {repo.main} and clean"
                if on == repo.main and dirty == "" else f"main checkout {main} is on {on}"
                + ("" if dirty == "" else ", not clean"))
        gates = []
        if repo.ci == "local":
            for series in repo.land_gates:
                run = passing_run(cfg.timing_log, series, p.key, cfg.machines)
                if run:
                    gates.append(describe_run(series, run))
                    p.check(True, f"local gate {describe_run(series, run)} (timing log)")
                elif override:
                    overridden.append(series)
                    gates.append(f"{series}: no passing run at {p.key[:9]}")
                    p.check(True, f"local gate {series}: no passing run at {p.key[:9]} in {cfg.timing_log}, "
                            f"OVERRIDDEN ({override})")
                else:
                    p.check(False, f"local gate {series}: no passing run (exit 0, not killed) at {p.key[:9]} in "
                            f"{cfg.timing_log}; run it through the gate, or --override \"<reason>\"")
        entry_check(p, cfg, rec)
        unstated = statement_check(p, cfg, res, override)
        if unstated is not None:
            overridden.append("statement")
        if override and not overridden:
            print("note: --override not needed (every check passed); not recorded")
        old_session_check(p, session)
        if p.refused:
            return p.refuse()
        p.data.update(gates=gates, overridden=overridden, reason=override if overridden else None, unstated=unstated or [])
    if res.derived:
        p.before_first_step = lambda: records.save(cfg, rec)
    key, branch, data = p.key, rec.branch, p.data
    landing = data.get("tip", key)  # the accepted sha, or its descendant that only removes its sprint folder

    def accepted() -> report.Report | None:
        """The accept report (read again on a resumed run, which skipped the checks)."""
        return rep or report.naming(cfg, name, wt, "READY FOR ACCEPT", key)[0]

    # ------------------------------------------------------------ steps

    create = ["gh", "pr", "create", "--base", repo.main, "--head", branch, "--title", title, "--body-file", "-"]

    def find_pr():
        prs = _gh_json(["pr", "list", "--head", branch, "--state", "all", "--json", "number,state,headRefOid"], main)
        for pr in prs:
            if pr["state"] == "OPEN" or (pr["state"] == "MERGED" and pr["headRefOid"] == landing):
                data["pr"] = pr["number"]
                return f"PR #{pr['number']} ({pr['state'].lower()}) for {branch}"
        return None

    def open_pr():
        body = accepted()
        data["pr"] = _pr_number(sh(create, cwd=main, input=body.text if body else title))
        return f"opened PR #{data['pr']}"

    def wait_ci():
        deadline = time.time() + repo.ci_wait_min * 60
        cmd = ["gh", "pr", "checks", str(data["pr"]), "--json", "name,state,bucket,workflow"]
        while True:
            r = subprocess.run(cmd, cwd=main, capture_output=True, text=True, timeout=120)
            try:
                checks = json.loads(r.stdout) if r.stdout.strip() else []
            except ValueError:
                raise Failed(f"{shlex.join(cmd)}: {r.stdout.strip()[:200]}") from None
            if not checks and r.returncode != 0 and "no checks reported" not in r.stderr:
                raise Failed(f"{shlex.join(cmd)} exited {r.returncode}: {r.stderr.strip()[:200]}")
            if checks:
                verdict, text = read_checks(checks, repo.ci_check)
                if verdict == "pass":
                    data["ci"] = text
                    return text
            else:
                text = "no checks reported yet"
            if time.time() >= deadline:
                raise Waiting(f"CI still pending after {repo.ci_wait_min:g} min ({text})")
            time.sleep(CI_POLL_S)

    def merged():
        if "pr" not in data:
            return None
        v = _gh_json(["pr", "view", str(data["pr"]), "--json", "state,mergeCommit"], main)
        if v.get("state") != "MERGED":
            return None
        data["merge_commit"] = (v.get("mergeCommit") or {}).get("oid")
        return f"PR #{data['pr']} is merged ({(data['merge_commit'] or '?')[:9]})"

    def merge():
        sh(["gh", "pr", "merge", str(data["pr"]), "--merge", "--match-head-commit", landing], cwd=main)
        if not merged():
            raise Failed(f"gh pr merge {data['pr']} ran, but the PR is not merged")
        return f"merged ({data['merge_commit'][:9]})"

    pull_cmd = ["git", "-C", str(main), "pull", "--ff-only", "origin", repo.main]

    def pulled():
        mc = data.get("merge_commit")
        if mc and records.git(main, "merge-base", "--is-ancestor", mc, "HEAD").returncode == 0:
            data["main"] = records.git_out(main, "rev-parse", "HEAD")
            return f"main checkout holds the merge ({data['main'][:9]})"
        return None

    def pull():
        sh(pull_cmd)
        data["main"] = records.git_out(main, "rev-parse", "HEAD")
        return f"main at {data['main'][:9]}"

    def settle_entries():
        pr = f"pr:{repo.name}#{data['pr']}"
        when = records.git_out(main, "show", "-s", "--format=%ct", data.get("merge_commit") or "HEAD")
        try:
            named = entries.settle(cfg, rec, pr, float(when) if when else time.time())
        except entries.EntryError as exc:
            raise Failed(str(exc)) from None
        return (f"{', '.join(named)}: {pr}" if named else
                f"no entry names this landing (it began before entries were asked for): add one with source {pr}")

    remove_cmd = ["git", "-C", str(main), "worktree", "remove", str(wt)]
    delete_cmd = ["git", "-C", str(main), "push", "origin", "--delete", branch]

    def remove():
        sh(remove_cmd)

    def delete():
        sh(delete_cmd)

    def line() -> str:
        how = (f"green CI ({data.get('ci') or repo.ci_check})" if repo.ci == "required"
               else f"local gates ({'; '.join(data.get('gates') or []) or 'none configured'})")
        text = (f"{repo.name.upper()} PR #{data.get('pr', '<n>')} ({branch}, session {name}) MERGED on {how}; "
                f"main {(data.get('main') or '<sha>')[:9]}")
        if data.get("removals"):
            text += (f"; landed {landing[:9]}: {key[:9]} plus only the removal of {data['folder']} "
                     f"({', '.join(c[:9] for c in data['removals'])})")
        if data.get("overridden"):
            text += f"; {' and '.join(data['overridden'])} overridden: {data['reason']}"
        return text

    steps = [
        push_step(wt, branch, landing, f"push {branch} to origin"),
        Step("pr", "open the PR (an open one for the branch is reused); the report is its body",
             f"{shlex.join(create)}  < the report's text", open_pr, find_pr),
    ]
    if repo.ci == "required":
        steps.append(Step("ci", f"wait up to {repo.ci_wait_min:g} min for every check of the PR, {repo.ci_check!r} among "
                          "them (exit 3 while one runs; stops on one that failed or was cancelled)",
                          lambda d: f"gh pr checks {d.get('pr', '<n>')} --json name,state,bucket,workflow  "
                          f"(every {CI_POLL_S:g} s)",
                          wait_ci))
    steps += [
        Step("merge", "merge" + (" on the local gates" if repo.ci == "local" else ""),
             lambda d: f"gh pr merge {d.get('pr', '<n>')} --merge --match-head-commit {landing}", merge, merged),
        Step("pull", "bring the main checkout up to the merge", shlex.join(pull_cmd), pull, pulled),
        Step("entries", "put the PR's number in the entries that name this landing",
             lambda d: f"(in the kit) in {cfg.entries_dir}: {entries.LANDING}{name} becomes "
             f"pr:{repo.name}#{d.get('pr', '<n>')}", settle_entries,
             lambda: "the entries have it" if entries.settled(cfg, rec, f"pr:{repo.name}#{data['pr']}") else None),
        stop_step(session),
        close_step(cfg, res),
        Step("worktree", "remove the worktree (stops if it is dirty)", shlex.join(remove_cmd),
             remove, lambda: f"{wt} is gone" if not wt.exists() else None),
        Step("delete", f"delete origin's {branch}", shlex.join(delete_cmd), delete,
             lambda: f"origin has no {branch}" if remote_at(main, branch) is None else None),
        Step("decision", "append the DECISIONS line",
             lambda d: f"(in the kit) append to {plan.control / 'DECISIONS.md'}: \"{line()}\"",
             lambda: procedures.append_decision(plan, line()),
             lambda: "already in DECISIONS.md" if procedures.decision_recorded(
                 plan, f"PR #{data.get('pr')} ({branch}, session {name})") else None),
    ]
    code = p.run(steps)
    if code == 0:
        left_to_control(plan, name, branch, accepted())
    return code


def entry_check(p: Procedure, cfg: Config, rec: records.Record) -> None:
    """An entry tells what the landing makes true. No override: it costs a sentence."""
    try:
        named = entries.telling(cfg, rec)
    except entries.EntryError as exc:
        p.check(False, f"entries: {exc}")
        return
    ahead = [] if named else [e["id"] for e in entries.naming(cfg, rec)]
    p.check(bool(named), f"entry {', '.join(e['id'] for e in named)} names this landing" if named else
            f"{', '.join(ahead)} names this landing, but stays a step ahead, so nothing tells what landed: give it --state done, or "
            f"{entries.how_to_write(rec.name)}" if ahead else
            f"no entry names this landing ({entries.LANDING}{rec.name}): {entries.how_to_write(rec.name)}")


def statement_check(p: Procedure, cfg: Config, res: records.Resolved, override: str | None) -> list[str] | None:
    """Work that changes published data said beforehand what would change. When that was overridden: the datasets nobody spoke
    for, which stay open until somebody explains them (entries.unsettled)."""
    try:
        changed = goldens.data_moves(res.repo, res.worktree)
        faults = {name: entries.unstated(cfg, res.record, {name: how}) for name, how in changed.items()}
        bad = [f for found in faults.values() for f in found]
    except (goldens.GoldenError, entries.EntryError) as exc:
        changed, faults, bad = {}, {}, [str(exc)]
    if bad and override:
        p.check(True, f"statement OVERRIDDEN ({override}): {'; '.join(bad)}")
        return [name for name, found in faults.items() if found]
    for fault in bad:
        p.check(False, f"statement: {fault}")
    if changed and not bad:
        p.check(True, f"what changes in {', '.join(changed)} was stated beforehand")
    return None


def _golden_failure(g: goldens.Result) -> str:
    if g.code == 2:
        return next((l[len("ERROR: "):] for l in g.lines if l.startswith("ERROR: ")), "error")
    moved = ", ".join(sorted({m.file + (f" {m.key}" if m.key else "") for m in g.not_allowed})[:3])
    return f"{len(g.not_allowed)} moves not allowed ({moved}{', ...' if len(g.not_allowed) > 3 else ''})"


def left_to_control(plan, name: str, branch: str, rep: report.Report | None) -> None:
    print("\nleft to control:")
    findings = [l.strip() for l in (rep.text.splitlines() if rep else []) if re.search(r"finding", l, re.I)]
    if findings:
        print("  the report's findings lines:")
        for l in findings:
            print(f"    {l[:200]}")
    else:
        print("  the report has no findings lines" if rep else "  no report found to read findings from")
    print(f"  the plan note {plan.path}: rewrite its Status")
    word = re.compile(rf"(?<![\w-])({re.escape(name)}|{re.escape(branch)})(?![\w-])")
    items = [i for i in plan.items if word.search(i.title)]
    for i in items or [None]:
        ident = i.id if i else "<id>"
        print(f"  the item: factory record --plan {plan.short_name} --item {ident} --status done"
              + (f"   ({i.title[:80]})" if i else ""))
    print(f"  {plan.control / 'STATE.md'} and {plan.control / 'TRIAL.md'}")
