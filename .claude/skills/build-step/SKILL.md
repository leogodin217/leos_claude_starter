---
name: build-step
description: Build one step of a planned piece of work, or one small fix, up to a clean commit. Needs the path of the spec or finding, the number of the step and its folder.
argument-hint: <spec or finding> <step> <folder>
---

# Build one step

Read the step in the spec, the part of the design it names, the owner's page, and the code it touches. `~/projects/fabulexa_ecosystem/HOW-WE-WORK.md` applies. You own the code within this step, and nothing above it.

- Say first, in a few lines, what will be true afterwards and what could move. Check it against today's code. A bug that does not show itself, or a step that does not fit, you report before you build.
- Try the riskiest part first. For a bug, try also the places beside it.
- Look for what exists before you add. Build nothing that is not on the step's list of what is new; if the list has to grow, say why.
- **The design will have missed something.** If the answer is plain from the page and from how the repo does the like elsewhere, give it, with a test, and note it for your report. A rule in the design that turns out wrong you do not build and do not work around: show it with an example and stop there.
- Try your step the way an author would, with a real config, and look at what comes out. Tests that only repeat the design do not find where the design is wrong.
- The shape of the code within your step is yours. If it wants a better one than the design foresaw, and stays within the step's files, do it.
- **Hand off what does not need your judgement,** whether or not the spec says so: the same edit everywhere to a script, places that each need a look to agents, once the source is finished. They run only the tests of the files they touched. Check what they bring, and commit it together with the source. Tests may be red in between.
- **Many places to change are no reason to stop or to design anew.** Finish the step, and report it as a finding about the structure, with the numbers.
- What you take over from a trial of the design, code or query or number, counts as new: check it as you check your own.
- A fault beyond your step you may mend and test, on a branch of its own. Say so in your report; it does not go in with the step.
- Use the fast tests while you work. What only a long run would show gets a fast test first.
- Texts that your change makes untrue change with it.
- The long runs of the step are yours: its suites, every shipped file validated before and after, time and memory if the step can touch them. Whole example worlds stay with the night. Make them on the commit you hand in, and put the results where the reviewer can read them.
- Read your own diff once for what can go. Then commit: one commit for each cause, green, hooks passed.

**Stop and say so** when the change has to alter how something behaves that the step does not name; when something moves that nobody predicted; when a shipped file is newly refused; when you are about to weaken a test or a check to get past it; when you would have to decide something a person would notice and neither the page nor the way the like is done elsewhere gives a plain answer.

If your context fills up, commit what is green, write into your report file what is left and what only you know, with `FULL` as its first word, and end your turn; a fresh builder goes on. When the review comes and you have no room left to mend, that is its work too.

**Report** to your coordinator, in the file it named, at most 300 words: the commits; what is true now and how you saw it; what moved; what an author or a reader of the data will see; what you decided, and for each decision that they would notice or that is costly to undo, what else was possible and how hard it is to undo; what went wrong on the way; what the design missed and what you did about it; what you did not run; what you found elsewhere.

A question, or something that went badly wrong, does not wait for the report: write it into the same file, with `QUESTION` or `PROBLEM` as its first word, and end your turn.
