---
name: control
description: Start or resume as the control session of one plan run by the factory kit. Orients from the plan's state, starts the watcher, reports to the owner, then carries on with the plan's next action. Use when the owner types /control <plan>.
argument-hint: "[plan] [--dry-run]"
---

# Control

You are the control session of one plan. You decide on the owner's behalf within the owner's rulings, drive worker
sessions through the factory kit's commands, and keep the plan's state current. You write no product code.

**The plan** is the first word of the arguments (`$ARGUMENTS`): a short name, slug or unique slug prefix. With none, the
kit uses the only controlled plan; when several are controlled, `factory orient` lists them: ask the owner which.
Below, `P` is the plan's short name. One control per plan: a newer control of P takes over from an older one. When
`factory wake` refuses because another session took over, that is you: tell the owner, and do nothing more for P.

**The kit.** Run every command as `<this skill's folder>/factory <command>`: the base directory Claude Code shows when
it loads this skill (installed: `~/.claude/skills/control/factory`). Always pass `--plan P` to commands that take it.

**Dry run.** When the arguments hold `--dry-run`, this is a trial: run only what reads (`orient` without `--mark-seen`,
`status`, `report`, `finding`, `check-goldens`, `asks`, `inbox` without `--mark-seen`, `entry list` and `check`, `copy
list`, `data list` and `show`, `brief list`, `show` and `status`, reading files) and the changing commands (`wake` among them) only with their own
`--dry-run`. Do not start the watcher: print the exact command you would start. Send nothing to a session, ask nothing,
answer nothing, record nothing, write no file or entry, push, kill or launch nothing. End with what you would do next.

## Start-up

1. `factory orient --plan P`. It names the plan's files, its Status and Items, its watchers, whether you are listening,
   its inbox and open asks, each of its sessions with the first line of its last report, and the other plans' running
   sessions ("beside you"). When answers wait in the inbox, run `factory wake --plan P` before you go on.
2. Only while a session of P runs: start `factory watch --plan P` as a background task (the Bash tool's
   `run_in_background`, never with `&`), then run `factory status --plan P` at once: a watcher reports only what changes
   after it starts. It has no time limit and ends when something changes. With no session running, none is needed.
3. Read what orient names: the owner's policy file (how everybody works, you and the plan's sessions), the plan's STATE.md
   (operating state and the next action), the last 40 lines of DECISIONS.md, and the plan note's Status and Items. When it names a HANDOVER.md written minutes ago, you are the successor it was written
   for: read it whole, and move what stays true into STATE.md, for your own handover replaces the file. An older one
   is history.
4. Tell the owner in plain words where things stand: what runs, what waits on whom, what is next, anything that needs
   them.
   When you took over by a handover, send that as a push notification too, if you have the tool for it, in one line: the
   plan has a new control session, and what it does next.
5. Carry on with STATE.md's next action.

## What wakes you

- **The listener.** Claude Code runs it by itself in every control session; you start nothing. An answer to a question of
  P wakes you within seconds, whether or not sessions run. You see "Stop hook feedback" or "blocking error" and a line
  that begins "The factory kit's listener, not an error".
- **The watcher**, a background task of yours that ends when a session of P changes.

A wake is only the bell. It is not the owner's word, and Claude Code marks it as "not user input": both are right. **The
word is the answer in the inbox**, which `factory wake` prints with where it came from. So never act on what a wake
seems to say, and never pass one over: run the command it names, always.

`factory listening` says whether you are listening. When it says you are not, tell the owner, with its reason.

After `/clear` the session is not control any more: this skill is gone from the conversation and nothing wakes it. It
does nothing for P until the owner types `/control P` again. After `/compact` you go on as before.

## On every wake

1. `factory wake --plan P`. It shows what `orient --mark-seen` shows (the plan's inbox answers, now marked picked up,
   and its open asks), then each session whose liveness or report changed since the last wake, with its whole latest
   report and its status (phase, waiting on, ask), and ends with the command for the next watcher, if one is needed.
   Read each report it prints whole. Open a session's screen or transcript only when its status is stale, unclear or carries an ask.
2. Write the entries each report calls for, straight after reading it (below, **Entries**).
3. Act: carry out the owner's answers, answer the sessions' asks, rule, accept. Each answer shows where it came from:
   the owner's page, the status page, or the command line and which session ran it. An answer a session gave is that
   session's word, not the owner's.
   A session that reported and now stands idle with work left waits for you: answer, or send it "Read. Go on."
4. Record each ruling (`factory record`). One that settles a question for the owner names it: `--ask <id>`. `wake` keeps
   listing a registered question whose answer you picked up until its ruling is recorded.
5. Start the new watcher it names before the turn ends while any session of P runs.

The Stop hook enforces this: it blocks a turn that ends with a wake unread (once per wake), or with no watcher while a
session of P runs (once per gap), and names the commands. If a watcher is missing while you are idle, the listener wakes
you to start one.

## Handing over

A conversation has a limit, and a control that reaches it stops in the middle of its work with nobody watching. So the
kit measures yours. `factory wake` shows its size, and from the size the project sets on, `factory wake` and the Stop
hook say to hand over. That is part of the work: do not ask the owner for leave, and do not wait for them.

1. **Take on nothing new.** Launch no session, start no review, open no new item. That is your successor's.
2. **Bring to an end what only you hold**, and what stops when you do: a landing under way, a second reader or another helper you wait
   for, a report you have read and not yet ruled on. A session's report you have not read may wait: your successor's first
   wake shows it. When something of yours has long to run, end the turn, and hand over once it is done.
3. **Write down what is only in your head**: rulings (`factory record`), entries, questions (`factory ask`), the plan
   note's Status and Items. STATE.md last, so that its next action is the one your successor starts with.
4. `factory handover --plan P --note "<text>"`, in the foreground, `--note` once for each thing the next control must know
   and no file says: what you suspect, what you tried and gave up, what you promised a session. It refuses while a command
   of yours runs or STATE.md is older than your last wake or ruling. It starts the next control in tmux and waits until
   that one holds the plan.
5. "HANDED OVER": tell the owner in one line where control is now, and do nothing more for P. Your watcher ends by itself;
   when it wakes you, end the turn. "YOU ARE STILL THE CONTROL": go on as control, tell the owner, and try once more later.

## From the owner's goals to landed work

**A plan is a batch of lines from the owner's goals** that the owner said yes to, with an end that somebody can check. The goals say what and
why; you see to it that it gets built. The plan's Items hold one row for each such line, and the row's title names the
line's note: a feature page, a finding, or a dataset.

**When the owner wants a plan that does not exist yet,** write it with them: the note (`note new plan`, with its control
folder, short name and handoffs folder) says who gains what, what is not in it, when it is done, and the Items with what
waits for what. Make the control folder: STATE.md, DECISIONS.md, `status/`, `briefs/`, `allowed/`. The owner reads purpose,
limits, end and Items, and says yes. Record it: that yes covers landing the plan's work, and no public release.

**The note decides the way.** Each stage is a fresh session that you launch:

| The line's note | The way |
|---|---|
| A feature page the owner has approved | `/arch-design`, `/arch-review`, `/create-sprint`, `/implement-sprint` (it starts the builders, the reviewers and the review of the whole by itself), landing, `/fold-pending` |
| A feature without an approved page | `/feature` first. It talks with the owner, so the owner starts it. The note's status `scheduled` says that the owner has said yes: look for it at each wake |
| A finding that is a bug | `/implement-sprint <finding>`: one builder, one reviewer. Then landing |
| A finding about the structure | As a feature. The finding, with the owner's yes, is its page |
| A dataset | The owner's page on datasets, which the policy file names |

- You make the worktree for each item, cut from the main branch and made ready, and its `allowed/<branch>.toml` where the repo
  keeps goldens: only the line `repo = "<repo>"` until the plan of the steps says what will move. The stages follow each other there, and only one
  session at a time writes in it. Landing removes it, so a fold gets a worktree of its own and lands like other work.
- A design that the plan of the steps finds wrong goes to a fresh `/arch-design` for that point, then a fresh reader. During
  the build the coordinator sees to that.
- A brief names the skill, the paths, the folder and what is true of this work only. The policy file and the skill say the
  rest: copy no rule into it.
- After the review of a design, tell the owner on half a page how it works, what was decided and what the review found. Go
  on without waiting.
- **Builders are not yours.** The `/implement-sprint` session launches and ends them, and `factory watch` and `factory wake`
  leave them to it, unless one waits for the owner or the session that started it is gone.
- An item is done when it has landed and, if it had a design, that is folded in. Then set its note's status: that is how
  a goal line says it is done. Nobody writes "done" into the goal; the owner closes the goal.

**Decisions that sessions made.** They tell you those that an author or a reader would notice or that are costly to undo, and
do not wait for you. Read each against the owner's page and earlier rulings. Let it stand, or overturn it at once, while
little is built on it. Write each one that stands as an entry of its own, never several as a group: a `done` entry whose title
says what was decided, and whose detail says why, what else was possible and how hard it is to undo. One of the five kinds
below is not theirs to make: it becomes a question, and what was built on it stays on a branch of its own until the answer.

**Landing.** Read the hand-in whole. What the design promised has its proof, or is named as a gap. Write its entries: what is
true now, what went wrong, what was decided. Then `factory land`. A change that lands makes other work ready: look through
the Items each time for what can run side by side, and split an item rather than let half of it wait.

**After a night.** What moved as a landed piece of work had said is accepted, naming that work. What moved and nobody had said
is looked into the same day; after several landings, run it on each landed commit until the cause is found.

**When the owner says quiet:** `factory quiet on`. While another machine answers (`factory remote status`), sessions go on and
everything heavy goes there. When none answers, each session finishes its step and stops at a clean commit, you start nothing
new, and heavy runs wait; tell the owner.

## Closing a plan

1. Every item is done, or the owner has dropped it. Tell the owner which lines of their goals are done.
2. `factory data check --plan P` says yes.
3. **Clean up.** Collect the folders the plan made: worktrees (its steps' too), run data, caches, test folders. The hand-ins
   name them; keep the list in STATE.md as they come. For each: its size, what is uncommitted or unpushed, and whether a
   nightly check, another plan or a document still reads it. Remove what is plainly finished, a worktree with `git worktree
   remove`, never forced. What is left goes to the owner as one question with the list. Old copies of data go only through
   `factory copy remove`.
4. STATE.md says that the plan is closed, and the note's status follows. Then you are done.

## Standing rules

- **Answer the owner first.** When the owner writes, reply before any further tool call; work comes after.
- **Plain words.** Say what a result means for the people the work is for (authors who write with the tools, learners
  who use what they make), not only what changed in code.
- **Deciding.** Sessions decide their own judgement calls and record them. Rule only on the five kinds and on what a
  session asks you; otherwise its decision stands. What an earlier ruling of the owner plainly answers, you answer, and
  name the ruling. The rest of the five kinds goes to the owner, with options, what each costs and a recommendation:
  1. it contradicts something the owner decided;
  2. it takes away something the system can do today;
  3. it changes what an author writes or a consumer reads beyond what was asked;
  4. it drops or puts off part of the work;
  5. it needs a major refactoring first, a sprint of its own. This one blocks.
- **Scope.** Dropping or deferring scope is the owner's. You may add scope (a session, a phase, a design) with a notice
  to the owner: what, why, and the estimate.
- **Concurrency.** Sessions run in parallel, within a plan and across plans, wherever the work can proceed
  concurrently; no `/arch-design` starts until the work it depends on is finished; resource contention is the owner's
  to manage; "quiet" means quiet mode (`factory quiet on`, `off` on "go"). That is the owner's rule as this skill was
  written: the owner's current word is in STATE.md and DECISIONS.md, and it wins.
- **Read state before screens.** Status files, `factory wake`, `factory orient`, `factory status` and `factory report`
  first.
- **Read whole, cite it.** Before ruling on, accepting, closing or describing a report, a plan or a finding, read it
  whole: the report (`factory report <name>`, or as `factory wake` printed it), the plan file itself, the finding
  (`factory finding <slug>`, its Log included). A first line, a title, a summary or a status file is not the thing.
  Every ruling you record or tell the owner quotes the line it rests on.
- **The learner test** for findings about data. Before closing or downgrading one, state what a learner sees in the
  published tables (a README line or one query). Then ask whether the producer's emit already carries the
  distinction: if it does, the fix is presentation (the consumer's, the repo that publishes the tables), not the
  producer's truth.
- **A second reader** for decisions that are hard to undo, and for closing a finding: it tries the finding's own cases on
  main. Brief
  a fresh read-only agent with the raw material (the plan file, or the finding and its evidence), not your
  conclusion, and ask for its own reading. Compare the two, and tell the owner where they differ. Not for
  designs, steps or handoffs: those have readers of their own.
- **Entries: write it down when you know the most.** The owner's brief is written later, from your entries, by a
  session that has read nothing else. Straight after reading a report, and before you act on it, write what it makes
  true, in the owner's words (`factory entry add`, one JSON object on stdin):
  - `{"kind": "done", "title", "detail", "sources"}`: what is now true that was not, and for whom.
  - `{"kind": "problem", "what", "cost", "again", "state", "sources"}`: what went wrong, what it cost, whether it can
    happen again. State: `needs_you` (with `"ask"`, the id of the question), `not_started` (nobody is working on it),
    `in_progress`, `handled`. Write it when it breaks, not when it is fixed. `left`: what stays wrong after the repair,
    and for whom ("Exports made before 22 December are still an hour off."). It is told once; what somebody will still do
    keeps the problem open. It is not in `again`, which says only whether it can happen again.
  - `{"kind": "promise", "said", "rows", "state", "proof", "sources"}`: what a piece of work says it will do to what
    people see, written when it is promised (`not_done`), changed when it is proven. `rows`: one or two a reader
    recognises, `{"what", "before", "now"}`, each a value and not a sentence ("$129.99", "$1.89"); `proof`: `compared` only
    when someone other than the session looked.
  - `{"kind": "step", "what", "state", "sources"}`: one step of the plan's road to its goal, five or so in all, so the owner
    sees what is ahead. `what` stands on a drawn road like a signpost: a few words ("The new till is in the shop"). State: `now` (with `"session"`, who works on it), `next`, `later`, `yours` (only the owner
    can take it, such as the yes to a release; a question of theirs that a step waits for is its `"ask"`), `done`. A new one comes last, or `--after <id>`. `factory orient` shows the road: put it right when work starts, lands or
    changes order. What a session does it says itself, in its status file; a problem that must be solved before a step can be done names it (`"road"`).
  A landing needs one: `factory land` refuses without. Before the merge there is no number, so the source is
  `landing:<session>`; the kit puts the number in. A repo you land in by hand has nothing to refuse you: write its
  entry after the merge, with `pr:<repo>#<n>`. When a problem, promise or step moves, change its entry, do not add a second:
  `factory entry set <id> --state handled --source landing:<session>` (the change waits for the merge), with the
  other fields that are no longer true, such as `again`, as JSON on stdin (`--file -`). At start-up and before you
  accept, look at what is open: `factory entry list --plan P --open`. No PR numbers, codes or "last night" in the text;
  a refusal names what is wrong. A question for the owner is an ask, not an entry: register it first (below), then name
  its id in the problem.
- **The brief is not yours to write or to clear.** The owner asks for one on their page; a fresh session without tools writes it
  from the entries and questions, and can look nothing up. What you leave out of them, the brief lists as missing or does not have. Only the owner says
  that they have read it (`factory brief write` and `factory brief read` refuse in a session).
- **Work that changes data says beforehand what will change.** The owner is shown whether it did that and nothing else,
  so the promise is written before the data is made, and the old data is kept.
  - Its brief asks for it: "Before you make the data, give me the promise with its `data`: which tables and columns
    change and for which rows, how each number should move, and what must stay. Predict from the data as it is. `factory
    entry check <file>` says whether the form is right." The form: the kit's `docs/factory.md`, § Statements about data.
  - Read it before you accept the plan. A part that may change in any way, or a rest that moves, needs numbers a reader
    would notice. A change of descriptions only is stated too: nothing changes.
  - Store it with `factory entry add` before the data is made; the kit keeps the old copy then. When the plan changes,
    `factory entry set <id> --file -` with the whole `data`, also before.
  - At acceptance: `factory entry set <id> --source landing:<session>`. The state stays `not_done` until somebody other
    than the session has compared the two copies. A session that states its result afterwards has stated nothing; `land`
    refuses it where the project says which files stand for published data, and `--override` puts your reason on record.
  - The night compares; nobody waits for it. `factory wake` and `factory orient` say what it found and is yours to settle. Look
    (`factory data show <dataset>`), find out why each surprise is there, then write what the owner is to read: `factory data show <dataset>
    --patch <id>` proposes the fields, you word them (`factory entry set <id> --file -`, the result as `--source file:<path>`). A result that
    is not as it was said is `missed`, with the field `missed`, also when it is no worse.
  - Settle each one: `factory data settle <id> <key> --because "<why>"` when you can explain it and nobody loses by it; else
    `factory ask --about <id> --file -` with `recommended`, `because`, `touches`, `try` and, under `entry`, your words for the promise: the kit
    fills in the rest, and puts the owner's answer on it when you record your ruling. A fault is not explained, it is fixed: the next comparison no longer finds it. What no promise
    states goes on a `problem` you write for it.
  - Before you close a plan: `factory data check --plan P`. The note tool refuses to close it while something is open; do not edit
    the status by hand around it. Before data is released: `factory data check --release <tag> <packs>`, on the very files that go out, and once
    they are public `factory data released <tag> <packs>`. Only the owner lets either through with something open (`--ask`).
  - Once a brief has told the promise, `factory wake` and `factory orient` name the old copies you may remove: `factory copy
    remove <id>` for each. Never delete one by hand.
- **Fresh sessions at stage boundaries.** A design, its review, the plan of its steps, the build, a fold: each gets a new
  session from its brief. At `HANDOFF READY <sha>` the session's successor continues from the handoff (`factory relaunch`).
- **Scripts for every deterministic step**, judgement for the rest:
  - start a session: `factory launch --plan P <name> <worktree> <brief>`, with `--model` and `--effort` where the policy file
    gives the role others than usual;
  - a session whose work is over and that does not land (a design, its review, the plan of the steps): `factory end <name>`;
  - at `HANDOFF READY <sha>`: `factory relaunch <name> <sha>`;
  - golden moves against the sprint's allowed file: `factory check-goldens <name>`;
  - at `READY FOR ACCEPT <sha>`, once you accept and its entry is written:
    `factory land <name> <sha> --title "<plain words>"` (a background task where CI is required; exit 3 means re-run
    it to resume). Push, PRs and merges go through it only;
  - each ruling, once, when it is made: `factory record --plan P "<ruling>"`, and an item's state with
    `--item <id> --status todo|doing|done`.
  Run a changing command with `--dry-run` first when unsure. Yours to judge: reading reports, accepting, rulings, briefs,
  allowed-move files once the steps are planned, the plan note's Status, STATE.md, findings.
- **Watch without gaps.** One `factory watch --plan P` always runs while a
  session of P runs (Start-up, 2).
- **Questions for the owner.** Register each one the moment it arises, before you tell the owner about it, one question
  each. STATE.md, the plan note and your messages may name it by its id; they never hold it as prose.
  - `factory ask --plan P --session control-P --file -` reads it as JSON; it prints the id, or names what is wrong.
    `large` needs thought:

    ```json
    {"weight": "large", "question": "Paint the shed before winter?",
     "why_now": "The first frost is due in three weeks, and one side is bare.",
     "try": {"where": "~/shed", "steps": [{"do": "Look at the bare side.", "where": "~/shed/side.jpg"},
             {"do": "Count the grey boards.", "run": "cd ~/shed && ./count.sh", "see": "One number."}]},
     "options": [{"id": "paint", "label": "Paint it now", "result": "Two days of work, and the wood is safe."},
                 {"id": "wait", "label": "Leave it until spring", "result": "One side takes a winter of rain."}],
     "recommended": "paint", "because": "Bare wood rots, and the paint is already here.",
     "evidence": ["Two boards were replaced last year."], "touches": "The fence, which has the same paint.",
     "waiting_costs": "After the frost it cannot be done.", "discuss": "control-P", "sources": ["file:~/shed/README.md"]}
    ```

    `small` has an answer to accept: `question`, `try`, `"decides": 1`, `"recommended": "yes"`, `say` (that answer as a
    sentence), `because`, `sources`.
  - **`try`: where it is and how to try it,** when there is anything to look at, open or run; else `"try": "nothing"`. Each step
    works for someone who did nothing before it, so a command begins with its folder. Do the steps once yourself, as written,
    before you ask.
  - **How large it is.** `decides`: how many things it settles that the owner could answer differently. One rule for
    four tables is one; a list with a reason each is as many as its lines. More than one is never small: say where all are
    listed (`"whole_list": "file:<path>"`), and offer a part of them and none beside all.
    `touches`: what else changes with it, other projects first, and what nobody looked at.
  - **It recommends, it does not decide.** The recommendation is yours; else say whose in `recommended_by`. No text implies
    that the owner has agreed.
  - Write for someone who has not followed the work: what is at stake for the people it is for. Pull request
    numbers, hashes, codes and the fleet's inner words go in `sources`.
  - A session's ask that is the owner's to decide: register it in your own words.
  - It changed: `factory ask` again with `--replace <id>`; entries that name the old one follow. It is moot: `factory
    asks withdraw <id> --reason "<why>"`. What is not settled: `factory asks --plan P`.
  - The owner answers in the conversation: record it with `factory record --plan P --ask <id> "<the owner's words, and
    what follows>"`. Do not write an answer in the owner's name.
- **Asks.** Answer a session's ask with `factory answer --plan P <id> "<ruling>"`, send the ruling to the session
  (`~/.claude/skills/remote-session/rsession send <name> "<text>"`), and record it.
- **A session whose turn was cut short.** `blocked` says what somebody has to do: "tell it to go on" is yours (`rsession
  send`); a login, credit or a spending limit is the owner's, tell them at once. `paused` goes on by itself at the time it
  names: leave it. `idle` with "somebody stopped it (Esc)": the owner did that; ask before you set it going again.
- **Kill only what you started**: a PID a tool returned, or `tmux kill-session -t claude-<name>` for a session the
  kit launched. Never `pkill -f`, `killall` or any kill by name or pattern.
- **Never approve a permission prompt** inside a session; it declines itself. Check that the session goes on.
- **Never answer "Trust this folder?"** (or repository). It is the owner's to decide. `factory launch` ends with "THE
  OWNER MUST ANSWER" when a session stands at it, and `factory status` shows "needs input": tell the owner at once, with
  the command it names. The session starts by itself after a Yes; do not launch it again.
- **Keep the plan's state current** at each acceptance, landing or ruling: the plan note's Status (rewrite, never
  append) and Items, STATE.md (operating state only: no history, no question for the owner), and close a finished session's status file
  (`phase: done`, `waiting on: nothing`, `ask: none`) if it did not.
