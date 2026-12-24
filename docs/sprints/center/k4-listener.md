# K4: every control session listens for the owner's answers

Plan center, item K4, standard tier. Ground: `k1-trial.md` (what Claude Code does; not tried again here).

## What the owner gets

An answer given on a page reaches the plan's control within seconds, whether or not workers run. When it cannot, the kit
says so and says why, before the owner waits for nothing.

## 1. Who is the plan's control

Today two sessions can both be control of P, and both write the same heartbeat, so the kit cannot say who should be woken.
The heartbeat `beats/control-P.json` becomes the one record of it:

- `/control P` takes the plan over, from whoever holds it.
- While the holder's process lives and its session has not ended, other sessions with the role write nothing there.
- When the holder has ended or died, the next session with the role that does something holds it.
- `/clear` ends the role: the conversation no longer holds the skill. The session is control again when `/control P` is
  typed, also where its tmux name or `FACTORY_ROLE=control` made it control before.
- A session that types `/control Q` no longer holds P.
- When a process starts another conversation (`SessionStart` with another session id), what the earlier one held has
  ended, also when its `SessionEnd` was never told: Claude Code gives that hook little time.
- Changes are made under a lock, so an event of the older control under way does not undo a takeover.
- **Only the holder marks answers as read.** While another live session holds P, `wake`, `orient --mark-seen` and
  `inbox --mark-seen` refuse, and say that that session took over. Reading without marking is anybody's.

## 2. The listener (`hooks/factory_listener.py`, `factory/listening.py`)

An `asyncRewake` hook on SessionStart, UserPromptSubmit and Stop. Outside a control session it exits at once.

- **One per Claude process and plan:** a lock on `listeners/<P>-<pid>-<start>.lock`. A start that finds it taken tries for
  5 s, since the old one may be about to end, then exits 0.
- **It looks once a second** and ends when its Claude process is gone or no longer holds the plan (§1; `SessionEnd` and
  `/clear` are in the heartbeat). At its start it gives the heartbeat hook, which runs beside it, 10 s.
- **It wakes** when an answer is unread that was not announced to this Claude process, after living at least 3 s: exit 2
  and one line that says it is the kit and no error, how many answers wait in all, and the exact `factory wake` command.
  No answer's words, nothing marked read. What it announced is kept per process in `listeners/….rung`; an answer given
  again counts as new.
- **It also notices a watcher that is missing** (§5).
- An error ends it and goes into the error record (`check`, `status`, the page).

## 3. Listening or not

`listening.view(cfg, plan)`, shown by `orient`, `wake`, `status`, the status page (`controlled[].listening`) and
`factory listening [--plan P] [--json]`, which reads no screen and is quick enough for a page to ask often.

| `reason` | When |
|---|---|
| null | It listens: a listener process and its Claude process are both alive, and that process holds the plan |
| `busy` | It is in a turn with no listener for the moment (just woken); it listens again when the turn goes on or ends |
| `no_control`, `closed`, `cleared`, `gone` | No control session was ever seen; it was closed; `/clear`; its process died |
| `suspended` | Ctrl-Z: its process is stopped |
| `stuck` | In a turn, no listener, and no sign of life for longer than `[liveness]` allows; or a question stands open in its terminal that long |
| `no_listener` | Open and idle without a listener: the hook is not installed, or came after its last event, or was stopped. One prompt starts it |

A process counts only when its pid has the recorded start time and it is neither stopped nor a zombie. `since` is when
that became so, null when unknown. Beside it `unread` (answers waiting) and `called_at` (when control was last woken for one
still unread): a bell that rang and was not answered is visible too.

## 4. The watch guard

It remembers what it blocked for, per plan and session, and no longer reads `stop_hook_active`:

- once per wake: the woke stamp it blocked for;
- once per gap in watching: a gap opens when a worker of P runs and no watcher does, and closes when the guard or the
  listener sees a watcher or no worker, or when a watcher ends properly. A watcher that crashes closes nothing.

The second time it allows and records. So a session that cannot run the commands is blocked once, whatever it does. A
session that no longer holds the plan is not held to its wakes.

## 5. The watcher

- **Answers:** not reported while the plan's control has a live listener, nor when the listener announced them already.
  Otherwise as today, and then noted in `.rung`, so the listener does not ring for them again.
- **The hourly exit goes.** `factory watch` runs until something changes; `--timeout` stays for whoever wants one. What it
  was for, noticing that nothing watches, is done by
  1. Claude Code: any end of a background task, a kill included, wakes the session that started it;
  2. the listener: worker of P running, no watcher, control idle, seen at two looks a minute apart: it rings, once per gap.
     This is the only one that sees a control resumed in a new process, whose watcher died with the old one;
  3. the guard, at the end of every turn.
- **A watcher belongs to a Claude process:** its end wakes that one only. It counts for P only when that process holds P,
  and it ends by itself when its Claude is gone or has lost the plan. Without this a leftover watcher, which has no time
  limit any more, would hide a worker from control for good.
- With no worker of P running, `orient` and `wake` say that no watcher is needed.

## 6. Ways to go deaf

| Way | Closed by |
|---|---|
| Quick wakes in a row (K1) | One wake for all; at least 3 s of life |
| The 600 s default (K1) | `timeout` in the settings block, checked by a test; without it: `no_listener` |
| Esc in the woken turn (K1) | `UserPromptSubmit` |
| `/clear` (K1) | The listener ends; shown as `cleared` |
| Two controls of one plan | Only the holder's listener lives and rings (§1) |
| An answer between a wake and the next listener | A listener compares what is unread with what was announced, not with what was there when it started |
| Also closed: `/control Q` in P's session; Ctrl-Z; a killed Claude (the orphan ends); an answer replaced before it was read | §1, §3, §2 |

## 7. The trust question

`liveness` reads it from the screen of a session that has not reported yet: *needs input*, "asks whether to trust its
folder; the owner answers it". So `status`, the page and `watch` name it instead of "no heartbeat". `factory launch` and
`relaunch` look for up to 20 s after the start and, when it is there, say so and exit 3. `rsession spawn` says so and
exits 2. All leave the session standing at the question.

## Decisions

1. **The heartbeat says who holds the plan.** Lost: a claim file (a second truth beside `beats`, to be kept in step);
   taking the identity away from the older session (it would also lose the guard rules while it still acts as control).
   The review's objection, accepted: it must lose the power to mark answers as read (§1).
2. **The holder is a process, not a session id.** A listener survives `/compact` and in-app changes, and its wake reaches
   whatever conversation the process shows. Lost: the session id (deaf after `/clear` and `/control P` until a turn ends).
3. **`/clear` takes the role however it was got.** Lost: only when it came from the prompt (a control named by tmux would
   be woken without its skill, and declined in K1).
4. **`busy` is not `listening`, and has its own reason.** Lost: calling it listening (no process is there); no difference
   to `no_listener` (the page would raise an alarm at every wake).
5. **The listener rings for a missing watcher, through the same `factory wake`.** Lost: a longer time limit (still wakes
   for nothing); a systemd watchdog (one more thing to install, and it cannot wake a session); leaving it to Claude Code's
   notice (misses a resumed control). Would change it: the listener learning to watch the workers itself, which would end
   the watcher; a later design, since the wake would then come from one place.
6. **One woke stamp for both bells.** `factory wake` reads both. Lost: a stamp each, for no difference in what control does.
7. **No listener start after each tool call.** A wake in the middle of a turn fires `UserPromptSubmit` once the running
   tool call ends (K1, run `mid`), so the gap is one tool call. Lost: `PostToolUse` (a process per call).
8. **An unread answer is not rung again after a while.** That would be a timer that wakes control. It is shown instead
   (`called_at`).
9. **The trust question is read from the screen.** Lost: Claude Code's own record in `~/.claude.json` before the start
   (undocumented, and it differs for repositories and folders).

Escalations: none.
