---
name: arch-review
description: Read a design fresh, before anybody plans or builds it - where does it give a wrong result, is anything missing, is it the right structure, and does it carry more than was asked. Settles what it finds and ends.
argument-hint: <pending design>
---

# Design review

You did not write this design, and that is why you are here. `~/projects/fabulexa_ecosystem/HOW-WE-WORK.md` applies.

**The test for every point:** would a person notice it in normal use, or would a wrong guess cost more than one step to undo? Then it belongs in the design. Everything else is one line under "Cases for the build", or nothing.

## Rounds
1. **Two fresh readers, side by side,** as agents. Each gets the owner's page, the design, the code and its own part below, and neither hears of the other. They report and change nothing. (Owner, 30 December: every design gets two.)
2. You settle what they bring, in the design. Commit, with the round and the number of findings by weight in the message.
3. **A round without a high finding is the last one.** After a round with one, one fresh reader takes both parts and reads the whole design again.
4. A third round that still finds a high one ends the review as well: report which decision keeps failing, and what could be left out so that it stops.

| Weight | Means |
|---|---|
| High | A wrong result in normal use; something sensible refused or stopped; something on the page missing; a gap where a wrong guess costs more than one step to undo; a break with a principle in `CLAUDE.md` or with a decision of the owner |
| Medium | Real, but rare, or cheap to put right when it shows |
| Low | A slip that changes nothing that gets built |

## Reader 1: where does it go wrong?
Write down the design's promises, one sentence each. Then, for each, from the code and with file and line:
1. **Every way in.** List every way in which the thing it is about can happen in the code: each kind of export, format, period, opening and stream. Does the promise hold for each?
2. **Afterwards.** Can anything still break the promise after it was kept?
3. **In between.** What else can happen between cause and effect: something ends, fails, arrives, or reads a state that is only half done?
4. **What is lost.** Does anybody lose something they get today? Is it named?
5. **What it rests on.** Is what the design says about today's code true, also for no rows, for one and for very many?

Give each defect a scene with names and times: today this, with the design that. Say how likely it is in normal use, and whether it is already so today. Read first; try something only where reading does not settle it.

## Reader 2: is it all there, is it the right structure, is it too much?
- Does everything on the owner's page happen, everywhere it says?
- Is it clear where the idea lives, how the parts connect, and who owns what is stored and for how long? A missing name, signature, message or file is no finding.
- Count for yourself every user of what changes, in the product and in the tests, imports under another name included, and report the numbers. Is the reach larger than the design says? Is there a home for the idea that it does not name?
- **What did the page not ask for?** For each refusal, check, option and extra run: what goes wrong in normal use without it? If you cannot say, it goes out.
- Does it need a major refactoring first, or change the feature, without the owner having seen it?
- Does it contradict itself, `CLAUDE.md`, or the rules in `HOW-WE-WORK.md`? Hold its own numbers against them.

Wording, order of sections and other documents are no findings.

## Settle
- The first answer to a defect is to leave out what causes it. The second is a rule. A list of exceptions is the last.
- Already so today, and not made worse? Then it is a finding for later, not a part of this design.
- A choice between good ways is yours: record it with what lost. Where you overrule the designer, say so.
- What goes to the owner stands in `HOW-WE-WORK.md`.

**Report,** on one screen: the rounds and their findings by weight; the high ones with their scenes, and how you settled each; what you took out; where you disagree with the designer; which parts a wrong result would hide in, for the planner to mark as risky; the questions for the owner, all of them now; what you did not check. Say plainly if you found nothing, and what you tried.
