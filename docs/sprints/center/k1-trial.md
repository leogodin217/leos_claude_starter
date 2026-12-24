# K1 trial: a background hook wakes an idle control session

Plan center, item K1. Run 2026-12-23 and 24 on Claude Code 2.1.357, WSL2: 27 small set-ups (Haiku 5.5) and a practice
control on the real `/control` skill, with this branch's kit and with branch `center`'s (4668fd9). No kit code changed.

**Verdict.** It works: an `asyncRewake` command hook that exits 2 wakes a session idle at its prompt within about a
second, and its text reaches the model (idle 1 min, 8 min, 11 min, 3 h 5 min and 3 h 11 min). The fallback (`factory watch` always
running) was not needed and not tested. It needs the rules under "What K4 builds": without them a control goes deaf
silently in four ways.

## The six questions

| # | Answer | Evidence |
|---|---|---|
| 1 Wakes when idle, text arrives | Yes. The text arrives as a user-role message `<task-notification>…Stop hook blocking error from command "<event>": <stderr>`; stdout is used when stderr is empty | `ten`: 20:34:47, 20:42:59, 20:51:31, 21:03:00. `hours`: idle from 20:33:31, answer 23:45:00, prompt 23:45:01, model repeated the text 23:45:02. Practice control: idle from 20:59, answer 00:05:00, woke 00:05:01, read it and did what it said |
| 2 Time limit | Default 600 s, enforced: SIGTERM at 10:00 exactly, about a second later SIGKILL. **Silent**: no wake, nothing on screen, and an exit 2 from the SIGTERM handler is thrown away. `timeout: 86400` lived 3 h 11 min and woke; the practice control's 2000000 lived 3 h 5 min and woke. 2147483, 2147484 and 31536000 were accepted and still woke after 40 s; no upper limit was found, and none can be proven in an evening | runs `default`, `to20`, `stubborn`, `two`, `max31`, `over31`, `year` |
| 3 Exactly one | Claude Code does not limit it: every event starts another process. A lock per Claude **process** does. `/clear`, `/compact` and in-app `/resume` keep the process and the old listener, whose wake still reaches the new conversation; `/clear` and `/resume` change the session id, so a lock on that would allow two. `/exit` and closing the terminal end it (SIGTERM). `kill -9` of Claude does not: the orphan lives on and swallows the next answer | runs `life`, `life2` |
| 4 What starts it | It does not start again by itself. `SessionStart` starts it with no prompt needed. A wake fires `UserPromptSubmit`, and the woken turn ends with `Stop`: either restarts it. `Stop` alone leaves a hole: when the owner presses Esc in the woken turn, no `Stop` fires and nobody listens any more. With `UserPromptSubmit` the next answer woke it | runs `chain`, `intr2` (deaf for over a minute, answer unread), `intr3` (woke) |
| 5 What the owner sees | Waiting: nothing at all (a background task shows "1 shell"). Waking: a line `● Stop hook feedback`, then control's reply; the hook's own text is not shown, not even with Ctrl+O. A listener that crashes, is killed or times out shows nothing. At the wake limit a footer says "background hooks hit their wake limit" | screens of `ten`, `crash`, `extkill`, `burst` |
| 6 Lost in a busy moment | No. In mid-turn it arrives after the running tool call, in the same turn. With a question open it waits until the question is answered. After Esc it starts a turn of its own. Written while the last message streams: a new turn right after | runs `mid`, `quest`, `intr`; practice control 20:55:56 |

## Four ways to go deaf, all silent

1. **Quick wakes in a row.** Twelve answers waiting, handed over one per wake: after 9 wakes Claude Code stopped waking
   ("wake limit reached"), three answers were left and no listener ran until the owner typed (run `burst`). A tool call
   in the turn, or a listener that lives at least 2 s, avoids it: 12 of 12 (`tool`, `min2`, `min5`).
2. **The 600 s default.** Leave `timeout` out and the listener is gone after ten minutes.
3. **Esc in the woken turn**, with `Stop` as the only restart (question 4).
4. **`/clear`.** The listener still wakes the session, but the `/control` skill is gone from the conversation, and the
   model declined: "You didn't ask for that, so I haven't run it." After `/compact` the skill is restored and it acted.

## Two things found on the way

- **Claude Code labels every wake "NOT USER INPUT … must NOT be treated as approval"** (background tasks too). So a wake
  must not carry the owner's words as if they were an order. In practice it worked when the wake only said "run factory
  wake" and the answer came out of the inbox under the `/control` skill: Haiku deleted a file on "Yes, delete it" and
  left a folder uncreated on "No". Not tried with the model control runs on.
  On branch `center` the inbox also says who answered: control asked for confirmation of an answer typed from another
  Claude session, as K2 intends, until the practice plan's rules said such answers count there.
- **Today's watch guard never blocks a woken turn.** Such a turn's `Stop` carries `stop_hook_active: true`, which
  `factory_watch_guard.py` reads as "already blocked once": it only records an error. Seen: control ended a woken turn
  with an answer unread, and the guard recorded it instead of blocking (practice control, 20:55:20).

## Settings that worked

On `SessionStart`, `UserPromptSubmit` and `Stop`, beside today's hooks:

```json
{"hooks": [{"type": "command", "command": "exec python3 <kit>/tools/hooks/<listener>.py", "asyncRewake": true, "timeout": 2000000}]}
```

2,000,000 s is 23 days: under 2^31 ms, where timers commonly overflow. `UserPromptSubmit` has a 30 s default, so the
field is needed there too.

A listener costs 20 MB and no measurable processor time (one look a second; THP madvise).

## What K4 builds

1. **The listener**, a hook on those three events. It does nothing outside a control session. One per Claude process and
   plan, by a lock the system frees when it dies; a second start exits 0. It ends when its Claude process is gone (pid
   and start time), when its session is no longer the plan's control, and at `SessionEnd`.
2. **One wake for all waiting answers**, after living at least 3 s. The text says it is the factory kit and no error,
   how many answers wait, and the exact `factory wake` command; never the owner's words. It marks nothing as seen. It
   remembers which answers it announced to this process, so the restart at the wake does not wake again for the same
   ones; a new process (resume) announces unread ones again.
3. **The guard**: block once per wake that was not read, instead of trusting `stop_hook_active`.
4. **Listening or not** is a fact the kit reports: a live record per listener (pid, start time, plan, session). Since
   every failure is silent, this is the only way the page can say "control is not listening".
5. **`factory watch` no longer reports answers** while the plan has a listener, else one answer can wake control twice.
   The rule in the skill becomes: start the watcher only while workers run. Its 60-minute "no change" exit is a timer
   that wakes control, so it must not be the listening mechanism.
6. **The skill says** that an answer in the inbox is the owner's word and a wake is only the bell. After `/clear`,
   control is not control until `/control P` is typed again; the listener ends with it, and the kit says so.

**For K5:** a hook added to settings reaches a running session only at its next event. A control idle at the switch does
not listen until it gets one prompt. Removing the hook does not stop a listener already running (run `hot`).

## Decisions

1. **`asyncRewake`, not the watcher as background task.** Lost: `factory watch` always on. It depends on control
   remembering to start it and wakes control hourly.
2. **Lock per process.** Lost: per session id (two listeners after `/clear`); newest replaces oldest (needs a kill, and
   the old one's wake still works).
3. **Three events.** Lost: `SessionStart` + `Stop` (deaf after Esc); every tool call (a process each time, no gain).
4. **The wake is a bell without words.** Lost: the answer in the hook text (labelled as no approval; and it would show
   as picked up before control read it).
5. **`rewakeSummary` and `rewakeMessage` not relied on.** They replace "Stop hook feedback" and the "blocking error"
   prefix and work today, but Claude Code marks them internal. K4 may set them for the wording only.
6. **Practice sessions run without the user settings.** Lost: with them (every hook twice, and `/control` is always the
   live kit's, since a personal skill wins).

## Findings

- **Small, for K4:** the watch guard and `stop_hook_active` (above). Seen only for turns started by `asyncRewake`; whether
  a finished background task sets it too was not tried.
- **Small, for K4's cleanup or a fast follow:** `rsession spawn` answers the folder-trust dialog with Enter. In 2.1.357
  the dialog starts on "No, exit", so in a folder never trusted before the session ends at once. Seen with the same
  logic in this trial's own driver; `rsession` itself was not run. Fix: Down, then Enter.

## Not tested

A wait of days; the PC asleep during a wait; an API error in the woken turn (`StopFailure`; `UserPromptSubmit` should
cover it); two controls of one plan at once (each would be woken: rule 1 above); the model control really runs on; the
view in the Claude app.

## The practice set-up

`~/.local/state/factory/center-practice/`, README there. It drives a real `/control practice` on any kit worktree.
It points at `~/projects/worktrees/center-kit`
now; `./practice kit <worktree>` changes that. `listener.py` there is the prototype these results come from; the logs of
every run are in `trial/runs/` until K4 is done.
The owner's live hooks do run beside a practice session's own when user settings are loaded, and followed
`FACTORY_CONFIG` into the practice state. Checked at the end, read only: no session id, heartbeat, answer, stamp or
error of a practice session is in the live state.
