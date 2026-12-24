# K2: control registers each question for the owner

Plan center, item K2, standard tier. Session center-k2, 2026-12-23, on starter main d5e694d. Nothing here is live before
item K5.

**What becomes true.** A question for the owner is stored with everything a decision in a brief needs. The owner's
answer names the option chosen, their own words, or both, and says where it came from. Control and the page's host read
one state per question: open, answered, picked up, ruled. The words "ask" (the kit's name for a question to the owner)
and "question" mean the same thing here. The vault's `question` notes are something else and do not change.

---

## 1. What a question holds

The names are the brief's (`decisions` in the vault note *daily brief: one file a morning*), so a brief writer copies a
question into a brief and adds only the decision's own `id` and `ask` (the question's id).

| Field | Large | Small | What it is |
|---|---|---|---|
| `weight` | yes | yes | `large` needs thought; `small` has an answer to accept |
| `question` | yes | yes | the question, in plain words |
| `why_now` | yes | may | why it comes up now |
| `options` | yes, 2 or more | may | each `id` (lower-case letters, digits, dashes), `label`, `result` |
| `recommended` | yes | yes | an option's id; for a small one without options, the id its accepted answer gets (`"yes"`) |
| `because` | yes | yes | why that one |
| `say` | may | yes | the recommended answer as a sentence; for a small one with options, the label of the recommended one, because that is what accepting it stores |
| `evidence` | yes | may | a list of facts |
| `waiting_costs` | yes | may | what waiting costs |
| `discuss` | yes | may | the session to talk it over with |
| `decides` | may | yes | how many things it settles that the owner could want to answer differently. More than one is refused in a small one, and needs `whole_list` |
| `whole_list` | may | may | where all of them are listed: `file:<path>` |
| `touches` | yes | may | what else changes with it |
| `try` | yes | yes | where the thing is and how to try it, or `"nothing"` (k12-where-and-how.md) |
| `sources` | yes | yes | a list: `pr:composite#223`, `ruling:2026-12-23 07:18`, `finding:<slug>`, `file:<path>` |
| `recommended_by` | filled in | filled in | whose recommendation it is. Absent means control's own (brief rule 4). When a session that is not a control asks and does not say, the kit writes that session's name |

Accepted, never demanded (format-requests.md): `short`, `letter`, `road` (`{"to": id}`), `invented`; on an option `fact`,
`no_work`, `also`, `road` (`{"from": id, "to": id}`), each a step of the plan's road (an entry's id). `letter`, when given, must hold every option's id as `{id|words}`
and no other.

A question that breaks this is refused, and the refusal lists everything wrong at once. An unknown field is refused by
name. `id` and `ask` are refused with a word on why: the kit gives the id.

The kit adds `id`, `session`, `plan`, `created` and, for a replacement, `replaces`.

**Two older forms stay.** Every question the kit shows has a `form`:

| `form` | Comes from | Has |
|---|---|---|
| `full` | JSON | the fields above |
| `short` | today's flags | question, options as plain words, a recommendation and an impact, both as text |
| `line` | a worker's `ask:` line in its status file | the question only |

## 2. States

| State | When |
|---|---|
| `open` | no answer yet |
| `answered` | an answer is written and control has not read it |
| `picked_up` | control has read it (`wake`, `orient --mark-seen`, `inbox --mark-seen`) |
| `ruled` | `factory record --ask <id>` recorded a ruling for it, with or without an answer before it |
| `withdrawn` | control took it back, with a reason |
| `replaced` | a better version took its place; `closed.replaced_by` is its id |

"Decided, not done yet" is H5's. It has what it needs: `ruling` on the question, and `(ask <id>)` in DECISIONS.md.

**The owner's words are never lost to a race or a clean-up:**
- withdrawing, replacing or ruling on a question whose answer control has not read is refused, and points to the inbox;
- a session's own answer does not replace an unread one from a page;
- writing an answer, marking it read, and changing a question take one lock (`<state_dir>/asks.lock`). Today, an
  answer replaced at the moment control marks the old one read could vanish.

## 3. Commands

Exit codes as in the rest of the kit: 0 done, 1 refused, 2 usage or config error.

### `factory ask`

```
factory ask --plan P --session control-P --file <path or ->  [--replace ID] [--json]
factory ask --session S --question Q [--option O]... [--recommendation R] [--impact I] [--plan P] [--replace ID]
```

Prints the id (`--json`: the question as §4 shows it). `session` and `plan` may stand in the JSON instead of the flags.
A full question must have a plan, or its answer would reach nobody's inbox.

The stored content never changes, so an answer can never land on options it was not given for:
- the same session asking the same thing again: one question, same id, nothing written. That holds for one picked up
  without a ruling too (the command says so), so a control that lost its context does not ask the owner twice;
- the same question text with other content while it is open or picked up: replaces it, with a new id;
- the same text after the earlier one was ruled on or withdrawn: a new question, with a new id;
- `--replace ID`: closes ID, which may have another text. ID must be open or picked up.

### `factory asks`

```
factory asks [--plan P] [--all] [--json]              open, answered, and picked up without a ruling; --all: every one
factory asks show ID [--plan P] [--json]              one question
factory asks withdraw ID --reason "<why>" [--plan P] [--json]  take it back (open or picked up)
```

ID may be a unique prefix. `--json` gives a list (`show` and `withdraw`: one object) as in §4.

### `factory answer`

```
factory answer ID ["<words>"] [--option OID] [--plan P] [--json]
factory answer ID --file <path or -> --from owner-page --json      what the page's host calls
```

The file is `{"option": "fix", "words": "but tell me first"}`: either or both. The option must be one of the question's.
With `--json` it prints the question after the answer.

### Refusals

`ask`, `asks` and `answer` refuse with exit 1 and, with `--json`, in one shape, that of `entry` and `brief` with the
question's state beside it: `{"ok": false, "problems": ["<why>", ...], "state": "<its state, or null>"}`. `problems` names each
fault of a question on its own; for the rest it holds one text. A plan that `--plan` names and that is not there is
refused this way too. Exit 2, a wrong command line, stays plain text on stderr.

A question or an answer with half a character in it (a lone surrogate, which JSON allows) is refused: `inbox` could not
print it. The flags, the status page's box, the reason of a withdrawal and a ruling (`record`) are held to it too.

### `factory record --ask ID`

`factory record --plan P --ask ID "<ruling>"` (repeatable, for one ruling that settles several) appends
`- <time> <ruling> (ask ID)` to DECISIONS.md and marks each question ruled. It is all or nothing with the Items cells,
as `record` is today.

### Unchanged in use, richer in what they show

`status`, `orient` and `wake` show a full question uncut, with its options and the recommended one; `asks` shows every
field, the page all but `sources`. `inbox`, `orient`, `wake`, `watch` and the page say beside each answer where it came
from. `orient` also names a settled question that a session's status file still asks: it may be asking again. `orient` (and so `wake`) also lists each registered question that was picked up and has no ruling, so an answer
read just before a context ends is not forgotten. The list of decisions says "Owner answered" only for an answer from a
page. Until now it said so for every answer, a session's too.

## 4. The question as JSON

What `asks --json`, `asks show --json`, `ask --json`, `answer --json` and `status --json` (`asks`, and
`controlled[].asks`) give. The keys below are always there; the other fields of §1 are there when the question has them.
Times are epoch seconds, as everywhere in the kit.

```json
{
 "id": "3f2a9c1b7d04", "form": "full", "state": "picked_up", "in_status": false,
 "session": "control-center", "plan": "center", "created": 1798012345.6, "replaces": null,
 "weight": "large", "question": "Fix the prices before the release?",
 "options": [{"id": "fix", "label": "Fix them first", "result": "One edit, and one dataset is made again."},
             {"id": "leave", "label": "Release them as they are", "result": "Revenue questions stay senseless.", "no_work": true}],
 "recommended": "fix",
 "recommendation": "", "impact": "",
 "answered": true,
 "answer": {"text": "Fix them first. But tell me first.", "option": "fix", "words": "But tell me first.",
            "from": "owner-page", "by": null, "at": 1798013000.0, "picked_up_at": 1798013060.0},
 "ruling": null,
 "closed": null,

 "decides": 1, "touches": "…",
 "why_now": "…", "because": "…", "evidence": ["…"], "waiting_costs": "…", "discuss": "control-center", "sources": ["…"]
}
```

- `in_status`: a running session's `ask:` line says it now. A `line` question without it is past, and takes no answer.
- `ruling`: `{"at", "text"}`. `closed`: `{"at", "how": "withdrawn" | "replaced", "reason", "replaced_by"}`.
- `recommendation` and `impact` are the short form's texts; empty in a full question, which has `recommended`,
  `because` and `waiting_costs`.
- The short form's options get the ids `"1"`, `"2"`, … and an empty `result`, so a page has one way to draw a button.
- `answer.from`: `owner-page`, `status-page`, `command-line`, or null (an answer written before this item).
  `answer.by`: the session that ran the command, null when none did.

The page's three states map onto it: *saved* = `answered`, *picked up by control* = `picked_up` or `ruled`; *control not
open* is K4's to say.

## 5. Where an answer came from, and what that proves

| Way in | `from` | `by` |
|---|---|---|
| The host, `--from owner-page` | `owner-page` | null |
| The status page's box | `status-page` | null |
| `factory answer` in a Claude session | `command-line` | the session's name, or `unnamed session` |
| `factory answer` in a plain terminal | `command-line` | null |

The kit looks at the processes above the command, up to the tmux server: that one keeps the command line of whatever
session started it, so a host in a tmux window would otherwise look like a Claude session. `--from owner-page` is refused when a Claude session is among them, so
a session that answers for the owner by the normal way is always recorded as itself.

**It proves:** no session that uses the kit as documented can pass for the owner's page, by mistake or by habit.
**It does not prove:** that the owner clicked. Every process here runs as the same user. One that wants to can write the
answer file itself, post to the status page, or start a command outside its session. The record is for telling sources
apart; it is not a signature.

**For H5:** the host must not run inside a Claude session (a background task of one counts). In a terminal, a tmux
session or a systemd service it works.

## 6. Files

| File in `<state_dir>` | Written by |
|---|---|
| `asks/<id>.json` | `ask`; `asks withdraw` and a replacement add `closed` |
| `answers/<id>.json` | `answer`, the status page; picking up adds `seen`, `seen_at` |
| `rulings/<id>.json` (new) | `record --ask`: `{"id", "at", "text", "plan", "session", "ask"}`, the latest ruling |

An answer file keeps today's keys (`id`, `session`, `ask`, `answer`, `at`, `seen`, `plan`) and gains `option`, `words`,
`from`, `by`. `answer` stays a whole sentence: the option's label, then the owner's words.

**Compatibility.** Today's files read as they are: an ask with options as strings is `short`; an answer without the new
keys has null `from`, and its text as `words`. No file is migrated. On 2026-12-23 the live state holds 32 answers (20 of
them without a plan) and no ask file.

## 7. Decisions

**D1. The stored fields have the brief's names, flat.** Lost: a nested `decision` object (two levels for no reader), and
the kit's own names (`recommendation`, `impact`) with a mapping (two names for one thing, and a brief writer who
translates). Would change: the brief format renaming a field.

**D2. A question's content never changes; a change is a replacement with a new id.** Lost: overwriting in place, as today.
The page may show the old options while the file has new ones, and a click would mean something the owner did not read.
Lost: a revision number that each answer must quote; every reader would have to carry it.

**D3. `sources` is demanded.** The task's list does not name it, but the brief's check refuses a decision without one.
Without it the brief writer digs, which is what this plan is meant to end. Lost: optional, with a gap found days later.

**D4. The ruling is a small file of its own, and its DECISIONS line ends in `(ask <id>)`.** Lost: reading the state out of
DECISIONS.md alone. The kit stops reading a plan's DECISIONS.md when the plan closes, and its questions would fall back
to "picked up". Lost: a key in the ask file; a worker's `ask:` line has no ask file, and can be ruled on too.

**D5. A ruling needs no answer first.** The owner often answers in the conversation. Control then records the ruling, and
the question closes. Lost: making control write an answer for the owner first, which would be the very record that looks
like the owner's.

**D6. `--from owner-page` is refused inside a Claude session.** Lost: trusting the flag (a session could copy the host's
command and look like the owner); recording it with the session's name beside `owner-page` (whoever reads only `from` is
misled); a secret the host holds (any process of this user can read it, so it proves no more and adds a file to lose).

**D7. One new command, `asks`, with `show` and `withdraw`,** as `signals` has its actions. Lost: `questions` (the vault's
open questions already have that name in `orient` and on the page); separate `withdraw` and `replace` commands.

**D8. The page's options have one shape everywhere, `{id, label, result}`,** the short form's too. `status --json` gave
strings before. Its one reader, the status page, changes with it. Lost: strings for old and objects for new questions.

**D9 (replaced at the merge with K3: a full question is refused for words of the records, by the check in `words.py`).
Plain words are the skill's rule here, not a check.** The brief's word check moves into the kit in K3. Two copies of
that list, built at once, would drift; using K3's for questions is a few lines once both are in.

**D10. `picked_up` without a ruling stays on control's list** (`asks`, `orient`), but leaves the status page, as today.
Lost: dropping it everywhere, as today: an answer read just before a session ends is then remembered by nobody.

**D11 (center-k6). A small question with options says in `say` what its recommended option is called.** Accepting it stores
that label, and the page's button shows `say`. Lost: storing `say` in place of the label (two texts for one option, and
a button that shows the label would be the wrong one). No real brief has a small question with options yet.

**D12 (center-k9). A small question says how many things it settles, and more than one is refused.** 26 renames had been asked as one
small yes. Reasons and what lost: k9-steps-and-size.md, decisions 7 to 9.
