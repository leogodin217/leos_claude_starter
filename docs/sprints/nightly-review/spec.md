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

## Failure

Any failure (prepare, session, report, verification) is a log line, never a signal and never the night's status.
The last reviewed commit moves on after any attempt that ran, so one bad range is not retried forever; it stays
when the trees could not be prepared, or the night had no budget left.

## Off and out

Off: `on = false` in `[nightly.review]`. Out: `tools/factory/review.py`, `review_sandbox`, `tests/test_review.py`,
`Review`/`_review`/`_flag` in config.py, the lines marked `review` in nightly.py and cli.py, the table in
factory.toml, its paragraph in docs/factory.md.

## Trial before the build

Four merges, blind, same prompt: three with a known bug (composite all-of-pins seize filter; forge `--from/--to`
an hour early November to March; forge `versions.changes` as nanoseconds in a ranged export) and one with none
known. Measure found, missed, false alarms, minutes, tokens. Shapes the prompt; the build goes ahead either way.
