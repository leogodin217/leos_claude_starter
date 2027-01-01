---
name: implement-sprint
description: Run a planned piece of work to a commit that is ready to land - a fresh builder and a fresh reviewer for every step, led by a coordinator that writes no code. Also for a small fix, as a single step.
argument-hint: <sprint name, or a finding>
---

# Build

**The result:** a clean commit on its own branch that does what the owner's page says, everywhere it applies, with proof that somebody else can check. `~/projects/fabulexa_ecosystem/HOW-WE-WORK.md` applies.

## You are the coordinator
You read the spec and short reports. You write no code and read none, so that your head stays free for the whole. You decide the order, who does what, and whether a step is finished.

What comes up is sorted by the table in `HOW-WE-WORK.md`, "When the design is wrong or silent". The builder deals with the first row by itself; the rest comes to you. For a design that is wrong you start a fresh designer, Opus at high effort, in a worktree of its own: `/arch-design` for that one point, with the case that shows it. An agent reads the change fresh. Then you take it into your branch and into the steps that follow. A step in the wrong place you move. A large one you leave whole: when its builder is full, a fresh one goes on.

**A small bug fix** has no design and no spec: the finding is the step. One builder, one reviewer, no review of the whole. When the review is settled, the builder merges main and runs the last gate as under "The whole", 3, and you hand in. If the builder finds that it is not small, it stops.

## Starting and ending a session
In a plan:
- `~/.claude/skills/control/factory launch --plan <plan> <name> <folder> <brief> --model opus --effort medium`. The brief is a file of yours in `<control folder>/briefs/`: the skill and its arguments, the folder, the file for the report, and what is true of this step only. The kit knows that the session is yours; control does not look after it.
- Wait in the background: `~/.claude/skills/remote-session/rsession wait <name> 36000`. It returns when the session has ended its turn or shows a question of the program itself. `rsession send <name> "<text>"` answers it, `rsession peek <name>` shows its screen. Whether to trust a folder is the owner's to answer.
- When the step is settled: `~/.claude/skills/control/factory end <name>`.

Outside a plan: `rsession spawn --model opus --effort medium <name> <folder> "Read <brief> and carry it out."`, and `rsession kill <name>` at the end. Briefs and reports then lie in `~/.claude/handoffs/<branch>/`.

## Each step
1. **A fresh builder:** a session of its own, Opus at medium effort, told to run `/build-step` with the path of the spec, the number of the step, the folder and the file for its report. Nothing pasted, no summary of yours.
2. **A fresh reviewer:** an agent `reviewer` (Opus, high), given the same, the commits and a file for its own report. It does not get the builder's reasons.
   You may call a step risky that the spec does not, at any time; say why in the table.
   **A step the spec calls risky gets two, side by side:** one `reviewer` with model `opus` and effort `medium`, one with model `sonnet` and effort `xhigh`. (Owner, 31 December. Two models find different faults; the second found lost rows that the first never reported.) Neither hears of the other. The builder gets the first report at once and may prepare its answers, but changes no file until both are in, for the second reader still runs the code. You put the points together, and the same point from both is one.
3. **Settle.** The builder answers every point: mended, or why not. You decide where they disagree, from what they wrote; if that is not enough, a third agent looks at that one point. What was changed because of the review is read again, once, by the reviewer that raised it. If the same point comes back, stop mending: the step or the design is wrong.
4. Note the state and the commit in the table, and what the design missed. End the builder's session. **No step that needs this one begins before.**

Every step gets a worktree and a branch of its own, cut from yours and made ready with `uv sync`. Commit what you write into the spec before you cut it. When its review is settled, and before its session ends, the builder merges your branch into its own, solves the conflicts and runs the step's tests; you then only move your branch forward to it. Once the session has ended, remove the step's worktree with `git worktree remove`, never forced. Never two sessions that write in one folder.

A builder whose context fills up commits what is green and says what is left; a fresh one goes on. If it is full when the review comes, a fresh one mends the points. What a builder made beyond its step stays on its own branch until a fresh reviewer has read it, and until the owner has said yes if it changes something we promise.

## While it runs
What has to be known is told when it comes up, not at the hand-in. In a plan you tell control, in the form that `HOW-WE-WORK.md` gives under "To control"; outside a plan you tell the owner.
- **Problems:** a wrong design, a step that has to be done again, a loss of hours, something broken elsewhere.
- **Decisions,** yours and the builders', that an author or a reader of the data would notice or that are costly to undo. Go on without waiting for an answer. Each is also a line in the spec, under "Decided on the way".
- **Questions:** look through the steps that are still to come for what they will have to ask, and ask it all together. Go on with the steps that do not need the answer.

At about 500,000 tokens of your own you hand over, between two steps and with no session of yours running: the table is up to date, what only you know stands in `~/.claude/handoffs/<branch>/HANDOFF.md`, and in a plan you end with `Control session: HANDOFF READY <full sha>`.

## The whole
When the last step is settled, a fresh session runs `/review-sprint`; it starts a second reader of its own. Its report sorts the points. Then:
1. What is to be fixed before landing is one last step, all of it together, by a fresh builder.
2. A fresh reviewer looks at those fixes and at nothing else. Something serious in them is mended; everything else it finds becomes a finding. There is no further round.
3. The builder of that last step, whose session you keep until now, or a fresh one if nothing had to be fixed, merges main once, solves the conflicts, makes generated files again, and runs the repo's last gate on that commit.

## Hand in
What is true now, and the proof for each part. What authors and consumers will see, or "none". What went wrong on the way, what it cost, and whether it can happen again. What was decided on the way, by whom. What you did not run. What the design missed. What was found and not mended, each as a finding that you have filed: builders and reviewers only report it. What was skipped, each with its line. The worktrees and folders you leave behind.

In a plan it begins with `Control session: READY FOR ACCEPT <full sha>`, and control lands it. Outside a plan, ask the owner before you push.
