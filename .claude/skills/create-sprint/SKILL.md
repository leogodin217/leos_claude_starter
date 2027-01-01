---
name: create-sprint
description: Cut a reviewed design into steps - what comes first, what can run side by side, and how a broad change is made. Decides no structure and nothing a person would notice.
argument-hint: <design>
---

# Plan the steps

**The result:** `docs/sprints/<name>/spec.md`, committed on the branch of the work: the steps, their order, and for each what is true after it. A coordinator that reads no code can run it. `~/projects/fabulexa_ecosystem/HOW-WE-WORK.md` applies.
You change no source and you did not make the design.

## Check the design against today's code
- Is what it says about today's code still true? A wrong line you put right in the design, and say so.
- Count again every user of what changes, in the product and in the tests, imports under another name included. Much larger than the design says: **the design goes back.** A clever way to change 200 tests is no answer to why there are 200.
- What you find missing or wrong, you sort by the table in `HOW-WE-WORK.md`, "When the design is wrong or silent". Most of it becomes a case of a step.

## Cut
- Improvements of the structure first, each a step of its own, with the same output to the byte.
- One cause for each step, and its tests pass at the end. **What belongs together stays together, however large it is.** No limit on lines, files or cases, and no half steps that leave tests broken. (Owner, 1 January.)
- For a large step, name the commits at which a builder could hand over to a fresh one. That is its normal course, not a failure.
- What breaks everything halfway lands in one step, source and tests together. "Make it optional first, tighten it later" is forbidden, and so is a default value that only keeps old calls working.
- The proof belongs to the step it proves. A test world is built with the behaviour, not at the end.

## Side by side
- Steps that need nothing from each other and share no file run at the same time, each in its own worktree. Say for each step what it needs and which files it changes.
- Say what is generated again after a merge.

## Broad changes
| The change | How |
|---|---|
| The same everywhere | One script on the syntax tree, kept with the steps, run again after a merge |
| Each place needs a look | One agent for each group of files, side by side, against the finished source |
| What a test claims changes | By whoever builds the step, never as a sweep |

One that mixes these is done kind by kind, inside its step. Name in the step what can be handed off.

## Write
On top a table that the coordinator keeps up to date: step, needs, risky or not, state, commit. Under it two empty sections, "What the design missed" and "Decided on the way". Then for each step:
- what is true afterwards, in a sentence or two, and which part of the design it builds;
- **whether it is risky,** and why in half a sentence. It is when a wrong result there would be costly and hard to see: it connects something new with a guard, a limit or a promise that was there before; it changes a rule that other checks lean on; it decides who is who; or it changes an order: who comes first, who is served, what happens before what. So is every step that builds something the review of the design had a high finding about. A risky step gets two reviewers. When in doubt it is risky, but if every step is, you have not looked;
- what is new, one line each, with who uses it: modules, classes, public functions, options, columns. No signatures;
- the cases that show it, and which wrong result each would catch. Every line of the design's "Cases for the build" stands in one step, with the answer if it is plain, and as a question to the builder if it is not;
- what will move, in numbers; its files; the tests to run, by their command. The short tests that compare whole outputs with stored ones belong to every step: they show what no single part does (forge: `tests/integration`, seconds; composite: `make test-integration`, about 4 minutes). After a step that others build on, the repo's ordinary suite runs once (forge: `make check`, 6 minutes; composite: `make test`, 12). Runs of whole example worlds stay with the night (composite: `make test-examples`, over 20 minutes).

Every promise of the design stands in exactly one step. Go through the design once more and tick them off.

**Report,** on one screen: the steps and their order, what runs side by side, what you put right in the design, what you could not place, and the questions for the owner that the build would otherwise meet later.
