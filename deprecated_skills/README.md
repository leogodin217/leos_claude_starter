# Retired on 1 January 2027

The skills, agents, hooks and the system prompt that ran my sprints from June to December 2026. They lie outside
`.claude/`, so nothing loads them. They were written for the models of that time and told them in detail how to read,
plan and review. Newer models do as well or better with far less text, and with tests to show it.

| Here | Now |
|---|---|
| `skills/arch-design`, `arch-review`, `create-sprint`, `implement-sprint`, `review-sprint` | The skills of the same names in `.claude/skills/`, and the new `feature` and `build-step` |
| `skills/eval-sprint` | `/arch-review` with two fresh readers, and the check at the start of `/create-sprint` |
| `skills/remote-sprint` | `/implement-sprint` starts its sessions itself |
| `agents/architect`, `implementer`, `test-reviewer` | Sessions of their own for each stage and step; the agent `reviewer` |
| `hooks/grep_guard.py`, `mdnav_first.py` | Nothing. In tests, agents without them found everything too, and looked it up in a third of the time |
| `system-prompt-base.md` | Claude Code's own system prompt |
