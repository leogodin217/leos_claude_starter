# K12: a question says where the thing is and how to try it

Plan center, 2026-12-24, session center-k12, on starter main aa07cdc. Standard tier. How to use it: `docs/factory.md`, § Questions for the owner,
§ Entries and the owner's brief, § The status page. Code: `trying.py`; `questions.py`, `briefs.py`, `ui.html`, `writer.md`.

**Why.** The owner, on 2026-12-24, to "Is the sales review at the right level for newer learners?": "Where is the exercise currently? We may want to
add links, file paths or instructions on how to test for stuff like this." The place stood in `sources`, which no page shows, and the steps in control's terminal. Control
then asked again with the steps inside `why_now`: one run of text, nothing to copy, and the real path refused by the check of plain words, so control made a link in the home folder to
get round it.

## The form

```json
"try": {"where": "/home/x/shed/photos",
        "steps": [{"do": "Look at the side by the fence.", "where": "/home/x/shed/photos/side.jpg"},
                  {"do": "Count the grey boards.", "run": "cd ~/shed && ./count.sh", "see": "One number."}]}
```

A page finds it on a question (`asks --json`) and on a brief's decision (`brief show --json`), the same object, or no `try`. A page needs no other rule than: a `where` with http or
https in front may be a link; everything else is text to copy.

## Decisions

1. **Control says for every question whether there is something to look at** (`try`, or `"nothing"`). Of the ten full questions stored on 24 December three were about a thing to look
   at (the sales review twice, a page beside its mockup); in the question itself only the second try at the sales review said so. Lost: asking for it only when the question's words call for it ("try", "look", "open"):
   the question that started this has none of them. Lost: whenever `sources` name a file: most do, for a list or a plan. Lost: a warning (whoever forgets it does not see that it is
   missing). The same choice as `decides` and `touches` in K9.
2. **The words are the second look, and only against `"nothing"`:** a path, an address, "see for yourself", "have a look", "before you answer". On those ten they
   found the three and none of the other seven. "Open", "run it before" and "try it first" are not among them ("Open the shop on Sunday?", "Should we try it first in one shop?"), and of
   paths only those from `~/` or a folder such as `/home` ("Should the shop answer at /api/v1/orders?"). A wrong guess costs a rewording. Would change it: refusals of questions that
   had nothing to show.
3. **`"nothing"` is not stored.** A page then has one case less to know: `try` is an object or absent. Lost: keeping the word (each page and the brief's check would have to
   know a text where an object is meant).
4. **A command begins with `cd <whole path> &&`, and the kit refuses it otherwise.** Lost: a field for the folder beside the command (each page puts the two together its own way, and what is copied
   is not what is stored); trusting the sentence to say it (that is what went wrong). `&&` and not `;`: after `;` the command runs in the wrong folder when the first part fails.
5. **A step opens a thing or runs a command, not both.** With both, nobody can tell which comes first.
6. **The kit looks on this machine once, when the question is asked.** Paths, folders, and whether a shell in that folder finds the command (`type`, which runs nothing). Lost: running
   the steps (they may change things, and what they should show is for a reader); calling a web address (a step may be what starts it, and a request goes out); looking again at the brief's
   check (a brief copies what was asked, and its writer could not mend it).
7. **`where` and `run` are free of the plain words, `do` and `see` are not.** A real path is what it is; a sentence can be reworded.
8. **`~/` is written out in `where`, and left in `run`.** An editor or a file window does not know `~`; a shell does.
9. **The limits:** 8 steps, 200 characters for a sentence, 300 for a place or a command. The real question needs 6 steps, 106 and 93. Whoever needs more writes a page and names it.
10. **`where` is one place.** A step has its own. Lost: a list at the top (which of them is it about?).
11. **The status page opens an address in a new tab:** in the same one, a choice and words that are not sent would be gone.
12. **The brief's check refuses a `try` that is not the question's own,** as it does with the options: the kit puts it in for a brief that is written on request, so only a brief by hand can
   get it wrong.
13. **The check of a brief and of an entry stay one function.** What no page can draw is refused already when the entry is written, where control can still mend it. Lost: checking
   briefs only (the writer would be refused for what an entry says, and cannot change that).
14. **A promise that is not done has no `beyond` and no `asked`.** The page says of it "Nothing has been done, so there is nothing to compare", and beside it that something moved. All 17 briefs stored
   on this machine and the design studio's, and all 345 entries, pass the new check. The writer is not shown them on an older promise: it was held to tell them and refused for it, so no brief could have been written.
15. **A `letter` that leaves out an option is refused too,** though a page can fall back on the question: a question refuses it already, and one rule is easier to keep than two.
16. **In the quotes of a command `<b>` and `...` count as meant.** Lost: refusing them everywhere (`grep "<title>"` is a real command). A placeholder in quotes is then not found; whoever does
   the steps once finds it.
