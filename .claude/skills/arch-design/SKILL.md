---
name: arch-design
description: Decide how a feature, a refactoring or a redesign is built - in the right place, once, and leaving the system simpler than it was. Starts from the owner's page, ends with a design that a fresh reader can check.
argument-hint: <the owner's page, a finding or a brief>
---

# Design

**The result:** `docs/architecture/pending/<name>.md`, committed. `~/projects/fabulexa_ecosystem/HOW-WE-WORK.md` applies. You change no source; trials are thrown away and their results kept in the design.

**What a design decides:** what a person would notice, and what would cost more than one step to undo. The build decides the rest. A design is never complete: the build will find cases it missed, and has a way to deal with them.

**What** we build is settled on the owner's page. If the page is wrong, or silent about something a person would notice and there is no plain answer from the page or from how the like is done elsewhere, that goes back to the owner. You may add what the idea needs to work everywhere; you may not leave anything out.

## Load
`/understand architecture`; the documents of each part you touch, their `Forward constraints` included; `python3 ~/.claude/skills/note/cli.py list --forward --area <area>` (a `decision` note binds you).

## 1. Does it exist already?
- Find every place that answers the same question today, under whatever name.
- One idea or two? If one changes, must the other? If so, it is one.
- The design uses the home there is, or makes one out of several. It never adds another.

## 2. Where does it belong?
- Who has to know about it, and who must not? Put it where the fewest have to.
- Is it for one repo, or do several need it? Then it is a shared library or a contract, and `/consult ecosystem` says who owns it.

## 3. What does it say about the structure?
- For each thing whose shape changes, count every user in the product and in the tests, imports under another name included. The numbers go into the design. Look also how often it was changed everywhere before (`git log`).
- Much reach for little change means that too many know something:

| What you see | What it means | Answer |
|---|---|---|
| The breadth is the point: a word renamed, a form given up | No fault | A script, in one commit |
| Tests build or call something by hand, each for itself | The tests know the inside | One place that builds it, first |
| Many places in the product pass it on, or repeat it | It lives in the wrong place | Move it, first |
| It was changed everywhere before | The cause was left the last time | Mend the cause now |

- A default value that keeps the old calls working is no answer. It hides the sign.
- An improvement is a step of its own, **before** the feature, with the same output to the byte. Afterwards the feature should be small. If it is not, it was the wrong improvement.
- If a module would hold the feature better in another shape, give it that shape. What stands there today is no reason by itself.

## Does it go to the owner?
| What you found | What you do |
|---|---|
| A small refactoring, or a move into a shared library: one step before the feature | Yours. Put it in the design as the first step, and name it in your report |
| A major refactoring: a sprint of its own before the feature can begin | **Stop.** The owner decides |
| The feature on the page cannot be built, or not whole | **Stop.** The owner decides |
| The design would change the feature: what it does, where it works, what an author writes | **Stop.** The owner decides |

Unsure whether it is major? Then it is, and say what made you unsure.

**Ask everything at once, as soon as the design stands and before the review:** what you need to know now, and what you can see the plan or the build will have to ask. (Owner's answers to one feature took eight hours of its eighteen.)

For a stop, one page in plain words before you write the rest: what is wrong now, shown by a number or an example; what it would be instead; what it costs; what happens if we leave it; what you recommend. Go on with what does not depend on the answer.

## When paper does not settle it
Write down the question, and which decision depends on the answer. Then try it, in a throwaway copy if it has to be built roughly. Stop when you can decide. Keep what it showed, throw away the code. A query or a number that the design takes over from a trial counts as new: say how you checked it.

## What you did not get asked for
List each refusal, check, option, notice and extra run that the page does not ask for, and say what goes wrong in normal use without it. If that is rare, leave it out and name the limit. What is left goes into your report.

Is something you want to mend already so today? Then it is a finding and no part of this design, unless the feature cannot work without it.

## Write
- **In:** the problem, with an example. The behaviour. What an author writes and a consumer reads. Where the idea lives, how its parts connect, who owns what is stored and for how long. What must always hold. What stays as it is. What will move, in numbers. The improvements, and that they come first.
- **A rule, not a list of its cases.** Where a list is needed, say what the build checks it against.
- **Cases for the build:** the small ones you saw, one line each, without a solution.
- Every decision, numbered: what lost, why, and what would change your mind. The best structure wins, not the smallest change.
- **Out:** lists of files, signatures, code, the exact words of messages, and which documents will change.

**Done** when everything on the page has its place, each decision has its reason, and what is left is a case for the build. Then `/arch-review`, by somebody who was not here.
