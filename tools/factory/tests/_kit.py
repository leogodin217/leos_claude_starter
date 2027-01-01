"""Fixtures for control's procedures: a plan with a control folder, a bare origin, a main checkout and a
worktree, fake tmux and gh first on PATH (logging every call), a temp ~/.claude.json and projects folder.

No test reaches the network, a real tmux session, GitHub or the vault: setUp asserts that `tmux`, `gh`
and `claude` resolve to the fakes, and session names start with "tst-" so a stray real call could not
name a live session.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import tempfile
import textwrap
from pathlib import Path
from unittest import mock

from factory import cli, config, launching, report
from factory.tests._support import Project

FAKES = Path(__file__).resolve().parent / "fakes"

PLAN = """\
---
type: plan
status: active
updated: 2026-12-19
control: {control}
short-name: fin
handoffs: {handoffs}
---
# A plan

## Status

Building.

## Items

| id | unit | depends-on | status | title |
|---|---|---|---|---|
| A1 | composite | - | doing | Sprint one (tst-a; branch `sprint1`) |
| A2 | composite | A1 | todo | Sprint two |
| `B1` | forge | - | todo | Forge work |
"""

GOLDEN = {"w": {"sidecar": "s0", "tables": {"firings": {"content": "f0", "rows": 10},
                                            "history": {"content": "h0", "rows": 5}}}}


class Kit(Project):
    extra_toml = """
        [plans]
        dir = "plans"
        statuses = ["active"]
        [timing]
        log = "timing.jsonl"
        [launch]
        command = ["claude", "--model", "m"]
        [[repos]]
        name = "composite"
        path = "repos/composite"
        main = "main"
        system_prompt = ".claude/prompt.md"
        ci = "local"
        land_gates = ["make test"]
        [[repos.goldens]]
        glob = "tests/goldens/**/*.json"
        format = "json"
        [[repos]]
        name = "forge"
        path = "repos/forge"
        main = "main"
        system_prompt = ".claude/prompt.md"
        ci = "required"
        ci_check = "lint + typecheck + test"
        ci_wait_min = 0.002
        [[repos.goldens]]
        glob = "tests/**/golden/**"
        format = "file"
        """

    def setUp(self):
        super().setUp()
        r = self.root
        self.control = r / "control"
        for d in ("status", "briefs", "allowed"):
            (self.control / d).mkdir(parents=True)
        (self.control / "DECISIONS.md").write_text("# Decisions\n\n- 2026-12-01 00:00 an old ruling\n")
        (self.control / "STATE.md").write_text("# State\n\n## Next\n1. Land sprint one.\n")
        self.handoffs = r / "handoffs"
        self.handoffs.mkdir()
        (r / "plans").mkdir()
        self.note = r / "plans" / "the-plan.md"
        self.note.write_text(PLAN.format(control=self.control, handoffs=self.handoffs))
        self.log = r / "calls.jsonl"
        self.log.touch()
        self.claude_json = r / "claude.json"
        self.projects = r / "projects"
        self.projects.mkdir()
        env = {"PATH": f"{FAKES}{os.pathsep}{os.environ['PATH']}", "FAKE_LOG": str(self.log),
               "FAKE_TMUX_STATE": str(r / "tmux.json"), "FAKE_GH_STATE": str(r / "gh.json"),
               "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
               "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_CONFIG_GLOBAL": "/dev/null",
               "GIT_CONFIG_NOSYSTEM": "1"}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        for tool in ("tmux", "gh", "claude"):
            assert shutil.which(tool) == str(FAKES / tool), f"{tool} is not the fake"
        for target, attr, value in self.patched_paths():
            p = mock.patch.object(target, attr, value)
            p.start()
            self.addCleanup(p.stop)
        self.repos = {}
        for name in ("composite", "forge"):
            self.repos[name] = self.make_origin_and_checkout(name)
        self.claude_json.write_text(json.dumps({"projects": {
            str(self.repos["composite"].resolve()): {"disabledMcpServers": ["mail", "docs"]},
            str(self.repos["forge"].resolve()): {"disabledMcpServers": ["mail"]}}}))
        self.cfg = config.load(self.cfg_path)

    def patched_paths(self) -> list[tuple]:
        """Machine paths the kit reads, pointed into the temp dir."""
        return [(report, "CLAUDE_PROJECTS", self.projects), (launching, "CLAUDE_JSON", self.claude_json)]

    # ------------------------------------------------------------ repos

    def make_origin_and_checkout(self, name: str) -> Path:
        origin = self.root / "origins" / f"{name}.git"
        origin.mkdir(parents=True)
        self.git(origin, "init", "-q", "--bare", "-b", "main")
        files = {".claude/prompt.md": f"{name} prompt\n", "README": "x\n"}
        if name == "composite":
            files["tests/goldens/worlds/a.json"] = json.dumps(GOLDEN, indent=1)
            files["tests/goldens/worlds/b.json"] = json.dumps(GOLDEN, indent=1)
        else:
            files["tests/x/golden/out.jsonl"] = "1\n"
        main = self.make_repo(self.root / "repos" / name, files)
        self.git(main, "remote", "add", "origin", str(origin))
        self.git(main, "push", "-q", "origin", "main")
        self.git(main, "branch", "-q", "--set-upstream-to=origin/main", "main")
        return main

    def merge(self, repo: str, number: int, at: str, title: str = "", branch: str = "b") -> None:
        """A pull request merged on origin's main at a local time; `title` and `branch` are where GitHub puts them."""
        main = self.repos[repo]
        with mock.patch.dict(os.environ, {"GIT_COMMITTER_DATE": at, "GIT_AUTHOR_DATE": at}):
            tree = self.git(main, "rev-parse", "HEAD^{tree}")
            side = self.git(main, "commit-tree", tree, "-p", "HEAD", "-m", "work")
            merge = self.git(main, "commit-tree", tree, "-p", "HEAD", "-p", side, "-m",
                             f"Merge pull request #{number} from o/{branch}" + (f"\n\n{title}" if title else ""))
        self.git(main, "reset", "-q", "--hard", merge)
        self.git(main, "push", "-q", "origin", "main")

    def declare_no_goldens(self) -> None:
        """composite declares `goldens = []`, as the starter does; its golden files stay in the repo."""
        block = '[[repos.goldens]]\nglob = "tests/goldens/**/*.json"\nformat = "json"\n'
        text = self.cfg_path.read_text()
        assert text.count(block) == 1
        self.cfg_path.write_text(text.replace(block, "goldens = []\n"))

    def worktree(self, repo: str, branch: str) -> Path:
        wt = self.root / "wt" / branch
        self.git(self.repos[repo], "worktree", "add", "-q", "-b", branch, str(wt))
        return wt

    def commit(self, wt: Path, files: dict[str, str], msg: str = "work") -> str:
        for name, text in files.items():
            (wt / name).parent.mkdir(parents=True, exist_ok=True)
            (wt / name).write_text(text)
        self.git(wt, "add", "-A")
        self.git(wt, "commit", "-q", "-m", msg)
        return self.git(wt, "rev-parse", "HEAD")

    def origin(self, repo: str) -> Path:
        return self.root / "origins" / f"{repo}.git"

    def use_gh_origin(self, repo: str) -> None:
        os.environ["FAKE_GH_ORIGIN"] = str(self.origin(repo))

    # ------------------------------------------------------------ fakes' state

    def calls(self, tool: str | None = None) -> list[list]:
        out = [json.loads(l) for l in self.log.read_text().splitlines()]
        return [c for c in out if tool is None or c[0] == tool]

    def changing_calls(self) -> list[list]:
        """tmux and gh calls that change something (reads left out)."""
        reads = {"has-session", "display-message", "show-environment", "list-sessions", "list-panes", "capture-pane",
                 "list", "view", "checks"}
        return [c for c in self.calls() if (c[1] if c[0] == "tmux" else c[2]) not in reads]

    def tmux_state(self) -> dict:
        p = self.root / "tmux.json"
        return json.loads(p.read_text())["sessions"] if p.exists() else {}

    def add_tmux(self, name: str, path: Path, env: dict | None = None, created: int = 1_000_000) -> None:
        st = {"sessions": self.tmux_state()}
        st["sessions"][name] = {"path": str(path), "created": created,
                                "env": {"FACTORY_ROLE": "worker"} if env is None else env, "cmd": [], "options": {}}
        (self.root / "tmux.json").write_text(json.dumps(st))

    def gh_state(self) -> dict:
        p = self.root / "gh.json"
        return json.loads(p.read_text()) if p.exists() else {"prs": [], "checks": []}

    def set_gh(self, **kw) -> None:
        st = self.gh_state()
        st.update(kw)
        (self.root / "gh.json").write_text(json.dumps(st))

    # ------------------------------------------------------------ reports

    def write_report(self, worktree: Path, text: str, session_id: str = "s1", at: str = "2026-12-19T10:00:00Z",
                     stop: str = "end_turn") -> Path:
        d = self.projects / report.project_folder(worktree)
        d.mkdir(parents=True, exist_ok=True)
        t = d / f"{session_id}.jsonl"
        lines = [{"type": "user", "message": {"content": "go"}},
                 {"type": "assistant", "timestamp": at,
                  "message": {"stop_reason": stop, "content": [{"type": "text", "text": text}]}}]
        with open(t, "a") as f:
            for l in lines:
                f.write(json.dumps(l) + "\n")
        return t

    # ------------------------------------------------------------ running

    def factory(self, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = cli.main(list(argv))
        return code, out.getvalue()

    def entry(self, *argv: str, given: dict | None = None) -> tuple[int, dict]:
        """`factory entry ... --json`, with `given` on stdin: the exit code and the JSON it prints."""
        with mock.patch("sys.stdin", io.StringIO(json.dumps(given))):
            code, out = self.factory("entry", *argv, "--json")
        return code, json.loads(out)

    def done_entry(self, *sources: str, title: str = "Queues empty in order") -> dict:
        code, out = self.entry("add", given={"kind": "done", "title": title, "detail": "Who comes first is served first.",
                                             "sources": list(sources)})
        self.assertEqual(code, 0, out)
        return out["entry"]

    def snapshot_files(self) -> dict[str, bytes]:
        """Every file under the temp root but the call log (git's own files included): what a dry run must
        leave unchanged."""
        out = {}
        for p in sorted(self.root.rglob("*")):
            if p.is_file() and p != self.log:
                out[str(p)] = p.read_bytes()
        return out


def dedent(s: str) -> str:
    return textwrap.dedent(s)


class VaultKit(Kit):
    """A Kit whose config names a vault (`[plans] vault = "V"`, found through a temp note registry): the plans stay in
    `plans/` (`dir` wins), the vault holds `questions/`."""

    extra_toml = Kit.extra_toml.replace('statuses = ["active"]', 'statuses = ["active"]\n        vault = "V"')

    def setUp(self):
        outside = Path(tempfile.mkdtemp())  # the registry is read by the first config load, in Project.setUp
        self.addCleanup(shutil.rmtree, outside, True)
        self.vault = outside / "vault"
        (self.vault / "questions").mkdir(parents=True)
        registry = outside / "note.json"
        registry.write_text(json.dumps({"vaults": {"V": str(self.vault)}}))
        p = mock.patch.object(config, "NOTE_REGISTRY", registry)
        p.start()
        self.addCleanup(p.stop)
        super().setUp()

    @staticmethod
    def name_repos(note: Path, *repos: str) -> None:
        """Give a plan note its `repos` list, unindented as the vault writes it."""
        note.write_text(note.read_text().replace("type: plan\n", "type: plan\nrepos:\n"
                                                 + "".join(f"- {r}\n" for r in repos), 1))

    def question(self, slug: str, repo: str, status: str = "open", created: str = "2026-12-01") -> None:
        (self.vault / "questions" / f"{slug}.md").write_text(
            f"---\ntype: question\nstatus: {status}\ncreated: {created}\nupdated: {created}\nrepo: {repo}\n"
            f"area: cross-cutting\n---\n# Question {slug}?\n\n## Context\n")
