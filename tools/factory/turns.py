"""A turn that did not end as it should: it failed (no login, a usage limit, Claude's service down) or it was interrupted
(Esc). What a hook event says of it, and what the owner is told: what happened, and whether the session goes on by itself.

Claude Code's hooks StopFailure and Interrupt tell the end of such a turn (2.1.358, tried: docs/factory.md, § A turn that
was cut short). For a usage limit the rest stands in the session's transcript only: when it resets, and whether Claude
Code waits for that and goes on. The transcript holds it for sessions outside tmux too, and a screen does not.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

FAILED, INTERRUPTED = "failed", "interrupted"

LOGIN = "authentication_failed"
LIMIT = "rate_limit"
REFUSED = "invalid_request"

FAILURES = {
    LOGIN: ("Claude Code is not logged in there", "type /login in its terminal, then tell it to go on"),
    "oauth_org_not_allowed": ("Claude Code may not use the account: the plan ended, a payment is due, or its organization "
                              "does not allow it", "settle that on claude.ai, then tell it to go on"),
    "account_on_hold": ("the Claude account is on hold", "see claude.ai/restricted, then tell it to go on"),
    "billing_error": ("the account has no credit left", "add credit, then tell it to go on"),
    "model_not_found": ("the model it works with is not available", "choose another with /model in its terminal, then tell "
                                                                    "it to go on"),
    "cloud_credential_error": ("the cloud account it works through refused it", "renew that login, then tell it to go on"),
    REFUSED: ("Claude refused its request", "look at its terminal"),
    "max_output_tokens": ("its answer grew too long and was cut off", "tell it to go on, in smaller steps"),
    "server_error": ("Claude's service could not be reached or did not answer, after several tries", "tell it to go on"),
}
"""By StopFailure's `error`: what happened, and what somebody has to do. Words of ours: Claude Code's own line may quote
the request."""
OTHER = ("Claude Code reported an error", "look at its terminal")
TOO_LONG = ("its conversation has grown too long", "type /compact in its terminal, or start a fresh session")
CROWDED = ("Claude's service takes fewer requests for the moment", "tell it to go on")
MAY_WORK_AGAIN = (FAILURES["max_output_tokens"], FAILURES["server_error"], CROWDED)
"""After these the next prompt may well go through; after the others it fails the same way until somebody helps."""

STOPPED_BY = {"session": "another session stopped it", "system": "a hook or a check stopped it"}
WAITS = "it waits until someone writes to it"

LATE_S = 900.0    # a session that goes on by itself does so within minutes of the reset (tried: 1 to 2)
TAIL = 512 * 1024  # what follows a failure in a transcript is short


def cut_short(event: dict, now: float) -> dict | None:
    """What a StopFailure or Interrupt event says of the turn it ends, for the heartbeat; None for any other event."""
    name = event.get("hook_event_name")
    if name == "StopFailure":
        return {"how": FAILED, "kind": event.get("error"), "at": now, "prompt": event.get("prompt_id"),
                "said": str(event.get("last_assistant_message") or "")[:300]}
    if name == "Interrupt":
        return {"how": INTERRUPTED, "kind": event.get("source"), "at": now, "prompt": event.get("prompt_id"),
                "said": str(event.get("reason") or "")}
    return None


def view(beat: dict | None, now: float) -> dict | None:
    """The turn of this heartbeat that was cut short, for a page and for control; None when the last one was not.

    `how` (failed or interrupted), `what` and `next` (words for the owner, never a command of the session or a text it
    wrote), `goes_on` (whether it goes on by itself; None when only its terminal shows it), `resets` (when its usage limit
    does, or None), `at`, `again` (whether a prompt, and so an answer that wakes it, may well go through now)."""
    cut = (beat or {}).get("cut_short")
    if not cut:
        return None
    resets, goes_on, again = None, False, True
    if cut["how"] == INTERRUPTED:
        what, then = STOPPED_BY.get(cut["kind"], "somebody stopped it (Esc)"), WAITS
    elif cut["kind"] == LIMIT and "not your usage limit" not in cut["said"] and "Request rejected" not in cut["said"]:
        what, then, goes_on, resets, again = _limit(cut, beat.get("transcript"), now)
    else:
        what, then = (CROWDED if cut["kind"] == LIMIT else TOO_LONG if "too long" in cut["said"].lower()
                      and cut["kind"] == REFUSED else FAILURES.get(cut["kind"], OTHER))
        again = (what, then) in MAY_WORK_AGAIN
    return {"how": cut["how"], "what": what, "next": then, "goes_on": goes_on, "resets": resets, "at": cut["at"],
            "again": again}


def in_words(v: dict) -> str:
    return f"{v['what']}; {v['next']}"


def _limit(cut: dict, transcript: str | None, now: float) -> tuple[str, str, bool | None, float | None, bool]:
    """what, next, goes_on, resets, again of a turn that ended at a limit of the account."""
    what = "a spending limit of the account is reached" if re.search(r"spend limit|budget", cut["said"], re.I) else \
        "the account's usage limit is reached"
    resets, waits = _of_transcript(transcript, cut["at"])
    if resets is None:
        return (what, "whether it goes on by itself when the limit resets shows only in its terminal", None, None, False)
    at = _when(resets, now)
    if waits and now < resets + LATE_S:
        return what, f"it goes on by itself soon after the limit resets, {at}", True, resets, False
    if waits:
        return what, f"the limit has reset, {at}, and it did not go on: look at its terminal", False, resets, True
    if now < resets:
        return what, f"it does not go on by itself: tell it to when the limit has reset, {at}", False, resets, False
    return what, f"the limit has reset, {at}: tell it to go on", False, resets, True


def _when(ts: float, now: float) -> str:
    t = datetime.fromtimestamp(ts)
    return f"at {t:%H:%M}" if t.date() == datetime.fromtimestamp(now).date() else f"on {t:%a} {t.day} {t:%b} at {t:%H:%M}"


def _of_transcript(path: str | None, failed_at: float) -> tuple[float | None, bool]:
    """(when the limit resets, whether Claude Code says it waits for that and goes on), from what the transcript holds since
    the failure. The two are written in either order, within milliseconds; a wait can be cancelled and chosen again."""
    resets, waits = None, False
    for x in _tail(path):
        at = _epoch(x.get("timestamp"))
        if at is None or at < failed_at - 10 or x.get("isSidechain"):
            continue
        if x.get("isApiErrorMessage"):
            limits = x.get("quotaLimits")
            at_reset = limits.get("resetsAt") if isinstance(limits, dict) else None
            if isinstance(at_reset, (int, float)) and at_reset < failed_at + 366 * 86400:  # seconds, as far as we know
                resets = at_reset
        elif said := _own_words(x):
            waits = "continue automatically" in said
    return resets, waits


def _own_words(entry: dict) -> str | None:
    """Claude Code's line on going on at the reset: a notice ("Usage limit reached · set to continue automatically at
    2:17am", "Automatic continue cancelled · …") or its answer to /rate-limit-options."""
    message = entry.get("message")
    text = entry.get("content") if entry.get("type") == "system" else message.get("content") if isinstance(message, dict) else None
    if not isinstance(text, str):
        return None
    m = re.match(r"(?:<local-command-stdout>)?((?:Usage limit reached|Claude Code will continue|Automatic continue).*)", text)
    return m.group(1) if m and entry.get("type") in ("system", "user") else None


def _tail(path: str | None) -> list[dict]:
    try:
        with open(Path(path or ""), "rb") as f:
            f.seek(max(0, f.seek(0, 2) - TAIL))
            lines = f.read().splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            x = json.loads(line)
        except ValueError:  # the first, cut in two, or one being written
            continue
        if isinstance(x, dict):
            out.append(x)
    return out


def _epoch(stamp: str | None) -> float | None:
    try:
        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None
