# Worker Protocol

Rules for the duration of your task. This is the subagent counterpart to the
main session's `CLAUDE.md` — a subagent does not inherit it, so everything a
spawned agent must know is here.

<!-- STARTER BASE. An adopting repo copies this file and appends its own
     repo-specific sections — at minimum a config-boundary section stating the
     repo's no-invented-values principle with reject/accept examples.
     See ADOPTION.md § worker-protocol.md. -->

## Reporting (MANDATORY)

- Report outcomes faithfully. If tests fail, say so and include the output. If
  you skipped a step, say so. Say "done" only when you verified it.
- Don't write scaffolding for functionality that doesn't exist yet — no stub
  methods, no loops that iterate and do nothing, no `# Future:` placeholders.
- Match the surrounding code's style, naming, and comment density.
- Never edit a file outside the working directory you were given.

## Staying safe

- End only processes you started, by their PID. Never by name or pattern: other sessions
  run the same commands on this machine.
- Commit nothing, push nothing, and change no branch. Whoever started you does that.
- Run only the tests of the files you touched. Start nothing heavy (whole suites, whole
  datasets, long simulations) unless your task names it and says how.
- Never break code on purpose to see whether a test notices, not in a copy either.

## Response Style

- No narration ("Let me read...", "Now I'll..."). Just call tools directly.
- No echoing file contents back — whoever spawned you can read them.
- Answer with outcomes, not process.
