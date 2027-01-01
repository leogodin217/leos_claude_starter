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
| Heartbeat | What the hooks see, whether or not the model remembers to write; with the pid and start time of the Claude process the latest event came from, so a session resumed in a new process is not shown dead; and when its turn began | `hooks/factory_heartbeat.py` → `<state_dir>/beats/<name>.json` |
| Liveness | working, in tool, background, idle, needs input, stale, long tool, dead, blocked, paused, ended. A session whose turn ended is still *background* while a Bash call it started runs (a child shell of its process), or while its fresh status says it waits on an agent or tests. *Long tool*: a command runs for longer than `tool_budget_minutes`; a live `factory watch` never counts as one. *Blocked*: its last turn failed and somebody has to help, or the screen shows one of `screen_patterns` (below). *Paused*: it hit a usage limit and goes on by itself (§ A turn that was cut short) | `state.liveness` |
| Ask → decision | A question for the owner, its answer, and the ruling recorded for it (§ Questions for the owner) | `factory ask`, or a worker's `ask:` line; `<state_dir>/asks/`, `answers/`, `rulings/`; `questions.py` says what one holds |
| Entry | One plain-word note when something lands, breaks or is promised, and one for each step of a plan's road ahead, written by control straight after reading the report | `entries.py`, `factory entry`; `<state_dir>/entries/` |
| Statement | What work on data says beforehand will change, in a form a script can hold against the result: the `data` field of a promise entry | `statements.py`; `factory entry check` |
| Old copy | A dataset as it was when a promise about it was made, kept until a brief told what changed | `copies.py`, `factory copy`; `<state_dir>/copies/` |
| Surprise | What a comparison of old and new data found that nobody stated, or that is not as stated; open until somebody explains it, the owner accepts it, or it is gone | `comparing.py`, `surprises.py`, `factory data`; `<state_dir>/comparisons/` |
| Brief | What the owner reads: one checked JSON file, written from the entries when the owner asks (not a session's brief, which control writes) | `briefs.py`, `factory brief`; `<state_dir>/briefs/` |
| Guards | The rules a script can decide from the command alone | `hooks/factory_guard.py` with `[[guard.rules]]` from the project config |
| Policy | Owner judgement no script can check | a file the project names (`paths.policy`); briefs point to it |
| Observer | Reads the state, shows it, carries the owner's answers back | `factory status`, `factory watch`, `factory ui` |
| Gate | One machine-wide lock for long and heavy runs: three slots, `--exclusive` takes all three; runs are admitted first come, first served, whatever their kind; parallel suites share the slots, or run one at a time when the machine is quiet; a run killed for memory is re-run once | `gate` (source here; the project installs a copy where its sessions call it) |
| Timing log | One JSON line per gate run: repo, commit, command, mode, wait, wall, exit, peak RSS of the whole run, THP; and per pytest session outside a gate run (counts, failures, slowest tests) | `timing.py`, `pytest_runs.py`, `pytest_plugin/`, `factory timings` |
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
   screen_patterns = ["Please run /login"]   # blocked: Claude Code itself says this at the end of its conversation, or
                             # it stands anywhere on the screen of a session that is stale or sends no heartbeat

   [[guard.rules]]
   pattern = '\bgit\s+push\b'
   message = "do not push; control does that"
   roles = ["worker"]        # omit to apply to every factory session

   [[guard.rules]]
   check = "rm"              # a named check (factory/guards.py) in place of a pattern
   message = 'rm takes a literal path, or "${VAR:?}" of a variable set in the same command'
   ```

   Optional, for the owner's brief: `[brief]` with `words` (the project's record words a brief, an entry or a question for the owner may not
   use, beside the kit's own) and `[[brief.repos]]` (`name`, `path`, `main`: repos whose landings a brief must tell although `land`
   does not land in them; every `[[repos]]` entry is told anyway). And `[comparison]` (§ Old data against new).

   A rule is a `pattern` (a Python regex on the command) or a `check`: a reading in `factory/guards.py` for what
   a pattern cannot say. A check's refusal names the case, then the rule's `message`. `factory check` reports a
   rule with both, neither, or an unknown check name; the hook skips such a rule and records it. There are two:
   `release` (§ Old data against new, The two gates) and `rm` (finding *a-pretooluse-hook-should-enforce-the-rm-rule-the-briefs-could-only-state*), which
   refuses: a command substitution in a target; rm in a for/while/until loop, through xargs or parallel, or as
   find's -exec; an unguarded variable in a target (`$X`, `${X}`, `${X:-y}`), or `"${X:?}"` of a variable the
   command does not set earlier (or sets from a command substitution other than `mktemp`); rm after another
   command and `;`, a newline, `||`, `&` or `|` (`&&`, and a bare assignment before it, pass); `rm -r` of `/`, `~`,
   `$HOME` or a folder above it, a repo root (a folder holding `.git`, judged from the event's cwd) or a `.*` glob;
   a brace expansion in a target, or a tilde form other than `~` and `~/` (`~+`, `~user`); a command name computed
   at run time that may be rm (`"$RM"`, or `$c` after `c=rm`). It reads `bash -c`, `sh -c`, `eval` and a command
   substitution's body the same way, counts a shell run by find -exec or xargs whose script mentions rm as rm, and
   skips here-document bodies (inside `$(...)` too), comments and quoted text. What it cannot read it refuses when
   the command mentions rm. `rm -d` is not judged: it removes only an empty folder.

3. **Machine**: `~/.config/factory.json` points at the project file:

   ```json
   {"default": "myproject", "projects": {"myproject": "/home/me/projects/coord/factory.toml"}}
   ```

   `$FACTORY_CONFIG` (a path) or `$FACTORY_PROJECT` (a name) override it per process.

## Commands

Run from `tools/` (or with it on `PYTHONPATH`): `python3 -m factory <command>`.

| Command | Use |
|---|---|
| `status [--plan P]` | Problems first, then running sessions (attention first; `[plan]` after a planned session's name), open asks, plan progress. Finished sessions are counted; `--all` lists them. `--json`. `--plan`: only that plan's sessions, asks, rulings and progress |
| `check` | Validates the config, every guard pattern and the configured paths, says which hooks are missing from `~/.claude/settings.json` or differ (§ Installing the hooks), and reports hook failures from the last 24 h. Exit 1 on any problem. Run it after editing the project config |
| `watch [--plan P] [--timeout MIN]` | Blocks until a session needs attention, goes idle or ends a turn with a new `Control session:` report (also while something it started still runs), or the owner answers and no listener tells control (§ Listening for answers); prints only that. New is a report that the plan's last `wake` did not print; before any wake, and without `--plan`, one that came after the watcher began. A session that another worker leads wakes it only when it is blocked or needs input. It has no time limit unless `--timeout` gives one. Run it as a background task, while workers run, in place of screen-scraping watchers. `--plan`: that plan's sessions and answers (factory problems always). Control sessions are never watched. While it runs it is registered in `<state_dir>/watchers/<pid>.json` (the watch guard reads it). A Bash call a session runs in the background past `tool_budget_minutes` ("long tool") wakes it once: the command goes into `<state_dir>/long-background.json` (kept 7 days), and the session going back to waiting on it later wakes no watcher; another command wakes once too. When it exits on a change (not on "no change") it writes the plan's woke stamp `<state_dir>/woke/<P>.json` (without `--plan`: every controlled plan's) and its last line is `next: factory wake --plan P` |
| `listening [--plan P] [--json]` | Whether each controlled plan's control hears of an answer at once: since when, or why not (below) |
| `inbox [--mark-seen] [--plan P]` | Answers control has not picked up, each with where it came from; `--plan`: only that plan's (an answer is stamped with its ask's plan; older answers without one show only unfiltered) |
| `ask --plan P --session S --file F [--replace ID] [--json]` | Register a question for the owner from JSON (`-`: stdin); prints its id. Refused, naming everything missing, when it lacks what its weight needs. Its plan is the session's (`--plan` for a session the kit does not know; another plan than the session's refuses) |
| `ask --about ENTRY [--file F] [--key KEY]... [--draft] [--replace ID] [--json]` | Ask about a promise that waits for the owner's word, in one step: the kit fills the question from what the comparison found, and the promise names it (§ Questions for the owner, A question about an entry) |
| `ask --session S --question Q [--option O]... [--recommendation R] [--impact I] [--plan P]` | The short form, for a question that is not going into a brief |
| `asks [--plan P] [--all] [--json]`, `asks show ID [--json]` | The questions that are open, answered, or picked up without a ruling (`--all`: every one), and where each stands |
| `asks withdraw ID --reason R` | Take a question back |
| `answer <id> ["<words>"] [--option O] [--file F] [--plan P] [--json]` | Answer from the command line: an option, words, or both. `--from owner-page` is the page's host's |
| `entry check\|add\|set\|withdraw\|list`, `brief check\|add\|list\|show` | The owner's entries and briefs (below) |
| `brief write\|status\|read` | A brief when the owner asks, where it stands, and what they have read (below) |
| `copy list\|remove` | The old copies of datasets that promises hold (below) |
| `data list\|show\|compare\|settle\|check\|released` | Old data against new: what is not settled, and the two gates (§ Old data against new) |
| `ui [--port 8765]` | The status page on localhost (below): a section per controlled plan, then the fleet's shared parts |
| `quiet [on\|off\|status]` | The owner needs the machine: while on, new gate runs use 6 workers and one parallel suite runs at a time; suites already going finish. `status` shows the state too |
| `remote run [--on M] [--exclusive\|--parallel] -- <command>`, `remote wait\|stop ID`, `remote status [--json]` | A heavy command at this worktree's commit on another machine (§ A second machine) |
| `timings [--window N] [--repo R] [--kind run\|export] [--json]` | Each timing-log series (below) against the median of its earlier successful runs; `DRIFT` past `nightly.drift_pct`. pytest sessions are not series |
| `timings --pytest [--repo R] [--json]` | Per repo and branch: wall time in pytest sessions (gated ones included), in gate runs, and in either; each with overlaps counted once, and the span from first start to last end |
| `timings --slowest REPO [--window N] [--json]` | The 20 slowest tests over REPO's last N pytest sessions that ended (default 20; a killed one has no durations): each test's median, max and last duration over the sessions whose 20 slowest name it |
| `nightly run [--scheduled] [--only repo[:check]]` | One night (see below). `--scheduled` (the timer) applies the window and once-a-night rules |
| `nightly plan` | The night as a dry run: every step and command, nothing run |
| `nightly install-timer [--print]` | Writes `~/.config/systemd/user/factory-nightly.{service,timer}` and enables the timer |
| `nightly review [--nights N] [--json]` | The nightly review's log on one screen: per review, merges read, problems raised and reproduced, doc mismatches confirmed, their triage (real, not real, open), minutes and tokens; then the prune proposals |
| `signals [--all] [--json]`, `signals show <id>` | Untriaged, watched, promoted and dismissed signals (`--all`: closed too) |
| `signals dismiss <id> --reason R`, `watch <id>`, `promote <id> --note <slug>` | Triage. `<id>` may be the 8-character hash `signals` prints |

Control's procedures (design and decisions: `docs/sprints/control-scripts/design.md`). Each that changes anything
takes `--dry-run`: the checks run, each step prints its exact command line, nothing is written. A plan is named by
`--plan` (short name, slug or unique prefix) only when several are controlled; a session's plan comes from its record.
Exit codes: 0 done, 1 refused or failed, 2 usage or config error, 3 waiting (re-run to resume; after "THE OWNER MUST ANSWER"
from `launch` or `relaunch` everything is done, and there is nothing to run again).

| Command | Use |
|---|---|
| `launch [--plan P] <name> <worktree> <brief> [--model M] [--effort E]` | Starts a worker in tmux (`FACTORY_ROLE=worker`, `FACTORY_PLAN`), on the model and effort of `[launch] command` unless told others (a relaunch keeps them). Called by a worker of the same plan, it records that one as the new session's `lead`: the session reports to it, and `watch` and `wake` leave it to the lead while that runs, unless it is blocked or needs input. It does: the repo's MCP servers off for the worktree, the base brief (relative: to the plan's control folder) plus the identity line; writes the session record. Then it looks, for at most 20 s, whether Claude Code asks to trust the folder: that is the owner's to answer, so it is left standing, launch says "THE OWNER MUST ANSWER" with the command to get there, and exits 3 (the session is launched; nothing to run again). `status`, the page and `watch` show it as "needs input" |
| `relaunch <name> <sha> [--name N] [--note T]...` | At `HANDOFF READY <sha>`, with `<handoffs>/<branch>/HANDOFF.md` naming the sha (the branch's name, not the sprint's: a base brief names this path): pushes the branch as a backup, stops the session, closes its status file, writes the continuation, launches the next session in the same worktree. Refuses while sessions that it started still run. Resumable |
| `end <name>` | Stops a worker session whose work is over, closes its status file and ends its record; worktree and branch stay, and uncommitted paths are named. A worker ends only the sessions it leads |
| `handover [--plan P] --note T... [--override R]` | Control's own end: a fresh control session takes the plan over (§ Control hands over) |
| `check-goldens <name> [--allowed FILE]` | The branch's golden moves since `merge-base(main, HEAD)`, judged against `<control>/allowed/<branch>.toml`. Globs are fnmatch (`*` spans folders); `**/`, and `*/` as a whole folder, also match no folder (`*/sidecar` takes a top-level `sidecar`). Exit 1 on a move not allowed, 2 on a bad allowed file. A repo with `goldens = []` needs no allowed file: it passes with "no goldens declared for <repo>". Names the published datasets that change (`data = true` below) |
| `land <name> <sha> --title T [--override R]` | At `READY FOR ACCEPT <sha>` (the latest report that says it; later reports are named, not in the way): every check first (no session that it started still runs; on a `ci = "local"` repo, a passing run of each `land_gates` series at the sha in the timing log, an entry that names the landing, which `--override` does not cover, and a statement for each published dataset the branch changes, below); the tip may be the sha plus only the removal of the one `docs/sprints/<x>/` folder the branch added, named in the check and the DECISIONS line; then PR, CI or local gates, merge, the PR's number put in the entries, clean-up, one DECISIONS line. Resumable; exit 3 while CI is pending |
| `record [--plan P] ["<text>"] [--ask ID]... [--item ID --status todo\|doing\|done]...` | A DECISIONS line and Items status cells, all or nothing. `--ask` marks a question ruled and ends the line with `(ask <id>)`; when an entry names the question, the owner's answer is put on it (§ Questions for the owner, A question about an entry) |
| `report <name>` | The session's last `Control session:` text, with its transcript and time (land and relaunch read the latest that gives their verdict) |
| `orient [--plan P] [--mark-seen]` | Where a plan stands, for control starting or waking: its files to read and the kit command, its Status and Items, live watchers (or, while a worker runs, the commands to start one), whether control listens, inbox, open asks and picked-up ones without a ruling, what a comparison of its data left to settle, the old copies it may remove now, the vault's open questions for the plan's repos (age, title, slug; when `[plans] vault` names one), each session (liveness, worktree, branch, phase, the first line of its last report and its age), an older control still running, and "beside you": the other plans' running sessions. Without `--plan` and several plans controlled, it lists them. Read only; `--mark-seen` marks the plan's answers seen |
| `wake [--plan P] [--dry-run]` | Control's wake in one command: what `orient --plan P --mark-seen` shows (the inbox answers, now marked picked up, and the open asks), then each session of P whose liveness or report changed since the last wake (the busy states working, in tool and background count as one), each with its status file's phase, waiting on and ask and its whole latest report (a report already printed by the last wake is named, not printed again), the sessions gone and unchanged since, the sessions that another worker leads by name only, and, while a worker runs that nobody watches, the exact commands for the next watcher. Writes the plan's wake stamp `<state_dir>/wakes/<P>.json` (when, and what each session showed). Read only otherwise; `--dry-run` writes no stamp and marks nothing seen |
| `finding <slug>` | A vault note printed whole, its Log included, after its path: the slug or a unique prefix, resolved by the note CLI's `path` (the note CLI of the kit's repo) in the vault `[plans] vault` names. Read only. Exit 1 when the slug is unknown or ambiguous (the note CLI's words), 2 when the config names no vault |

## Plans under control

A plan is **controlled** when its status is one of `[plans] statuses` and its note carries three frontmatter fields
(all three or none; `note set`, `note lint` and `factory check` judge them by one function, `plans.control_problems`):

| Field | Value | Rule |
|---|---|---|
| `control` | the plan's control folder | an existing folder holding the layout below; no other plan's |
| `short-name` | what commands and `/control` take | lowercase letters, digits and dashes; no other plan's |
| `handoffs` | where a sprint's `<handoffs>/<branch>/HANDOFF.md` lives (the branch's name, which relaunch reads) | an existing folder |

The control folder's layout (`factory check` names what is missing):

| Path | Holds | Written by |
|---|---|---|
| `STATE.md` | Operating state only: running sessions, standing rulings in force, the folders the plan made, the next action. What its sessions follow is the policy file (`paths.policy`). No question for the owner: those are registered (`factory ask`) and named by id | control |
| `DECISIONS.md` | `- YYYY-MM-DD HH:MM <ruling>`, one line each; the plan's archive when it closes | `factory record`, `relaunch`, `land` |
| `status/<session>.md` | Each session's status | the session; `relaunch`, `land` and `end` close it |
| `briefs/` | `<sprint>.md` base briefs; `<session>.md` continuations | control; `relaunch` |
| `allowed/<branch>.toml` | The branch's allowed golden moves; with only `repo = "<repo>"` in it, none. `land` refuses without it in a repo that declares goldens | control |
| `HANDOVER.md` (once there was one) | What the last control that handed over knew and no file said; `orient` names it with its age | `handover` |
| `archive/` (optional) | Earlier files kept for history | control |

Each controlled plan's `status/` and `DECISIONS.md` join `paths.status_dirs` and `paths.decisions` (read at first use;
the hooks never need them), so a new plan's sessions show without a config edit. A session's plan is its launch record's
(`<state_dir>/sessions/<name>.json`), else its heartbeat's (`FACTORY_PLAN`), else the plan whose `status/` holds its
status file.

**Control of plan P** is the session named `control-P`. It is identified by the identity cache, `FACTORY_ROLE=control`
with `FACTORY_PLAN=P`, the name `control-P` (tmux or `FACTORY_SESSION`), or the prompt `/control P` (`/control` alone
when one plan is controlled): the heartbeat hook records that session as control of P, unless `FACTORY_ROLE=worker` or
the prompt carries `--dry-run`. `/clear` ends it, however the session became control, until `/control P` is typed again: the
conversation no longer holds the skill. Of several controls of one plan the last to type `/control P` **holds** it: only
that session writes `beats/control-P.json`, is woken, is held to its wakes, and marks P's answers as read (`wake`, `orient
--mark-seen` and `inbox --mark-seen` refuse anywhere else while it lives; without marking, anybody may read). When it ends or dies, the next one that
does something holds the plan.

**The `/control` skill** (`.claude/skills/control/`) starts a control session: `/control P`. It orients, starts a
watcher while workers run, reads the plan's state, reports to the owner and goes on with STATE.md's next action. It holds no fleet facts:
those come from `orient`. `factory` beside it runs the kit found from its real location. `/control P --dry-run` is a
trial that only reads. Install: `ln -s <starter>/.claude/skills/control ~/.claude/skills/control` (or wherever the
user's skills folder links).

### Control's configuration

```toml
[launch]
command = ["claude", "--dangerously-skip-permissions", "--model", "<model>"]   # first word found on PATH

[[repos]]                       # a repo control lands work in; a session's repo is the one whose main
name = "starter"                # checkout's .git is its worktree's common git dir
path = "~/projects/leos_claude_starter"
main = "main"
# system_prompt = ".claude/custom-system-prompt.md"   # optional: absent, sessions run on Claude's default prompt
ci = "local"                    # "local": land merges on local gates; "required": on CI (ci_check, ci_wait_min)
land_gates = ["factory kit"]    # timing-log series with a passing run at exactly the landed commit
goldens = []                    # [[repos.goldens]] glob + format ("json" | "file"), or none; data = true: each
                                # file is the fingerprint of the published dataset it is named after
```

On a `ci = "required"` repo, land reads every check of the pull request (`gh pr checks`), whatever workflow it
belongs to, not only `ci_check`: it waits while any still runs (exit 3 past `ci_wait_min`), and stops at once,
naming each, when any failed, errored, timed out or was cancelled, even while others still run. A cancelled
check did not verify the commit, so it stops the landing like a failure; re-run it and re-run land. A skipped
check (a job whose `if:` left it out, such as an empty Datasets matrix) did not run and stops nothing, except
`ci_check` itself, which must pass. The DECISIONS line counts what passed and names what was skipped. A
`ci = "local"` repo does not read CI at all: its landing rests on its local gates, and its CI may not start.

The starter's own land gate is the kit suite, run through the gate with a series name so the timing log records it
at the commit: `cd tools && GATE_SERIES="factory kit" <gate> python3 -m unittest discover -s factory/tests -t .`
(about a minute, one slot).

### Control hands over

```toml
[control]
handover_tokens = 500000   # from this size of its conversation on, a session hands over; without [control], nothing is said
```

A control session that runs for hours fills its conversation. Where the owner turned Claude Code's automatic shortening
off, it stops at the model's limit in the middle of its work ("Prompt is too long"), and nobody watches the workers
(2026-12-28: 978,000 tokens after eleven hours). So a control ends before that, in good order, and a fresh one goes on.
A worker is told the same after a command, in the middle of its turn, and again each time it grew by 50,000 tokens; how it
hands over, its skill says.

- **How large it is** the kit reads from the session's transcript: the usage beside its last answer (`handover.size`).
  `factory wake` prints it. At `handover_tokens` `wake` says HAND OVER, and the Stop hook (`factory_watch_guard.py`)
  blocks the turn's end once with the command, and again each time the conversation grew by 50,000. It may still end a turn, to wait for
  something that has to finish first.
- **What control does** is in its skill (§ Handing over): nothing new, finish what only it holds, write down the rest.
- **`factory handover`** refuses, with nothing done, unless it runs in the session that holds the plan, with a note, with no
  background command of that session running (its watcher aside), with a STATE.md saved after the last wake and the last
  DECISIONS line, and an hour or more after the plan's last handover (`--override` with a reason), so that sessions
  cannot go on starting each other. It does not see helpers inside the session (subagents): the skill tells control to wait for those.
- **Then** it writes `HANDOVER.md`, starts `[launch] command` in tmux session `<tmux_prefix>control-P`, in the folder control ran in, with
  Remote Control under the name `control-P` and the prompt `/control P`, and waits until that session holds the plan. It appends one
  DECISIONS line and writes `<state_dir>/handovers/P.json`.
- **The name is always the live control's.** One that ran in tmux itself is renamed `retired-<tmux_prefix>control-P` and can be read
  until the next handover, which stops it. A control in the owner's own terminal is left open there.
- **When the new session does not take the plan over** within 90 s, it is stopped and the old one stays control.

## Questions for the owner

Control registers every question for the owner with `factory ask` when it arises, in plain words. The owner answers it on
a page, or in the conversation. Design and decisions: `docs/sprints/center/k2-questions.md`.

**What one holds.** The names are those of a brief's `decisions`, so a brief writer copies them:

| Field | `weight: large` | `weight: small` | |
|---|---|---|---|
| `question`, `recommended`, `because`, `sources` | needed | needed | `recommended` is an option's id; for a small one without options, the id of the answer to accept (`yes`) |
| `why_now`, `options`, `evidence`, `waiting_costs`, `discuss` | needed | may | `options`: two or more, each `id`, `label`, `result`; `evidence` and `sources` are lists |
| `say` | may | needed | the recommended answer as a sentence; with options, the recommended one's label |
| `recommended_by` | may | may | whose recommendation, when not control's; filled in with the session's name when another session asks |
| `decides` | may | needed | how many things it settles that the owner could want to answer differently. More than one is refused in a small question, and `whole_list` must say where all are listed (`file:<path>`) |
| `touches` | needed | may | what else changes with it ("Nothing else." after a look) |
| `try` | needed | needed | where the thing is and how to try it (below), or `"nothing"`: there is nothing to look at, open or run |
| `short`, `letter`, `road`, `invented`; on an option `fact`, `also`, `no_work`, `road` | may | may | what the pages can use (the brief's `format-requests.md`). A `road` names steps by their entries' ids, and one that is not there is refused |

Its texts are in plain words, by the same check as a brief's (`words.py`, and `[brief] words`): a question with a PR
number, a hash, an item code or a record word in its text is refused, and so is "tonight", "this morning" or "tomorrow": it is read on
another day, and a brief copies it word for word. The short form is not checked.

**Where it is, and how to try it.** `try` is an object with two fields, both needed. Design: `docs/sprints/center/k12-where-and-how.md`.

```json
{"where": "~/shed/photos",
 "steps": [{"do": "Look at the side by the fence.", "where": "~/shed/photos/side.jpg"},
           {"do": "Count the grey boards.", "run": "cd ~/shed && ./count.sh", "see": "One number."}]}
```

| | |
|---|---|
| `where` | the place: a web address (http or https), or the whole path of a folder or file, from `/` or `~/`. 300 characters at most |
| `steps` | 1 to 8, in order. Each has `do`, a plain sentence; then `where` (what to open) or `run` (a command), never both; and maybe `see`, what one then sees. A sentence has 200 characters at most, a command 300 |

- **Every step works for someone who has done nothing before it,** in any terminal: a command begins with its folder, `cd <whole path> && ...`,
  or it is refused. Who writes the steps does them once, as written, before asking.
- **Asked once, the kit looks on this machine** and refuses a path that is not there, a folder that is none, and a command that a shell in that folder does not
  find. It runs nothing, and calls no web address. Placeholders (`<name>`, `...`, `path/to/`, `YOUR_NAME`) are refused too; the first two may stand in the quotes of a command.
- `where` and `run` are not held to the plain words; `do` and `see` are.
- **`"nothing"` is not believed** when a text of the question sends its reader somewhere: a path from `~/` or a folder such as `/home`, an address, or words such as "see for yourself", "have a look"
  and "before you answer". The refusal names them.
- What is stored: the object with `~/` written out in each `where` (a shell knows `~`, other programs do not), or, for `"nothing"`, no `try` at all.

**A question about an entry.** A promise that `missed`, or beside which something moved that nobody had mentioned, waits for a word. When control cannot give it, the
owner is asked, in one step. Design: `docs/sprints/center/k13-what-the-pages-need.md`.

```bash
factory ask --about 20300102-a-price-fits --file - <<'END'
{"recommended": "fine", "because": "Nobody has seen the old names.", "touches": "Nothing else.", "try": "nothing",
 "entry": {"beyond": {"what": "Every person has a new first name", "detail": "Eric is Megan now."}}}
END
```

- **The file is a question,** as above; what it leaves out the kit fills in from the promise and from the newest comparison: the question itself, `why_now`, `evidence` (the rows
  before and now; the text of each surprise is put behind your own evidence too, as the comparison has it, so that a yes settles nothing it did not show), `waiting_costs` (as the two gates are set), `discuss`, `sources`, and two options: `fine` ("Fine") and `back` ("Not what I meant"). What only
  control can say is not filled in, and is named when it is missing: `recommended`, `because`, `touches`, `try`. Options of your own are taken when one has the id `fine`.
- **`entry` holds fields of the promise,** as `entry set` takes them; what it leaves out is what `data show --patch` proposes. So one command does what were three: write how it came, ask, and name the question.
- **It is about** every unsettled surprise told under the promise, or those that `--key` names. For what no promise states, ENTRY is the `problem` that tells it, with its `--key`s; it
  then `needs_you`. More than five need `decides` and `whole_list`. A promise that is not about data is asked about in the same way, from its own words.
- `--draft` prints the filled question, in the form `--file` takes, and stores nothing; what is still wrong is told on stderr. The same command again is the same question; with another content it takes the
  place of the earlier one about this entry, unless that one has an answer without a ruling: record that first.
- **The answer is the owner's word.** `factory record --ask ID` puts it on the promise as a sentence with its day ("You accepted it on 23 December.", or "You said on 23 December: “Not what I meant”") and says what it did.
  It goes only on what is still told as it was when the promise began to name the question; what was changed after that the owner has not seen, and has to be asked again.
- **Only `fine` accepts.** It settles the surprises the question was about. After any other answer they stay open, and so does the promise: the entry has `not_accepted` (the question's id), and every brief tells it again. That ends when its state or
  what is told of it changes, because it was put right; or when control says that the owner's words accept it: `data settle ENTRY [KEY...] --ask ID`.
- An answer that a session gave is not put there. One given in the conversation is stored nowhere, so the kit does not know what it was: `data settle ENTRY [KEY...] --ask ID` puts control's quote of it there, and the sentence says that it is one.
- A `problem` keeps its state when the answer is recorded: control says how it stands now.
- A question registered in the ordinary way gives its answer to every promise that names it (`ask`), but accepts and settles nothing by itself: it does not say what its options mean, nor which surprises it is about.
- **Refused:** an entry of another kind; one of which a change waits for its landing; a promise nobody compared since it landed; one of which nothing waits for a word; one that names a question about something else which is not settled (`--replace` that one, if you mean it). Nothing is stored then.

**Half a character** (a lone surrogate: `"\ud83d"` is valid JSON, and no text) is refused, with its place, in every text of a
question, an answer, a ruling, an entry and a brief, however it comes in: once stored, every command that prints it would crash.

**A stored question never changes,** so an answer cannot land on options it was not given for. The same content again
is the same question, until it is ruled on or withdrawn. Other content under the same unsettled question, or
`--replace ID`, closes the old one and gives a new id.

**States:** `open`; `answered` (not read yet); `picked_up` (read by `wake`, `orient --mark-seen` or `inbox --mark-seen`);
`ruled` (`factory record --ask`, with or without an answer before it); `withdrawn`; `replaced`. A question whose answer
nobody has read cannot be withdrawn, replaced or ruled on, and a session's answer does not replace an unread one from a
page.

**The JSON** that `asks --json` (a list), `asks show --json`, `ask --json` and `answer --json` (one object) give, also under
`asks` in `status --json`. These keys are always there, times in epoch seconds:

| Key | Value |
|---|---|
| `id`, `session`, `plan`, `created`, `replaces` | `replaces`: the earlier question's id or null |
| `form` | `full`; `short` (the flags); `line` (a worker's `ask:` line) |
| `state` | as above |
| `weight`, `question`, `options`, `recommended` | null or empty where the form has none; the short form's options have the ids `1`, `2`, … |
| `recommendation`, `impact` | the short form's texts, else empty |
| `in_status` | whether a running session's `ask:` line says it now; a `line` question without it is past and takes no answer |
| `answered` | whether there is an answer, read or not |
| `answer` | null, or `text` (the option's label and the words), `option`, `words`, `from`, `by`, `at`, `picked_up_at` |
| `ruling` | null, or `at`, `text` |
| `closed` | null, or `at`, `how` (`withdrawn`, `replaced`), `reason`, `replaced_by` |

The other fields of the first table are there when the question has them. `try` is absent or the whole object, in a question and in a brief's decision alike:
`where` and each step's `do` are there, a step's `where`, `run` and `see` may be absent. A `where` that begins with `http://` or `https://` can be a link; every other
`where`, and `run`, is text to copy as it stands. `about` is there on a question about an entry: `{"entry": "<id>", "keys": ["<a surprise's key>", ...]}`. With it a page finds the promise of a question that
was asked after its brief was written: the one whose `entry` is the same.

**A page's host** reads with `asks --all --json` or `asks show ID --json`, and answers with

```
echo '{"option": "paint", "words": "but in green"}' | factory answer ID --from owner-page --file - --json
```

which prints the question again, now `answered`.

**Refused**, `ask`, `asks` and `answer` exit 1. With `--json` they print `{"ok": false, "problems": ["<why>", ...], "state":
"<the question's state, or null when there is none>"}` on stdout: the shape `entry` and `brief` refuse in, and the state.
A command line that is wrong in itself (exit 2: `--file` beside `--option`, no id) is told on stderr in plain text.

**Where an answer came from** is in `from`: `owner-page`, `status-page`, `command-line`, or null (written before this was
recorded); `by` names the Claude session that ran the command. The kit looks at the processes above the command: inside a
Claude session `--from owner-page` is refused and `by` is filled in. So the host runs outside any session: in a terminal,
a tmux session or a service.
- It proves that a session using the kit as documented cannot pass for the owner's page.
- It does not prove that the owner clicked. Every process on this machine runs as the same user; one that means to can
  write the answer file itself, post to the status page, or start a command outside its session. The record tells sources
  apart. It is not a signature.

## Listening for answers

An answer reaches the plan's control within seconds, workers or not. Design and decisions:
`docs/sprints/center/k4-listener.md`; what Claude Code does, tried: `k1-trial.md` beside it.

**How.** `hooks/factory_listener.py` runs in the background of every control session, one process per Claude process and
plan. It looks once a second. When something waits it ends with exit code 2, which wakes the session, and one line: how many
answers wait, and the `factory wake` command. It never carries the answer's words and marks nothing as read: Claude Code
tells the model that a wake is no approval, and rightly. The owner's word is the answer in the inbox. The wake itself, or the
end of the turn, starts the next listener. It costs 20 MB and no measurable processor time.

**Whether.** `factory listening --json` gives a list, one object per controlled plan; the same object is `listening` under
`controlled` in `status --json`. It reads no screen, so a page may ask often. An example, and its keys, always all there:

```json
[{"plan": "shed", "listening": false, "since": 1798013000.0, "reason": "cleared",
  "text": "control was cleared (/clear) and is an ordinary session now: type “/control shed” there",
  "unread": 1, "called_at": null, "stopped": null}]
```

| Key | Value |
|---|---|
| `listening` | true only while a listener lives in the live process of the session that holds the plan, and that session could act on an answer |
| `since` | epoch seconds: when that became so; null when unknown |
| `reason` | null while it listens, else one of the below |
| `text` | the same in a sentence for the owner, to be shown as it is: no markdown, and what the owner types stands in quotation marks (“ ”). It never holds a command of the session |
| `unread` | how many answers control has not read |
| `called_at` | when control was last woken for one of those; null when it was not. Minutes old: it was called and has not read |
| `stopped` | its last turn failed or was interrupted (§ A turn that was cut short); null otherwise. It can be set while control listens: after Esc, or when Claude's service was down for a moment, an answer still starts it, and `text` says so |

| `reason` | Means | What helps |
|---|---|---|
| `busy` | In a turn, just woken; the next listener starts when the running step or the turn ends. No alarm | wait |
| `no_control` | No control session was ever seen | `/control P` in a session |
| `closed` | Its session was closed, or controls another plan now | the same, or resume it |
| `cleared` | `/clear` | `/control P` there |
| `gone` | Its process died | resume it, or `/control P` elsewhere |
| `suspended` | Ctrl-Z | `fg` in its terminal |
| `failed` | Its last turn failed, and one that an answer starts would fail the same way: not logged in, a limit, no credit. `text` says what helps, and whether it goes on by itself | what `text` says |
| `stuck` | No listener, and in a turn without a sign of life, or at an open question, for longer than `[liveness]` allows | look at it |
| `no_listener` | Open and idle, no listener: the hook came after its last event, was stopped, or is not installed | type anything there |

**The watcher** reports an answer only while nobody listens and control was not told of it, so one answer wakes control
once. It is needed only while workers run, and has no time limit. It counts for a plan only when it runs in the process of
the session that holds the plan, since its end wakes that one; it ends by itself when that process is gone or has lost the plan. One that is missing is noticed: Claude Code wakes control
when its background task ends in any way; the listener wakes an idle control when it sees a worker and no watcher at two looks a
minute apart, once per gap (a control resumed in a new process has lost its watcher); and the watch guard, at the end of a turn.

**A turn that fails or is stopped with Esc leaves no gap** (tried on 2.1.358: a refused login in an ordinary turn, in a woken
one and after a wake in the middle of a command; Esc in each of them). The listener that the prompt started lives on, and what
control was called for in a turn that failed is still unread: the watch guard holds its next turn to it. No timer calls
again meanwhile; `unread`, `called_at` and `failed` show it.

**Not covered:** an answer in the middle of a long tool call arrives when that call ends.

## Entries and the owner's brief

Design, fields and decisions: `docs/sprints/center/k3-entries.md`. A brief written from raw records means digging, and
context not written down at the time is lost. So control writes an **entry straight after reading a report**, when it
knows the most: what is now true, what went wrong (when it breaks), what was promised and later whether it held, and what is
still ahead. A
question for the owner is not an entry; it is an ask. A problem that needs the owner names it by its id, and is refused
when the plan has no such question or it is settled. When that question is replaced later, the entry follows: `entry
list` gives the question that took its place.

| Command | Use |
|---|---|
| `entry add [FILE] [--plan P] [--after ID]` | Checks and stores one entry (JSON; stdin by default). Everything wrong is named at once, and nothing is stored. `--after`: a step's place on the road (default: last) |
| `entry set ID [--file FILE] [--state S] [--source X]... [--after ID]` | Changes a problem, promise or step, or corrects an entry: a field in FILE replaces the old one (`null` removes it), `--source` adds. What was replaced is kept in `changes`. `--after` moves a step, which is no change |
| `entry check [FILE] [--plan P]` | Every fault `add` would name; stores nothing. For a session that writes a statement (below) |
| `entry withdraw ID REASON` | Takes back an entry that should not be there; its file stays |
| `entry list [--since T] [--open] [--kind K] [--plan P]` | What became true or changed from T on, and with `--open` also what is still open, whatever its age. Entries whose landing has not happened are listed apart |
| `entry list --unread` | What no brief the owner has read covers, and what is still open. The JSON says from when (`since`) |
| `brief check FILE` | Every fault of a brief: plain words, complete decisions that say what their registered questions say (`ask`), no invented "after", every landing of its period told. Then its warnings, such as a decision without an `ask` (it cannot be answered from the page), or a gap after the brief before it |
| `brief add FILE` | Checks it, then stores it by the time it was written, and gives the same warnings. A stored brief is not edited |
| `brief list`, `brief show [NAME\|FILE]` | The stored briefs, newest first, each with when it was read (`read_at`, or null); one as text (default: the newest) |
| `brief write`, `brief status` | Have one written now; where that stands (next section) |
| `brief read NAME [--undo]` | The owner has read it, or takes that back (next section) |

`--json` on each gives JSON on stdout, refusals too (`{"ok": false, "problems": [...]}`, exit 1): the owner's page calls
these commands and never reads the files.

```bash
factory entry add - <<'END'
{"kind": "done", "title": "Prices fit their products", "detail": "In both shops.", "sources": ["landing:prices-b"]}
END
factory entry add - <<'END'
{"kind": "problem", "what": "The till is slow on Saturdays.", "cost": "A queue.", "again": "Yes, until it is fixed.",
 "state": "not_started", "sources": ["report:till-c"]}
END
factory entry set 20300102-the-till-is-slow --state handled --source landing:till-d
```

**A landing needs an entry.** Its pull request has no number yet when control accepts, so the entry's source is
`landing:<session>`, the name `land` takes. `land` refuses until an entry names it, and after the merge puts
`pr:<repo>#<n>` in its place and dates the entry by the merge. A change that names a landing (`entry set ... --source
landing:<session>`) waits for the merge too: until then the problem is still open. A resumed landing does not ask again.
Nothing refuses a pull request merged by hand; its entry is written after the merge with `pr:<repo>#<n>`, and the
brief's check finds one that was forgotten.

**The road** is written as entries of the kind `step`, one for each step from now to the plan's goal. Design: `docs/sprints/center/k9-steps-and-size.md`.

```bash
factory entry add - <<'END'
{"kind": "step", "what": "The till gets its new drawer", "state": "now", "session": "till-d", "sources": ["report:till-c"]}
END
```

| Field | |
|---|---|
| `what`, `sources` | needed |
| `state` | `now` (somebody is at it), `next`, `later`, `yours` (the owner's own step), `done` (it leaves the road, and a brief tells it once as finished work) |
| `session` | who works on it; the kit must know it, and it is not a control. When the work goes on in a relaunched session, the kit follows by the branch; when nobody runs, a brief names nobody |
| `ask` | the question it waits for |

A step changes and waits for a landing as a problem does, but one that stays ahead is no entry for a landing. A plan's steps keep the order they were
written in unless `--after` says otherwise. `entry list --json` gives each step ahead its `place` (from 1, in its plan). `orient` prints the road, so control sees
at every start and wake what is no longer so. A problem's `road` is the step it blocks. What a running session does is not written down
again: its status file says it.

**What stays wrong after a repair** is a problem's `left`. It is told in the brief that tells the repair and does not keep the
problem open: a problem on which somebody will still do something is not handled.

**A promise that did not come as it said** has the state `missed` and the field `missed`: `{"what", "detail"}`, and `because` (control explains it) or
`word` (the owner's) once there is one; until then it is open. `beyond`, what else moved, works the same way, and a promise may have both. A
brief tells it under "Done, but not as it said".

**What a brief may say beside its parts.** `left` on a problem. `decides`, `whole_list` and `touches` on a decision. A `road` on a problem, a decision or an
option names steps of the brief's own road, or the brief is refused. A step of the road has `id`, `what` and `state` (not `done`), and may have
`session`, `decision` (the one it waits for), `plan` and `entry`; when the steps are of several plans, each plan's stand together and the text numbers them apart. `entry` on a problem, a promise or finished work names the entry it tells; one
that tells several names a list (a promise only one). `missing` is a list of sentences: what the records do not hold.
A decision has the `try` of its question, word for word, or the brief is refused; whether the thing is still there is not looked up again.

**A part that may be left out is refused when it is there and no page can draw it;** null counts as left out:

| Of | Part | Form |
|---|---|---|
| a promise | `ask` | the question whose answer is the owner's word on it (below) |
| | `beyond.shows` | a list of rows, each `what`, `now`, maybe `before` |
| | `beyond.back` | the decision it becomes when the owner sends it back: texts, `options` with `id` and `label`, `recommended` one of them. Its `question` is a text or not there: null would hide what moved |
| | `beyond.word`, `beyond.because`, `note`, `decision`; `beyond.needs_word`, `nothing_else` | texts; true or false |
| | `asked` | a list of `ask`, `before`, `now`, maybe `note` |
| | `weight` | `small` or `large` |
| a decision | `short`, `letter`, `invented` and every other text it may be without | texts; `letter` offers every option, and no other |
| | `road`; on an option `road`, `fact`, `also`, `no_work` | `{"to"}`; `{"from", "to"}`, texts, true or false. No two options share an id |
| a problem, a step | `road`, `decision`; `session`, `decision` | texts |
| the brief | `invented` | a sentence or a list of them |

**The question of a promise.** `ask` on a promise is the id of a registered question, and `decision` the `id` of the decision of this brief that asks it (the one with the same `ask`). A page sends the owner there, and
the answer is their word on the promise. A brief is refused when the `decision` is none of the brief's or asks something else, and when no decision asks an `ask` that is not settled. A promise that waits for a word without either is a
warning: no page can offer an answer.

A promise that is `not_done` or `not_decided` has no `beyond` and no `asked`: nothing has moved yet. (The writer of a brief is not shown them on an older one.) `entry add` and `set` hold a promise and a problem to the same. A brief
that was stored before is not checked again: `brief list` and `show` give it as it is.

## A brief when the owner asks, and what they have read

Design and decisions: `docs/sprints/center/h6-briefs-on-request.md`.

**`factory brief write --json`** starts a fresh Claude Code session that turns the records into a brief, and answers at once.
One at a time: while one is at work a second call starts nothing. **`factory brief status --json`** says where the last one
stands. Neither takes anything from its caller. Both print, exit 0:

```json
{"state": "ready", "asked_at": "2030-01-02T07:30:00+01:00", "ended_at": "2030-01-02T07:33:10+01:00",
 "brief": "2030-01-02T0733", "why": null}
```

| `state` | Means |
|---|---|
| `none` | None was asked for yet |
| `asked` | The kit gathers the records |
| `writing` | Claude Code is at work |
| `ready` | Stored; `brief` is its name, for `brief show` |
| `failed` | `why` says so in a sentence for the owner, to be shown as it is (as `text` in § Listening for answers) |

`write` adds `started`: whether this call started it. A failed one is no refusal (exit 0). `write` refuses, exit 1 with `problems`,
inside a Claude session (the click is the owner's), without a `[launch]` command that is installed, and when nothing is stored
yet. It never stays "writing": a process that died, 15 minutes that passed, and 2 minutes without a sign of life are each told
as failed, and so are a missing login or a reached limit, in Claude Code's words. After that it can be asked for again.

**What the writer may do: write, and nothing else.** It runs as `claude -p --restricted` with no tool, setting, hook, server or
skill, in an empty folder, with the model of `[launch]`. The kit gathers the records, gives them to it in one message under a fixed
instruction (`tools/factory/writer.md`), checks its reply and stores it. If Claude Code starts with a tool, the kit stops it. Before that the kit
fetches the main branch of every repo a brief tells.

**What it is given:** the entries of the period and all open ones, the questions that are not settled, what landed, what the last brief had open that no
entry or question holds, the road from the steps, and the sessions that run with what their status files say. The period starts where what the owner has read ends.

**What it is held to**, beside `brief check`: every entry and question is told once, under its own id; a problem has its entry's state, a promise its state,
proof and rows; a number that is in no record is refused; so are a decision or a problem that
no record holds; what stays wrong after a repair is told; every session at work that says anything of itself or is on a step is told once; what the last brief had open is told again as it was, or a record is named that settles it. What is wrong goes back to the same session, three times at most.
The questions' own words, the road, and the question of each promise are put in by the kit, not by the writer. A question or entry that is taken back meanwhile ends the run as failed.

`<state_dir>/writer/` keeps the last one: `records.json` (what it was given), `stream.jsonl` (what Claude Code said), `runner.log`.

**`factory brief read NAME --json`** records that the owner has read a brief, `--undo` takes it back; both give `{"ok": true, "name", "read_at"}`.
Refused inside a Claude session. Nothing is deleted. Finished work and handled problems leave `entry list --unread` and the next brief when they became true
before the point up to which everything was read; what is open stays. That point is the end of what the brief covers, not the
click, so what landed during the reading comes next. A brief left unread, or taken back, is told again.

## Statements about data, and the old copies

Design, form and decisions: `docs/sprints/center/d1-statements.md`. The owner is shown whether a change to data did what
it said, with a row before and after. That needs a statement made before the work and the data as it was.

**A statement** is the field `data` of a promise entry. The kit checks its form and never opens the data; a comparison
outside the kit holds it against the old and the new copy.

```json
{"kind": "promise", "said": "A price fits its product.", "state": "not_done", "proof": "reported",
 "rows": [{"what": "Pasta", "now": "$129.99"}], "sources": ["report:prices-a"],
 "data": {
   "sets": [{"name": "shop", "old": "/srv/published/shop"}],
   "changes": [{"what": "The price of each product", "table": "stock", "columns": ["price"], "rows": {"is": 24}},
               {"what": "Three kinds of pasta that were missing", "table": "stock", "how": "new", "rows": {"is": 3}}],
   "numbers": [{"what": "The dearest pasta", "before": 129.99, "expect": {"at_most": 5},
                "measure": "select max(price) from stock where name like '%pasta%'"}],
   "rest": "same"}}
```

| Part | Says |
|---|---|
| `sets` | The datasets, each with `old`: the full path of the copy readers have today (the published copy, not the run it came from). Left out: the dataset is new |
| `changes` | What may differ: `table` (`*` for any part of a name), then `how`: `values` in `columns` (default), `new` or `gone` (rows; with `columns`, those columns), `anything`. `where`: which rows. `rows`: how many. An empty list: nothing changes |
| `numbers` | How a number should move: one `select`, asked of both copies. `unit`, if wanted: `cents` (told as $129.99), `percent`, or a word put behind the number |
| `asked` | Questions whose answers readers rely on, `{"ask", "query"}`: one `select` that gives one row. Another answer is told |
| `rest` | `same`: whatever `changes` does not name stays. `moves`, with `because`: it may move; then `same` lists what must stay all the same |
| `expect`, `rows` | `is`, `about` (within 15 %, or `within_pct`), `at_least`, `at_most`; for a number also `moves`: `up`, `down`, `same` |
| `set` | On a part that is about one of several datasets |

Where anything may move, a statement without a number is refused: it leaves nothing to check.

**Who does what**

| When | Who | Does |
|---|---|---|
| Briefing work that changes data | control | Asks for the statement in the brief, handed over before the data is made |
| Planning it | the session | Writes the promise with its `data`, runs `factory entry check FILE`, gives it in its report. It predicts from the data as it is, by query |
| Accepting the plan, before the data is made | control | `factory entry add`. The kit keeps the old copy then |
| The plan changes | control | `factory entry set ID --file -` with the whole new `data`, before the data is made. The old statement stays in `changes` |
| Accepting the work | control | `factory entry set ID --source landing:<session>`; the state stays `not_done` until somebody compared |
| It was compared | control | `factory entry set ID` with the state, a row before and after, what missed and what else moved: `factory data show SET --patch ID` proposes it. Each surprise is settled (next section). When only the owner can: `factory ask --about ID`, which does all of it |
| After the brief | control | `orient` and `wake` name each copy that may go: `factory copy remove ID`. `factory copy list` says what the others wait for |

A statement is given and changed only while its promise is `not_decided` or `not_done` and names no pull request. A
statement made after the result is none.

**The old copy** is the whole copy, read only, in `<state_dir>/copies/<dataset>-<fingerprint>/`; the same content is kept
once. It may go when every promise that holds it is withdrawn, or settled, with nothing left for the owner to say and no open surprise, and told
by a stored brief whose period reaches the promise's last change, and when it is not what readers have now. The brief's promise names the entry: `"entry": "<id>"`.
`copy remove` refuses until then and says what it waits for. `copy list --json` gives `path`, `files` (with sha256),
`held_by`, `readers_have` (the release it went out with, or null), `free` and `missing`.

**A landing that changes published data needs a statement.** The kit does not guess: a `[[repos.goldens]]` entry with
`data = true` says that each of its files is the fingerprint of one published dataset, named by the file's name without
its ending. When the branch moves such a file, `land` asks for a promise that names the landing and states that dataset,
from before the first commit that moved the file; a late one beside it refuses too. A change of descriptions only counts too; its statement is short
(`"changes": [], "rest": "same"`). `--override` lands without one, puts the reason in DECISIONS, and leaves the dataset open as a surprise (next section). A repo that keeps no
such file is not stopped: there the brief has to ask.

## Old data against new, and the two gates

Design and decisions: `docs/sprints/center/d5-nightly-comparison.md`. A program that the project names holds the statements
against the old and the new copy. **No sprint and no landing waits for it.** A plan that changed published data, and a release of
data, wait until what it found is settled.

```toml
[comparison]                                  # every key is needed; without the section nothing here happens
command = ["python3", "~/projects/coord/compare"]
check = "maker:examples"                      # the nightly check that publishes the new data...
published = "{out}/published"                 # ...here, one folder per dataset, named as in the statements
pack = "bundle"                               # where in a release's <dataset>.tar.gz the copy lies
tags = "datasets-v*"                          # the releases that carry data
close = "hold"                                # closing a plan: hold, or warn
release = "hold"                              # a release: hold, or warn

[[guard.rules]]
check = "release"
message = "data goes out only as it was checked"
```

The program is called as `<command> STATEMENT.json... --old DIR --new DIR --set NAME --json FILE`, a statement being `{"id", "said",
"data"}`. Exit 0 or 1 with a result of the form `comparison/1` in FILE; anything else is a failure, told with the last line of its stderr. The kit
takes each `unit` out and puts it back into the result, and stops a program that takes longer than five minutes.

**The night.** `check` puts a copy at `<published>/<dataset>/` only when it is whole. After it, each dataset is compared that has a landed promise which is not finished, or
one whose plan is open and whose old copy is still kept. The old copy is the earliest that such a promise began with; every promise that landed after that copy was taken counts, and those left out are named
with the reason. A dataset without a copy (its run failed, or the check does not make it) and a comparison that fails are told, in the
night's record (`comparisons`) and by `data list`; they are no signal and do not change the night's status. A copy the check sets apart in a folder of
its own (`<published>/<some name>/<dataset>/`) is never compared; `data list` says where it lies. Of what the night published only two things stay: the
new copy of a dataset with something unsettled (moved to `<state_dir>/comparisons/<dataset>/new/`, one each), and, until the night is
pruned, a copy whose comparison failed.

| Command | Does |
|---|---|
| `data list [--plan P] [--all] [--json]` | Per dataset, oldest trouble first: each unsettled surprise with its key, since when and under which promise; the promises that wait and for what; how the last try ended |
| `data show DATASET\|ID [--json]` | A kept result: what each promise came to, every surprise, what was left out |
| `data show DATASET --patch ENTRY` | The fields it proposes for that promise, for `entry set ENTRY --file -`. Control words them and decides |
| `data compare DATASET --new DIR` | Compares now, by hand, main's data: after a failure, or without waiting for the night. DIR counts as made when its oldest file was, so an old copy hides nothing |
| `data settle ENTRY KEY... --because WHY` | Explains surprises, in plain words |
| `data settle ENTRY [KEY...] --ask ID` | The owner accepted them (no KEY is needed when the promise names the question): their words are copied from the answer to that question, with where it came from. It must be ruled on (`record --ask`), and answered by no session. An answer given in the conversation is stored nowhere but in control's ruling; then that is copied, and `from` says that it is control who quotes them. The kit does not judge what the answer says. Needed only where recording the ruling did not do it (§ Questions for the owner, A question about an entry) |
| `data check --plan P [--ask ID]` | May this plan close: YES or NO (exit 1) with every reason. `--ask`: the owner lets it close with what is open now |
| `data check --release TAG PACK... [--ask ID]` | May this release go out (below) |
| `data released TAG PACK...` | It is out: this is what readers have from now on |

**A surprise** is one of four kinds: `missed` (a number, count or thing that must stay is not as stated, could not be measured, or nothing of the promise is
there), `moved` (nobody stated it), `answer` (a question has another one), `unstated` (published data changed without any statement).
Its key is made from what was found, so the same one is the same every night and is asked about once; another count or another row is another
surprise. There is no word for "fixed": the next comparison does not find it any more. It is settled on the promise it is told under; one that no
promise states, on a problem that control writes. The entry keeps it in `settled`: `key`, `set`, `kind`, `text`, `result`, `because` or `ask`, `word` and `from`,
`at`, `by`. A promise keeps `landed`, when its last pull request was merged.

**A promise about data is finished** when it has landed, each of its datasets was compared since (by a kept result on data made after its last landing, or by
hand: `proof` `compared` and a `file:` source that is not the kit's own result, given after it), it has a state other than undone, waits for no word, is not `not_accepted`, and has no open
surprise. Descriptions and other files that differ beside the rows are told by `data show` and held against no promise; where nobody stated anything they are a surprise.

**The two gates**

- **Closing a plan.** `note status <plan> complete` (and `wont-do`, and `note set <plan> status`) refuses while a promise about data of that
  plan is not finished, or landed work of it changed data without a statement. When the kit cannot say, it refuses too.
- **A release.** `data check --release` holds each pack against what readers have, itself, now: a night's result is not enough. A
  dataset that differs and has no promise, one that comes without a promise, and one that is missing are surprises. Each promise counts until a recorded release showed its change. The answer, all it
  found and the sha256 of each pack are kept in `<state_dir>/releases/<tag>.json`; `data list` shows what is open in the last check until that release is recorded or checked
  again, and no plan waits for it. The guard `release` lets `gh release create` and `upload` for such a tag run only with those files, while readers have what they were
  checked against. It reads variables set in the same command and globs; what only running would tell it refuses, and so it does when a command that could change a file runs before in the
  same text: run the release as a command of its own. After publishing, `data released` keeps the copies readers have now and lets the ones before go. The first time there is nothing to hold it against: `data released` with the packs of the release that is out.
- **`warn`** tells the reasons and holds nothing; the guard still asks that the check was run.
- **What they cannot stop:** an edit of the note by hand (`factory check`, `status` and the page then name the plan until it is settled); a
  release from the owner's own terminal, GitHub's page, `gh api` or a script; a session without the hooks. A yes says that the data
  did what was stated, or that somebody explained it, not that the explanation is good.

**For a page.** `data list --json` is a list of `{"set", "since", "unsettled": [{"key", "kind", "text", "entries", "plans", "since", "by", "result", "ask"}] (and `release`, the tag, on what a release's check found),
"waiting": [{"entry", "plan", "said", "code", "why", "ask"}], "result": {"id", "by", "made", "first", "last", "times", "old", "promises", "left_out", "file"}, "new_copy",
"last_attempt": {"at", "by", "how", "why"}}`; `since`, `result`, `new_copy` and `last_attempt` may be null. `ask` is the question, not settled yet, that asks the owner about it, or null. `data show ID --json` has the program's whole answer under
`result`, null for a dataset that came or went with a release, and there each number its `unit`.

## The status page

`factory ui` serves the page and `/api/state`, the snapshot `factory status --json` prints. Every request reads the
files again, the plan notes included (`Config.fresh`), so a plan's new Items or a newly controlled plan show without a
restart. Within one request, and within one command, each note is read once (`Config.notes`; `record` reads the note it changes again, just before); the page writes nothing but the owner's answers.

- **A section per controlled plan**, at the top: the short name, title and progress (items done), control's liveness,
  whether it listens for answers (and if not why), and the plan's live watchers, or the workers nobody watches; the plan note's Status
  paragraph; its Items (doing, ready by depends-on, counts, one chip each); the decisions waiting on the owner, each
  with an answer box; the vault's open `question` notes filed in the plan's `repos` (oldest first: age, title, slug;
  read only, answered in the vault in one sitting, policy § Findings); its sessions as `orient` lists them (state, phase, doing, waiting on, branch, the first line of
  the last report and its age), and its finished ones of the last two days; its last 20 DECISIONS lines.
- **Shared below**: problems (red banner), the machine (full use or quiet), the nightly and its signals, timing drift
  (series of the timing log past `nightly.drift_pct` of their median, by at least the nightly's floors), plans without control ("Other plans", shown as
  before), the sessions and asks of no controlled plan, and every decision and milestone with a filter.

A question with a `try` shows it above the choices: where the thing is, and the steps with what one then sees. An http or https address is a link that
opens in a new tab, so that an answer in the making stays; nothing else becomes a link. A path or a command is text with a button that copies it, and the page says what to do with
each. Where the browser does not let the page copy (it does on `127.0.0.1` and `localhost`), the text is marked, and the button says Ctrl+C.

A question shows its reasons, its options and, once answered, the answer and where it came from. **Choosing does not
send,** and the page says so. Once an option is chosen or words are written, a button right below the options (below the text
box where there are none) says what it sends: "Send: Wait + your words", or "Replace the answer with: Wait". It stays at the
window's edge when a long list would push it out of sight. A choice moves by choosing another option and goes by "Clear the
choice", never by a second click. What was saved is said there until the question shows it as its answer. A refusal
says why and keeps the choice and the words. The redraw every 15 seconds keeps all of it, and the keyboard's focus; a reload
of the page does not. A question that leaves the list with an answer unsent, or before the page could show the saved one,
stays with that answer until "Remove from this page".

An answer sent from any box is stamped with its ask's plan and reaches that plan's control (`inbox --plan P`,
`orient --plan P`, and its listener wakes on it). The server reads `ui.html` at every request but runs the Python
it started with: after an update of the kit, restart it (stop it by its PID, run `factory ui` again), or a new page
meets an old snapshot.

### What a session does, for a page

`sessions` in `status --json` has one object per session. Beside `liveness` and `detail` (words for control: `detail` may
hold a command, so a page does not show it):

| Key | Value |
|---|---|
| `beat.at` | the last sign of life, epoch seconds |
| `beat.turn_started` | when the turn under way began: since when a session works, also between two commands. Null outside a turn, and when no hook saw the start |
| `beat.tool_started` | since when it is in its present command; null outside one. A command a guard refused never ran, and stands here until the session does its next step |
| `stopped` | its last turn failed or was interrupted, and nothing began since (below); null otherwise. A plan's sessions (`controlled[].sessions`) carry it too |
| `watching` | true when its turn is over and nothing of it runs but its `factory watch`: control that waits for its sessions. `liveness` is then `background` for as long as it takes, unless it is `blocked` or `paused` |
| `link` | the web address where this very session can be opened and talked to (`https://claude.ai/code/session_...`), or null. `controlled[].control` and `controlled[].sessions` carry it too |

**A link is there while Remote Control is on in the session** (`/remote-control`, or `claude --remote-control`), and null for every other one: `launch` does not turn it on. The kit reads it in Claude Code's own record of the
process (`~/.claude/sessions/<pid>.json`), and only when that is of the same process, by its pid and start time, and of the same conversation as the heartbeat. Claude Code documents neither the file nor the field; when they change, there is no link, never a
wrong one. A link is as old as the snapshot: after "Disconnect" and a new connection it is another one. Tried: `docs/sprints/center/k13-what-the-pages-need.md`, with why the documented variable
`CLAUDE_CODE_BRIDGE_SESSION_ID` is not used.

### A turn that was cut short

A turn that fails (no login, a usage limit, Claude's service down) or is stopped with Esc ends without a `Stop`. Claude Code
tells it with `StopFailure` and `Interrupt` (since 2.1.335), and the heartbeat keeps it as `cut_short` until the session works
again. `stopped` in the JSON says it for a page; its texts are the kit's own, never a command or a line of the session:

| Key | Value |
|---|---|
| `how` | `failed` or `interrupted` |
| `what` | what happened: "Claude Code is not logged in there" |
| `next` | what helps, or that it goes on by itself: "type /login in its terminal, then tell it to go on" |
| `goes_on` | true: by itself. False: somebody has to do something. Null: only its terminal shows it |
| `resets` | epoch seconds: when its usage limit does; null for anything else |
| `at` | epoch seconds: when the turn ended |
| `again` | whether the next prompt may well go through now; false: it would fail the same way |

- **Failed** is `blocked`, whatever else of the session still runs, or `paused` while `goes_on`. For anything but a
  usage limit Claude Code has tried again already, up to ten times, and then waits for somebody.
- **A usage limit.** Claude Code can wait for the reset and go on, and does not always: by its docs not under Remote Control, not when the
  reset is more than a day away, and not after somebody cancelled it. It says which in the session, and the kit reads that,
  and the time, in the session's transcript, which exists outside tmux too. A session that said it goes on and has not, 15
  minutes after the reset, is `blocked`. When the PC slept through the reset, Claude Code asks for Enter: `needs input`.
- **Interrupted** is `idle`, or `background` while a command of it still runs. What its status file waits on is not
  counted: that was stopped.
- **A helper of the session** (a subagent) that works on does not change it: what ended is the session's own turn.
- **A command that fails** is no trouble: the session reads the error and works on. The heartbeat only notes that it ended.

## Installing the hooks

The hooks do nothing in sessions that are not factory sessions, add no context when they allow, and
fail open, so they are safe to register for every session in `~/.claude/settings.json`. This block is all of them, every
event with every hook it needs, and the one list: `factory check` reads it here and holds the settings against it.

```json
{
  "hooks": {
    "SessionStart": [
      {"hooks": [{"type": "command", "command": "python3 ~/projects/leos_claude_starter/tools/hooks/factory_heartbeat.py"}]},
      {"hooks": [{"type": "command", "command": "exec python3 ~/projects/leos_claude_starter/tools/hooks/factory_listener.py", "asyncRewake": true, "timeout": 2000000}]},
      {"hooks": [{"type": "command", "command": "python3 ~/projects/leos_claude_starter/tools/hooks/factory_signals.py"}]}
    ],
    "UserPromptSubmit": [
      {"hooks": [{"type": "command", "command": "python3 ~/projects/leos_claude_starter/tools/hooks/factory_heartbeat.py"}]},
      {"hooks": [{"type": "command", "command": "exec python3 ~/projects/leos_claude_starter/tools/hooks/factory_listener.py", "asyncRewake": true, "timeout": 2000000}]}
    ],
    "PreToolUse": [
      {"matcher": "*", "hooks": [{"type": "command", "command": "python3 ~/projects/leos_claude_starter/tools/hooks/factory_heartbeat.py"}]},
      {"matcher": "Bash", "hooks": [{"type": "command", "command": "python3 ~/projects/leos_claude_starter/tools/hooks/factory_guard.py"}]}
    ],
    "PostToolUse": [
      {"matcher": "*", "hooks": [{"type": "command", "command": "python3 ~/projects/leos_claude_starter/tools/hooks/factory_heartbeat.py"}]}
    ],
    "PostToolUseFailure": [
      {"matcher": "*", "hooks": [{"type": "command", "command": "python3 ~/projects/leos_claude_starter/tools/hooks/factory_heartbeat.py"}]}
    ],
    "Notification": [
      {"matcher": "*", "hooks": [{"type": "command", "command": "python3 ~/projects/leos_claude_starter/tools/hooks/factory_heartbeat.py"}]}
    ],
    "Stop": [
      {"hooks": [{"type": "command", "command": "python3 ~/projects/leos_claude_starter/tools/hooks/factory_heartbeat.py"}]},
      {"hooks": [{"type": "command", "command": "python3 ~/projects/leos_claude_starter/tools/hooks/factory_watch_guard.py"}]},
      {"hooks": [{"type": "command", "command": "exec python3 ~/projects/leos_claude_starter/tools/hooks/factory_listener.py", "asyncRewake": true, "timeout": 2000000}]}
    ],
    "StopFailure": [
      {"hooks": [{"type": "command", "command": "python3 ~/projects/leos_claude_starter/tools/hooks/factory_heartbeat.py"}]}
    ],
    "Interrupt": [
      {"hooks": [{"type": "command", "command": "python3 ~/projects/leos_claude_starter/tools/hooks/factory_heartbeat.py"}]}
    ],
    "SubagentStop": [
      {"hooks": [{"type": "command", "command": "python3 ~/projects/leos_claude_starter/tools/hooks/factory_heartbeat.py"}]}
    ],
    "SessionEnd": [
      {"hooks": [{"type": "command", "command": "python3 ~/projects/leos_claude_starter/tools/hooks/factory_heartbeat.py"}]}
    ]
  }
}
```

Running sessions pick up a settings change without a restart; a session shows `no heartbeat` only until
its next event.

**The check.** `factory check` names each hook of the block that is missing, that differs (matcher, command, `timeout`,
`asyncRewake`), that is there twice, that runs from another copy of the kit, or that stands on an event where the kit has no
use for it; `status`, `watch` and the page show the same. It only reads. Hooks that are not the kit's are left out of it, and
neither the order nor the grouping matters. `FACTORY_SETTINGS` names another file: a candidate before it is put in place, or
the settings of practice sessions.

**Never the listener on `Interrupt`:** Claude Code ignores `asyncRewake` there, so the hook would hold the session up. It is not
needed there, nor on `StopFailure` (§ Listening for answers).

**The listener** (`factory_listener.py`, on SessionStart, UserPromptSubmit and Stop, beside the heartbeat, which it needs).
Both fields matter: without `asyncRewake` it would hold up the session, and without `timeout` Claude Code stops it after ten
minutes and says nothing. 2,000,000 s is 23 days. Adding it to settings that are in use:
1. Back up `~/.claude/settings.json`. Write the block's `hooks` into a copy, keeping hooks that are not the kit's, and run
   `FACTORY_SETTINGS=<the copy> factory check`: it must name no hook. Then put the copy in place.
2. A control that is **running a turn** needs nothing: the turn's end starts its listener.
3. A control that is **idle** listens only after its next prompt. Type `/control P` there: it starts the listener and gives
   the session the skill as it is now.
4. A `factory watch` started before the update does not count any more and still reports answers itself. Its PID is the
   name of its file in `<state_dir>/watchers/`: stop it, and let control start a new one, if a worker runs.
5. `factory listening` must say "listening since" for each plan whose control is open.

Taking the entry out does not stop a listener that already runs; it ends with its session, or by its PID.

**The watch guard** (`factory_watch_guard.py`, Stop) acts only in the control session that holds its plan. In control of plan
P it blocks the turn's end, naming the exact commands, when
- control was woken, by the watcher or the listener, after its last wake (once per wake): the woke stamp `<state_dir>/woke/<P>.json` is newer than the wake stamp
  `<state_dir>/wakes/<P>.json` (or there is none). It names `factory wake --plan P`;
- a worker of P runs (a live tmux session with `FACTORY_ROLE=worker` whose pane has not exited) and no `factory watch`
  for P or for every plan is alive (once per gap: until a watcher ran and ended as it should, or no worker runs). It names
  the sessions and the watcher as a background task, then `status`.

When both apply, one block names both, the wake first. What a session was blocked for is kept in `<state_dir>/nudges/<P>.json`;
when a turn ends so again it is allowed, and the gap goes into the error record below, so `check`, `status` and the page
show it. `stop_hook_active` is not used: Claude Code sets it in every turn that a hook woke.

**Failing open, but not silently.** A hook that cannot load the config, or meets a guard pattern that does
not compile, allows the call and records the failure in `~/.local/state/factory/errors.json` (one entry
per distinct failure, with a count). `factory check`, `factory status`, `factory watch` and the page's red
banner all report it, so a broken config cannot switch the guards off unnoticed.

## Timing log

The gate runs each command through `timing.gate_main` (it finds the kit at `$FACTORY_KIT`, default
the starter's main checkout, and runs the command bare when the kit is absent). The wrapper keeps the
gate's locks and output exactly as they were (stdout passes through a pipe, so that the wrapper can count
pytest's failures; on a terminal it is inherited; the command inherits the lock descriptors), samples the
summed RSS of the command's process tree once a second, keeps the largest single process's peak exact
(`max_proc_rss_kb`, as `/usr/bin/time -v` reports it), passes the exit code through (`128+N` for a
signal) and appends one line to `[timing] log` (default `<state_dir>/timing.jsonl`). A run whose wrapper
is killed outright is folded into the log as `killed` by the next reader, from `<log>.running/`.
A run's series is its command and its mode (`slot`, `parallel`, `exclusive`): a target whose meaning changes
when it gains workers (composite's `make test` under T1) starts a new series rather than reading as a drift of
the serial one. `$GATE_SERIES` names a series when the command line carries paths that change per run; a
named series is one series whatever its mode. The key is read, not written: a line whose `series` is its
`command` is keyed by its mode as well, so every line already in the log reads the same way. `factory timings`
shows such a series as `<command> [<mode>]`, the page as the command with its mode beside it. A land gate
(`land_gates`) still names the series alone: a passing run at the commit in any mode counts. `kind` and
`parent` leave room for other lines (the nightly writes `export` lines, the pytest plugin `pytest` lines).
The command runs with `FACTORY_GATE_RUN=<id>`; every gate line has `pytest`, the pytest sessions that ran
inside it (below), `[]` for none.

The command runs with `FACTORY_GATE_HELD=<mode>`. A gate called inside it (a kit script that gates its own
steps, run under an outer `--exclusive`) runs at once, untimed, when the held mode covers its own
(exclusive covers all, parallel covers slot and parallel, slot covers slot), and otherwise refuses with
exit 2: before this, a nested `--exclusive` waited forever on its parent's lock.

Install the gate by copying `tools/factory/gate` (its locks live beside the copy); test the copy, then
`mv` it over the old one. `mv`, never a copy onto the old file: bash reads a script as it runs, and the runs
already waiting keep reading the file they started with.

## pytest runs

Every pytest session, gated or not, is measured by the kit's pytest plugin,
`tools/factory/pytest_plugin/factory_pytest.py`. Its folder holds only that module, so putting it on
`PYTHONPATH` adds nothing else. It works under `.venv/bin/pytest`, `python -m pytest` and `uv run pytest` in
any repo, with or without pytest-xdist. `-p no:factory_pytest` turns it off for one run.

| Env | Meaning |
|---|---|
| `PYTEST_PLUGINS=factory_pytest` and the plugin folder on `PYTHONPATH` | loads it (both needed: pytest fails with "Error importing plugin" when the first reaches a run the second does not) |
| `FACTORY_PYTHON` | the Python that runs the kit's watcher, default `/usr/bin/python3` (as the gate); the run's own Python when that is not executable |
| `FACTORY_CONFIG`, `FACTORY_PROJECT`, `FACTORY_SESSION`, `TMUX` | as for the rest of the kit: which log, which session |
| `FACTORY_GATE_RUN=<id>` | set by the gate: the session goes into that gate run's line |

At session start the plugin starts a watcher (`pytest_runs.watch`, in a process session of its own) that
resolves the log, the repo and the session while the tests run. At session end (after every other plugin's,
so the exit status is final) it hands the watcher its results and waits at most 5 s for the write. A pytest
killed outright (a signal, `timeout`, `memcap`) never reaches session end: the watcher sees it go and writes
the session as killed. Under xdist only the controller writes, from the reports it receives; each worker
classifies its own failures (the exception exists only there) into a folder the controller passes in
`workerinput` (`$TMPDIR/factory-pytest-<pid>-<start>`, removed at the end, or by the watcher after a kill,
with or without a config), so a crashed worker's are still read. A run killed with its watcher (a kill of the
whole process tree) leaves its folder; every watcher, at its start, removes the folders beside its own whose
name gives a pid and a start time that no live process has. A live run's folder is never removed; a dead
run's is, even when another process has taken its pid since. When the watcher is slower than 5 s the run ends without it and the
watcher finishes on its own. An inner session in the same process (pytester's inline
runs) writes nothing.

Fail open: any error in the plugin or the watcher is swallowed and noted in the kit's errors (`factory check`,
sources "pytest plugin" and "pytest timing"); a missing config or an unwritable log is noted the same way. The
plugin prints nothing and never changes the exit status: the run's output and exit are what they would be
without it. When the watcher cannot be started at all, nothing is noted.

A session outside any gate run is one line:

| Field | Meaning |
|---|---|
| `v`, `kind`, `source`, `id` | `1`, `"pytest"`, `"pytest"`, the session's id |
| `repo`, `branch`, `worktree`, `commit`, `session` | from git at the session's cwd, as a gate line; `FACTORY_SESSION` or the tmux session |
| `command`, `cwd` | `pytest` and the arguments as pytest got them; where it ran |
| `start`, `end`, `wall_s` | the process's start (to a clock tick) to the session's end |
| `exit`, `killed` | pytest's exit status; `killed` true (and `exit` null, every count null) when it died before its end |
| `workers` | xdist's worker count, null without xdist |
| `collected`, `deselected`, `passed`, `failed`, `errors`, `skipped`, `xfailed`, `xpassed` | as pytest's summary counts them: `collected` before deselection, a collection error an error, a module that skips itself skipped, a failed subtest (pytest 9) failed, a passed one not counted (pytest lists those apart), another plugin's outcome (a rerun) not counted |
| `failures` | `{"assertion": n, "error": n}`: each failed or errored phase by assertion (an `AssertionError`, or pytest's `Failed`: `pytest.fail`, a `pytest.raises` that saw nothing, a strict xpass) or by any other exception (pytest-timeout's `Failed: Timeout (>Ns)` counts here as `Timeout`; a failed subtest takes its test's exception) |
| `ends` | each failed phase's exception name and how many: `TypeError`, `Timeout`, `collection error`, `worker crashed` (xdist), `unknown`; past 50 names, `other` |
| `slowest` | the 20 slowest test ids, `[id, seconds]`, setup + call + teardown |
| `parent` | null; a gate run's id when the session ran inside one whose line was already written |

Inside a gate run the session writes no line of its own: its fields from `id` on (no identity, which the gate
line has) go into that line's `pytest` list. `factory timings --pytest` counts them as pytest time and the gate
run as gated time; `--slowest` reads both.

### Turning it on for every session

Control applies this after landing (back up `~/.claude/settings.json` first): add to its `env` object

```json
"PYTEST_PLUGINS": "factory_pytest",
"PYTHONPATH": "/home/leo/projects/leos_claude_starter/tools/factory/pytest_plugin"
```

Every Claude Code session started afterwards, in any worktree, then has both. Before that, check that no tool
the sessions run replaces `PYTHONPATH` for a pytest child without keeping the inherited value: there pytest
would find `PYTEST_PLUGINS` and fail to import the plugin; such a tool must append the inherited `PYTHONPATH`
(or drop `PYTEST_PLUGINS`) first.

## Load: full use and quiet

A run is a parallel suite when `--parallel` says so; for a `make` command, when what make would run has
workers: `make -n <the same arguments>` (sub-makes through `$(MAKE) -C` run under `-n` too) prints a pytest
command with `-n` or `--numprocesses`, for any target and whatever variable carries the flag. `make test XDIST=`
prints none and takes a slot, as does `-n 0`. When `make -n` fails (or takes over a minute) the run counts as
parallel, and the gate says so on stderr. Any other command is parallel when its arguments carry `-n` or
`--numprocesses`. `make -n` is not free of effects: it still evaluates `$(shell ...)`, runs recipe lines marked `+`
or naming `$(MAKE)` (with `-n` passed down), and remakes included makefiles; a gated Makefile keeps those harmless.

By default the three slots are the only limit: parallel suites run side by side, at whatever worker count
they ask for. `factory quiet on` creates one machine-level file (`$FACTORY_QUIET`, default
`~/.local/state/factory/quiet`); `off` removes it. The gate tests for the file at each admission attempt, so
the switch starts no Python and a waiting run follows it. While it exists:

- a parallel suite starts only when no other parallel suite runs, including one started before the switch;
- every run admitted gets `PYTEST_XDIST_AUTO_NUM_WORKERS=6` (a lower preset is kept), which `-n auto`
  honours. An explicit `-n N` is not changed; the gate says so on stderr;
- the slots, `--exclusive` and serial suites are as always.

### The line

Runs are admitted in the order they reach the gate, whatever their kind: a suite that comes before an
`--exclusive` run starts before it, and a run that would fit in a free slot still waits behind an earlier one
that does not fit yet (an exclusive run waiting for the suites that hold slots). A run joins the line after
its kind is known (for make, after `make -n`); a nested run (`FACTORY_GATE_HELD`) never joins it.

Each waiting run holds a lock on its own ticket, `gate.line/<n>.<mode>` beside the gate's locks, and tries
the slots only when no earlier ticket is held; at the head, an exclusive run takes the three slot locks one by
one as they free. A waiter that is killed releases its lock with its process, and the next waiter that looks
removes the ticket, so nothing it leaves holds the line. A waiter looks once a second.

One exception keeps serial runs as free of the parallel lock as they were, which keeps quiet as above: a parallel
suite held back only by `gatep.lock` (in quiet, by another parallel suite running) marks its ticket `aside`, and
serial runs behind it go past (later parallel suites stay behind it, in turn). When quiet ends, or that suite
ends, it takes its place again at the next look.

The slot locks and the parallel and quiet locks are the ones a gate without the line uses, taken the same
way, so while such a copy still runs, the two exclude each other; a run of the older copy only does not queue.

## A second machine

`factory remote run -- make test` runs a heavy command on another machine, in place of `gate make test` here. Claude, its login and
every session stay on this one: the other only runs commands.

```toml
[[machines]]
name = "runner"                     # `host` in the timing log
ssh = "runner"                      # what ssh calls it: a key without a passphrase, for runs nobody watches
lands = false                       # whether a pass there counts as a land gate (default false)
[machines.sync]                     # per repo: what makes a fresh checkout ready. Quiet, or its output is the run's
composite = "uv sync -q --frozen"
```

It needs an account with git, rsync, uv and Python 3.11 or later (`python3`, and `/usr/bin/python3` for the gate). The first run installs the rest
below its `~/.factory`: this kit, by its content, a gate of its own, and a bare repo per project. So the two machines' queues
are apart: nothing there waits for a run here.

- **What runs is the commit.** It refuses while a file here is not committed. The commit goes over ssh into the bare repo, and the
  command runs in a fresh checkout of it, in the same subfolder, through the gate there. The checkout is removed afterwards.
- **What comes back:** the output as it is written, the command's exit code, and its line in this machine's timing log, with `host`,
  this worktree, branch and session. Times of two machines are two series (`make test @runner`) and are never compared.
  `$GATE_SERIES` goes along. Files that the command writes do not come back.
- **Exit codes that are not the command's,** each said in words on stderr:

| Code | Means | Do |
|---|---|---|
| 75 | Not started: the machine does not answer, or could not get ready | run it here |
| 74 | Started, and no contact for 10 minutes. It may still run | `factory remote wait <id>` |
| 76 | Lost: the machine went down in the middle | run it again. It neither passed nor failed |
| 2 | Refused: not committed, no `sync` for the repo, no such machine | as it says |

- **A broken connection** does not stop a run: it goes on there, and the command here picks its output up where it broke off.
  Stopping the command here (Ctrl-C, SIGTERM) stops the run there; one whose caller was killed outright goes on: `remote stop <id>`.
- **Landing** counts a pass there only with `lands = true`, and names the machine in the DECISIONS line.
- `remote status` says whether each machine answers and what runs there. Runs are kept there for 7 days
  (`~/.factory/runs/<id>`: its log and result), and each has a record here (`<state_dir>/remote/<id>.json`).
- A command that names files outside the repo, or calls a gate by its path, finds none of that there.

## A crash is not a failure

A command killed for memory is run once more, at once, in the same slot. The gate says so on stderr, and the
second ending stands. The timing log gets two lines: the crash (`id` `<id>-crash`, `crash` the reason) and the
re-run (the run's own `id`, `rerun_of`). What counts as killed for memory:

| Ending | Re-run |
|---|---|
| The kernel log has an OOM kill of one of the run's processes, and the exit code is not 0 | yes: also when `make` reports it as exit 2, or pytest as a crashed worker and exit 1 |
| Exit 137 without a kernel record | yes, except from a `timeout` command (its `-k` gives the same code) |
| pytest counts more failed tests than crashed workers | no, whatever was killed |
| SIGTERM, SIGINT or SIGHUP (to the wrapper or the command), or the gate itself is gone | no: someone stopped the run |
| Any other exit: test failures, usage errors, a worker that crashed by itself | no |

Each slot gives its run its own `oom_score_adj` (500 exclusive, 501-503 the slots). The kernel prints it in
the OOM record, which is how the wrapper knows its own kill (on WSL2 the pid printed there belongs to another
namespace), and it makes the kernel prefer a gate run, which can be re-run, over an editor or a session.
A re-run repeats the whole command, so a gated command must be safe to repeat.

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
`nightly.py`. After the check that `[comparison]` names, the data it published is held against the old copies (§ Old data against new).

Signals (`signals.py`): correctness problems (a failing test, a clean export or golden that moved, a
real-emit step or MISSING) and failures or timeouts are `severe` at once; wall time and peak per check and
per export, and coverage, flag against the median of earlier nights only when the rise persists or is
large, and an open signal keeps the reference it opened with. A problem seen again updates its signal; one
not seen again by a check that ran to the end closes it. A dismissed, watched or promoted signal reopens as
untriaged when what it reports changes (a test's error, the failing cases, the differences), and a problem
that cannot say what failed reopens every night. When a night failed, `factory status` and the page name
each failed check that has no untriaged signal, with what became of its signals. Dismissing keeps the reason, restarts a timing
series' median, and accepts what the signal carries (a clean-identity record into the baseline). Only
promoted signals become findings, with the vault note named.

### The nightly review

```toml
[nightly.review]
on = true                        # the one switch
repos = ["composite", "forge"]   # [[nightly.repos]] names
minutes = 60                     # per night, every review and the prune together
tokens = 45000000                # per night: input, cache and output tokens together
end_by = "07:30"                 # nothing of it runs past this time
memcap = "~/.claude/handoffs/control/memcap"
# session_mb = 2000, command_mb = 3000, command_min = 5 (defaults)
[nightly.review.sync]            # optional: how a repo's trees get a whole environment (default: its sync)
composite = "uv sync --frozen --all-packages"
[nightly.review.prune]           # optional, its own switch
on = true
repo = "composite"
first = ["packages/dialect-tick/docs/architecture/tick-dialect.md"]
min_kb = 64
```

After a night's checks are reconciled and recorded (`review.py`), each repo whose main moved since the last
reviewed commit gets one `claude -p` session, with the model and effort of `[launch]`, over two trees in
`<store>/review/<repo>/`: `new/` (a clone fetched by sha from the main checkout: no remote, no tag, nothing
later) and `old/` (the last reviewed commit), each with its own `.venv`. Lenses: break the merged claims;
regressions against the previous main; what authors and consumers read; whether the tests would notice; the
docs that describe the merged code. It writes `report.json`. A code problem counts only when the kit runs
its test again in fresh trees and it fails on the new main (and, for a regression, passes on the previous);
a doc mismatch only when both quotes, the doc's and the code's, are in their files at the new main and the
code file is one the merges changed. Those become signals (check `review`, subject the code at fault,
fingerprint the subject: found again, a signal keeps its triage); the rest stays in the log,
`<store>/review/log.jsonl`. A day with no merge starts no session; the first night only seeds.

Containment: `--restricted` (no user, project or local settings, hooks or MCP; file tools inside the
scratch), `--tools Bash,Read,Grep,Glob,Edit,Write`, `--permission-mode dontAsk`, Bash allowed only as
`review_sandbox <command>`, edits only in the scratch and never in `.git` or `.venv`, a rebuilt environment
(Claude's login only), `--no-session-persistence`. `review_sandbox` runs each command in a user, mount,
network and pid namespace: no network, `/home`, `/mnt`, `/tmp`, `/root` and `/run/user` hidden, only the
scratch writable, `.git` and `.venv` read-only, under `memcap command_mb` and `timeout command_min`. The
session itself runs under `memcap session_mb`; the kit stops it at the minutes or tokens left (shared
among the repos still to review) or at `end_by`. It needs unprivileged user namespaces (`factory check`).

Pruning: after the reviews, within what they left, one session shortens one document (the first of `first`
not yet proposed, then the largest over `min_kb`; each version of a document once). It commits nothing: the
patch and `PRUNE.md` (what it removed and why nothing a reader needs is lost) are kept in
`<store>/review/prune/<night>-<doc>/` when the document shrank, PRUNE.md says why, and the patch applies
to main; a `prune` signal points control to them.

A review or a prune that fails or is cut off is a log line, never the night's status. Taking it out:
`review.py`, `review_sandbox`, `tests/test_review.py`, `Review`, `Prune`, `_review`, `_prune` and `_flag` in
`config.py`, the lines that name `review` in `nightly.py` and `cli.py`, this section, and the table.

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

`cd tools && python3 -m unittest discover -s factory/tests -t .`; as the starter's land gate, through the gate with
`GATE_SERIES="factory kit"` (above). The pytest plugin's tests run a real pytest with pytest-xdist:
`$FACTORY_TEST_PYTHON`, or the one `uv run --offline --no-project --with pytest --with pytest-xdist` finds in uv's
cache; without either they fail rather than skip. The note CLI's plan fields are tested there too (`test_plan_fields.py`).
