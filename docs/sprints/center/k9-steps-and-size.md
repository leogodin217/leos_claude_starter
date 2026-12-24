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

`working_now` is the writer's: the status files are in the sessions' words, and it says them in the owner's. Each session is told once, but for
one that says nothing of itself and is on no step. One whose status file says `phase: done` is at no work.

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

## The trial's day once more

Practice state `~/.local/state/factory/center-practice-brief/` (README there). A fresh agent that had the raw records of 23 December 06:43 and the new control
skill, and neither code nor the later answers, wrote the road, gave each question its size and corrected what fell short. The writer then wrote the
day (run 7: 2 min 9 s) and the fifty minutes after it (run 9: 47 s; run 8 had a record that the replay script had damaged, and the writer
said so under `missing`). Both were right at the first reply. Another fresh reader compared them with the briefs written by hand, not told which was which:

| | By hand | From entries |
|---|---|---|
| Road, 06:45 | Six short lines; leaves out the speed work that the next step waits for | All the plan's steps, right states, right order; its lines are 20 to 30 words, "right but heavy" |
| Who works now, 06:45 | Names a session that had landed three minutes before; no progress | The two that ran, with their progress |
| The large question | 28, 26 or a marked list; says honestly that waiting costs nothing yet. No path to the list, no breakdown, three more decisions behind "part B" | "It settles 26 things at once", 6, 9 and 11 by kind, the path, what else it touches, "all but the ones you name". Did not say that the recommendation is control's own; "if you wait" sounds more urgent than it is |
| Road and work, 07:39 | Two of three sessions belong to no step; one had just handed over | Every session is at a step, the relaunched one under its new name; "live feeds carry real values (now)" says too much |

"Morning A and later B are better on every point compared": both are the ones from entries. Mended since: a step is a few words (the skill; run 9 has it), and the text names control
where the recommendation is its own. What is left is how control words an entry, not what an entry can hold.

`left` was used in run 9 (prices repaired, the published copies not made again yet) and told rightly in both problems.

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
12. **Several plans: one road after the other, each with its `plan`,** the plan that wrote its first step first. Lost: one mixed road (it would say that one plan's steps
   wait for the other's).

Escalations: none.
