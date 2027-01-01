# Adoption Contract

How a repo adopts the starter's shared skills, agents, and context tooling.
This is the contract: what the starter provides, what the adopting repo must
provide, and the gate that verifies the handshake. If onboarding a repo
requires something this document does not say, the fix is to this document —
not a private workaround in the repo.

## The model

- **Shared bodies are symlinked, not copied.** Skills and agents listed below
  live here, once. An adopting repo symlinks them; drift is impossible.
  Accepted cost: the repo's git history no longer shows which skill version
  produced a sprint — that history lives in this repo's git.
- **The worker protocol is copied, then extended.** `worker-protocol.md` is a
  per-repo file built from this repo's base plus repo-specific sections. The copy is
  accepted here deliberately; keep the base portion byte-identical so drift is greppable.
- **Repo facts are declared, not assumed.** Shared bodies read the shape keys
  an adopting repo declares in its `understand` bundle frontmatter. A skill
  configured by a key names both branches in its own prose and keys them to
  the declared value — there is no templating engine.
- **Degrading a skill is never an option.** If a repo lacks something a shared
  skill reads (a doc section, a bundle, an agent), the repo adds it. A skill
  that quietly does less in one repo is the failure mode this design removes.

## What the starter provides

**Shared skills** (symlink targets): `arch-design`, `arch-review`,
`create-sprint`, `implement-sprint`, `build-step`, `review-sprint`,
`audit-docs`, `fold-pending`, `whats-next`. Linked once per machine into
`~/.claude/skills/`: `feature`, `control`, `understand`, `note`, `consult`,
`session`, `remote-session`. `understand` is also linked in the repo, for its
pre-commit gate.

**Shared agents** (symlink targets): `reviewer`, `doc-auditor`. These bodies
carry no repo principle content: repo principles reach them through the injected
worker protocol and by reading the repo's `CLAUDE.md`.

**One page of rules that the skills name and do not repeat:** how we decide, prove,
report and stay safe, which model does what, and what runs on which machine. Mine
describes my own machines and lies in a private repo; the skills name it as
`~/projects/fabulexa_ecosystem/HOW-WE-WORK.md`. If you adopt the skills, write your
own and change that path. What they expect of it: the kinds of decisions that go to
you, a table "When the design is wrong or silent", and the sections "Staying safe"
and "Heavy commands".

**The base of the worker protocol**: `.claude/worker-protocol.md` (generic sections).

**What was retired** lies in `deprecated_skills/`, with the reason for each.

**Tools**: `tools/mdnav` (prints the outline of a markdown file; nobody has to use it),
`tools/hooks/inject_worker_protocol.py` (SubagentStart protocol injection),
`tools/hooks/deny_question_tool.py` (AskUserQuestion block),
`tools/hooks/git_commit_guard.py` (subagent git-write block),
and the `understand` loader (`load.py`, `template.md`). Hooks are symlink
targets like the skills; their per-repo knobs live in the adopting repo's
`.claude/hooks-config.json`, never in the hook body.

### Symlink form

Links are committed **relative**: `../../../leos_claude_starter/...` from
`.claude/skills/`, `.claude/agents/`, and `tools/hooks/`. This assumes two
layout conventions, which the adopting machine must keep:

1. The starter is cloned as a **sibling of the repo** (both under the same
   parent directory).
2. Git worktrees are created at the **same depth** as the main checkout — or,
   if they live one level deeper (e.g. `<parent>/worktrees/<branch>`), the
   machine adds one compensating link:
   `ln -s ../leos_claude_starter <parent>/worktrees/leos_claude_starter`.

## What the adopting repo must provide

### `CLAUDE.md`

Auto-loaded repo identity. Shared bodies read it by **section name**, so these
sections must exist:

- **Core Principles** — including a config-boundary / no-invented-values
  principle stated with reject/accept precision (code examples of what fails
  and what is fine). Shared skills and agents hold designs and code against it. Principles are cited **by name, never by number** in every shared
  body; numbering is repo-local and collides across repos.
- **Key Invariants**, **Anti-Patterns** — the reviewer's checklist points here.
- **Phase Status** — `whats-next` reads it for current phase scope.
- **The commands**: how the step's tests, the whole suite and the last gate are run.

### `.claude/understand/` bundle(s)

At least an `architecture` bundle, with the shape keys declared in its
frontmatter. The keys (semantics and validation in
`.claude/skills/understand/template.md`, the authority):

| Key | Values | Read by |
|---|---|---|
| `layout` | `monorepo` \| `single-package` | every consumer — decides which prose applies |
| `packages` | directory glob (monorepo only; error under single-package) | whoever works per package |
| `subsystem-docs` | directory of per-subsystem architecture docs | doc-loading skills, `audit-docs` |
| `typecheck-hook` | optional: the repo's pre-commit typecheck hook name | sessions, as a fact about the repo |
| `output-judge-agent` | optional: the repo's output-judging agent name | sessions that want output judged |

`load.py <repo> --check` validates the declaration (unknown key, bad enum,
monorepo-without-packages, file-glob-where-directory-required, dangling agent
reference) and that every bundle selector resolves. **Wire it into pre-commit**
so a renamed heading or missing key fails at commit time, not mid-task.

### `.claude/worker-protocol.md`

Copy the starter base, then append repo-specific sections — at minimum a
config-boundary section restating the repo's no-invented-values principle with
its scope test and reject/accept examples, voiced for what the repo's authors
configure. Every subagent gets it, the `reviewer` included.

Register `tools/hooks/inject_worker_protocol.py` as a SubagentStart hook
(matcher `*`) in `.claude/settings.json`.

### `.claude/hooks-config.json`

The per-repo knobs the shared hooks read (missing file or key = safe-empty):

```json
{"git_committers": []}
```

`git_committers` — agents allowed to run mutating git besides the top-level session.
Empty, or no file at all, means that only sessions commit, as the skills expect.

### Repo-specific agents and skills

- If the program makes output worth judging, an **output-judge agent** (whatever
  `output-judge-agent` names) — the repo's own definition.
- Repo-specific skills stay in the repo. A sentence that cannot be written
  without naming a repo-only noun belongs in a repo-only skill, not a shared
  one.

### Docs the shared bodies read

- `docs/architecture/README.md` — architecture index.
- `docs/PROCESS.md` with a **Documentation Lifecycle** section (`fold-pending`
  follows it).
- Source under a layout matching `':(glob)**/src/**/*.py'` — the portable
  pathspec every shared gate uses.

### Note vault binding (if using vault-integrated skills)

`fold-pending`, `whats-next`, and the QA chain track findings through the
`note` skill. The repo needs `.claude/note.json` and registration in the
vault's `meta/note-areas.md` (two-key handshake; see the note skill).

## Handling a repo difference

When a shared body reads differently in a new repo, climb this ladder — take
the **highest** rung that works, and never fork the skill:

1. **Find one expression correct everywhere** (e.g. the portable pathspec).
2. **Delete it** — a difference is usually a bug in both, not a variation.
3. **Declare a shape key** — a commitment every adopter keeps forever, so
   third choice, not first.
4. **Rewrite the prose to name the role, not the instance.** Vocabulary is
   never a knob.
5. **Accept the skill does not move** — it was repo-specific all along.

## Onboarding checklist

1. Provide the repo-side artifacts above (CLAUDE.md sections, understand
   bundle + shape keys, worker-protocol, hooks, docs), and your page of rules.
2. `python3 .claude/skills/understand/load.py <repo-root> --check` → zero
   errors.
3. Symlink the shared skills and agents from this repo.
4. Delete the repo's superseded local copies (and any retired skills this
   repo has removed — check git history here, not the repo's).
5. Run `/whats-next`, and take one small fix through `/implement-sprint`; anything that reads wrong is a defect in this contract or a
   missing repo artifact — fix it there, never by editing a shared body for
   one repo.
