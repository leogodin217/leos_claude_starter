# D5: old and new data are compared every night, and surprises are settled before a plan closes or data goes out

Plan center, item D5, the kit's half. Builds on D1 (`d1-statements.md`: the statement, the old copy) and D2 (the comparison, a
program outside the kit). Code: `tools/factory/comparing.py` (runs the comparison, keeps results, what is unsettled),
`gates.py` (closing a plan, a release, what readers have), and small parts of `entries.py`, `statements.py`, `nightly.py`,
`orient.py`, `guards.py`, `landing.py` and the note tool. Nothing happens until the project's configuration has a `[comparison]`.

**No sprint and no landing waits for a comparison.** `land` asks what it asked before.

## 1. The comparison, as the kit calls it

The configuration names a program. The kit calls it with files and never opens a dataset:

`<command> STATEMENT.json... --old FOLDER --new FOLDER --set NAME --json FILE`

Exit 0 or 1 with a result of the form `comparison/1` in FILE; anything else is "could not be compared", with what it said on
stderr. The kit decides which promises count, because it knows when each landed; the program does not ask the kit back.

**Which old copy, which promises.** Main is held against a promise that has landed while it is not finished, and after that while its
plan is open and its old copy is kept. Of these the one that began with the earliest copy names the old copy. With it come all that landed after that copy was
taken. The others are left out, each with the reason. A promise that has not landed is never held against main.

**Compared, and since when.** A result keeps when its new data was made: for a night, when the night began; by hand, the time of the
copy's oldest file. It counts for a promise only when that is after the promise's last landing, and of two results the one on newer data speaks.

## 2. What the kit takes in

| New | Where | What |
|---|---|---|
| `missed` | a promise's state | Done, but not as it said. Needs the field `missed`: `{what, detail}`, and `because` or `word` once it is settled, as `beyond` has |
| `asked` | in `data` | Questions whose answer readers rely on: `{"ask", "query", "set"?}` |
| `unit` | on a number in `data` | `cents` (told as $129.99), `percent`, or any word put behind the number |
| `landed` | on a promise, kept by the kit | When its last pull request was merged |
| `settled` | on a promise or problem, kept by the kit | Section 4 |
| results | `<state_dir>/comparisons/<dataset>/<id>.json` | The whole result with its surprises, who held it and since when. An entry names it as `file:<path>`. What the check of a release found stands in `<state_dir>/releases/<tag>.json` instead: these packs against what readers have is another question, and neither may hide what the other found |

What is stored today reads as before; every new field is optional. **In a brief** a missed promise stands under "Done, but not
as it said", with `missed` told like `beyond`. A page that does not know the state yet must not draw it as kept (finding 1).

## 3. In the night

After the check that `[comparison]` names, the runner compares each dataset with a wanted promise. A dataset without a copy in
that night's folder is told ("the night left no copy of shop") and not compared; so is a comparison that fails. Neither is a
signal, changes the night's status or stops it.

**Kept:** the result (7 to 50 KB); a night that finds the same as the one before adds only its date. The new copy, while
something in it is unsettled: whoever explains a surprise has to query both, and the world cannot be run again for it. It is
moved, not copied, one for each dataset. Everything else the night published is deleted at once, except a copy
whose comparison failed, which stays as long as the night does.

**A copy of a world that did not pass** (the check sets it apart, in a folder of its own) is never compared: its failed check is a
signal of its own already, and its data may be half made. The kit says that there is no copy, and where that one lies until the night is pruned.
The check has to put a copy in its place only when it is whole; then those of a check that ran out of time are good too.

## 4. A surprise, and when it is settled

The kit reads the surprises from the result. Each has a short key made from what was found (the promise, the table and columns, the
counts, the rows shown), so the same finding has the same key every night, and another count or another row is another one.

| Kind | Is |
|---|---|
| `missed` | A stated number, count or thing that must stay is not as stated or could not be measured; or nothing of it is there |
| `moved` | Something nobody stated |
| `answer` | A question has another answer, or none any more |
| `unstated` | Published data changed with no statement: a landing that overrode it, a landed statement taken back, a release whose data differs, comes or goes |

It is settled in one of three ways:

- **Explained:** `factory data settle ENTRY KEY... --because "<why>"`. Control's word, in plain words, with who wrote it.
- **Accepted by the owner:** `... --ask ID`. The question must be ruled on, and its answer must not be a session's. The kit copies the
  owner's words from the answer, and says where it came from. When the owner answered in the conversation there is only control's ruling that quotes
  them, as for every question; the record says that it is control who says so.
- **Fixed:** nobody says so. The next comparison no longer finds it.

The record goes on the promise it is told under. Where no promise states it, on a problem that control writes for it. The state and the words for
the owner stay control's: `factory data show SHOP --patch ENTRY` proposes them.

**A dataset is finished** when no surprise is unsettled and each of its promises has a state other than undone, says why it
missed or what else moved, and was compared: by a kept result, or by hand with `proof: compared` and a `file:` source.

## 5. The two gates

| | Closing a plan | A release |
|---|---|---|
| Command | `factory data check --plan P` | `factory data check --release TAG PACK...` |
| Yes when | Every promise about data of the plan is finished, and no landing of it changed data without a word | Each pack, compared now with what readers have, holds nothing unsettled; so does the list of packs |
| What makes sure | The note tool refuses to give the plan's note another status than an active one | The guard `release` refuses `gh release create` and `upload` for such a tag, unless these very files (by sha256) got a yes and nothing in the same command could change them first |
| And if passed by | `factory check`, `status` and the page name the plan until it is settled | nothing |

- **What readers have** is a record of the kit: `factory data released TAG PACK...`, after publishing, keeps the copies that went out and
  lets the ones before go. A release of other files than were checked is refused there too. The very first one is taken as it is.
  It also keeps which promises' changes the release showed. The others still count at the next one, whenever they landed.
- **Settings:** `close` and `release` are each `hold` or `warn`. With `warn` the reasons are told and nothing is refused; the guard still
  asks that the check was run, or nobody would see the warning.
- **A way through** when it cannot be settled (the comparison itself is broken): `--ask ID`, the owner's word, recorded with the
  reasons it covers. A new reason is not covered.

**What a gate cannot stop:** a note edited by hand (it is told afterwards); a release from the owner's terminal, the web page, `gh
api`, or a script that holds the command; a session without the hooks. A yes says the data did what was stated or somebody explained
it; whether the explanation is good is read, not checked. Exports are not compared: the program reads the base copies only.

## Decisions

1. **The kit picks the promises and passes files.** Lost: `--promise ID`, where the program calls the kit back: two programs in a circle, and the
   landing time, which decides who counts, is the kit's.
2. **`unit` is taken out before the call and put back into the result.** The program as it is refuses fields it does not know. Would
   change it: the program taking `unit`.
3. **Compared as long as the plan is open and the old copy kept, settled or not.** Lost: only what is undone or unsettled, as the brief has it: a later night could never
   open a settled one again. It costs seconds. Also lost: keeping every old copy until its plan closes (up to 159 MB each); what comes after a brief told the promise is
   found by the release's own check.
4. **A surprise's key holds its counts and rows.** Lost: table and column only (a second renaming of all users would pass as the first).
5. **Fixed is not something one can say.** Lost: a third word beside the others; it would open the gate on a promise to repair.
6. **The owner's words are copied from the answer.** Lost: `--word "..."` (control would speak for the owner). The kit does not judge what the answer
   says; it keeps it beside the surprise.
7. **A new field `missed`.** Lost: using `beyond` for both; a promise can miss and move something else, and D3 needs to tell them apart.
8. **Settling does not open or change the entry for a brief.** Control changes state and words, and that is what a brief tells. Lost: raw findings in a brief.
9. **The note tool holds the closing.** All plans were closed with it so far. Lost: a guard on edits (hooks see only Bash, and an edit has a hundred
   forms); a line in a checklist (nobody is stopped).
10. **The guard compares files, not names.** Lost: a yes per tag (other packs could go out under it); the kit running `gh` itself
    (it would own the release's steps, notes and undo).
11. **Release copies are compared again, always.** Lost: trusting last night's result by fingerprint: the file differs when the same data is published twice.
12. **Outside the gate's queue.** At most 2.5 GB for seconds, after the heavy check ended. Lost: an exclusive slot for each.

From the review of the whole diff (21 points; three it would have decided otherwise, taken):

13. **What a release's check found is kept with that check.** Lost: one store for both; an older pack then hid what main had, and a forgotten pack stayed open for ever.
14. **"Compared" holds from the time the data was made, against the last landing.** Lost: any result that ever named the promise.
15. **The guard wants the release in a command of its own.** Lost: judging what runs before it (`make`, `cp`); it would have looked at files that are replaced a moment later.

Kept against the review:

- **An answer in the conversation still counts,** marked as control's quote. Asking for a stored answer only would shut out an owner who says yes in the terminal,
  which every other question allows. Would change it: the owner.
- **A night whose check ran out of time is still compared.** The check puts a copy in its place only when that world passed, so what is there is whole.
