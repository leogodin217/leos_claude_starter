# K9: entries hold what a brief needs

Plan center, the change of the entry format that H6's trial asked for (h6-briefs-on-request.md, § The trial). Session center-k9,
2026-12-24. Nothing here is live before item K5. Code: `entries.py` (§ the road), `briefs.py`, `questions.py`, `writer.py`, `writer.md`,
`orient.py`. How to use it: `docs/factory.md`.

## 1. The road: entries of the kind `step`

```json
{"kind": "step", "what": "The till gets its new drawer", "state": "now", "session": "till-d", "sources": ["report:till-c"]}
```

`state`: `now`, `next`, `later`, `yours`, `done`. `ask`: the question the step waits for. It changes, waits for a landing, is corrected and
withdrawn as a problem is. Open until `done`.

**Who says what about work under way:**

| Fact | Who knows it | Control writes |
|---|---|---|
| Which sessions run, of which plan, on which branch | the kit (`launch`'s record, tmux, heartbeats) | nothing |
| What a session does now, what it waits for | the session (its status file) | nothing |
| Which session went on with another's work | the kit (a relaunch keeps the branch) | nothing |
| Which step a session works on, and what the step is for the owner | control | `session` and `what` on the step |

**In a brief** the kit puts the road in, and these with it:

| Field | From |
|---|---|
| `road[]`: `id`, `entry` (both the entry's id), `plan`, `what`, `state` | the step |
| `road[].session` | the session that works on it now, a relaunched one under its new name; absent when none runs |
| `road[].decision` | the brief's decision that asks the step's `ask` |
| `problems[].road` | the step its entry says it blocks, while that is ahead |
| `decisions[].road`, `options[].road` | the question's own, without steps that were reached since |

The page draws all of these already (`format-requests.md`, 5), but for `plan`.

`working_now` is the writer's: the status files are in the sessions' words, and it says them in the owner's. Each session is told once. One whose
status file says `phase: done` is at no work.

A step that is done is told once, by the `done` or `also_landed` item that tells its result.

## 2. How large a question is

`decides`: how many things one answer settles that the owner could want to answer differently. `whole_list`: where all of them are listed. `touches`: what
else changes with it. The kit refuses:

- a small question without `decides`, and one that `decides` more than one;
- a large one without `touches`, and one that `decides` more than one without `whole_list`.

A brief's check refuses the same, but for a missing field: questions from before stay right. A brief's text says "It settles 26 things at once;
the whole list: …" beside the question, not after the reasons.

## 3. What stays wrong after a repair

`left` on a problem, in any state. The writer must tell it where the entry has it, and may not where it has none. **A handled problem with
something left is not open:** it is told in the brief that tells the repair, and leaves when that is read.

## Decisions

1. **A step is an entry.** Lost: a road file of its own for each plan (a second store, check and history); the plan note's Items (sessions' words and
   codes, a table of thirty rows, and every edit of it would change what the owner reads).
2. **The kit puts the road in, the writer does not.** Lost: the writer copying it under a check, as it did with the last brief's road (nothing in it is
   the writer's to decide, and every slip costs a round of corrections).
3. **The last brief's road is not carried on.** Lost: carrying it on until a step is written (it was a day old in the trial, and nobody would notice that no
   step is ever written). Without steps the brief says so under `missing`, and `orient` says it at each start.
4. **The order is a list beside the entries (`entries/.road`), and `--after` changes it.** Lost: a number on each step (one put between moves all
   that follow, or the numbers become fractions); `after` as a field (two steps after the same one, a circle, an anchor that was withdrawn). A move is
   not kept in `changes`: no fact changed.
5. **`session` on the step.** Lost: `factory launch --step` (a step whose session was launched without it could not be put right, and a second place holds
   what control knows); a list of names (the page takes one; a second session is told under "working now" anyway). Would change it: steps
   that two sessions share often.
6. **Work beside the road is not an entry.** Its session says itself what it does. Lost: a step off the road (one more thing to write at every launch).
7. **`decides` is asked of every small question, and more than one is refused.** The kit cannot count the changes in a sentence; it can make control say the
   number. Lost: looking for numbers in the text ("eleven tables become one" is one thing; "all of them" is many and has none); a warning
   (the one who writes 26 as one yes does not see it as a mistake, so would not heed it); leaving it optional (then it is missing exactly where it matters).
8. **What counts is what could be answered differently,** not files or rows. One rule for four tables is one thing; 26 renames with a reason each are 26.
9. **`touches` is needed in a large question.** Lost: optional (H6's question knew that the boards read the columns; nobody had asked it to say so). "Nothing else." is a
   right answer.
10. **A handled problem with something left is not open.** Lost: open until `left` is taken away (exports made before a repair stay wrong for ever, so it would be
   told in every brief and "I've read this" would clear nothing); a word of the owner on it, as on `beyond` (a question should ask for that). The line: what somebody
   will still do keeps the problem from being handled; what nobody will do is `left`.
11. **A landing needs more than a step that stays ahead.** Lost: any kind counts, as before (the brief would know that landing by its title only).
12. **Several plans: one road after the other, each with its `plan`,** the plan whose road is oldest first. Lost: one mixed road (it would say that one plan's steps
   wait for the other's).

Escalations: none.
