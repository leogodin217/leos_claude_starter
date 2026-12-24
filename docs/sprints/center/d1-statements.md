# D1: work that changes data says beforehand what will change, and the old copy is kept

Plan center, item D1. Nothing here is live before item K5. Code: `tools/factory/statements.py` (the form),
`copies.py` (the old copies), and small parts of `entries.py`, `goldens.py`, `landing.py`, `config.py`, `briefs.py`.
D2 builds the script that compares; the kit never opens a dataset.

## 1. The statement

A promise entry (K3) gains one field, **`data`**. The promise says it in the owner's words; `data` says the same so that
a script can hold it against the result. Each part carries `what`, a plain sentence the owner reads, beside the names a
script needs.

| Field | Holds |
|---|---|
| `sets` | The datasets: `{"name", "old"}`. `old` is the path of the copy that readers have today; storing the entry keeps a copy and puts its id here. No `old`: the dataset is new |
| `changes` | What may differ (below). Empty: nothing changes |
| `numbers` | How a number should move: `{"what", "measure", "expect", "before"?}`. `measure` is one `select` that gives one number, asked of the old and the new copy |
| `rest` | Everything not named in `changes`: `same`, or `moves` with a `because` |
| `same` | Only with `rest: moves`: what must not move all the same, `{"what", "table", "columns"?, "where"?}` |

A change: `{"what", "table", "how"?, "columns"?, "where"?, "rows"?, "set"?}`.

- `table` and `columns` are the names in the copy; `*` stands for any part of a name.
- `how`: `values` (the default: the rows stay, these columns' values change), `new`, `gone` (these columns come or go;
  without `columns`, rows, or the whole table), `anything`.
- `where`: which rows, as an SQL condition on that table. A changed row is covered when it holds in the old or the new.
- `rows`: how many rows change, come or go, as an expectation.
- `set`: only this dataset, when there are several. A number needs it then.

An expectation is one of:

| Form | Met when the new number |
|---|---|
| `{"is": 0}` | is exactly that |
| `{"about": 1080}` | is within 15 % of it, or within `within_pct` |
| `{"at_least": 1.5}`, `{"at_most": 5}`, or both | is not below, not above |
| `{"moves": "up"}`, `"down"`, `"same"` | is above, below or equal to the old one. Not for `rows` |

The kit writes `how` and `within_pct` out when it stores a statement, so a script needs no defaults.

**What is refused**, beside a missing or misspelt field: `rest: moves`, or a change `anything`, in a statement without a
number, and so is every column or row of table `*`. "Every table moves" is what the shipping sprint's allowed-moves file said, and a script had nothing to check.

### Tried on real promises

The statements are in `d1-examples/`, written from what each session had predicted. A throwaway script held each against
the real copies (read only, 0.1 to 1.6 s each):

| Promise | Statement | Result |
|---|---|---|
| A price fits its product (`prices.json`) | three columns, `rest: same` | Every number met, and nothing unstated in 29 tables |
| Every user has an own address (`emails.json`), landed with "a cancelled company works to the end of its month" (`month-end.json`) | one column; new rows and states | **The surprise is found:** first names, last names and the address convention of about 10,100 users, stated by neither |
| Obstetric patients are women (`obstetrics.json`) | `rest: moves`, five numbers | 0 men, 1,083 patients. **The surprise is found:** lung patients wait 15 and 20 days where 32 and 37 were stated |
| Black Friday stands out (`black-friday.json`) | new rows and columns, three numbers | **The surprise is found:** 23, 49 and 52 orders where 19, 26 and 36 were stated |

**Where the form does not fit:**

- **A new column with odd values.** "Orders have a value" would have passed with pasta at $129.99: a statement cannot
  name what nobody thought of. That needs a reader of the new data.
- **Answers that change under a stated column.** "Every invented value is drawn again" covers the industry column, and
  the most loyal industry became the least loyal. Only questions asked of both copies show it (the trial's check 2).
- **A world that is run again.** One new patient moves every chance event after it. Then `rest` moves, the list of
  differences says little, and the numbers do the work.
- **"Clearly weaker".** The Cascade field team fell from 26.6 to 18.2 in a hundred and stayed inside its band. A band
  finds it only when it is set at what a learner notices.
- **Running numbers.** One row more renumbers every later one. That is the format's doing, not the work's: the
  comparison has to know such columns. No author would state them.

### One thing that grows

The statement is part of the promise entry, not a second record. It is the same promise, it is settled by the same
landing, and it is taken back with it. So `add`, `set`, `withdraw`, `list` and the landing work as they are.

**Before the work, and then fixed.** `data` can be given and changed only while the promise is undone (`not_decided`,
`not_done`) and names no pull request. A change keeps the old statement and its time in `changes`. `entry list --json`
gives `stated`, when the statement took its present form, to hold against the time the new data was made. A statement
never waits for a landing: `data` is given first, and the landing named afterwards. A changed statement that names the
path again means the copy taken then, not what is at the path today.

**When control writes it:** when it accepts the plan, or at the latest the report that comes before the data is made
(`EDITS READY`). The session writes it, because it knows the tables; `factory entry check FILE` tells it whether the
form is right, and stores nothing. At acceptance control adds the landing to the promise as before. The state stays
`not_done` until somebody has compared.

### Beside the allowed moves

| | Allowed-moves file | Statement |
|---|---|---|
| Asks | Did this branch move a recorded fingerprint it should not? | Did the data change as promised? |
| Holds | Files and keys of one repo's branch | Tables, columns, rows and numbers of a dataset |
| Judged | By the kit, at the landing, from git | By the comparison, on the rows, between two copies |

They stay apart. A fingerprint cannot say how a price moved, and a statement does not know a fixture world.

## 2. The old copy

**What: the whole copy that readers get**, not the run it was made from and not only the named tables.

| On disk, 2026-12-23 | Size |
|---|---|
| Published copy of a dataset: smallest, median, largest | 1.3 MB, about 40 MB, 159 MB |
| All ten published copies | 455 MB |
| The same ten with their runs | 7.6 GB |
| Free on the disk | 624 GB |

- Only the named tables: lost. What was not named is where the surprises are, and the kit would have to open the data.
- A pointer to a copy that exists: lost. Two of the four older copies were deleted that day, three datasets were moved
  aside inside a third within hours, and the nightly keeps fingerprints, not rows, and its exports (11.5 GB) two nights.
- Hard links: lost. A program that writes the original in place would change the copy too.

**When and by whom:** the kit takes it while it stores the promise, so it cannot be forgotten and is what the
predictions were made on. **Where:** `<state_dir>/copies/<dataset>-<fingerprint>/`, read only, with a record beside it
(`.json`: from where, when, every file's fingerprint). The same content is kept once, whoever asks. Each copied file is
held against its original; an original that changes or gets a file meanwhile, or a disk that would keep under 10 GB free, is refused.

**When it may go:** when every promise that holds it is withdrawn, or is settled (not undone, and nothing that sticks out
waits for the owner's word) **and told by a stored brief** whose period reaches the promise's last change. A brief's
promise names its entry for that: a new optional field, `entry`. `factory copy list` says what each copy waits for;
`factory copy remove ID` removes one that may go and refuses otherwise. Nothing is removed by itself. The record stays. A copy or a removal that dies half way is never taken for a whole copy.

## 3. A landing that changes data

**How the kit knows: the project says which recorded fingerprints are those of published data.** A golden entry of a
repo may say `data = true`; each file it matches is one dataset, named by the file's name without its ending:

```toml
[[repos.goldens]]
glob = "tests/goldens/published/*.json"
format = "json"
data = true
```

When the branch moves such a file, `land` asks that a promise with a statement for that dataset names the landing, and
that every such statement is from before the first commit that moved the file. Otherwise it refuses, and says what to
write. (One late statement beside an early one would excuse whatever was found meanwhile.) Once a landing has begun, none
of its statements changes.
`--override` covers it: a statement written after the result is no statement, so the honest way out is a reason, which
goes into DECISIONS. `check-goldens` names the datasets that moved, so it shows before acceptance.

A change of descriptions only moves the file too, and needs a statement (`changes: []`, `rest: same`). That is on
purpose: the edit that renamed 16,664 people was a change of descriptions only.

**What the kit cannot know, and does not guess:** a repo that keeps no such file. The exports of published data are
checked by the nightly, not by a file in their repo; there control asks for the statement in the brief.

## 4. Commands

| Command | Does |
|---|---|
| `entry check [FILE] [--plan P]` | Every fault `entry add` would name; stores nothing, copies nothing |
| `entry add`, `entry set` | As before; with `data`, keep the old copies |
| `copy list [--json]` | Each kept copy: size, from where, who holds it, what it waits for |
| `copy remove ID [--json]` | Removes a copy that may go |

`copy list --json`: `[{"id", "name", "path", "from", "taken", "bytes", "files": {name: sha256}, "missing", "free",
"held_by": [{"entry", "waits_for"}]}]`; `waits_for` is null when that promise no longer needs it.

## 5. Which repo should own the comparison

**Forge.** It reads the format every day, has the database library and follows each version of the format; the comparison
needs exactly that knowledge (what a record's key is, that history repeats a column, which columns are running numbers).
- The kit: lost. It knows no data and has no libraries.
- The ecosystem repo: lost. It has no code environment and would need a second reader of the format.
- Composite: lost, narrowly. It makes the data and fingerprints it, but whoever made a change should not also be the
  one who says it did what it promised, and the data readers get is forge's subject.

## Decisions

1. **The statement is a field of the promise.** Lost: a file of its own that the promise points at (two things to keep
   in step, and the landing, withdrawal and history built twice); growing the allowed-moves file (one branch of one
   repo, and digests). Would change it: a statement that several promises share.
2. **Names as they are in the copy, a plain sentence beside each.** Lost: plain names that a script translates (a second
   dictionary that goes stale).
3. **`measure` is SQL.** Lost: a small language of our own for shares and medians. Every real prediction was a query.
4. **`about` is within 15 %.** It is what the owner's policy counts as met. Lost: asking for it each time (nobody
   predicted a tolerance).
5. **Fixed once the promise is no longer undone.** Lost: correcting it afterwards with a trace. A wrong measure is told
   in the promise's note.
6. **The whole published copy, taken by storing the promise.** Lost: above.
7. **The brief names the entry.** Lost: matching by pull request (one landing had four promises, and one told would free
   the copies of all).
8. **No way around `copy remove`'s refusal.** Withdraw the promise or write the brief. Would change it: a full disk.
9. **`data = true` on goldens.** Lost: reading paths or the session's text (guessing); a flag at `launch` (a session that
   finds it must change data has no flag); every golden (fixture worlds are nobody's data).
10. **`land` compares times.** Lost: only noting a late statement. Would change it: rebases that keep old times
    (`git commit --amend` does, so a statement made between the two is refused, and needs the override).
