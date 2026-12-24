# H6, the kit's half: a brief when the owner asks, and what the owner has read

Plan center, item H6, standard tier. Session center-h6, 2026-12-24. Nothing here is live before item K5. Code:
`tools/factory/writer.py` (the job, the records it is given, what it is held to), `writer.md` (the fixed instruction), and
small parts of `briefs.py`, `entries.py`, `orient.py`, `cli.py`.

## What the owner gets

- A click starts a fresh Claude Code session that turns the records into a brief. The page can always say where it stands.
- "I've read this" clears finished work and handled problems. What is open stays, and what landed meanwhile comes next time.

## 1. Asking for one

| Command | Does |
|---|---|
| `factory brief write [--json]` | Starts the writer and answers at once. One at a time: when one is at work, it says so and starts nothing |
| `factory brief status [--json]` | Where the last one stands |

Neither takes anything else, so nothing a page sends can reach the writer. `write` is refused inside a Claude session: it is
the owner's own click (the terms, and K2's rule for the owner's answers).

```json
{"state": "ready", "asked_at": "2030-01-02T07:30:00+01:00", "ended_at": "2030-01-02T07:33:10+01:00",
 "brief": "2030-01-02T0733", "why": null, "started": false}
```

| `state` | When |
|---|---|
| `none` | Nobody asked yet |
| `asked` | The kit gathers the records |
| `writing` | Claude Code is at work |
| `ready` | Stored; `brief` is its name |
| `failed` | `why` says so in a sentence for the owner |

The keys are always there. `started` is in `write`'s answer only. `status` exits 0 for a failed one too: the question was
answered.

**Never "writing" for ever.** The state is worked out at reading, not believed:

| Case | Told as failed by |
|---|---|
| The kit's process died (kill, reboot, the host's service stopped) | whoever reads: its pid and start time are gone. Looked at first, so a shutdown is not told as too slow when the owner looks later |
| Claude Code hangs or is slow | a limit of 15 minutes, and 2 minutes for its first sign of life; past the limit a reader says failed even if the kit's process is stuck |
| Not logged in, limit reached, no network | Claude Code's own words |
| The trust question | cannot come: `-p` never asks. If a later version does, there is no sign of life |
| The brief still has faults after three corrections | the faults |

The next click then starts afresh, and stops what is left of the old one. Claude Code dies with the kit's process.

## 2. The writer

**It gets no tools at all.** The kit gathers the records, hands them over as one message, takes the brief from its reply,
checks it and stores it. So "decides nothing, answers nothing, changes nothing" is not a request:

- `claude -p --restricted --tools "" --strict-mcp-config --no-session-persistence`, in an empty folder, with an environment
  that holds a home and a path. No settings, hooks, servers, skills. It cannot read a file, run a command or reach the network.
- Claude Code lists its tools as it starts. If there is one, the kit stops it.
- The model is the one `[launch] command` names. No other permission of that command is passed on.
- What it writes goes through `brief check` and the checks below; the kit alone sets who wrote it, when, and the period.

**What it is given** (`<state_dir>/writer/records.json`, kept until the next one):

| Part | Holds |
|---|---|
| `period` | from where what was read ends (§3) to now |
| `questions` | every full question that is not ruled, withdrawn or replaced, with its state and answer |
| `entries` | what became true or changed in the period, and what is open whatever its age; a promise with its statement in words |
| `landings` | each merge of the period, its title, and the entries that name it. The kit fetches the told repos first |
| `road` | the steps ahead, in order, with who works on each now |
| `last_brief` | of the newest stored one: its open matters that no entry or question carries |
| `sessions` | who runs now, what its status file says, and its steps. One that says nothing and is on no step is left out |
| `words` | the words of the records it may not use |

**What it is held to**, beside `brief check`. Each fault goes back to the same session, at most three times:

1. every entry is named once by what tells it (`entry`; one that tells several names a list), and every question by one decision;
2. a problem has its entry's state; a promise its entry's state, proof and rows;
3. a number that is in no text of the records is refused;
4. open matters of the last brief stay under their id, as they were, or the record that settles them is named;
5. every session at work is told once (one that says nothing is not given), and what a repair leaves wrong (`left`) is told where its entry says so.

The kit puts each question into its decision, word for word. The writer adds a name, a letter and facts to it. **The kit also puts the
road in,** from the steps (k9-steps-and-size.md); what the writer says about it is not used.

**What is not in the records** goes into a new optional part of a brief, `missing`: plain sentences, told at the end of the
text.

A landing whose merge is on main but not yet in its entries (`land` is between two steps, or runs after a merge by hand) is told
as landed: its entries are given as they will be. Otherwise it would be in no brief: its entry is dated by the merge, before the
next period. The merge names the branch, and the branch the session.

**Checked when written, not again when copied:** a word or a repo that leaves or joins the configuration later must not make every
later brief impossible. So the texts of a brief that are those of its question or entry are not judged for words again.

## 3. "I've read this"

| Command | Does |
|---|---|
| `factory brief read NAME [--undo] [--json]` | Records that the owner read it, or takes that back. Refused inside a Claude session |
| `factory entry list --unread [--json]` | What no read brief covers, and what is open. `since` says from when |
| `factory brief list --json` | gains `read_at`, null when unread |

`<state_dir>/reads/<name>.json` keeps every click. Nothing else changes: an entry leaves the page because it became true
before the point up to which everything was read, and is not open.

**That point** starts at the first stored brief's beginning and moves to the end of each read brief that reaches back to
it. So a brief left unread, or taken back, is told again, and so is a gap between two briefs. Its end is `covers.to`, not
the click.

## 4. Old copies

`orient`, and so `wake`, names each copy that may go, with `factory copy remove <id>`: for the plan whose promises held it,
or for every plan when no promise does. Nothing is removed by itself.

## Decisions

1. **No tools, instead of few.** Lost: Read and the kit's commands (it could open anything the owner can, and each
   permission is one more thing to get right); a sandbox like the nightly review's (needed only because that one runs
   code). Would change it: briefs that need what no record holds. Then the entry should hold it.
2. **`claude -p`, not a session in tmux.** Lost: a terminal session (it stops at the trust question, needs its screen
   read, and leaves a session behind that someone must close).
3. **The kit writes the period, the time and the writer's name.** Lost: the writer copying them (they decide what is told
   next time).
4. **Corrections in the same session.** Lost: a fresh try (pays for the records again and loses what was right).
5. **`brief write` and `brief read` are refused inside a Claude session.** Lost: recording who ran it, as `answer` does:
   nobody would read that, and finished work would leave the page unseen.
6. **An unsettled question is told although the owner has answered it,** until control has ruled. Lost: only open ones (what
   was decided and not yet done would be nowhere). The page shows its state beside it.
7. **Read up to an unbroken point.** Lost: the newest end of any read brief (one left unread would vanish).
8. **Short questions are left out.** They are how sessions ask control, in the records' words.
9. **`entry` on every part of a brief,** optional there and demanded of the writer. Lost: judging by sources (one landing has
   several entries); a separate list of what was told where (a second truth).
10. **The kit copies the questions, not the writer** (from the review: only the question, the labels and the recommendation were
    compared, so an option's result could be changed unseen). Lost: comparing every field (a round of corrections for each quote mark).
11. **A record taken back while the brief is written ends the run.** Lost: patching what was given (two minutes, seldom; the next click works).
12. **What else moved is told in the writer's words, the owner's word on it too;** only whether there is one is checked. Lost: word
    for word ("Let's accept it" says nothing without who said it and when).
13. **The kit fetches.** Lost: main as it was last seen here (a landing not fetched yet would fall between two periods).

Escalations: none.

## The trial

Practice state: `~/.local/state/factory/center-practice-brief/` (README there; `./show <run>` prints a run's brief). The day of the
brief of 2026-12-23 06:45 was written again as 54 entries and 8 questions by an agent that had the raw records and the control
skill, and not that brief. The second real brief (07:38) followed, after the first was marked as read. Two fresh readers
compared, one after run 1 and one after runs 3 and 4.

| | By hand | Run 1 | Runs 3 and 4 | Runs 5 and 6 |
|---|---|---|---|---|
| The day: words, time | 1,325 | 3,974, 2 min 18 s | 3,374, 2 min 53 s | 3,372, 2 min 15 s |
| The next fifty minutes | 665 | | 1,045, 1 min 14 s | 1,039, 56 s |

- **Invented:** nothing in about 230 sentences and rows checked in runs 3 and 4. All six passed the checks, five of them at once.
- **Better than by hand:** retail's prices, the new names of all users, growing hospital waits, what Composite answered on prices.
- **Wrong:** a recommendation the owner later decided against, a road a day old, "prices now fit" while the data was still being made again. The first two came
  from the records; the third is mended in the instruction.
- **First instruction:** everything passed through at full length. It now sorts: an item for what changes what the owner decides or people get, a few
  words for the rest. No length limit (owner's rule).
- **Verdict:** the day's brief would do in place of the hand-written one; the later one "not quite" at run 4. Runs 5 and 6 answer its points and were read by
  their maker only.

**The belief holds:** entries make a brief easy to write. **What the records should hold beside today's.** 1, 2, 4 and 5 are built
(k9-steps-and-size.md, where this day was written once more); 3 is left to the design rounds on the page:

1. **The road and who works on it.** No entry says either; the brief can only carry an old road on. A fourth kind of entry, `step`
   (`what`, `state`, `sources`), changed like a problem. The most worth.
2. **How large a question is:** a field for what else it touches and where the whole list is. 26 renames were asked as one small yes.
3. **A promise that missed its aim and was accepted.** No state says it; it hides in `note` under "kept".
4. **What stays wrong after a repair:** on a problem, `left`: exports made before it, copies not yet delivered.
5. **Guidance, no field:** `before` and `now` are values, not sentences; `word` is a sentence to the owner with the day; the recommendation is
   control's own, or says whose it is.
