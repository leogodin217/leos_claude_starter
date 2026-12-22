# Nightly review: spec

**Owner, 2026-12-22 (plan finish, added scope):** a nightly correctness review of what merged that day, by
`claude -p`. Low risk: if it does not catch bugs, improve it or remove it. So: small, simple, easy to remove.
Standard tier. The replacement for mutants (finding *mutation-testing-found-no-code-bugs…*).

## What it does

After a night's heavy checks are reconciled and recorded, for each repo of `[nightly.review] repos` whose main
moved since the last reviewed commit (`<store>/review/state.json`):

1. **Trees.** In `<store>/review/<repo>/`: `new/`, a clone fetched by sha from the main checkout (no remote,
   no tag, nothing later than the new main), checked out at the night's main; `old/`, a worktree of it at the
   last reviewed commit. Each synced into its own `.venv` (`sync` per repo, default the nightly repo's).
2. **Session.** One `claude -p`, model and effort from `[launch]`, in that folder. Lenses: break the merged
   claims; regressions against the previous main; what authors and consumers read; whether the tests would
   notice. It writes `report.json`: problems, each with a pytest file it wrote in `new/`.
3. **Reproduction.** The kit copies each test into fresh trees and runs it itself. A problem counts when the
   test *fails* (a FAILED, not an error) on the new main and, for a regression, passes on the previous one.
   Reproduced: a nightly signal. Not reproduced: the night's log only.
4. **Log.** One line per review in `<store>/review/log.jsonl`; `factory nightly review` shows two weeks
   on one screen with each signal's triage (promoted = real, dismissed = not real).

A day with no merge starts no session. The first night seeds the last reviewed commit and reviews nothing.

## Containment (it runs unattended; text in a diff is data)

| What | How |
|---|---|
| Tools | `--tools Bash,Read,Grep,Glob,Edit,Write`; no agents, web or MCP |
| Settings, hooks, MCP | `--restricted`: user, project and local settings ignored; file tools confined to the scratch |
| Commands | `--permission-mode dontAsk`; Bash allows one prefix, `review_sandbox`; anything else is refused |
| Writes | `Edit`/`Write` allowed in the scratch, denied in `.git` and `.venv`; inside the sandbox only the scratch is writable |
| Sandbox | `unshare` user+mount+net+pid namespace: no network, `/home` `/mnt` `/tmp` `/root` `/run/user` hidden, the scratch and the venvs' Python put back (`.git`, `.venv` read-only), private `/proc`, fresh environment |
| Blind | no vault, handoffs, GitHub, other checkouts, transcripts (`--no-session-persistence`) |
| Credentials | environment rebuilt: HOME, PATH, LANG, USER, REVIEW_*; Claude's own login only, invisible inside the sandbox |
| Memory | the session under `memcap session_mb`; each command under `memcap command_mb` and `timeout command_min` |
| Minutes, tokens | per night, shared among the repos still to review; the kit kills the session at either; `end_by` too |
| Gate's rules | single tests and fixture worlds only (prompt + per-command caps); no gate taken, no example world, no real emit |
| Outputs | no commit, push, PR, vault note or message: none of those commands can run |

## Signal

Check `review`, subject the code the report names (`<path>::<function>`), severity warn, class correctness,
fingerprint = the subject: a problem raised again updates its signal, a triaged one stays triaged. The prompt
lists the review's earlier signals so it does not look for them again. Review signals never close by "not
seen again" (the review is not a check that re-runs everything). The reproduction is kept in
`<store>/review/repros/<signal id>/`.

## Docs (owner, 2026-12-22, added to the brief: doc work blocks no sprint)

- **(a) Do the docs still match the merged code?** The same session's fifth lens. A mismatch counts only with
  both quotes, the doc's and the code's; the kit confirms each is in its file at the new main (spaces aside,
  at least 20 characters), the doc is a document (`.md`, `.rst`, `.txt`, CLAUDE.md) and the code file is one
  the merges changed. Confirmed: a signal (class `docs`, subject `doc <path>: <code>::<function>`).
- **(b) Prune one oversized doc a night.** `[nightly.review.prune]`, its own switch, after the reviews and
  within what they left of the night's limits. First the listed docs (composite's `tick-dialect.md`, 269 KB),
  then the largest `.md` over `min_kb`; each version of a doc once. A separate session edits the doc in its
  clone and writes `PRUNE.md`: each removed part, and why nothing a reader needs is lost (where it still
  lives, or why it no longer holds); kept on purpose; statements that look wrong, left alone. The kit keeps
  `doc.patch` + `PRUNE.md` in `<store>/review/prune/<night>-<doc>/` only when the doc shrank, PRUNE.md says
  why, and the patch applies to main; a `prune` signal points control to it. Nothing is committed: control
  reads and lands it.

## Failure

Any failure (prepare, session, report, verification) is a log line, never a signal and never the night's status.
The last reviewed commit moves on once a session has run, so one bad range is not retried forever; it stays
when no session ran: the trees could not be prepared, the night had no budget left, or the kit crashed first.

## Off and out

Off: `on = false` in `[nightly.review]`. Out: `tools/factory/review.py`, `review_sandbox`, `tests/test_review.py`,
`Review`/`_review`/`_flag` in config.py, the lines marked `review` in nightly.py and cli.py, the table in
factory.toml, its paragraph in docs/factory.md.

## Trial before the build

Four merges, blind, same prompt: three with a known bug (composite all-of-pins seize filter; forge `--from/--to`
an hour early November to March; forge `versions.changes` as nanoseconds in a ranged export) and one with none
known. Measure found, missed, false alarms, minutes, tokens. Shapes the prompt; the build goes ahead either way.
