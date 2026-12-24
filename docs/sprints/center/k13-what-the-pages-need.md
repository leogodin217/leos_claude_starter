# K13: a question for each surprise, a link to a session, and sentences a page can show

Plan center. From what the owner's pages could not do for want of the kit (reports of center-h9 and center-h10) and from D5. Code:
`tools/factory/asking.py`, `links.py`, and small parts of `entries.py`, `questions.py`, `comparing.py`, `briefs.py`, `writer.py`, `procedures.py`, `listening.py`. The guide:
`docs/factory.md`, § Questions for the owner (A question about an entry) and § What a session does, for a page.

## 1. A surprise is a question

What nobody mentioned about a change to data, and a promise that missed, waits for a word. Control gave it, or asked the owner in a question that nothing tied to the
promise; the page could offer no button. Now:

| Step | Who | What the kit does |
|---|---|---|
| `factory ask --about ENTRY --file F` | control | fills the question from the comparison, registers it, and changes the promise: state, rows, what missed or moved, and `ask` |
| the answer | the owner, on a page | as for every question |
| `factory record --ask ID "..."` | control, as for every question | puts the answer on the promise as the owner's word; a yes settles the surprises it was about |

Before, control wrote the promise, wrote and registered the question, named it on the promise, and after the answer recorded the ruling, settled each key and wrote the word.

**Where the link between the two is kept.** The promise has `ask`. The question has `about`: the entry and the keys of the surprises, as they were when it was asked. So a surprise that
is found between the question and the answer is not settled by it: the owner has not seen it.

**A yes is an option, not a reading.** Only the option `fine` accepts and settles anything. Words alone, or "Not what I meant", are put on the promise as they are, and it stays open (`not_accepted`); whether words accept something is control's to
say, with `data settle --ask`, as before.

**The word goes only on what the owner was asked about.** An entry keeps its changes. A part of the promise that changed after the promise began to name the question gets no word, and `record` says so.

**No answer is lost in silence.** An earlier question whose answer control has read and not ruled on is not replaced; a ruling on a question that its entry does not name says that the answer is nowhere. One `ask --about` runs at a time.

## 2. A link to a session: what is dependable

Looked at on 2026-12-24, Claude Code 2.1.358, in the records of five running sessions and in one throwaway session of its own.

| Where | Found |
|---|---|
| `~/.claude/sessions/<pid>.json`, `bridgeSessionId` | Right in all three running sessions that had Remote Control on: `https://claude.ai/code/` and the id is the address that Claude Code itself had printed in each. Not there in the two that had it off |
| the same, in the throwaway session | Not there before `/remote-control`. There after it. The same after `/clear`, with the new conversation's `sessionId`. Null a second after "Disconnect". Another id after the next connection. The file was gone after `/exit` |
| files of processes that are gone | Some stay, with the last id, as after a shutdown. 18 lay there, back to July |
| `CLAUDE_CODE_BRIDGE_SESSION_ID`, the documented way | **Wrong here.** A session started in tmux from another one inherits that one's value: in the session that wrote this, which had no address, it named the one of another plan's control |
| the transcript (`bridge_status`) | Right, but it does not say when the connection ended. In 4 older conversations a later line empties the id |
| the screen (what `rsession spawn` reads) | Right when it is printed, then it scrolls away |

So the record is used, and only when its pid, its start time and its conversation are those of the session's heartbeat, and the process lives. Not tried: what the record says while the network is away;
the address is the same session's then too.

**What it does not give:** sessions that `launch` starts have Remote Control off, so "Discuss" finds no link for them, only for a control in which the owner turned it on. Turning it on for all is a setting of Claude Code or a flag in
`[launch]`, and the owner's to decide: every session would then stand in their list on claude.ai.

## 3. The kit's sentences

A sentence that reaches a page is shown as it is: no markdown, and what the owner types stands in quotation marks: type “/control shed” there. It is so in `listening`, in why a brief
was not written, and was already so in `stopped`. Commands for control, in a terminal, keep their backticks.

## Decisions

1. **One command, under `ask`.** Lost: `data ask` (a promise that missed need not be about data, and it is the same file, flags and checks as `ask`); `data settle --ask-owner` (settling is what follows the answer).
2. **The kit fills in what the records say, and names what they do not.** Lost: a whole question written by the kit (it would recommend something and say "nothing else is touched" without anybody having looked);
   only the id tied to the promise (three steps stay three).
3. **Two options, "Fine" and "Not what I meant",** the words of the owner's page. Lost: a small question to accept (it would go through with "accept both", and a surprise is what the owner did not expect). Control may still make it one.
4. **`about` on the question, `ask` on the promise.** Lost: the keys on the promise (a question that takes the place of another would leave the old keys there, and a page could not go from a question to its promise).
5. **The word is put there when control records the ruling.** Lost: at the answer (nobody would have read it, and a promise would be closed while control does not know); working it out at each reading (a brief copies entries, and they must hold what was said).
6. **"Not what I meant" leaves the surprises and the promise open.** Lost: settling them as answered (the gate would open on data the owner has just refused); closing the promise with their word on it (first built so; a promise that is not about data has
   no surprise to hold it, and the refusal would have been told once and forgotten).
7. **An answer in the conversation is not put there by the ruling.** The kit sees only control's sentence and cannot know whether it is a yes. `data settle` does it, and says whose words they are.
8. **The owner's words are not held to the plain words of an entry** once they are copied there. Lost: refusing the entry's next change because of how the owner speaks.
9. **The kit puts the question of a promise into the brief; one without it is a warning, a wrong one is refused.** Lost: leaving it to the writer (an id is nothing to be creative about); refusing a brief that lacks it (first built so; a question asked
   while a brief is being written, or one that no decision can ask, then kept the owner from the whole brief).
10. **No link when in doubt, and no reason given.** Lost: a field that says why there is none (nobody asked for it).
11. **Quotation marks in the text.** Lost: a field with the text to type beside the sentence (no page draws it, and the sentence already says where to type it); backticks as the rule, with every page translating.

12. **What a comparison found stands in the question in the comparison's own words,** behind whatever evidence control gives, and is not held to the plain words. Lost: control's evidence alone (a yes would settle what the owner was not shown).
13. **"Asked about as it is" is read from the entry's changes.** Lost: the asked text on the question (a second copy of it to compare, and pages would find it beside the first).

A fresh reader went through the whole diff once and found 16 points; all are taken, and 6, 9, 12 and 13 come from them.

## For the comparison (outside the kit)

It refuses the field `unit` of a number, so the kit takes it out before the call and puts it back into the result. It should accept, on each of `numbers`, an optional `unit`: a text without a line break; and give it back on that number in
the result. With `cents` it should say $129.99 in `rows` and in `patch.rows`, with `percent` 67.5 %, with any other word the number and the word. The kit's form of a statement is in `statements.py` (`amount`). Then `_statement` and `_put_units` in
`comparing.py` can go.
