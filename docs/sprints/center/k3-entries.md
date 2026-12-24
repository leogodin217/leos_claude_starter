# K3: entries as work gets done, and the brief format in the kit

Plan center, item K3. Nothing here is live before item K5. The page's host calls these commands with `--json` and never
reads the files. Code: `tools/factory/entries.py`, `tools/factory/briefs.py`, the check and the step in `landing.py`.

An **entry** is one short plain-word note control writes when something lands, breaks or is promised, and one for each step of
the road ahead (`step`, added later: k9-steps-and-size.md). A **brief** is written later from the entries. A question is not an
entry: it is an ask (K2).

## An entry

One file, `<state_dir>/entries/<id>.json`. What its writer gives:

| Kind | Must have | May have |
|---|---|---|
| `done` | `title`, `detail` | |
| `problem` | `what`, `cost`, `again`, `state` | `ask`, `left` (what stays wrong after the repair), `road` (the step it blocks) |
| `promise` | `said`, `rows`, `state`, `proof` | `note`, `beyond`, `nothing_else`, `asked`, `weight`, `ask`, `data` (d1-statements.md) |
| `step` | `what`, `state` | `session` (who works on it), `ask` (the question it waits for) |

- Every kind: `kind`, `sources` (at least one), and `plan` when several plans are controlled and no source names a
  session.
- The fields mean what they mean in a brief, and one function judges both, so an entry that was accepted fits a brief.
- Problem states: `needs_you` (needs `ask`, the id of the question that asks), `not_started` (nobody is working on it),
  `in_progress`, `handled`. Promise states: `not_decided`, `not_done`, `kept`, `more_moved`, `answers_changed`. Step states: `now`, `next`,
  `later`, `yours` (the owner's own), `done`.
- `rows`: `{"what", "now", "before"?}`; no `before` while the work is not decided or not done. `beyond`: `{"what",
  "detail", ...}`. `proof`: `compared`, `fingerprint`, `reported`.
- Text is plain: no PR numbers, hashes, item codes or record words, and no "last night", "this morning", "tonight",
  "yesterday", "tomorrow": an entry is read on another day than it is written. "Today" is allowed (it also means "as
  things are").
- An unknown field is refused, so a misspelt one is not lost. So is half a character (a lone surrogate) in any text, here
  and in a brief: it could be stored and never printed.

Sources: `pr:<repo>#<n>` (a repo whose landings a brief tells), `landing:<session>` (below), `ruling:<YYYY-MM-DD
HH:MM>`, `finding:<slug>`, `report:<session>`, `file:<path>`.

What the kit adds:

| Field | Meaning |
|---|---|
| `schema` | `entry/1` |
| `id` | the day and the first words: `20261223-prices-fit-their-products` (`-2` when taken) |
| `plan` | the plan's short name |
| `written` | when it was written |
| `at` | when it last became true: written, changed, or the merge's own time. `--since` filters on it |
| `changes` | `[{"at", "was": {field: old value}}]`, oldest first: nothing a change replaces is lost |
| `on_landing` | a change that waits for a landing, or absent |
| `withdrawn` | `{"at", "reason"}`, or absent |

Times are local with their offset, `2026-12-23T20:35:12-05:00`. A time without an offset is read as local.

## An entry and its landing

The PR number does not exist when control accepts. So the entry's source is **`landing:<session>`**, the name `factory
land` takes. The session must be known to the kit and its work not landed yet, or the entry is refused. When the work goes
on in another session on the same branch (a relaunch), the entry still names the landing.

1. `land` checks, with its other checks and before anything is done, that an entry names the landing. If none does it
   refuses and prints the command to write one. Any kind counts, but not a step that stays ahead: no brief tells
   what landed by it. `--override` does not cover it.
2. Until the merge such an entry is **waiting**: `list` shows it apart. It says what will be true, not what is.
3. After the merge a step `entries` turns `landing:<session>` into `pr:<repo>#<n>` in every entry that has it, and sets
   `at` to the merge commit's time, the time a brief's own check goes by.
4. The check runs only before the first step, so a resumed landing does not ask again. A landing that was already under
   way when this kit arrived finds no entry; the step says so, and how to write one with the PR's number.

`entry set` with a `landing:` source changes nothing yet: the change waits in `on_landing`, and the problem (or step) stays open as
it is until the merge applies it. Control can write everything straight after reading the report. A second such change
adds to the first (one that names two landings waits for both); `{"on_landing": null}` calls it off. A change that does
not wait has the last word on its fields, and is refused when the entry would no longer be right after the landing.

## Commands

`FILE` is a path or `-` (stdin, the default for `add`). With `--json` every answer is JSON on stdout. Exit 0 done, 1
refused, 2 usage or configuration. A refusal with `--json`: `{"ok": false, "problems": ["...", ...]}`.

| Command | Does |
|---|---|
| `entry add [FILE] [--plan P] [--after ID]` | Checks and stores one entry. The same entry twice on one day is one. A step comes last on its plan's road, or straight after the step `--after` names (`start`: first) |
| `entry set ID [--file FILE] [--state S] [--source X]... [--after ID]` | Changes a problem, promise or step, or corrects an entry. `--after` moves a step. A field in FILE replaces the old one (`null` removes it); `--source` adds. The result is checked whole. `ID` may be a unique prefix |
| `entry withdraw ID REASON` | Takes back an entry that should not be there. The file stays |
| `entry list [--since T] [--open] [--kind K] [--plan P]` | The entries, newest first |
| `brief check FILE` | Every fault; or ok, how many landings it tells, and its warnings |
| `brief add FILE` | Checks and warns, then stores `<state_dir>/briefs/<YYYY-MM-DDTHHMM>.json`, named by `written_at`. A name that is taken is refused, unless the brief is the same: a brief is not edited |
| `brief list` | Newest first |
| `brief show [NAME\|FILE]` | The text; with `--json` the brief itself. Default: the newest |

`add` and `set` give `{"ok": true, "entry": {...}}`; `withdraw` too.

`entry list --json`:

```json
{"entries": [{"schema": "entry/1", "id": "20261223-prices-fit-their-products", "kind": "done", "plan": "finish",
              "title": "Prices fit their products", "detail": "In shipping and in retail.",
              "sources": ["pr:composite#223"], "written": "2026-12-23T06:58:00-05:00",
              "at": "2026-12-23T07:20:41-05:00", "changes": [], "open": false}],
 "waiting": [{"...": "the same fields; its landing has not happened"}]}
```

When the question an entry names (`ask`) was replaced, `list` gives in `ask` the one that stands in its place now, the last
if there were several, and the entry's own in `ask_was`. The file does not change.

`open` is worked out at reading: a problem that is not handled; a promise not decided, not done, or with a `beyond`
that has neither the owner's `word` nor a `because`; a step that is not done. Finished work is never open, nor is a handled
problem with something `left`. A step ahead has its `place` on its plan's road, from 1.

`--since T` gives what became true or changed at T or later. `--open` gives what is open, whatever its age. **Together
they add up**: `entry list --since <the read brief's covers.to> --open --json` is what the page shows and what a brief
is written from. `waiting` is not filtered by time.

`brief check --json`: `{"ok": true, "problems": [], "warnings": [], "landings": 26}`. `brief add --json`: `{"ok": true,
"name": "2026-12-23T0738", "warnings": [], "landings": 2}`. A **warning** is what the writer should know and may leave. `brief list --json`: `[{"name", "written_at", "written_by", "covers": {"from",
"to"}, "headline", "counts": {"decisions", "problems", "done", "promises"}}]`.

## The brief's check

Moved from the trial's `brief.py`. The text is no longer the same to the byte: a part with nothing in it leaves no empty
sentence, and `compared` names no session. What is new in the check:

- `not_started` ("Not started", told after "Needs you").
- A brief with a part or field missing gets a named fault instead of a Python error.
- Plain words are asked of every text a page shows, not of eleven fields. Record words of one project come from its
  configuration. Item codes are one capital and a digit (not Q, S or V: Q4, S3, V2 are ordinary words; and B2B passes).
- `covers.from` before `covers.to`, and that not after `written_at`: a brief cannot claim a time it has not seen.
- **A decision with an `ask` says what its registered question says:** the same `question`, `recommended`, options (each `id`
  and `label`, in any order); and what a small one `say`s is what accepting it stores. Otherwise a button would store something the owner did not read.
  The question must be there, registered in full and not withdrawn; for a replaced one the fault names the question that
  took its place. `why_now`, `because`, the options' results and the
  rest may be put in other words: no button says them.
- A decision without an `ask` passes, with a warning that names it: the page has no question to send its answer to. So
  does one whose question takes no answer any more (picked up, or ruled).
- A brief that starts later than the ones written before it end gets a warning with both times: what happened between is
  told in none.
- A promise may name its entry (`entry`), which lets go of the old copy it holds (d1-statements.md); the entry must exist.
- A `pr:` source of a repo the configuration does not know is a fault, as is a `landing:` source: it has not landed.

```toml
[brief]
words = ["nhs", "saas"]        # this project's record words that a brief may not use, plurals too

[[brief.repos]]                # repos whose landings a brief must tell, beside every [[repos]] entry
name = "ecosystem"
path = "~/projects/fabulexa_ecosystem"
main = "main"
```

## Decisions

1. **An entry names its landing by the session.** Lost: the commit (every fix round gives a new one, and the entry
   would be refused though still true); the branch (land takes a session, so control would have to look it up; the
   kit compares branches itself, so a relaunch costs nothing); a
   number filled in by hand afterwards (forgotten). Would change it: a session that lands twice.
2. **An unlanded entry is shown apart, and a change waits.** Lost: showing it at once (the page would say done during
   the CI wait, or for ever if the landing fails); asking control to write after the merge (it knows the most before).
3. **`at` is the merge commit's time.** Lost: the time the step ran: a brief whose period ends between the two would
   have the landing in one period and its entry in the next.
4. **No override.** The override is for checks that cost minutes; an entry costs a sentence.
5. **Repos to tell: all `[[repos]]` plus `[[brief.repos]]`.** Lost: the ecosystem repo in `[[repos]]` (that table says
   how `land` lands, and would need a gate the repo does not have); a full list under `[brief]` (a repo added to one
   and forgotten in the other is dropped silently).
6. **A landing made by hand** (the ecosystem repo) is not stopped by anything. The skill asks for its entry with
   `pr:`, and the brief's check catches a missing one.
7. **The question an entry names must exist and be its plan's** (control, 2026-12-23, once K2 was in), and for
   `needs_you` it must not be ruled, withdrawn or replaced: then nothing asks the owner. Checked when the entry is
   written and when its state, plan or question changes, not at every correction. Lost: at every one (a worker's `ask:`
   line is gone once answered, and the problem could never be marked handled).
8. **One file an entry, changes kept inside.** Lost: one append-only log (every reader would have to replay it).
9. **A brief may still say "last night".** The rule against it is younger than a real brief that must pass.
10. **One list of record words, `words.py`, for briefs, entries and questions** (K2's D9). Lost: questions importing it
   from `briefs.py` (a circle: briefs, state, questions). The short form of `ask` stays free: running sessions use it to
   ask control, in their own words.
11. **`brief show` prints the text**, for a stored brief or a file. Lost: a separate `text` command.
12. **A decision without an `ask` is a warning, not a fault.** Lost: a fault (the briefs from before K2 must still be
   stored, and a brief that can only be read is better than none); silence (its writer would find out from the owner that
   the buttons are missing). Would change it: the first brief written with K2 live that still has one.
13. **A question that is ruled or picked up is a warning too.** Lost: a fault (control may rule while the brief is being
   written, and a decision that is made but not carried out may belong in it). A withdrawn one is a fault: nobody asks it.
14. **An entry follows a replaced question by itself, when it is read.** `ask --replace` says that the new question stands
   where the old one did, so nothing is left to decide. Lost: only telling (the owner's page would lead to a dead
   question until control had changed each entry by hand); writing the new id into the entries (`ask` would need the
   entries' lock beside its own, and an entry would change that nobody changed). A brief's decision does not follow: it
   holds the question's words, and those are others now.
15. **A gap between two briefs is a warning,** from `check` as well as `add`, so its writer reads it while the brief can
   still be changed. Lost: a refusal (the owner may ask for the last day only, after a week away; then no brief at all
   would be the worse answer, and what is still open is told again anyway). Would change it: a gap that nobody meant and
   that was stored in spite of the warning.
