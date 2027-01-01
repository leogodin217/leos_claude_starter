---
name: feature
description: Decide with the owner what to build and what it is for - the whole feature, not a band-aid - before anybody thinks about how. Ends with one page the owner has approved.
argument-hint: <idea, finding or request>
---

# What we build

**The result:** one page, a `feature` note in the vault (`/note`), that the owner has said yes to. `/arch-design` starts from it in a fresh session.

`~/projects/fabulexa_ecosystem/HOW-WE-WORK.md` applies. This is a conversation. The owner is the product owner and decides; you bring what is known, show examples, and say what you would do. No packages, classes or files.

One question about the how belongs here: **is there something much simpler that does the same?** A tool or language that exists, instead of settings of our own. It changes what the feature is. (On 30 December the owner asked whether a query would do. It
replaced a whole language for groups and sums, and could do more.)

Not for a small bug (a builder and a reviewer are enough), nor for an improvement of the structure alone (its page is the finding that the owner said yes to).

## Before you ask anything
- Say in one sentence which idea is behind the request, without the case that brought it up. A sentence that names a table, a screen or one kind of record is still the case: ask what it is an example of, until the answer would hold in any
  dataset. (The first try asked for sessions, then for "one row per run", then for "one row per thing". The idea was aggregation.)
- Say which repo it belongs to, and what that repo is for (`/consult ecosystem`). The same word in another repo may be another idea: composite sums because a rule needs the number, forge because a person wants to see it.
- Look for the idea in its own repo, under any name. What is there says how it is written; a second way to write it is a defect.
- Find out what there is today: the documents, `/consult`, and trying it as an author would. The owner is not asked what can be looked up.
- Find out what somebody who knows the field would expect, and how comparable products do it.

## What the page has to settle
1. **Purpose.** Who is it for, and what can they learn, teach or do afterwards that they cannot today?
2. **What will they try next?** Write the example the way an author would. Then write the next three things that author will try. Where the answer is "that does not work", we are building a band-aid.
   A dialect that takes one distribution where people expect several is one; so is a validator that checks half of a branch.
3. **Where else would they expect it?** Every dialect, kind of record, step, file and output in which the same sentence makes sense.
4. **What belongs to it?** The way to undo it or switch it off, the reader of what it writes, the message when it is wrong.
5. **What is left out,** why, and what somebody sees who tries it. Would we come back to it within the year? Then it belongs in. "Nobody asked" and "it is a lot of work" are not reasons;
   the owner may still choose the smaller thing, and then the page calls it a band-aid.

6. **What does each promise cost?** Go through the page once more. For every promise that is not plainly easy, show the owner one example in which it could go wrong, and ask whether they need it at all. (30 December: the page promised every
   file format and daily portions, and called the second "the hard part". The owner first saw what that meant while the design was running, and gave half of it up.)

Ask in plain sentences, one question at a time, with an example and your recommendation. Do not ask what follows from an earlier answer.

## The page
The idea in one sentence · who it is for and what they gain · the example as an author writes it, and what comes out of it · what else works, as a short list · what is left out, and why · how we will see
that it is good: two or three things a person can try.

It fits on one screen. If it does not, it is two features, or it says how.

## Afterwards
Once the owner has said yes, set the note to `scheduled`, with their words as the reason. That is how a plan's control sees that the work can start. Nothing wakes control for it, so ask the owner to tell it, if a plan waits for this page.

Look for older notes with the same idea and close those that this one replaces, with the reason (`deferred`: features have no other word for it).

When a later stage finds that the page is wrong, or silent about something a person would notice and neither the page nor the way the like is done elsewhere gives a plain answer, the question comes back to the owner.
