# Factory kit

A control session drives work through worker sessions: it reads plans, briefs workers, rules on their
questions, accepts their work and merges it. This kit is the part of that setup a script can carry:
liveness, the rules a script can check, a status page for the owner, and a way for the owner to answer.
It is general; a project tailors it with one TOML file.

Background and evidence: the vault research note *the control session as an accidental software factory*.

## Primitives

| Primitive | What it is | In this kit |
|---|---|---|
| Plan | Work items with dependencies; the factory's input | `plans.py` reads plan notes: numbered sections with checkboxes, or an `## Items` table |
| Worker | A session with a role, a brief, a workspace, a status file and a heartbeat | identity from `$FACTORY_SESSION` or the tmux name `claude-<name>` |
| Status | What the worker says it is doing: `<name>.md` of `key: value` lines | read from `status_dirs` |
| Heartbeat | What the hooks see, whether or not the model remembers to write | `hooks/factory_heartbeat.py` → `<state_dir>/beats/<name>.json` |
| Liveness | working, in tool, background, idle, needs input, stale, long tool, dead, blocked, ended. A session whose turn ended is still *background* while a Bash call it started runs (a child shell of its process), or while its fresh status says it waits on an agent or tests | `state.liveness` |
| Ask → decision | A question for the owner, and the ruling recorded for it | a worker's `ask:` line, or `factory ask` (question, options, recommendation, impact); answers in `<state_dir>/answers/` |
| Guards | The rules a script can decide from the command alone | `hooks/factory_guard.py` with `[[guard.rules]]` from the project config |
| Policy | Owner judgement no script can check | a file the project names (`paths.policy`); briefs point to it |
| Observer | Reads the state, shows it, carries the owner's answers back | `factory status`, `factory watch`, `factory ui` |
| Gate | One machine-wide lock for long and heavy runs: three slots, `--exclusive` takes all three, one parallel suite at a time | `gate` (source here; the project installs a copy where its sessions call it) |
| Timing log | One JSON line per gate run: repo, commit, command, mode, wait, wall, exit, peak RSS of the whole run, THP | `timing.py`, `factory timings` |
| Nightly | Heavy checks on each fleet repo's main, one at a time under `gate --exclusive`, from a systemd user timer | `nightly.py`, `factory nightly` |
| Signal | One problem a night found, keyed by repo + check + subject, triaged by the owner | `signals.py`, `factory signals`, `hooks/factory_signals.py` |

Not here yet, on purpose: a scheduler that starts ready items, briefs and pipelines per tier, and the
memory caps. Those stay in the project's control folder until a second project needs them.

## Configuration: three layers

1. **Workflow**: this kit (`tools/factory`, `tools/hooks/factory_*.py`). No project names in it.
2. **Project**: a `factory.toml`, kept in the project's coordinating repo:

   ```toml
   [project]
   name = "myproject"

   [paths]
   state_dir   = "~/.local/state/factory/myproject"   # beats, answers, asks (the kit writes here)
   status_dirs = ["~/.claude/handoffs/control/status"] # workers write <name>.md here
   decisions   = ["~/.claude/handoffs/control/DECISIONS.md"]  # "- YYYY-MM-DD HH:MM ruling" lines
   policy      = "policy.md"                           # relative to this file

   [plans]
   vault = "MyVault"         # via ~/.config/note.json; or dir = "/path/to/plans"
   folder = "plans"
   statuses = ["active"]

   [sessions]
   tmux_prefix = "claude-"
   control = ["control"]     # session names with the control role; all others are workers

   [liveness]
   stale_minutes = 15        # working, but no event for this long
   tool_budget_minutes = 45  # one tool call running longer than this
   screen_patterns = ["Please run /login"]

   [[guard.rules]]
   pattern = '\bgit\s+push\b'
   message = "do not push; control does that"
   roles = ["worker"]        # omit to apply to every factory session
   ```

3. **Machine**: `~/.config/factory.json` points at the project file:

   ```json
   {"default": "myproject", "projects": {"myproject": "/home/me/projects/coord/factory.toml"}}
   ```

   `$FACTORY_CONFIG` (a path) or `$FACTORY_PROJECT` (a name) override it per process.

## Commands

Run from `tools/` (or with it on `PYTHONPATH`): `python3 -m factory <command>`.

| Command | Use |
|---|---|
| `status` | Problems first, then running sessions (attention first), open asks, plan progress. Finished sessions are counted; `--all` lists them. `--json` |
| `check` | Validates the config, every guard pattern and the configured paths, and reports hook failures from the last 24 h. Exit 1 on any problem. Run it after editing the project config |
| `watch --timeout 30` | Blocks until a session needs attention or goes idle, or the owner answers; prints only that. Run it as a background task in place of screen-scraping watchers |
| `inbox [--mark-seen]` | Owner answers control has not picked up |
| `ask --session S --question Q [--option O]... [--recommendation R] [--impact I]` | Raise a structured decision; the same question twice is one ask |
| `answer <id> "<text>"` | Answer from the command line |
| `ui [--port 8765]` | The status page on localhost: progress, sessions, decisions needed (with an answer box), the last night and its signals, decisions and milestones |
| `timings [--window N] [--repo R] [--kind run\|export] [--json]` | Each timing-log series (repo + command) against the median of its earlier successful runs; `DRIFT` past `nightly.drift_pct` |
| `nightly run [--scheduled] [--only repo[:check]]` | One night (see below). `--scheduled` (the timer) applies the window and once-a-night rules |
| `nightly plan` | The night as a dry run: every step and command, nothing run |
| `nightly install-timer [--print]` | Writes `~/.config/systemd/user/factory-nightly.{service,timer}` and enables the timer |
| `signals [--all] [--json]`, `signals show <id>` | Untriaged, watched, promoted and dismissed signals (`--all`: closed too) |
| `signals dismiss <id> --reason R`, `watch <id>`, `promote <id> --note <slug>` | Triage. `<id>` may be the 8-character hash `signals` prints |

## Installing the hooks

Both hooks do nothing in sessions that are not factory sessions, add no context when they allow, and
fail open, so they are safe to register for every session in `~/.claude/settings.json`:

```json
{
  "hooks": {
    "PreToolUse":       [{"matcher": "*",    "hooks": [{"type": "command", "command": "python3 ~/projects/leos_claude_starter/tools/hooks/factory_heartbeat.py"}]},
                         {"matcher": "Bash", "hooks": [{"type": "command", "command": "python3 ~/projects/leos_claude_starter/tools/hooks/factory_guard.py"}]}],
    "PostToolUse":      [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 ~/projects/leos_claude_starter/tools/hooks/factory_heartbeat.py"}]}],
    "Notification":     [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 ~/projects/leos_claude_starter/tools/hooks/factory_heartbeat.py"}]}],
    "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "python3 ~/projects/leos_claude_starter/tools/hooks/factory_heartbeat.py"}]}],
    "Stop":             [{"hooks": [{"type": "command", "command": "python3 ~/projects/leos_claude_starter/tools/hooks/factory_heartbeat.py"}]}],
    "SubagentStop":     [{"hooks": [{"type": "command", "command": "python3 ~/projects/leos_claude_starter/tools/hooks/factory_heartbeat.py"}]}],
    "SessionStart":     [{"hooks": [{"type": "command", "command": "python3 ~/projects/leos_claude_starter/tools/hooks/factory_heartbeat.py"}]}],
    "SessionEnd":       [{"hooks": [{"type": "command", "command": "python3 ~/projects/leos_claude_starter/tools/hooks/factory_heartbeat.py"}]}]
  }
}
```

Running sessions pick up a settings change without a restart; a session shows `no heartbeat` only until
its next event.

**Failing open, but not silently.** A hook that cannot load the config, or meets a guard pattern that does
not compile, allows the call and records the failure in `~/.local/state/factory/errors.json` (one entry
per distinct failure, with a count). `factory check`, `factory status`, `factory watch` and the page's red
banner all report it, so a broken config cannot switch the guards off unnoticed.

## Timing log

The gate runs each command through `timing.gate_main` (it finds the kit at `$FACTORY_KIT`, default
the starter's main checkout, and runs the command bare when the kit is absent). The wrapper keeps the
gate's locks and output exactly as they were (the command inherits the lock descriptors), samples the
summed RSS of the command's process tree once a second, keeps the largest single process's peak exact
(`max_proc_rss_kb`, as `/usr/bin/time -v` reports it), passes the exit code through (`128+N` for a
signal) and appends one line to `[timing] log` (default `<state_dir>/timing.jsonl`). A run whose wrapper
is killed outright is folded into the log as `killed` by the next reader, from `<log>.running/`.
`$GATE_SERIES` names a series when the command line carries paths that change per run; `kind` and
`parent` leave room for other lines (the nightly writes `export` lines; `test` is reserved).

The command runs with `FACTORY_GATE_HELD=<mode>`. A gate called inside it (a kit script that gates its own
steps, run under an outer `--exclusive`) runs at once, untimed, when the held mode covers its own
(exclusive covers all, parallel covers slot and parallel, slot covers slot), and otherwise refuses with
exit 2: before this, a nested `--exclusive` waited forever on its parent's lock.

Install the gate by copying `tools/factory/gate` (its locks live beside the copy); test the copy, then
`mv` it over the old one.

## Nightly checks

```toml
[nightly]
store = "~/.local/state/factory/myproject/nightly"   # runs/, signals/, nights/, baselines/, metrics.jsonl
worktrees = "~/projects/worktrees"                   # nightly-<repo> under it
gate = "~/.claude/handoffs/control/gate"
at = "02:00"                 # the timer, and the start of the window
latest_start = "05:00"       # a scheduled start after this is a skipped night
yield_s = 30                 # pause between checks: a session waiting on the gate goes first
keep_nights = 3              # output dirs kept; records, signals and metrics are kept
window = 7                   # metric median over this many earlier points...
min_points = 3               # ...once there are this many
drift_pct = 20               # a rise past this on `persist` nights in a row: warn
persist = 3
large_pct = 50               # a rise past this at once: severe
floor_wall_s = 2             # rises smaller than these never count
floor_peak_mb = 64
coverage_drop_pt = 0.5

[[nightly.repos]]
name = "forge"
path = "~/projects/forge"    # the main checkout; never touched beyond `git fetch`
sync = "uv sync --locked"

[[nightly.checks]]
repo = "forge"
name = "suite"
reader = "pytest"            # pytest | clean-identity | real-emit | peaks
timeout_min = 25
command = "uv run pytest -q --cov=forge --cov-report=json:{out}/coverage.json"
[nightly.checks.options]
coverage = "{out}/coverage.json"
```

A night: per repo, `git fetch origin main`, then `<worktrees>/nightly-<repo>` is reset to origin/main
(detached, `clean -ffdx` keeping `.venv`) and synced; each check runs as
`GATE_SERIES="nightly <repo> <check>" <gate> --exclusive timeout <min> bash -c '<command>'` in that tree
(`{tree}` and `{out}` are filled in; kits' own inner gates must be switched off with `GATE=`, since a
nested `--exclusive` waits forever). A timeout is a severe signal, and the night goes on. The run record is
`<store>/runs/<night>.json`. A new repo joins by config alone; a new kind of output needs a reader in
`nightly.py`.

Signals (`signals.py`): correctness problems (a failing test, a clean export or golden that moved, a
real-emit step or MISSING) and failures or timeouts are `severe` at once; wall time and peak per check and
per export, and coverage, flag against the median of earlier nights only when the rise persists or is
large, and an open signal keeps the reference it opened with. A problem seen again updates its signal; one
not seen again by a check that ran to the end closes it. Dismissing keeps the reason, restarts a timing
series' median, and accepts what the signal carries (a clean-identity record into the baseline). Only
promoted signals become findings, with the vault note named.

The owner is reminded at session start by `hooks/factory_signals.py` (register it on `SessionStart`): two
lines when untriaged signals exist, nothing otherwise, and nothing in a session started with
`$FACTORY_ROLE` set (workers launched by control; `FACTORY_ROLE=worker rsession spawn ...` passes it on).

## Plans with items

A plan note may carry an `## Items` table; then progress counts items and the page marks the ones ready
to start (every dependency done):

```markdown
## Items
| id | unit | depends-on | tier | status | title |
|---|---|---|---|---|---|
| policy | ecosystem | - | authoring | done | Owner-policy file |
| hooks | starter | - | small | todo | Heartbeat and guard hooks |
| ui | starter | hooks | small | todo | Status page |
```

Without one, progress comes from the `## <n>. <title>` sections and their checkboxes (a heading with DONE
counts as done).

## Tests

`cd tools && python3 -m unittest discover -s factory/tests -t .`
