"""Plans: the factory's input. Read-only parsing of plan notes (markdown with YAML-ish frontmatter).

Two shapes are understood:
- Sections: `## <n>. <title>` headings with `- [ ]` / `- [x]` boxes under them. Progress is
  boxes ticked; a heading containing DONE counts as done whatever its boxes say.
- Control (optional): three frontmatter fields name a plan's state (design control-scripts D2):
  `control` (the plan's control folder), `short-name` (what commands take), `handoffs` (where a
  sprint's HANDOFF.md lives: <handoffs>/<sprint>/HANDOFF.md). A plan with an active status and
  `control` is *controlled*.
- Items (optional, for scheduling): a `## Items` section holding a markdown table with at least
  `id` and `status` columns, and optionally `unit` (or `repo`), `depends-on`, `tier`, `title`.
  `depends-on` is a comma-separated list of ids. An item is *ready* when its status is a
  to-do status and every item it depends on is done.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

DONE = {"done", "complete", "completed", "merged", "accepted", "resolved"}
TODO = {"todo", "to do", "ready", "pending", "planned", "", "-"}
_SECTION = re.compile(r"^##\s+(\d+[a-z]?)\.\s+(.*)$")
_LOG = re.compile(r"^- (\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2})?):?\s+(.*)$")
_BOX = re.compile(r"^\s*[-*]\s+\[([ xX])\]")


@dataclass
class Section:
    key: str
    title: str
    ticked: int = 0
    total: int = 0
    done: bool = False

    @property
    def fraction(self) -> float:
        if self.done:
            return 1.0
        return self.ticked / self.total if self.total else 0.0


@dataclass
class Item:
    id: str
    status: str
    unit: str = ""
    tier: str = ""
    title: str = ""
    depends_on: list[str] = field(default_factory=list)
    ready: bool = False


@dataclass
class Plan:
    slug: str
    path: str
    title: str
    status: str
    repos: list[str]
    updated: str
    sections: list[Section] = field(default_factory=list)
    items: list[Item] = field(default_factory=list)
    log: list[dict] = field(default_factory=list)  # {"at", "text"} from every "## Log" section
    control: Path | None = None
    short_name: str = ""
    handoffs: Path | None = None
    status_text: str = ""  # what stands under "## Status"

    @property
    def fraction(self) -> float | None:
        """Share done, or None when the plan has nothing to measure (no items, no numbered sections)."""
        if self.items:
            return sum(i.status.lower() in DONE for i in self.items) / len(self.items)
        measured = [s for s in self.sections if s.done or s.total]
        if measured:
            return sum(s.fraction for s in measured) / len(measured)
        return None


def _frontmatter(text: str) -> tuple[dict, str]:
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---", 4)
    if end < 0:
        return {}, text
    fm: dict = {}
    key = None
    for line in text[4:end].splitlines():
        m = re.match(r"^([A-Za-z][\w-]*):\s*(.*)$", line)
        if m:
            key, val = m.group(1), m.group(2).strip()
            fm[key] = [] if val == "" else val.strip("\"'")
        elif key and re.match(r"^\s*-\s+", line):
            if not isinstance(fm.get(key), list):
                fm[key] = []
            fm[key].append(re.sub(r"^\s*-\s+", "", line).strip().strip("\"'"))
    return fm, text[end + 4:]


def _table(lines: list[str]) -> list[dict[str, str]]:
    rows = [l.strip() for l in lines if l.strip().startswith("|")]
    if len(rows) < 2:
        return []
    cells = lambda r: [c.strip() for c in r.strip("|").split("|")]
    head = [h.lower().replace(" ", "-") for h in cells(rows[0])]
    out = []
    for r in rows[1:]:
        if re.fullmatch(r"[|\s:-]+", r):
            continue
        out.append(dict(zip(head, cells(r))))
    return out


def _items(rows: list[dict[str, str]]) -> list[Item]:
    items = []
    for r in rows:
        if not r.get("id"):
            continue
        deps = [d.strip() for d in re.split(r"[,\s]+", r.get("depends-on", "")) if d.strip() not in ("", "-")]
        items.append(Item(
            id=r["id"].strip("`"), status=r.get("status", "").strip("`* "),
            unit=r.get("unit") or r.get("repo", ""), tier=r.get("tier", ""),
            title=r.get("title") or r.get("item", ""), depends_on=deps,
        ))
    done = {i.id for i in items if i.status.lower() in DONE}
    for i in items:
        i.ready = i.status.lower() in TODO and all(d in done for d in i.depends_on)
    return items


def section(text: str, title: str) -> str:
    """The text under `## <title>` up to the next `## ` heading, trimmed."""
    out, inside = [], False
    for line in text.splitlines():
        if line.startswith("## "):
            inside = line[3:].strip().lower() == title.lower()
            continue
        if inside:
            out.append(line)
    return "\n".join(out).strip()


def read_notes(folder: Path | None) -> list[tuple[Path, str]]:
    """Every note of a folder with its text, by name; none without the folder. A command takes them from `Config.notes`,
    which reads them once."""
    out = []
    for p in sorted(folder.glob("*.md")) if folder else []:
        try:
            out.append((p, p.read_text()))
        except OSError:
            continue
    return out


def parse(path: Path, text: str) -> Plan:
    fm, body = _frontmatter(text)
    title = next((l[2:].strip() for l in body.splitlines() if l.startswith("# ")), path.stem)
    repos = fm.get("repos") or ([fm["repo"]] if fm.get("repo") else [])
    plan = Plan(
        slug=path.stem, path=str(path), title=title, status=str(fm.get("status", "")),
        repos=repos if isinstance(repos, list) else [repos], updated=str(fm.get("updated", "")),
        status_text=section(body, "Status"),
    )
    for key, attr in (("control", "control"), ("handoffs", "handoffs")):
        if isinstance(fm.get(key), str) and fm[key]:
            setattr(plan, attr, Path(os.path.expandvars(fm[key])).expanduser())
    if isinstance(fm.get("short-name"), str):
        plan.short_name = fm["short-name"]
    current: Section | None = None
    in_items = in_log = False
    item_lines: list[str] = []
    for line in body.splitlines():
        if line.startswith("## "):
            in_items = line[3:].strip().lower() == "items"
            in_log = line[3:].strip().lower() == "log"
            m = _SECTION.match(line)
            current = Section(m.group(1), m.group(2).strip()) if m else None
            if current:
                current.done = bool(re.search(r"\bDONE\b|\bCOMPLETE\b", current.title))
                plan.sections.append(current)
            continue
        if in_items:
            item_lines.append(line)
        if in_log and (m := _LOG.match(line)):
            # "- 2026-12-12: active → active (what happened)" -> "what happened"
            text = re.sub(r"^\w[\w-]* → [\w-]+ \((.*)\)$", r"\1", m.group(2).strip())
            plan.log.append({"at": m.group(1), "text": text})
        if current and (b := _BOX.match(line)):
            current.total += 1
            current.ticked += b.group(1) != " "
    plan.items = _items(_table(item_lines))
    return plan


def of_status(notes: list[tuple[Path, str]], statuses: list[str]) -> list[Plan]:
    """The plans among `notes` with one of `statuses` (any, when none is named), the last updated first."""
    out = [plan for path, text in notes if (plan := parse(path, text)).status in statuses or not statuses]
    return sorted(out, key=lambda p: p.updated, reverse=True)


def open_questions(notes: list[tuple[Path, str]], repos: list[str], now: float) -> list[dict]:
    """The open `question` notes among `notes` filed in any of `repos`, oldest first: the intent questions the owner
    answers in one sitting (policy § Findings, 2026-12-20). Each: slug, title, repo, created (as written) and
    age_days (None when `created` is not a date)."""
    today = date.fromtimestamp(now)
    out = []
    for p, text in notes:
        fm, body = _frontmatter(text)
        if fm.get("type") != "question" or fm.get("status") != "open" or fm.get("repo") not in repos:
            continue
        created = fm.get("created") if isinstance(fm.get("created"), str) else ""
        try:
            age = (today - date.fromisoformat(created)).days
        except ValueError:
            age = None
        title = next((l[2:].strip() for l in body.splitlines() if l.startswith("# ")), p.stem)
        out.append({"slug": p.stem, "title": title, "repo": fm["repo"], "created": created, "age_days": age})
    return sorted(out, key=lambda q: (q["created"], q["slug"]))


class PlanError(Exception):
    pass


# ---------------------------------------------------------------- the control fields (design D2, D4)

CONTROL_FIELDS = ("control", "short-name", "handoffs")
SHORT_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
CONTROL_LAYOUT = {"STATE.md": "file", "DECISIONS.md": "file", "status": "folder", "briefs": "folder",
                  "allowed": "folder"}
"""What a plan's control folder holds (D4): what control and the commands read and write. `archive/` is
optional: earlier files kept for history."""


def _folder(value) -> Path:
    return Path(os.path.expandvars(value)).expanduser()


def layout_problems(control: Path) -> list[str]:
    """What the control folder lacks of CONTROL_LAYOUT."""
    out = []
    for name, kind in CONTROL_LAYOUT.items():
        p = control / name
        if not (p.is_file() if kind == "file" else p.is_dir()):
            out.append(f"{name}{'/' if kind == 'folder' else ''}")
    return [f"control folder {control} lacks {', '.join(out)} (the layout: "
            f"{', '.join(n + ('/' if k == 'folder' else '') for n, k in CONTROL_LAYOUT.items())})"] if out else []


def control_problems(fm: dict, others: list[tuple[str, dict]], partial: bool = False) -> list[str]:
    """Problems with a note's control fields; [] when it carries none.

    `fm` is the note's frontmatter, `others` (slug, frontmatter) of every other plan note. The rules: the
    fields are scalars and only on plans; all three or none (not checked with `partial`, for `note set`,
    which sets one at a time); `short-name` is lowercase letters, digits and dashes; `control` and
    `handoffs` are existing folders, `control` holding the layout; `short-name` and `control` are unique
    among plans. Used by `factory check` and the note CLI (`note set`, `note lint`, `note new plan`)."""
    given = {f: fm[f] for f in CONTROL_FIELDS if fm.get(f) not in (None, "")}
    if not given:
        return []
    out = []
    if fm.get("type", "plan") != "plan":
        return [f"{', '.join(given)}: only plans name a control folder (type={fm.get('type')!r})"]
    missing = [f for f in CONTROL_FIELDS if f not in given]
    if missing and not partial:
        out.append(f"has {', '.join(given)} but lacks {', '.join(missing)} (all three or none)")
    for f, v in given.items():
        if not isinstance(v, str):
            out.append(f"{f} must be one text value, not {v!r}")
    short = given.get("short-name")
    if isinstance(short, str) and not SHORT_NAME.fullmatch(short):
        out.append(f"short-name {short!r} must be lowercase letters, digits and dashes")
    for f in ("control", "handoffs"):
        v = given.get(f)
        if isinstance(v, str):
            if not _folder(v).is_dir():
                out.append(f"{f} {v} is not an existing folder")
            elif f == "control":
                out += layout_problems(_folder(v))
    control = given.get("control")
    for slug, other in others:
        if isinstance(short, str) and other.get("short-name") == short:
            out.append(f"short-name {short!r} is also plan {slug}'s")
        oc = other.get("control")
        if isinstance(control, str) and isinstance(oc, str) and _folder(oc).resolve() == _folder(control).resolve():
            out.append(f"control {control} is also plan {slug}'s")
    return out


def control_check(notes: list[tuple[Path, str]]) -> list[str]:
    """Every plan note's control-field problems, for `factory check` (any status: a closed plan keeps its
    folder as its archive, and its short name stays taken)."""
    found = [(path.stem, _frontmatter(text)[0]) for path, text in notes]
    return [f"plan {slug}: {problem}" for slug, fm in found
            for problem in control_problems(fm, [(s, o) for s, o in found if s != slug])]


def resolve(found: list[Plan], name: str | None) -> Plan:
    """One of the controlled plans `found` by short name, slug or unique slug prefix; with no name, the only one.

    A controlled plan must carry all three fields: a command that reads one cannot guess the others."""
    if name is None:
        if len(found) != 1:
            names = ", ".join(p.short_name or p.slug for p in found) or "none"
            raise PlanError(f"--plan is needed: {len(found)} plans are controlled ({names})")
        plan = found[0]
    else:
        exact = [p for p in found if name in (p.short_name, p.slug)]
        match = exact or [p for p in found if p.slug.startswith(name)]
        if len(match) != 1:
            raise PlanError(f"no single controlled plan matches {name!r}" + (f" ({len(match)} do)" if match else ""))
        plan = match[0]
    missing = [f for f, v in (("short-name", plan.short_name), ("handoffs", plan.handoffs)) if not v]
    if missing:
        raise PlanError(f"plan {plan.slug} has control but lacks {', '.join(missing)} (all three fields or none)")
    return plan


ITEM_STATUSES = ("todo", "doing", "done")
_CELL_SPLIT = re.compile(r"(?<!\\)\|")


def set_item_statuses(text: str, changes: dict[str, str]) -> str:
    """The plan note's text with each item's status cell in `## Items` set; nothing else changes.

    Every id must be in the table exactly once and every status one of ITEM_STATUSES, or PlanError
    with nothing changed."""
    bad = [s for s in changes.values() if s not in ITEM_STATUSES]
    if bad:
        raise PlanError(f"status {bad[0]!r} is not one of {', '.join(ITEM_STATUSES)}")
    lines = text.split("\n")
    in_items, head, rows = False, None, {}
    for n, line in enumerate(lines):
        if line.startswith("## "):
            in_items = line[3:].strip().lower() == "items"
            continue
        if not in_items or not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in _CELL_SPLIT.split(line.strip().strip("|"))]
        if head is None:
            head = [c.lower() for c in cells]
            continue
        if re.fullmatch(r"[|\s:-]+", line.strip()):
            continue
        row = dict(zip(head, cells))
        rows.setdefault(row.get("id", "").strip("`"), []).append(n)
    if head is None or "id" not in head or "status" not in head:
        raise PlanError("the plan has no ## Items table with id and status columns")
    col = head.index("status")
    for item_id, status in changes.items():
        found = rows.get(item_id, [])
        if len(found) != 1:
            raise PlanError(f"item {item_id!r} is in the Items table {len(found)} times, not once")
    for item_id, status in changes.items():
        n = rows[item_id][0]
        line = lines[n]
        # cell `col` sits between the col-th and (col+1)-th pipe: every row starts with one (only such
        # lines are rows), and a row without its closing pipe ends at its last character
        bars = [m.start() for m in _CELL_SPLIT.finditer(line)]
        if not line.rstrip().endswith("|"):
            bars.append(len(line.rstrip()))
        if col + 1 >= len(bars):
            raise PlanError(f"item {item_id!r}: its row has no status cell")
        start, end = bars[col] + 1, bars[col + 1]
        old = line[start:end]
        pad_l = old[: len(old) - len(old.lstrip())] or " "
        pad_r = old[len(old.rstrip()):] or (" " if end < len(line.rstrip()) else "")
        lines[n] = line[:start] + pad_l + status + pad_r + line[end:]
    return "\n".join(lines)
