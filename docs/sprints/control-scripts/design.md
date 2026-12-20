# Design: control's procedures as scripts, `/control`, several plans

Session scripts-plan, 2026-12-19, on starter main 481da0b. A design, not a sprint plan: decisions, each command's
interface, and the build cut into three slices (one short session and one PR each).

**The flow:** plan note → scripts → sessions → status page → control. The plan note names its state; the commands
read it; every session belongs to one plan; answers and reports reach that plan's control; the page shows each plan.
Judgement stays with control: reading a report, accepting, ruling. Everything with one right answer is a command.

**Why (owner, 2026-12-19):** "Scripts are always better for deterministic processes." Control runs 10-15 step
procedures from prose; on 2026-12-19 four hours were lost with no watcher running. A fresh control session should
continue from one short command. Several plans must run at once.

---

## 1. Decisions

Each: options, the choice, why the others lost, what would change the call.

### D1. One control session per plan

Options: (a) one control session serves every plan; (b) one control session per plan; (c) one per plan plus a
coordinating control above them.

**Chosen (b).** A control session is bound to one plan when it starts (`/control <plan>`); its watcher, Stop guard,
inbox, DECISIONS, STATE, briefs and allowed files are that plan's.
- (a) lost: control works because its context holds one plan's state and rulings, and the owner starts a fresh one
  after each large step. Serving every plan, each context would carry every plan's rulings and be woken by every
  plan's sessions: each wake costs the others' attention, and one slip stalls all plans.
- (c) lost: what plans share is the machine and the repos. The gate (D5) and `orient`'s "beside you" list (the other
  plans' running sessions, with repo and branch) already cover that, and the status page shows every plan in one
  place. A coordinator would be one more session doing what they do.
- Cost accepted: the owner talks to one control per plan. A new control of the same plan takes over (the owner's
  fresh-session habit); `orient` names an older one still alive so the owner can close it.
- Would change: two plans that share most files. Their work should then be one plan.

### D2. Where each plan's state lives: the plan note names it

Options: (a) a `[[control.plans]]` table in factory.toml naming each plan's folder; (b) the plan note's frontmatter
names its state (the owner's requirement); (c) one fixed folder per plan, found by naming convention.

**Chosen (b).** Three frontmatter fields on `type: plan`:

| Field | Value | Example |
|---|---|---|
| `control` | the plan's control folder (layout in D4) | `~/.claude/handoffs/control2` |
| `short-name` | the name commands and `/control` take: lowercase letters, digits and dashes, unique among plans | `finish` |
| `handoffs` | where a sprint's handoff lives: `<handoffs>/<branch>/HANDOFF.md` (the branch's name, F4) | `~/.claude/handoffs` |

- A plan is **controlled** when its status is one of `[plans] statuses` and it has `control`.
- Commands take a plan by short name, slug or unique slug prefix (`--plan finish`). `--plan` may be left out only when
  exactly one plan is controlled. A command that takes a session finds the plan from the session (D3).
- Each controlled plan's `status/` and `DECISIONS.md` join the config's status folders and decisions files when the
  config loads, so a new plan's sessions show without a second edit.
- factory.toml keeps only what belongs to the fleet, not to a plan: `[launch]` (the claude command line) and
  `[[repos]]` (D9).
- One `control` field, not five (STATE, DECISIONS, briefs, status, allowed): the layout inside the folder is the kit's
  contract, checked by `factory check` and `note lint`. Five paths could only drift apart.
- The note CLI (`.claude/skills/note/cli.py`) learns the fields:
  - scalar fields, valid only on plans; all three or none;
  - `control` and `handoffs` must be existing folders, and `control` must hold the layout;
  - `short-name` and `control` must be unique among plans;
  - `note set` validates before writing, and `note lint` reports problems.

  One pure function does the validation, so tests run without Obsidian.
- (a) lost: a plan's facts would be split between its note and a config file, and every new plan would need an edit
  in both. (c) lost: the owner ruled that nothing is looked up by convention.
- Would change: a plan whose state has to live in two places. That would need one field per file.

### D3. Each session belongs to exactly one plan, recorded at launch

Options: (a) a `plan:` line in the session's status file; (b) the launch record; (c) the config.

**Chosen (b).** `launch` writes `<state_dir>/sessions/<name>.json`, with these fields:

| Field | Meaning |
|---|---|
| `name` | the session's name |
| `plan` | the plan's short name |
| `repo` | the repo it works in |
| `worktree` | its worktree |
| `branch` | the worktree's branch |
| `brief` | the sprint's base brief |
| `continuation` | the continuation file, for a relaunched session |
| `tmux` | its tmux session's name |
| `started` | when it started |
| `origin` | `launch` or `derived` |

- The plan also goes into the tmux session's environment (`FACTORY_PLAN`) and into the session's identity line.
- `relaunch`, `land`, `check-goldens` and `report` take a session name and read its plan from the record.
- (a) lost: the status file is the worker's to write and can drift or be missing. (c) lost: the config is static, and
  sessions come and go hourly.
- A session started before the kit (dates-a) has no record. One is derived from its live tmux session: worktree from
  `#{session_path}`, start time from `#{session_created}`, and the plan from `FACTORY_PLAN` or else from the one plan
  whose `status/` holds `<name>.md`. That is a fact: the session's brief told it where to write. The derived record is
  saved at the first command that is not a dry run.
- A tmux session is control's when its environment has `FACTORY_ROLE=worker`. Both launch.sh scripts and
  `FACTORY_ROLE=worker rsession` set it; the owner's own sessions do not. No command kills a tmux session without it.

### D4. The control folder's layout

| Path | Holds | Written by |
|---|---|---|
| `STATE.md` | Operating state only: running sessions (each with its allowed-moves file and what it waits on), standing rulings still in force that policy.md does not hold, the next action. No history. | control |
| `DECISIONS.md` | One line per ruling: `- YYYY-MM-DD HH:MM <text>`. It belongs to the plan and stays as its archive when the plan closes, so it never needs rotating. | `factory record`, `relaunch`, `land` |
| `briefs/<sprint>.md` | The sprint's base brief (D6) | control, at plan acceptance |
| `briefs/<session>.md` | A relaunched session's continuation (D6) | `relaunch` |
| `status/<session>.md` | Each session's status (RULES.md's format) | the session; `relaunch` and `land` close it |
| `allowed/<sprint>.toml` | The sprint's allowed golden moves (D7) | control, at plan acceptance |
| `archive/` | Earlier files kept for history | control |

- Fleet tools that are not a plan's state stay where they are: RULES.md, the gate, memcap. The plan's STATE.md names
  the RULES file its sessions follow.
- The fleet's machine-wide paths stay in factory.toml (gate, state_dir).

### D5. Two plans share the machine gate as it is

Options: (a) a slot quota per plan; (b) a priority by plan; (c) the gate unchanged.

**Chosen (c).**
- The gate is already machine-wide: three slots, `--exclusive` for heavy runs, quiet mode, the nightly window. Sessions
  of any plan queue first come, first served.
- (a) lost: a quota would leave slots idle while another plan waits, against the owner's full-use ruling (2026-12-15).
  (b) lost: no evidence yet that a plan starves.
- Each control sees the other plans' running sessions in `orient`. That is what spacing `--exclusive` runs (standing
  practice) and writing a brief's "Beside you" lines need.
- The serial ruling (2026-12-19) reads per plan: one work session at a time in a plan, unless the owner says
  otherwise.
- Would change: the timing log showing one plan's suites waiting long behind another's. A priority by plan would come
  then.
- **Amendment (owner, 2026-12-19): the serial rule is replaced.** Sessions run in parallel, within a plan and across
  plans, wherever the work can proceed concurrently; no `/arch-design` starts until the work it depends on is finished;
  several plans may run at once; resource contention is the owner's to manage (resource gates come later); "quiet"
  still means quiet mode. `/control` states the rule this way and reads the owner's current word from the plan's
  STATE.md and DECISIONS.md.

### D6. How a brief carries over at a relaunch: a base brief plus a generated continuation

Options: (a) a template with placeholders filled at each launch; (b) a base brief per sprint plus a short
continuation generated at each relaunch; (c) the stopping session writes its successor's brief into its HANDOFF.

**Chosen (b).** It has three parts:
- **The base brief** (`briefs/<sprint>.md`) is written once, when control accepts the plan. It names no session and no
  start commit. Its first line may be a `/skill` command.
- **The identity line** is appended by `launch`, as launch.sh does today: "Your session name is X, for plan P. Keep
  <control>/status/X.md current as RULES.md says."
- **The continuation** is written by `relaunch` to `briefs/<next>.md`. It says which session stopped, at which commit,
  and that the branch is pushed as a backup. It tells the new session to start with the HANDOFF, and that the HANDOFF
  wins wherever the base brief says where to start or what is done. Any `--note` lines follow.

The opening prompt is base + continuation + identity line.

Why the others lost:
- (a) What changes between relaunches (what is done, which handoff points are left) is what the HANDOFF already says.
  Placeholders would have control fill them in by hand, which is the copying the owner wants gone. A placeholder
  language is also one more format to keep.
- (c) It puts control's instructions in the worker's hands, and a rule it dropped would go unseen. With (b), every rule
  control wrote reaches every session of the sprint word for word.
- The values briefs show the shape. values-b and values-c differ from values-a only in the session line, the start
  line, the handoff points and two later notes. Notes meant for the rest of the sprint go into the base brief; a note
  for one session goes into `--note`.
- Would change: sessions needing instructions at each relaunch that are neither standing rules nor one line.

### D7. Allowed golden moves: a file per sprint, judged at digest level

**Options for where they live:** a list in STATE.md; JSON; a file on the sprint's branch; TOML in the plan's folder.

**Chosen: `allowed/<sprint>.toml` in the plan's folder.**
- (a) A list in STATE.md lost: a script cannot check prose.
- (b) JSON lost: no comments.
- (c) A file on the branch lost: it would be the worker's to edit.
- Control writes the file when it accepts the plan. Plan briefs ask the planner to give its predicted moves in this
  form in PLAN READY, so control copies rather than retypes.

```toml
sprint = "schedules"
repo = "composite"
plan = "835468897"                 # the accepted plan's commit

[[move]]
cause = "settle commit: one settle pass a pool"
paths = ["tests/goldens/worlds/nhs.json"]
keys = ["*/tables/firings/*", "*/sidecar"]   # optional: which digests inside a JSON golden
# expect = "move" (default: predicted, reported when unmoved) | "may" (allowed, not predicted)
```

**What counts as a move.** Options: a changed golden file; a changed digest inside it.

**Chosen: per repo, per golden glob, a `format`:**
- `json`: composite's `tests/goldens/**/*.json`. Each changed scalar leaf is a move, keyed by its path (for example
  `reference/tables/firings/branches/trunk/content`). An added or removed file is one move.
- `file`: forge's `tests/**/golden/**` (jsonl, sql, json, debezium). Each changed file is one move.

A file-level check lost because composite's allowed moves are written per digest ("nhs in firings and the sidecar"). At
file level, a moved `cases` table in nhs.json would pass under the cause "firings".

**Matching.** All globs use `fnmatch` (`*` spans folders), for the config's globs, `paths` and `keys` alike. A `**/`
(B17), and a `*/` that is a whole folder (F3), may also match no folder: the key `*/sidecar` takes an example world's
top-level `sidecar`.

**The comparison base.** `git merge-base <main> HEAD` in the worktree:
- no fetch, no network;
- main is the repo's local main branch, which control fast-forwards at every landing;
- a sprint that merged main gets main's tip at that merge as its base, so main's own moves are not counted as the
  branch's.

### D8. Landing and relaunching run through one resumable step runner

- **The sha is an argument** (`land <name> <sha>`): it records control's acceptance. The command refuses unless the tip
  is that sha and the session's last report says `READY FOR ACCEPT <sha>` (or `HANDOFF READY <sha>`), matching a prefix
  of 7 or more hex digits. Taking the sha from the report alone could land a commit made after control read it.
  Amended (F1, 2026-12-20): the latest report that says it, not the last report; the reports after it are named.
- **All refusals come first.** Every precondition known in advance is checked before the first push. A command never
  half-runs for a reason it could have seen.
- **Resuming.** Options: re-run every step idempotently; keep a journal; both. **Chosen both.** A journal per session
  (`<state_dir>/landings/<name>.json`, `relaunches/<name>.json`) is keyed by the sha. Each step also has a read-only
  "already done?" check (remote branch at the sha, PR merged, tmux session gone, status file closed, worktree removed).
  A journal alone would trust a record a crash cut short; checks alone could not recover the PR number once the branch
  is deleted. A journal for another sha refuses.
- **Waiting for CI.** Options: block until CI ends; exit and let control re-run; a separate command. **Chosen: wait up
  to the repo's `ci_wait_min`, then exit 3**, keeping progress, and re-run to resume. Control runs `land` as a
  background task for a CI-required repo. Blocking would hold control's tool call past its limit. A separate command
  would give one routine two names.
- **Worker sessions are refused.** `land` and `relaunch` refuse to run when `FACTORY_ROLE=worker`. The guard reads only
  the command line, so without this a worker could reach `push` through the kit.
- **Amendment (control, 2026-12-19): a local-gates landing needs its gate run at the sha.** For a repo with
  `ci = "local"` (composite: its CI never starts), `land` does not merge on trust.
  - Each `[[repos]]` entry names `land_gates`: timing-log series (tools/factory/timing.py) that must have a run at
    exactly `<sha>` with exit 0, not killed and no crash. Composite: `["make test"]`; forge: none, CI decides.
  - `land` names the run in its output and in the DECISIONS line: "on local gates (make test at <sha>: 22 min,
    2026-12-19 18:40)".
  - Without one it refuses, unless `--override "<reason>"`; the line then says "<series> overridden: <reason>".
  - The log is read as it stands (orphans are not folded), so a dry run writes nothing.
- **Amendment (control, 2026-12-19, second): the sprint folder's removal after acceptance.** The session removes
  `docs/sprints/<sprint>/` at ACCEPT, after its report and its `make test`. `land <name> <sha>` therefore also
  accepts a tip that descends from `<sha>` when every commit between them has one parent and only DELETES files under
  `docs/sprints/<branch>/`. The report check and the local gate stay on `<sha>`; the push and
  `--match-head-commit` take the tip. The check prints those commits, and the DECISIONS line ends with "landed
  <tip>: <sha> plus only the removal of docs/sprints/<branch>/ (<commits>)". Any other change (a file added or
  changed anywhere, another sprint's folder removed, a merge) refuses as before. Amended (F2, 2026-12-20): the folder
  is the one `docs/sprints/<x>/` the branch added (absent at `merge-base(<main>, <sha>)`), whatever its name; the
  check line and the DECISIONS line name it. Not chosen: the session removing
  the folder before its final gate, because control reads the spec at acceptance and the shared implement-sprint
  skill would change mid-sprint.

### D9. Per-repo settings: a new top-level `[[repos]]` in factory.toml

Options: extend `[[nightly.repos]]`; a file per repo; a new `[[repos]]` table.

**Chosen the new table.** Each entry has: `name`, `path` (the main checkout), `main`, `system_prompt`, `ci`
(`required` | `local`), `ci_check` (the summary check, for example `lint + typecheck + test`), `ci_wait_min`,
`land_gates` (D8's amendment), and `goldens` (D7).
- Extending `[[nightly.repos]]` lost: those are the repos the nightly checks, with a sync command; changing them would
  change the nightly.
- A file per repo lost: it splits one fleet's config.
- **A session's repo is derived from its worktree**: the entry whose main checkout's `.git` is the worktree's
  `git rev-parse --git-common-dir`. There is no `--repo` argument to get wrong.
- **The status folder is the plan's, no longer the repo's.** Today's two folders (control2/status,
  forge-control/status) exist because there were two controls; a plan folder is now exactly that.

### D10. Recording: one line, and an Items row's status

- `record` appends `- YYYY-MM-DD HH:MM <text>` to the plan's DECISIONS.md.
- `record --item <id> --status todo|doing|done` sets that row's status cell in the plan's `## Items` table. The
  rewrite is atomic and changes only that cell. Plans now keep items in that table, not checkboxes.
- Every item is checked before anything is written: an unknown id or another status refuses with nothing written.
- It writes the file directly, not through the Obsidian CLI. `plans.py` already defines and parses the table, control
  edits the plan body directly today, and the note CLI's Obsidian path is for frontmatter.
- Would change: Obsidian sync conflicts on body writes. The write would then go through the Obsidian CLI.

### D11. The watch guard: a Stop hook in control's session

**Who is control.** Control of plan P is the session named `control-<P>` (beats and the identity cache are per name).
It is identified by, in order:
1. the identity cache;
2. `FACTORY_ROLE=control` together with `FACTORY_PLAN`;
3. the tmux or `FACTORY_SESSION` name `control-<P>`;
4. a prompt `/control <plan>`, or `/control` alone when exactly one plan is controlled. On that prompt the heartbeat
   hook records the session as control of that plan, unless `FACTORY_ROLE=worker`.

The prompt marker exists because control runs outside tmux with no variable set. The command that starts control
cannot be forgotten.

**What counts.**
- "A session running": a live tmux session `claude-<name>` with `FACTORY_ROLE=worker`, a pane not dead, and plan P.
  - Why tmux and not heartbeats: a session idle for hours waiting for acceptance still needs a watcher, because the
    owner's answer wakes control through it.
- "A watcher alive": a `factory watch` that registered `<state_dir>/watchers/<pid>.json` for P, or for no plan, and
  whose pid and start time are alive.
  - Why pid files and not a process scan: a scan cannot tell one plan's watcher from another's.

**What it does.**
- It blocks the turn's end once, naming the sessions and the exact command. The command starts the watcher as a
  background task, never with `&`, then runs `status`.
- When the hook is already active it allows the turn and records the gap with `state.record_error`, which `factory
  check`, `status` and the page show in red. Why block only once: a second block could loop a session that cannot
  start a watcher.
- It fails open on any error and records that the same way.

**Amendment (owner, 2026-12-20): a wake must be read.** On 2026-12-20 control woke three times (10:36, 11:17, 12:18),
read the watcher's lines, ran `status` and re-armed, and never ran `orient --mark-seen` or `report`: an owner answer
would not have been marked picked up, and a report carrying an ask could have been missed, since `status` shows the
phase, not the report.
- **`factory wake --plan P`** is the wake in one command: orient's output with the inbox marked seen, each session of
  P whose liveness or report changed since the last wake with its whole latest report and its status (phase, waiting
  on, ask), and the next watcher's command. It writes the plan's **wake stamp** `<state_dir>/wakes/<P>.json`.
- **The watcher names it.** `watch --plan P` exiting on a change writes the plan's **woke stamp**
  `<state_dir>/woke/<P>.json`, and its last line is `next: factory wake --plan P`.
- **The guard checks it.** When the woke stamp is newer than the wake stamp, the guard blocks the turn's end once and
  names `factory wake --plan P`, whether or not a worker runs (an owner answer can be the change). The once-only rule
  and the gap record are as above; when both blocks apply, one block names both, the wake first.
- Build decisions W1-W10 below.

### D12. Answers reach their plan's control

- `write_answer` stamps each answer with the plan of the ask's session, whether the answer comes from the page or the
  CLI.
- `inbox --plan P` returns only that plan's answers. The stamp holds after the session's record is gone.
- Older answers without a plan appear only in an unfiltered inbox.

### D13. Where the commands live

**In the kit** (`python3 -m factory <cmd>`), not in scripts in control's folder.
- The code is generic.
- The fleet's facts live in factory.toml, a plan's facts in its note, and a plan's state in its folder.
- The skill is generic text. Fleet specifics reach it through `orient`'s output, never through the skill parsing files.

**Escalations: none.** Nothing here contradicts a ruling, removes an ability, changes what an author writes or a
consumer reads, or drops scope.

**Added scope, with a notice:**
- `factory report` and `factory orient`, which fold in lastreport.py and wake.sh (about 45 minutes).
- `--plan` on `status`, `watch`, `inbox`, `answer`, needed for several plans.

### Slice 1 build decisions (scripts-1, 2026-12-19)

Made while building; none escalates (no ruling contradicted, no ability removed, no author- or consumer-visible
change, no scope dropped).

- **B1. `[launch] command` is a TOML list**, its first word found on PATH at launch (launch.sh's `command -v claude`).
  Lost: a shell string split by shlex, one more set of quoting rules to get wrong.
- **B2. A session record gains `ended`**, set when relaunch or land stops the session; launch's "live record" is one
  without it. Lost: "live" meaning its tmux session runs (the tmux check already says that, so the record check would
  say nothing), and any record blocking its name for ever.
- **B3. A relative brief path is relative to the plan's control folder** (§4's `briefs/<sprint>.md`; D4 puts briefs
  there). Lost: the working directory (control runs from the ecosystem repo); trying both (two rules to guess between).
- **B4. A derived record's base brief is `<control>/briefs/<branch>.md`**: the sprint is the branch, as D6's handoff
  folder and D7's allowed file already read it. relaunch refuses when it does not exist.
- **B5. A resumed run does not repeat the checks.** When the journal for the sha has steps done, the checks passed
  before its first step, and its own steps undo some of them (the old session gone, the next one running, the worktree
  removed). The journal is found by a 7+ digit prefix of its sha, so a resume works after the worktree is gone. Lost:
  re-running every check (a relaunch resumed after its launch, or a landing after the worktree's removal, would always
  refuse); skipping only the checks each step undoes (a list per step to keep right). Every step still has its own
  "already done?" check, and the merge has `--match-head-commit`.
- **B6. The exact commit goes to origin** (`<sha>:refs/heads/<branch>`): relaunch sends it while the old session still
  runs, and a commit made after the checks must not ride along. The merge passes `--match-head-commit <sha>` for the
  same reason.
- **B7. One `--override` covers both checks it may excuse** (a failed golden check, a missing local gate run). The line
  names each check it excused; an override nothing needed is said and not recorded. Lost: one flag per check, two
  reasons for one judgement.
- **B8. A clean worktree has no untracked files either** (`git status --porcelain`): `git worktree remove` refuses
  them too, and every refusal comes first.
- **B9. The next session's name:** the last letter a-y moves on, a trailing number counts up (scripts-1 → scripts-2);
  otherwise `--name` is needed.
- **B10. A step that fails writing a file the kit writes itself** (OSError) is a failed step like any other: the
  journal keeps what was done.
- **B11. Machine paths** (`~/.claude/projects` for report, `~/.claude.json` for the MCP list) follow the kit's
  pattern for machine-level files (state.QUIET, state.ERRORS): a module constant with an environment override
  (`FACTORY_CLAUDE_PROJECTS`, `FACTORY_CLAUDE_JSON`), not factory.toml keys: they belong to the machine, not the
  project.
- **B12. CI that has not started is pending:** gh's "no checks reported" waits to `ci_wait_min` and exits 3; it never
  merges. "Missing" is checks that finished without the summary check.
- **B13. `record`**: text alone appends a line; `--item` alone sets rows and appends nothing; both, rows first.
- **B14. "Left to control" names the item** whose Items title names the session or its branch; `<id>` when none does.
- **B15. launch prints the prompt as `<prompt: brief + continuation + the identity line>`**, not its text (a brief runs
  to pages); the identity line is printed when the session starts.
- **B16. Nothing on the landing path defaults** (review): a `[[repos]]` entry writes out `main` and `goldens`
  (`goldens = []` when it has none); `ci = "local"` needs `land_gates`, `ci = "required"` needs `ci_check` and
  `ci_wait_min` and takes no `land_gates`; unknown keys are config errors. A forgotten key would otherwise land on
  trust or judge no golden.
- **B17. `**/` also matches no folder** (review): `tests/goldens/**/*.json` takes `tests/goldens/a.json`. D7's fnmatch
  needs the slash, and a golden there would never be judged.
- **B18. The sha is 7 to 40 hex digits** (review): `HEAD` or a branch name would let the tip, not control, name the
  commit.

### Slice 2 build decisions (scripts-2, 2026-12-19)

None escalates (no ruling contradicted, no ability removed, nothing an author writes or a consumer reads changes, no
scope dropped).

- **C1. The control fields' rules live once, in the kit** (`plans.control_problems`); the note CLI loads it from the kit
  beside it (`tools/` of the same repo). Lost: a copy in the note CLI (two definitions of the layout drift); the kit
  importing the note CLI (the kit would need PyYAML and a skill's file).
- **C2. The required layout is STATE.md, DECISIONS.md, status/, briefs/, allowed/**: what control and the commands read
  and write. `archive/` stays optional. Lost: requiring `archive/` (an empty folder nothing reads).
- **C3. Folder and uniqueness rules hold for plans of any status**: a closed plan keeps its folder as its archive (D4),
  so its short name and folder stay taken. Lost: active plans only (a reused short name would make old DECISIONS and
  answers ambiguous).
- **C4. `note set` checks the one field it writes** (format, folder, layout, uniqueness, plans only); "all three or
  none" is checked by `lint` and `new plan`. Lost: `set` refusing until all three are present (it writes one field at a
  time, so no plan could ever get them).
- **C5. Plan folders join at first use, not at config load** (`Config.controlled_plans`): the hooks load the config on
  every event and never need them. Lost: at load (every plan note read on every tool call).
- **C6. A session's plan:** its launch record's, else its heartbeat's (`FACTORY_PLAN`), else the plan whose `status/`
  holds its file (D3's derivation). The guard and orient also read `FACTORY_PLAN` from the tmux environment.
- **C7. `/control P --dry-run` is a trial**: the skill only reads and starts no watcher, and the heartbeat hook does
  not record the session as control (a trial must not take over control's name, beat or guard).
- **C8. The skill runs the kit through `factory` beside it**, which finds the kit from its real location; the skill
  names it through the base directory Claude Code shows when it loads a skill. Lost: a fixed path in the skill (a fleet
  fact, and a trial from a checkout would run the installed kit); `cd tools` (relative worktree and brief arguments
  would change meaning).
- **C9. A watcher killed before it removes its file** is ignored by readers (pid and start time) and its file removed
  at the next registration.
- **C10. A newer control of P takes over the name `control-P`**; its beat keeps the older one as `previous`, and
  orient names it while its process lives (D1: "orient names an older one still alive").
- **C11. orient's sessions of P:** running in tmux, running per heartbeat, or an open status file (phase not `done`)
  touched within two days. Closed and old ones are left out (control2 holds a hundred).
- **C12. The starter is a `[[repos]]` entry** named `starter`, `ci = "local"`, `goldens = []`, no system prompt, land
  gate `factory kit`: the kit suite run through the gate with `GATE_SERIES="factory kit"`. Lost: a Makefile target in
  the starter (the starter is a template copied into other projects); the command line as the series (it names a path).
- **C13. The owner's D5 ruling** (parallel by default) is written into the skill as stated, and the skill names
  STATE.md and DECISIONS.md as where the owner's current word is.

### Slice 3 build decisions (scripts-3, 2026-12-19)

None escalates (no ruling contradicted, no ability removed, nothing an author writes or a consumer reads changes, no
scope dropped). Added, with this notice: quiet mode and timing drift on the page (the owner named them among the
shared parts; the snapshot had quiet and the CLI had drift, the page showed neither), and control's liveness and the
plan's watchers in each plan's head (E2). About 20 minutes of the slice.

- **E1. A plan's sessions on the page are orient's** (`orient.sessions_of`: running in tmux, running per heartbeat, or
  an open status touched within two days), each through `orient.session_view`. The page and orient cannot disagree.
  The plan's other sessions of the last two days show collapsed as "Recently finished". Control's own session is the
  head's control line, not a session. Lost: every session whose plan is P (closed ones would crowd the section).
- **E2. Each plan's head shows control's liveness and its live watchers**, "no watcher: an answer waits until control
  wakes" when there is none. An answer reaches control only when a watcher wakes it, so the owner sees at the box
  whether it will. Lost: leaving it to the problems banner (the guard records a gap only when control stops a turn).
- **E3. The server reads the plans again at every request** (`Config.fresh`: a copy with the C5 cache empty). Lost:
  the process-wide cache (a running page would keep the Items it read first and miss a new plan's sessions);
  reloading factory.toml per request (not asked; a config edit is rare and `factory check` follows it).
- **E4. The page writes nothing**: it reads the timing log without folding orphans (`timing.read(fold=False)`); the
  gate's next reader and `factory timings` fold them. Lost: folding from a reader polled every 15 s.
- **E5. The shared parts stay below the plans.** "Decisions needed" and "Sessions" there list only what no controlled
  plan owns; "Progress" becomes "Other plans" (plans without control, shown as before); "Decisions and milestones"
  keeps every line with its filter, since a plan's section shows only its last 20 and the search over history is an
  ability the page has today.
- **E6. A plan's section is built once per set of plans and its parts refreshed in place**, so an answer being typed
  survives the 15-second refresh, as it did in the one asks list.
- **E7. The page test runs the page's own script under node** against the served fixture snapshot, with a DOM of
  elements by id; it is skipped where node is absent. Lost: headless Chrome (a browser per run, timing-dependent);
  string checks of the served HTML (the render code would not run).
- **E8. The plan note's inline `**bold**` and `` `code` `` render** in the Status and item titles, after escaping;
  no other markdown.
- **E9. The note CLI's Obsidian call runs in its own session; a timeout kills that process group by PID** (finding F1
  of slice 2). Lost: killing the child alone (what it spawned would live on; the test shows it); any kill by pattern.
- **E10. A dead session out of tmux is history after two days** (cleanup, small, found in the real-state read: six
  forge sessions killed four days earlier without their last event showed red, and the header said "6 sessions need
  attention"). `is_current` keeps every other attention state shown whatever its age, and a dead session whose tmux
  session still exists; `status --all` and `/api/state?all=1` still list them. Lost: hiding every attention state
  after two days (a process alive but silent for days is a real alarm).
- **E11. The page's timing drift uses the nightly's floors**: a series shows when it rose past `drift_pct` by at least
  `floor_wall_s` or `floor_peak_mb`, as a nightly signal must. On real state the card went from 12 series (most "0 s vs
  0 s +35%") to 5. `factory timings` is unchanged. Lost: the CLI's flag alone (noise buries the real drifts on a page
  read at a glance); changing `timings` too (not asked; it prints every series with its numbers).

### Fast follow build decisions (land-fixes, 2026-12-20)

Three snags `land` and `relaunch` hit on 2026-12-19/20 (control2 DECISIONS.md, 22:52 to 09:28). None escalates (no
ruling contradicted, no ability removed, nothing composite's or forge's authors or consumers see changes, no scope
dropped).

- **F1. The report is the latest that gives the verdict for the sha** (dates-b, 22:52: the session's own report that
  the sprint folder was removed, asked for by control, displaced the accept report). Options: (a) the last report
  (before: any later line hides it); (b) skip later reports that look like a removal or timer note (prose patterns, a
  new one each time); (c) the latest report naming `<verdict> <prefix of sha>`. **Chosen (c)**, for land and relaunch
  alike (one function). The check line names how many reports came after it and the last one's first line, so a later
  word is never silent; the PR's body and "left to control" read the report found. A later report naming another sha
  needs no rule: the tip check holds land to `<sha>` or its removal-only descendant. Would change: a session that
  withdraws a verdict in words with no commit, if control lands without reading the check line.
- **F2. The sprint folder is the one the branch added, not the branch's name** (queue-b, 09:28: branch
  leaving-a-queue-2, folder docs/sprints/leaving-a-queue/). Options: (a) `docs/sprints/<branch>/` (before); (b) a sprint
  name kept in the session record or the allowed file (one more field to get right, and the allowed file's `sprint`
  must already be the branch); (c) any `docs/sprints/<x>/` absent at `merge-base(<main>, <sha>)`: the branch added
  it, so removing it leaves main as it was. **Chosen (c)**, one folder only: a second folder's deletion, a file
  directly in `docs/sprints/`, or a folder main already had refuses, each named. Deleting part of the folder still
  counts, as before. Would change: a sprint whose documents span two folders.
- **F3. A `*/` that is a whole folder may match no folder, in every glob** (queue-b: the key `*/sidecar` missed nhs's
  top-level `sidecar`; control added the bare key). Options: (a) keys only; (b) every glob, as D7 has one rule for
  the config's globs, `paths` and `keys`. **Chosen (b)**: one rule to read, B17's. In paths it widens an allowed
  `a/*/x.json` to `a/x.json` (never meant to be refused) and a config glob judges a little more (the strict side).
  `a*/b` still needs its folder: only a `*` that is the whole folder name drops.
- **F4. relaunch's handoff is the branch's** (queue-a, 06:50: control's base brief named the sprint's folder). No
  change to what it reads (B4: the branch keys the base brief, the allowed file and the handoff). Its refusal says
  so, and docs/factory.md's relaunch row and `handoffs` field name `<handoffs>/<branch>/HANDOFF.md`, so a base brief
  names that path.

### Fast follow build decisions (wake-and-reading, 2026-12-20)

D11's amendment, `factory finding`, and three standing rules in the /control skill (read whole and cite; the learner
test; a second reader), from control's slips of 2026-12-20 (vault finding
findings-that-span-repos-or-turn-on-intent-are-triaged-wrongly-by-agents). None escalates: no ruling contradicted, no
ability removed (`orient` and `report` are unchanged), nothing composite's or forge's authors or consumers see changes,
no scope dropped.

- **W1. Two stamps per plan, in the kit's state folder**: `woke/<P>.json` (the watcher's) and `wakes/<P>.json`
  (wake's), beside `watchers/` and `beats/`. Options: (a) one file per plan holding both times; (b) the plan's control
  folder; (c) two files in `<state_dir>`. **Chosen (c).** (a) lost: two writers of one file (a watcher exiting while a
  wake runs) need a lock for no gain. (b) lost: the control folder is the plan's operating state for people (D4); the
  kit's machine state (watchers, beats, answers) lives in `<state_dir>`.
- **W2. "Changed" compares liveness by kind**: working, in tool and background are one kind, busy. Lost: the exact
  liveness (every wake would reprint each working session, which moves between them at every tool call); the report
  alone (a session that died or went stale without a new report would not be shown). Would change: a busy state
  control must act on.
- **W3. A report the last wake already printed whole is named, not printed again**: its first line and
  `factory report <name>`. Lost: printing it whole again. Beside a changed liveness, an old report printed whole reads
  as new, which is the misreading this work is for, and it costs control's context at every wake. A first wake (no
  stamp) prints every session's report whole. Would change: control losing what it read between wakes.
- **W4. The wake stamp's time is when the wake began reading**, so a watcher that wakes while a wake runs is unread.
- **W5. A watcher without `--plan` stamps every controlled plan** and names a wake per plan. Lost: no stamp (the guard
  counts an unfiltered watcher as every plan's watcher, D11; its wake must count the same way); only the plans whose
  sessions changed (a factory problem belongs to every plan).
- **W6. wake prints orient's whole output** (one source; the skill's step 1 was `orient --mark-seen`), then the
  changed sessions. Lost: a cut of orient (two views of a plan to keep in step). Without `--plan` and several plans
  controlled it lists them and exits 2: nothing was read or written.
- **W7. The unread wake blocks whether or not a worker runs**; the no-watcher block keeps D11's condition. An owner
  answer reaches control through the watcher when no session runs.
- **W8. `finding` runs the note CLI of the kit's own repo** (as the note CLI loads the kit beside it, C1) with
  `--vault` and `--vault-path` from `[plans] vault` (the config now keeps the vault's name and folder), from the kit's
  repo folder, so the binding of the repo control runs in does not matter. Lost: importing the note CLI's resolver
  (its internals; the brief named `path`); a note CLI found on PATH (another copy, maybe another version). It prints
  any note the slug names, not only findings: the slug space is the vault's, and the frontmatter says the type.
- **W9. The learner test is written without fleet names**: "the producer's emit", "the consumer's presentation". The
  skill holds no fleet names (§2; `test_skill`); for this fleet the producer is composite and the consumer forge, as
  the brief states it.
- **W10. The skill's wake splits act, record and the watcher into steps**, and says the Stop hook enforces it. The
  start-up keeps `orient`: a fresh control has no wake to read and needs the plan's files and Items.

---

## 2. Command interfaces

**Conventions for every command:**
- Exit codes: 0 done, 1 refused or failed, 2 usage or config error, 3 waiting.
- `--plan` is needed only when more than one plan is controlled. Commands that take a session read the plan from the
  session.
- **`--dry-run`** on every command that changes anything:
  - it runs the read-only checks, so it says whether the command would refuse;
  - it prints each step with its exact command line;
  - it writes nothing: no record, journal or file, no tmux call, no git or gh call that changes anything.
- Read-only commands need no `--dry-run`.

### `factory launch [--plan P] <name> <worktree> <brief> [--dry-run]`

- **Checks:**
  - `[launch]` is configured;
  - the plan resolves;
  - the worktree belongs to a configured repo;
  - the brief and the repo's system prompt exist;
  - neither tmux session `claude-<name>` nor a live record of that name exists.
- **Does:**
  1. Copies the repo's disabled MCP servers onto the worktree's entry in `~/.claude.json`. This is mcp_off.py's
     behaviour unchanged: atomic, read back, retried, and a failure warns but the launch goes on.
  2. Runs `tmux new-session -d -s claude-<name> -e FACTORY_ROLE=worker -e FACTORY_PLAN=<P> -c <worktree> -x 200 -y 50
     <[launch] command> --system-prompt-file <repo prompt> "<base brief>\n\n<identity line>"`.
  3. Sets `remain-on-exit on`.
  4. Writes the session record.
- **Prints:** each step and the tmux command line.

### `factory relaunch <name> <sha> [--name N] [--note TEXT]... [--dry-run]`

At "HANDOFF READY <sha>".

- **Checks:**
  - not a worker session;
  - the session resolves (record, or derived);
  - the worktree's tip is `<sha>` and the worktree is clean;
  - a report names `HANDOFF READY <sha>` (the latest that does; later reports are named: F1);
  - `<handoffs>/<branch>/HANDOFF.md` (the branch's name, not the sprint's: F4) was written after the session started
    and names a 7+ digit prefix of `<sha>`;
  - the next session does not exist. Its name is the last letter moved on by one (`dates-a` → `dates-b`; `--name`
    overrides).
- **Does:**
  1. Pushes the branch to origin as a backup (skipped if the remote is already at `<sha>`).
  2. Stops the old tmux session (only if it is control's).
  3. Closes its status file: `phase: done`, `waiting on: nothing`, `ask: none`, `updated` now; other lines are kept.
  4. Writes `briefs/<next>.md` (the continuation).
  5. Launches the next session with the same plan, worktree and base brief.
  6. Appends a DECISIONS line: "<name> HANDOFF READY at <sha> (pushed as a backup); <next> launched in <worktree> from
     <brief> + <continuation>".
- **Prints:** each check and step.
- **Resumable:** re-run the same command to continue.

### `factory check-goldens <name> [--allowed FILE]`

Read only.

- **Reads:** the session's repo, its golden globs, and the allowed file (default `<plan control>/allowed/<branch>.toml`).
- **Does:** lists every golden move between `merge-base(<main>, HEAD)` and HEAD (D7) and judges each against the
  allowed file.
- **Prints:**
  - the base commit;
  - `ALLOWED`: the moves by file, leaves under one parent on one line, each with its cause;
  - `NOT ALLOWED`;
  - `PREDICTED BUT UNMOVED`: entries with `expect = "move"` that matched nothing;
  - a note when the worktree is dirty, since only commits are judged.
- **Exit:** 1 on any move not allowed; 2 on a missing or invalid allowed file, or a changed JSON golden that does not
  parse.

### `factory land <name> <sha> --title "<plain words>" [--override "<reason>"] [--dry-run]`

At "READY FOR ACCEPT <sha>".

- **Checks** (all before the first push):
  - not a worker session;
  - the session resolves;
  - the tip is `<sha>`, or `<sha>` plus only the removal of the sprint folder the branch added (D8's amendment, F2),
    and the worktree is clean;
  - a report names `READY FOR ACCEPT <sha>` (the latest that does; later reports are named: F1);
  - `check-goldens` passes, or `--override` gives a reason;
  - the main checkout is on its main branch and clean.
- **Does:**
  1. Pushes the branch.
  2. Opens the PR with `gh pr create --base <main> --head <branch> --title T --body-file -`. The report goes in on
     stdin, because gh is a snap and cannot read /tmp. An open PR for the branch is reused.
  3. If `ci = "required"`: polls `gh pr checks <n> --json name,state,bucket` up to `ci_wait_min`. If CI is still
     pending, it exits 3; re-run to resume. If `ci_check` fails or is missing, it exits 1.
  4. Merges with `gh pr merge <n> --merge`. For `ci = "local"` this happens on the local gates, with no CI step.
  5. Runs `git pull --ff-only` in the main checkout.
  6. Stops the tmux session.
  7. Closes the status file.
  8. Runs `git worktree remove` (stops if the worktree is dirty).
  9. Runs `git push origin --delete <branch>`.
  10. Appends a DECISIONS line: "<REPO> PR #<n> (<branch>, session <name>) MERGED on green CI (<check>) | on local
      gates; main <sha>[; golden check overridden: <reason>]".
- **Prints:**
  - each check and step;
  - then, after a dry run too, what is left to control: the report's findings lines, the plan note and its Status to
    rewrite, the item to set (`factory record --plan P --item <id> --status done`), STATE.md and TRIAL.md.
- **Resumable:** after any failure, re-run the same command.

### `factory record [--plan P] ["<text>"] [--item <id> --status todo|doing|done]... [--dry-run]`

- **Checks:**
  - the plan resolves;
  - the text is one line;
  - every item id exists once in the plan's `## Items` table, and every status is one of the three.
- **Does:** sets each item's status cell, then appends `- YYYY-MM-DD HH:MM <text>` to the plan's DECISIONS.md. It is
  all or nothing.
- **Prints:** the line and the rows as written.

### `factory report <name>`

Read only. Prints the session's last `Control session:` text: its transcript path, time and text.
- The transcript is found from the session's heartbeat, or else as the newest transcript in the worktree's project
  folder.
- It replaces lastreport.py.

### `factory orient [--plan P] [--mark-seen]`

Read only, except that `--mark-seen` marks the plan's inbox answers as seen.

For one plan it prints:
- the plan's folder and the files to read (STATE.md, DECISIONS.md, policy, the plan note);
- the plan's Status paragraph and its Items: doing, ready, and counts;
- the live watchers for the plan, or `NONE` with the command to start one;
- the plan's inbox;
- each session of the plan: liveness, worktree, branch, and the first line of its last report with its age;
- "beside you": the other plans' running sessions, with repo and branch.

Without a plan, when several are controlled, it lists them. It replaces wake.sh and RESUME.md's first steps.

### `factory wake [--plan P] [--dry-run]` (D11's amendment)

What `orient --plan P --mark-seen` prints, then each session of P whose liveness (by kind, W2) or report changed since
the last wake: its status file's phase, waiting on and ask, and its whole latest report (W3), then the sessions gone
and unchanged since, then the commands for the next watcher. Writes `<state_dir>/wakes/<P>.json`. `--dry-run` writes
no stamp and marks nothing seen.

### `factory finding <slug>`

Read only. A vault note printed whole after its path, its Log included: the slug or a unique prefix, resolved by the
note CLI's `path` (W8). Exit 1 on an unknown or ambiguous slug, 2 when the config names no vault.

### `factory status|watch|inbox|answer|ask ... [--plan P]`

- **Without `--plan`:** as today. `status` also shows `[plan]` after a planned session's name.
- **With `--plan`:**
  - only that plan's sessions, asks and answers;
  - `watch --plan P` wakes on P's sessions, on answers for P, and on factory problems.
- **Every `watch`:** registers itself while it runs (D11) and ignores control-role sessions. On a change it writes the
  woke stamp of its plan (every controlled plan's without `--plan`) and its last line is `next: factory wake --plan P`.

### Hooks

- **`hooks/factory_watch_guard.py`**: the Stop hook, registered for every session. It does nothing outside a control
  session (D11).
- **`hooks/factory_heartbeat.py`**: on the prompt `/control [plan]`, it records the session as control of that plan.
  Nothing else changes.

### `/control [plan]` (user-level skill, `.claude/skills/control/SKILL.md`)

**Start-up:**
1. `factory orient --plan P`.
2. Start `factory watch --plan P --timeout 60` as a background task (never with `&`), then run `factory status --plan
   P` right after.
3. Read STATE.md, the plan's Status and Items, the last 40 DECISIONS lines, policy, and the RULES file named in
   STATE.md.
4. Tell the owner in plain words where things stand.
5. Carry on with STATE.md's next action.

**On every wake:** `orient --plan P --mark-seen`, `report <name>`, and a new watcher before the turn ends. Amended
(2026-12-20): `wake --plan P`, act, record, a new watcher; the guard enforces it. Standing rules added: read whole and
cite; the learner test for data findings; a second reader for accepting a strict plan and closing a finding.

**Standing rules** (generic, from CONTROL.md and RESUME.md):
- Answer the owner first.
- Plain words, and what a result means for authors and learners.
- Rule only on the four escalation kinds and on disagreements.
- One work session at a time in the plan, unless the owner says otherwise.
- Added scope gets a notice to the owner. Dropping or deferring scope is the owner's.
- Read status files, not screens.
- Fresh sessions at stage boundaries.
- Kill only what control started.
- Control writes no product code.
- Every deterministic step goes through its command.
- Always pass `--plan`.

The skill holds no fleet names.

---

## 3. The build in three slices

Each slice is one short session and one PR on the starter. Each has:
- tests on fixtures in `tools/factory/tests`: a throwaway git repo with a bare `origin` and goldens, fake `tmux` and
  `gh` executables first on PATH that log every call, a temp config, a temp plans folder, a temp `~/.claude.json`.
  No network, and no real push, merge, launch or vault write;
- the kit suite green (123 tests today, about 40 seconds);
- a dry run on real state at its end, read only. Its inputs are a scratch config and a copy of the plan note in
  `~/.cache/control-scripts/`. Before and after the run, a check that the worktree, tmux sessions, state dir and
  control's folder are unchanged.

### Slice 1: launch, relaunch, check-goldens, land, record (about 5 h; first: dates-a's acceptance is about 10 h away)

Built in this order, so the command needed next lands first:
1. The base: `[launch]` and `[[repos]]` in config; the plan's three frontmatter fields read by `plans.py`; `resolve`;
   session records (derived for dates-a); the step runner.
2. `record`.
3. `launch` and `relaunch` (dates-a's next handoff point is after its phase 6, possibly before acceptance), and
   `report`.
4. `check-goldens`.
5. `land`.

- **Tests:**
  - each check of each command refuses with nothing changed;
  - the whole relaunch, and the whole landing for a local-gates repo and a CI-required one (pending, then pass, fail,
    missing, timeout and resume);
  - resuming after a failed step, and refusing a journal for another sha;
  - `--dry-run` changes nothing;
  - golden judging at digest level, the merge base after merging main, added and removed goldens, predicted but
    unmoved;
  - Items rows set all or nothing;
  - deriving a record from a live worker tmux session.
- **Dry run on real state:**
  - `check-goldens dates-a` on ~/projects/worktrees/schedules, against an allowed file built from STATE.md § Running;
  - `relaunch dates-a <tip> --dry-run` and `land dates-a <tip> --title "dry run" --dry-run`, expected to refuse for true
    reasons (no matching report at the tip);
  - the plan's fields are given in the scratch copy of the note.
- **Before control uses it (no note CLI support yet):** control adds the three fields to the plan note's frontmatter by
  hand, adds `[launch]` and `[[repos]]` to factory.toml, writes `allowed/schedules.toml` and `briefs/schedules.md` in
  control2, and runs `factory check`.

### Slice 2: `/control`, the plan fields in the note CLI, the folder layout, the watch guard (about 3.5 h)

- **Contents:**
  - the note CLI's fields (`validate_plan_control`, `set`, `lint`);
  - `factory check` validating each plan's folder layout, and unique short names and folders;
  - plan folders joining the status folders and decisions files;
  - `--plan` on `status`, `watch`, `inbox`, `answer`, `ask`;
  - answers stamped with their plan;
  - watcher registration;
  - control's identity (the `/control` marker, `FACTORY_ROLE=control`, `control-<P>`);
  - the Stop hook;
  - `orient`;
  - the skill;
  - docs/factory.md (the layout, the plan fields, the commands, the hook).
- **Tests:**
  - every field problem, decided without Obsidian;
  - the marker in each case (with a plan, alone with one plan, alone with two, a worker);
  - the guard (block, allow with a watcher for the plan or an unfiltered one, block with only another plan's watcher,
    `stop_hook_active` records, fails open);
  - watch and inbox filtered by plan;
  - the skill naming only real commands and flags, and no fleet names.
- **Dry run on real state:** `orient --plan finish` and `status --plan finish` against the scratch config; the Stop
  hook run against a recorded control event, with dates-a running and no watcher, printing its block.
- **Control at landing:**
  - link the skill into `~/claude_skills/skills/`;
  - register the Stop hook;
  - `note set` the three fields (replacing the hand edit) and run `note lint`;
  - rewrite control2 to the layout;
  - start with `/control finish`.

### Slice 3: the status page per plan (about 2.5 h)

- **Contents:**
  - `snapshot` gains each controlled plan's items and progress, Status text, sessions, open asks, and its last 20
    DECISIONS lines;
  - `ui.html` gets one section per plan, each with its own answer box (the answer POST is unchanged, and slice 2
    already stamps answers with their plan);
  - sessions not in any plan appear as today.
- **Tests:**
  - the snapshot per plan;
  - an answer posted for plan A reaches `inbox --plan A` and not B;
  - the page served with every section rendered from a fixture snapshot.
- **Dry run on real state:** `factory snapshot` against the scratch config, read only. The page is served on a spare
  port and its `/api/state` checked.

**Order and sizes:** 1 → 2 → 3, about 11 h of session work in all. Slice 1 is the largest and could be cut, after
`land` (its steps 1-2 and 4-5) and before `relaunch` (step 3), if control would rather have `land` sooner.

---

## 4. What control and the owner will type differently

| Today (by hand) | After the slices |
|---|---|
| Owner pastes RESUME.md's start-up prompt into a fresh session | `/control finish` (slice 2) |
| `launch.sh` or `forge-control/launch.sh` (each calling mcp_off.py) | `factory launch --plan finish <name> <worktree> briefs/<sprint>.md` |
| At HANDOFF READY: copy and edit the brief, push, kill the tmux session, close the status file, launch, add a DECISIONS line | `factory relaunch <name> <sha>` |
| Compare moved goldens by hand with STATE.md § Running | `factory check-goldens <name>` (allowed file written once, at plan acceptance) |
| The merge routine (STATE.md § Standing practice), 12 steps | `factory land <name> <sha> --title "..."` (a background task for forge; re-run to resume) |
| `echo "- <date> ..." >> DECISIONS.md`; edit the plan's Items row | `factory record --plan finish "..." --item A1 --status done` |
| Remember to start a watcher after every acceptance and wake | the Stop hook blocks the turn's end and names the command (slice 2) |
| `wake.sh <file> <worktrees>`; `lastreport.py worktrees-<x>` | `factory orient --plan finish --mark-seen`; `factory report <name>` |
| status, watch, inbox across everything | the same with `--plan finish` |
| Owner answers on the page under one list | each plan's section with its own answer box (slice 3) |

Still control's: reading the report and deciding acceptance, the base brief and the allowed-moves file at plan
acceptance, rulings, the plan's Status prose, STATE.md, TRIAL.md, vault findings.

## 5. Migration from today

Today there is one plan, one control folder (`~/.claude/handoffs/control2`), and an old second status folder
(forge-control/status).
- **control2 stays the working plan's folder**, so every running session's paths stay valid: status, gate, memcap,
  RULES.md. The plan note gets `control: ~/.claude/handoffs/control2`, `short-name: finish`,
  `handoffs: ~/.claude/handoffs`.
- **DECISIONS.md:** today's file holds the old plan's rulings and today's. It moves to
  `archive/DECISIONS-before-<date>.md`, and a new DECISIONS.md begins with a line naming the archive.
- **STATE.md** is cut to operating state. control2 gains `allowed/schedules.toml` and `briefs/schedules.md` (dates-a.md
  without its session line).
- **Forge sessions** write status to the plan's folder from now on. forge-control/status stays in
  `paths.status_dirs` as history.
- **dates-a**, launched before the kit, resolves to plan finish (its status file is in control2/status). It gets a
  derived record at its first relaunch or landing.
- **A second plan** gets its own folder in the same layout, the three fields on its note, and its own control, started
  with `/control <short-name>`.

## Visible to authors and consumers

None. Nothing in composite's or forge's grammar, emits, exports or refusals changes.

For the owner:
- `/control <plan>` replaces the start-up prompt.
- `factory status` shows a session's plan.
- status, watch and inbox take `--plan`.
- `note set` and `note lint` know three plan fields.
- `factory check` names problems in plan folders and repos.
- The page gets a section per plan (slice 3).
