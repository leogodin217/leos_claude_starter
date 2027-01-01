---
name: review-sprint
description: Read a finished piece of work as a whole, fresh, before it lands - does it do what was promised, and is the code easy to understand and to change. Two readers.
argument-hint: <sprint name>
---

# Review the whole

Every step has been reviewed. You look for what nobody could see from inside one step. `~/projects/fabulexa_ecosystem/HOW-WE-WORK.md` applies. Change nothing.

**Two readers.** You are the first. Before you read anything about the work, start the second, an agent, with its part below. It gets the folder, the name of the feature in one sentence and the place in the config where it begins. It does not get the page, the design, the spec, the diff or the history, and nothing of what you suspect. It does not read `HOW-WE-WORK.md`, so tell it: no code broken on purpose, nothing heavy run, only its own processes ended, and those by PID. (Owner, 31 December: such a reading found in 17 minutes five things that the review against the design had not.)

## Reader 1, you: does it do what was promised?
You get the owner's page, the design, the spec and the whole diff against main; not the reports of the builders and reviewers. Whoever knows why something was done explains it instead of questioning it.

1. **Together.** Which cases need two steps at once, or this work and a feature that was there before? Write them down before you read the diff, and run them.
2. **Everything promised.** Go through the page and the design sentence by sentence: where does it happen, and which test would fail without it? Write the page's example as an author would, and look at what comes out. Where the design and the page disagree, the page is right.
3. **What cannot happen.** Each sentence in the design that says something is impossible, or as safe as something else: try to make it happen, on another computer and with another version of what it rests on as well.
4. **Nothing too much.** For each new public name, look for its users, imports under another name included: is there one in the product, and not only in tests? For each new function and constant: is there one like it already in this package or beside it? For each refusal and check: did the page ask for it, or does something go wrong in normal use without it?
5. **The reach.** Compare the numbers of the design with what happened: how many test files changed, and how often the same edit? The same line in dozens of tests is a finding about the structure.
6. **Texts.** What do an author, a consumer and the next builder read that is no longer true?

## Reader 2: is the code easy to understand and to change?
You have just joined and are to maintain this. You learn it from the code alone; other documents only after the code, and say when. Read no page, design, spec, diff or history.

1. **Follow it** from the config to what is written, on each way it can take. Note every place where you had to jump back and forth, guessed wrong, were misled by a name, could not tell why something is there, or met an order of steps or an object filled elsewhere whose rightness you could not see on the spot.
2. **One job each.** Say in a sentence what each module is for. Who knows of the feature and need not? Which two places have to be kept in step by hand?
3. **Change it.** Take the two changes that are likeliest to come, a new version of a library among them if the code leans on one. Trace what each would touch, or make the change in a scratch copy, as you would if it were asked for. What breaks, and does anything break without a word? Never break code to see whether a test notices, not in a copy either.
4. **The tests.** Would they tell you which behaviour matters? Which would break though the behaviour stays the same?

Say what is good and should be left alone. The most costly point first, each with its place and what it cost you. No style, and no hunt for bugs.

## Settle
Put the points of both readers together, and ask of each: **what goes wrong if we leave it, and for whom?** (Owner, 31 December.)

| | When |
|---|---|
| **Fixed before landing**, without asking | This work gives a wrong result, breaks a promise of the page or makes a text untrue. Or something is right today only because of what the code does not show. Or it is small: one place, and nobody notices a change |
| **The owner decides first** | Mending it changes what an author writes or a learner gets, or needs a major restructuring |
| **Finding** | It was there before, lies elsewhere, or makes the next change harder and hurts nobody today. Name the change it should come before |
| **Skipped** | Taste, a cost paid once and already paid, or nobody can say what goes wrong. One line says why, so that somebody can disagree |

**Report,** on one screen: these four lists, each point with a case; what you tried that held; what you did not check.
