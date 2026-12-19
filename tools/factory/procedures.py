"""Control's procedures as commands (design docs/sprints/control-scripts/design.md, slice 1):
record, launch, relaunch, land. check-goldens is in goldens.py, report in report.py.

Each takes `--dry-run`, which runs the read-only checks, prints each step with its exact command line,
and writes nothing.
"""

from __future__ import annotations

import re
import time
from pathlib import Path

from . import plans, state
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
           dry_run: bool) -> int:
    """Set Items rows' status cells, then append one DECISIONS line; all or nothing."""
    print(f"record{'  (dry run: nothing is changed)' if dry_run else ''}")
    if len(items) != len(statuses):
        print("record: give one --status for each --item")
        return 2
    if not text and not items:
        print("record: give a text, or --item with --status")
        return 2
    try:
        plan = plans.resolve(cfg.plans_dir, cfg.plan_statuses, plan_name)
    except plans.PlanError as exc:
        print(f"REFUSED: {exc}; nothing was written")
        return 1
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
        line = decision_line(text.strip())
        print(f"{'would append' if dry_run else 'appended'} to {decisions}:\n   {line}")
        if not dry_run:
            try:
                with open(decisions, "a") as f:
                    f.write(line + "\n")
            except OSError as exc:  # all or nothing: the note goes back as it was
                if old_text is not None:
                    state.write_text(note, old_text)
                print(f"FAILED: {decisions}: {exc}; the plan note is as it was")
                return 1
    return 0
