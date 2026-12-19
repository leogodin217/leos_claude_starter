"""The step runner behind launch, relaunch and land (design control-scripts D8).

A procedure checks every precondition it can know in advance first, and refuses with nothing done
when any fails. Then it runs its steps in order. Each step prints its exact command line; a step with
a journal is resumable: the journal (keyed by the commit the procedure is for) records each step done,
and each step also has a read-only "already done?" check, so a re-run after any failure continues.
`--dry-run` runs the checks and prints the steps; it writes nothing and changes nothing.

Exit codes: 0 done, 1 refused or failed, 3 waiting (re-run to resume).
"""

from __future__ import annotations

import shlex
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import state

DONE, REFUSED, WAITING = 0, 1, 3


class Failed(Exception):
    """A step that could not be done; the journal keeps what was."""


class Waiting(Exception):
    """A step that must be run again later (CI still running); exit 3."""


@dataclass
class Step:
    id: str
    title: str
    command: Callable[[dict], str] | str = ""   # the exact command line; may read the journal's data
    run: Callable[[], str | None] | None = None  # does the step; returns a note; raises Failed or Waiting
    done: Callable[[], str | None] | None = None  # read only: a note when already done, else None

    def line(self, data: dict) -> str:
        return self.command(data) if callable(self.command) else self.command


@dataclass
class Procedure:
    title: str
    dry_run: bool
    journal: Path | None = None   # None: not resumable (launch, or until open_journal)
    key: str = ""                 # the full commit the journal is for
    checks: list[tuple[bool, str]] = field(default_factory=list)
    data: dict = field(default_factory=dict)
    _steps_done: dict = field(default_factory=dict)
    before_first_step: Callable[[], None] | None = None

    def __post_init__(self):
        print(f"{self.title}{'  (dry run: nothing is changed)' if self.dry_run else ''}")

    def open_journal(self, path: Path, sha: str) -> bool:
        """Read the journal. True when it is for `sha` (a 7+ digit prefix of its key) and has steps done:
        the procedure is resuming, and its checks passed before its first step. A journal for another
        commit refuses."""
        self.journal = path
        j = state.read_json(path)
        if j is None:
            return False
        key = str(j.get("key", ""))
        if len(sha) < 7 or not key.startswith(sha):
            done = ", ".join(j.get("steps", {})) or "none"
            self.check(False, f"journal {path} is for {key[:12]}, not {sha} (steps done for {key[:9]}: {done}). "
                       f"Finish that run with its own sha; if {key[:9]} will not land, delete that journal file "
                       f"and re-run")
            return False
        self.key, self.data, self._steps_done = key, j.get("data", {}), j.get("steps", {})
        if self._steps_done:
            print(f"resuming: journal {path} has {len(self._steps_done)} steps done; "
                  f"the checks passed before the first one")
        return bool(self._steps_done)

    def check(self, ok: bool, text: str) -> bool:
        self.checks.append((ok, text))
        print(f"check  {'ok  ' if ok else 'FAIL'}  {text}")
        return ok

    @property
    def refused(self) -> bool:
        return any(not ok for ok, _ in self.checks)

    def refuse(self) -> int:
        n = sum(not ok for ok, _ in self.checks)
        print(f"REFUSED: {n} check{'s' if n != 1 else ''} failed; nothing was done")
        return REFUSED

    def _save(self) -> None:
        if self.journal is not None and not self.dry_run:
            state.write_json(self.journal, {"key": self.key, "steps": self._steps_done, "data": self.data,
                                            "updated": time.time()})

    def run(self, steps: list[Step]) -> int:
        if self.refused:
            return self.refuse()
        started = False
        for i, s in enumerate(steps, 1):
            print(f"step {i}/{len(steps)}  {s.title}")
            line = s.line(self.data)
            if line:
                print(f"         $ {line}")
            if s.id in self._steps_done:
                print("         done earlier (journal)")
                continue
            if self.dry_run:
                continue
            if not started:
                started = True
                if self.before_first_step:
                    self.before_first_step()
            try:
                found = s.done() if s.done else None
                note = found or (s.run() if s.run else None)
            except Waiting as exc:
                self._save()
                print(f"         WAITING: {exc}")
                print("re-run the same command to resume")
                return WAITING
            except (Failed, OSError, subprocess.TimeoutExpired) as exc:  # OSError: a file the kit writes itself
                self._save()
                print(f"         FAILED: {exc}")
                print("re-run the same command to resume once the cause is fixed")
                return REFUSED
            if note:
                print(f"         {'already done: ' if found else ''}{note}")
            self._steps_done[s.id] = {"at": time.time(), "note": note}
            self._save()
        print("dry run: nothing was changed" if self.dry_run else "done")
        return DONE


def sh(cmd: list[str], cwd: Path | str | None = None, input: str | None = None, timeout: float = 600) -> str:
    """Run a command; its stdout, or Failed with its stderr."""
    try:
        r = subprocess.run(cmd, cwd=cwd, input=input, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Failed(f"{shlex.join(cmd)}: {exc}") from None
    if r.returncode != 0:
        tail = (r.stderr.strip() or r.stdout.strip()).splitlines()[-5:]
        raise Failed(f"{shlex.join(cmd)} exited {r.returncode}: {' / '.join(tail)}")
    return r.stdout


def join(cmd: list[str]) -> str:
    return shlex.join(cmd)
