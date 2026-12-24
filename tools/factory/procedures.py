"""Control's procedures as commands (design docs/sprints/control-scripts/design.md, slice 1):
record, launch, relaunch, land. check-goldens is in goldens.py, report in report.py.

Each takes `--dry-run`, which runs the read-only checks, prints each step with its exact command line,
and writes nothing.
"""

from __future__ import annotations

import contextlib
import re
import time
from pathlib import Path

from . import asking, copies, entries, plans, questions, state, surprises, words
from .config import Config


def decision_line(text: str, now: float | None = None) -> str:
    now = time.time() if now is None else now
    return f"- {time.strftime('%Y-%m-%d %H:%M', time.localtime(now))} {text}"


def append_decision(plan: plans.Plan, text: str, now: float | None = None) -> str:
    """Append one ruling line to the plan's DECISIONS.md; returns the line."""
    line = decision_line(text, now)
    path = plan.control / "DECISIONS.md"
    with open(path, "a") as f:
        f.write(line + "\n")
    return line


def decision_recorded(plan: plans.Plan, fragment: str) -> bool:
    path = plan.control / "DECISIONS.md"
    return path.is_file() and fragment in path.read_text()


# ---------------------------------------------------------------- record


def record(cfg: Config, plan_name: str | None, text: str | None, items: list[str], statuses: list[str],
           dry_run: bool, asks: list[str] = ()) -> int:
    """Set Items rows' status cells, mark the questions the ruling settles (`asks`), then append one DECISIONS line
    that names them, "… (ask <id>)"; all or nothing."""
    print(f"record{'  (dry run: nothing is changed)' if dry_run else ''}")
    if len(items) != len(statuses):
        print("record: give one --status for each --item")
        return 2
    if not text and not items:
        print("record: give a text, or --item with --status")
        return 2
    if asks and not text:
        print("record: --ask needs the ruling's text")
        return 2
    try:
        plan = cfg.plan(plan_name)
    except plans.PlanError as exc:
        print(f"REFUSED: {exc}; nothing was written")
        return 1
    with state.asks_lock(cfg) if asks and not dry_run else contextlib.nullcontext():
        return _record(cfg, plan, text, items, statuses, dry_run, asks)


def _ruled_on(cfg: Config, plan: plans.Plan, asks: list[str]) -> tuple[list[dict], list[str]]:
    """The questions `asks` name, and why any of them cannot be ruled on."""
    found, bad = [], []
    sess = state.sessions(cfg, screens=False) if asks else []
    for wanted in asks:
        try:
            v = state.find_ask(cfg, sess, wanted)
            state.refuse_unread(v)
        except state.AskError as exc:
            bad.append(str(exc))
            continue
        if v["plan"] not in (None, plan.short_name):
            bad.append(f"question {v['id']} belongs to plan {v['plan']}, not {plan.short_name}")
        elif v["state"] in (questions.WITHDRAWN, questions.REPLACED):
            bad.append(f"question {v['id']} was {v['state']}")
        elif v["id"] in [f["id"] for f in found]:
            bad.append(f"question {v['id']} is given twice")
        else:
            found.append(v)
    return found, bad


def _record(cfg: Config, plan: plans.Plan, text: str | None, items: list[str], statuses: list[str], dry_run: bool,
            asks: list[str]) -> int:
    problems = []
    if text is not None and ("\n" in text or "\r" in text or not text.strip()):
        problems.append("the text must be one non-empty line")
    if len(set(items)) != len(items):
        problems.append("an item is given twice")
    note = Path(plan.path)
    new_text = None
    if items and not problems:
        try:
            new_text = plans.set_item_statuses(note.read_text(), dict(zip(items, statuses)))
        except plans.PlanError as exc:
            problems.append(str(exc))
    decisions = plan.control / "DECISIONS.md"
    if text is not None and not decisions.is_file():
        problems.append(f"{decisions} does not exist")
    ruled, bad = _ruled_on(cfg, plan, asks)
    problems += bad + words.halves({"ruling": text})
    if problems:
        for p in problems:
            print(f"check  FAIL  {p}")
        print("REFUSED: nothing was written")
        return 1
    old_text = note.read_text() if new_text is not None else None
    if new_text is not None:
        rows = [l for l in new_text.split("\n")
                if any(re.match(rf"^\|\s*`?{re.escape(i)}`?\s*\|", l.strip()) for i in items)]
        print(f"{'would set' if dry_run else 'set'} in {note}:")
        for r in rows:
            print(f"   {r}")
        if not dry_run:
            state.write_text(note, new_text)
    if text is not None:
        now = time.time()
        line = decision_line(text.strip() + "".join(f" (ask {v['id']})" for v in ruled), now)
        print(f"{'would append' if dry_run else 'appended'} to {decisions}:\n   {line}")
        for v in ruled:
            print(f"{'would mark' if dry_run else 'marked'} as ruled: [{v['id']}] {v['question'][:120]}")
        told = [line for v in ruled for line in asking.ruled(cfg, v["id"], dry_run=True)] if dry_run else []
        if not dry_run:
            paths = [cfg.rulings_dir / f"{v['id']}.json" for v in ruled]
            before = [state.read_json(p) for p in paths]
            try:  # the line last: stopped before it, the same command again completes the record
                for v, p in zip(ruled, paths):
                    state.write_json(p, {"id": v["id"], "at": now, "text": text.strip(), "plan": plan.short_name,
                                         "session": v["session"], "ask": v["question"]})
                with open(decisions, "a") as f:
                    f.write(line + "\n")
            except OSError as exc:  # all or nothing: the note and the questions go back as they were
                if old_text is not None:
                    state.write_text(note, old_text)
                for p, was in zip(paths, before):
                    if was is None:
                        p.unlink(missing_ok=True)
                    else:
                        state.write_json(p, was)
                print(f"FAILED: {decisions}: {exc}; the plan note is as it was")
                return 1
            for v in ruled:  # the ruling stands, whatever becomes of the entries
                try:
                    told += asking.ruled(cfg, v["id"])
                except (entries.EntryError, copies.CopyError, surprises.StoreError, OSError) as exc:
                    told.append(f"the owner's answer to {v['id']} is not on its entry yet; recording the ruling again puts it there: {exc}")
        for line in told:
            print(f"   {line}")
    return 0
