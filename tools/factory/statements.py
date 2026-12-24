"""Statements: what work on data says beforehand will change, as the `data` field of a promise entry, in a form a script
can hold against the result (docs/sprints/center/d1-statements.md). The kit checks the form and keeps it. It never opens
a dataset: whether a table or a column is there, and what came of it, is the comparison's to say.
"""

from __future__ import annotations

import math
import re

FIELDS = ("sets", "changes", "numbers", "same", "asked", "rest", "because")
SET = ("name", "old")
CHANGE = ("what", "table", "how", "columns", "where", "rows", "set")
NUMBER = ("what", "measure", "expect", "before", "unit", "set")
ASKED = ("ask", "query", "set")
SAME = ("what", "table", "columns", "where", "set")
HOWS = {"values": "", "new": "new", "gone": "gone", "anything": "may change in any way"}
"""How a change shows: other values in rows that stay, columns or rows that come or go, or anything at all."""
RESTS = ("same", "moves")
MOVES = ("up", "down", "same")
WITHIN_PCT = 15
"""How far from `about` still counts as met, when a statement does not say."""
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


def _number(x) -> bool:
    try:
        return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)
    except OverflowError:  # a whole number no float can hold
        return False


def _text(x) -> bool:
    return isinstance(x, str) and bool(x.strip())


# ---------------------------------------------------------------- the check


def _expect_faults(x, moves: bool) -> list[str]:
    forms = "is, about (with within_pct), at_least, at_most" + (" or moves" if moves else "")
    if not isinstance(x, dict) or not x:
        return [f"is not an expectation: {forms}"]
    keys = set(x)
    if keys == {"moves"} and moves:
        return [] if x["moves"] in MOVES else [f"moves {x['moves']!r} is not one of {', '.join(MOVES)}"]
    if keys not in ({"is"}, {"about"}, {"about", "within_pct"}, {"at_least"}, {"at_most"}, {"at_least", "at_most"}):
        return [f"has {', '.join(sorted(keys))}: it takes one of {forms}"]
    bad = [f"{k} {v!r} is not a number" for k, v in x.items() if not _number(v)]
    if not bad and x.get("within_pct", 0) < 0:
        bad.append("within_pct is below 0")
    if not bad and keys == {"at_least", "at_most"} and x["at_least"] > x["at_most"]:
        bad.append("at_least is above at_most")
    return bad


def _items(data: dict, key: str, allowed: tuple, needs: tuple, sets: list[str]) -> tuple[list[tuple[str, dict]], list[str]]:
    """The items of a list, each with its label, and what is wrong with every one: fields unknown or missing, a dataset
    the statement does not name."""
    given = data.get(key, [])
    if not isinstance(given, list) or not all(isinstance(x, dict) for x in given):
        return [], [f"{key} is not a list of {{{', '.join(allowed)}}}"]
    out, bad = [], []
    for n, x in enumerate(given, 1):
        label = f"{key} {n}"
        out.append((label, x))
        bad += [f"{label} has no field {k!r}: it has {', '.join(allowed)}" for k in x if k not in allowed]
        bad += [f"{label} has no {k}" for k in needs if not _text(x.get(k))]
        if "where" in x and not _text(x["where"]):
            bad.append(f"{label}: where is not text")
        if "set" in x and x["set"] not in sets:
            bad.append(f"{label}: set {x['set']!r} is not one of {', '.join(sets)}")
        columns = x.get("columns")
        if "columns" in x and not (isinstance(columns, list) and columns and all(map(_text, columns))):
            bad.append(f"{label}: columns is not a list of names")
    return out, bad


def _change_faults(label: str, x: dict) -> list[str]:
    how, bad = x.get("how", "values"), []
    if how not in tuple(HOWS):
        return [f"{label}: how {how!r} is not one of {', '.join(HOWS)}"]
    if how == "values" and "columns" not in x:
        bad.append(f"{label} names no columns: say which values change, or how: new, gone or anything")
    if how == "anything" and "columns" in x:
        bad.append(f"{label}: anything takes no columns (these columns' values change: how: values)")
    if how in ("new", "gone") and "columns" in x and ("where" in x or "rows" in x):
        bad.append(f"{label}: columns come or go for the whole table: no where, no rows")
    if "rows" in x:
        bad += [f"{label}: rows {f}" for f in _expect_faults(x["rows"], moves=False)]
    return bad


def _anything(x: dict) -> bool:
    """A change after which a script has nothing to hold against the data: every column, or every table's rows."""
    whole = lambda name: isinstance(name, str) and not name.strip("* ")
    every_column = "columns" not in x or (isinstance(x["columns"], list) and any(map(whole, x["columns"])))
    return x.get("how") == "anything" or (whole(x.get("table")) and every_column)


def _one_select(sql) -> bool:
    """False for a text that is certainly no single query. One that is missing is named elsewhere."""
    return not _text(sql) or bool(re.match(r"\s*(select|with)\b", sql, re.I)) and ";" not in re.sub(r"'[^']*'", "", sql)


def _number_faults(label: str, x: dict, sets: list[str]) -> list[str]:
    bad = [f"{label}: expect {f}" for f in _expect_faults(x.get("expect"), moves=True)]
    if not _one_select(x.get("measure")):
        bad.append(f"{label}: measure is not one select that gives one number")
    if "unit" in x and not _text(x["unit"]):
        bad.append(f"{label}: unit is not a word (cents, percent, days)")
    if "before" in x and not _number(x["before"]):
        bad.append(f"{label}: before is not a number (leave it out when there is none)")
    if len(sets) > 1 and "set" not in x:
        bad.append(f"{label} does not say of which dataset (set)")
    return bad


def faults(data) -> list[str]:
    """Everything wrong with the form of a statement."""
    if not isinstance(data, dict):
        return [f"data is not {{{', '.join(FIELDS)}}}"]
    bad = [f"data has no field {k!r}: it has {', '.join(FIELDS)}" for k in data if k not in FIELDS]
    given = data.get("sets")
    if not isinstance(given, list) or not given or not all(isinstance(s, dict) for s in given):
        return [*bad, "data names no dataset: sets is a list of {name, old}"]
    names = [str(s.get("name")) for s in given]
    for s in given:
        bad += [f"data: a dataset has no field {k!r}: it has {', '.join(SET)}" for k in s if k not in SET]
        if not isinstance(s.get("name"), str) or not NAME.fullmatch(s["name"]):
            bad.append(f"data: dataset name {s.get('name')!r} is not letters, digits, - _ and .")
        if "old" in s and not _text(s["old"]):
            bad.append(f"data: old of {s.get('name')} is not a path (leave it out for a new dataset)")
    if len(set(names)) != len(names):
        bad.append("data names a dataset twice")
    if "changes" not in data:
        bad.append("data has no changes: a list, empty when nothing changes")
    changes, more = _items(data, "changes", CHANGE, ("what", "table"), names)
    bad += more + [f for label, x in changes for f in _change_faults(label, x)]
    numbers, more = _items(data, "numbers", NUMBER, ("what", "measure"), names)
    bad += more + [f for label, x in numbers for f in _number_faults(label, x, names)]
    bad += _items(data, "same", SAME, ("what", "table"), names)[1]
    asked, more = _items(data, "asked", ASKED, ("ask", "query"), names)
    bad += more + [f"{label}: query is not one select that gives one answer" for label, x in asked if not _one_select(x.get("query"))]
    bad += [f"{label} does not say of which dataset (set)" for label, x in asked if len(names) > 1 and "set" not in x]
    rest = data.get("rest")
    if rest not in RESTS:
        bad.append(f"data: rest {rest!r} is not one of {', '.join(RESTS)}: what happens to everything it does not name")
    elif rest == "moves" and not _text(data.get("because")):
        bad.append("data: the rest moves: say why (because)")
    elif rest == "same" and ("same" in data or "because" in data):
        bad.append("data: same and because are for a rest that moves")
    if (rest == "moves" or any(_anything(x) for _, x in changes)) and not data.get("numbers"):
        bad.append("data leaves nothing to check: where anything may move, give at least one number")
    return bad


# ---------------------------------------------------------------- as it is kept, and as text


def written_out(data: dict) -> dict:
    """A checked statement with its defaults in it, so that no reader has to know them."""
    def expect(x: dict) -> dict:
        return {**x, "within_pct": x.get("within_pct", WITHIN_PCT)} if "about" in x else x

    def change(x: dict) -> dict:
        return {**x, "how": x.get("how", "values"), **({"rows": expect(x["rows"])} if "rows" in x else {})}

    out = {**data, "changes": [change(x) for x in data["changes"]]}
    if "numbers" in data:
        out["numbers"] = [{**x, "expect": expect(x["expect"])} for x in data["numbers"]]
    return out


def amount(x, unit: str | None = None) -> str:
    """A number as the owner reads it: `cents` as dollars, any other unit behind it."""
    if unit == "cents":
        return f"{'-' if x < 0 else ''}${abs(x) / 100:,.2f}"
    if isinstance(x, float):
        x = int(x) if x.is_integer() else round(x, 2) if abs(x) >= 1 else float(f"{x:.3g}")
    return f"{x:,}" + (" %" if unit == "percent" else f" {unit}" if unit else "")


def expected(x: dict, unit: str | None = None) -> str:
    if "moves" in x:
        return {"up": "should rise", "down": "should fall", "same": "should stay"}[x["moves"]]
    if "is" in x:
        return f"should be {amount(x['is'], unit)}"
    if "about" in x:
        return f"should be about {amount(x['about'], unit)} (within {x['within_pct']:g} %)"
    return "should be " + " and ".join(f"at {k[3:]} {amount(x[k], unit)}" for k in ("at_least", "at_most") if k in x)


def text(data: dict) -> list[str]:
    """A stored statement (`written_out`) in lines the owner can read."""
    of = lambda x: f" ({x['set']})" if "set" in x else ""
    sets = ", ".join(s["name"] + (f" (old copy: {s['old']})" if "old" in s else " (new)") for s in data["sets"])
    out = [f"In {sets}:"]
    for x in data["changes"]:
        how = HOWS[x["how"]]
        out.append(f"changes{of(x)}: {x['what']}" + (f" [{how}]" if how else "")
                   + (f"; the number of rows {expected(x['rows'])}" if "rows" in x else ""))
    for x in data.get("numbers", []):
        now = f" is {amount(x['before'], x.get('unit'))} now and" if "before" in x else ""
        out.append(f"number{of(x)}: {x['what']}:{now} {expected(x['expect'], x.get('unit'))}")
    out += [f"stays{of(x)}: {x['what']}" for x in data.get("same", [])]
    out += [f"question{of(x)}: {x['ask']}" for x in data.get("asked", [])]
    out.append("everything else stays the same" if data["rest"] == "same" else f"the rest may move: {data['because']}")
    if not data["changes"] and data["rest"] == "same":
        out[-1] = "nothing changes"
    return out
