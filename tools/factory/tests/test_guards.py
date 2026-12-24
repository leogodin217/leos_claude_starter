"""The rm guard (finding a-pretooluse-hook-should-enforce-the-rm-rule-the-briefs-could-only-state; RULES.md § Safety):
every deny and pass case of the finding as a table, read from a repo root under a temp home, then the rule as the
hook and `factory check` see it through `[[guard.rules]] check = "rm"`."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from factory import config, guards, state
from factory.tests._support import TOOLS, Project

# (command, the words its refusal must carry). Run from the repo root <home>/projects/repo.
DENY = [
    # a command substitution in a target: a path computed or read at run time (finding, evidence 2026-11-19)
    ("rm -rf $(cat list.txt)", "a command substitution in an rm target"),
    ("rm -rf `cat list.txt`", "a command substitution in an rm target"),
    ('rm -r "$(cat /tmp/claude-1000/revb_scratch)"/', "a command substitution in an rm target"),
    ("rm -f <(ls)", "a command substitution in an rm target"),
    # rm inside a loop (evidence 2026-11-26 and 2026-11-27), however its target is written
    ('for o in a b; do rm -rf "$D/$o"; done', "rm inside a for/while/until loop"),
    ('for s in x y; do rm -rf "${S:?}/$s"; done', "rm inside a for/while/until loop"),
    ("for f in a b; do rm a; done", "rm inside a for/while/until loop"),
    ('while read f; do rm -f "${f:?}"; done < list.txt', "rm inside a for/while/until loop"),
    ("until false; do rm x; done", "rm inside a for/while/until loop"),
    ("for f in *.tmp\ndo\n  rm build/x\ndone", "rm inside a for/while/until loop"),
    # rm through xargs, parallel or find -exec
    ("ls | xargs rm", "rm through xargs"),
    ("xargs -0 rm -f < list.txt", "rm through xargs"),
    ("parallel rm ::: a b", "rm through parallel"),
    ("find . -name '*.pyc' -exec rm {} +", "rm as find -exec"),
    ("find build -type f -execdir rm -f {} \\;", "rm as find -exec"),
    # an unguarded variable in a target
    ("rm -rf $X", "an unguarded variable in an rm target ($X in $X)"),
    ("rm -rf ${X}", "an unguarded variable in an rm target (${X} in ${X})"),
    ('rm -rf "$D/$o"', 'an unguarded variable in an rm target ($D in $D/$o): write "${D:?}"'),
    ('rm -f "$1"', "an unguarded variable in an rm target ($1"),
    ('rm -rf "${X:-/tmp/x}"', "an unguarded variable in an rm target (${X:-/tmp/x}"),
    ('D=/tmp/x && rm -rf "$D"', "an unguarded variable in an rm target ($D"),
    ('D=/tmp/x && rm -rf "${D:?}/$sub"', "an unguarded variable in an rm target ($sub"),
    # "${VAR:?}" of a variable the command does not set, or computes from anything but mktemp
    ('rm -rf "${D:?}"', 'rm of "${D:?}", a variable not set earlier in this command'),
    ('rm -rf "${TMPDIR:?}/x"', 'rm of "${TMPDIR:?}", a variable not set earlier in this command'),
    ('D=$(cat where.txt) && rm -rf "${D:?}"', 'rm of "${D:?}", a variable computed by a command other than mktemp'),
    # rm chained after another command with ; (and the separators that run it as blindly)
    ("cd /tmp/x; rm -rf build", "rm chained after another command with ';'"),
    ("make clean; rm -f out.txt", "rm chained after another command with ';'"),
    ("cd /tmp/x\nrm -rf build", "rm chained after another command with ';' or a newline"),
    ("cd /tmp/x || rm -rf build", "rm chained after another command"),
    ("sleep 1 & rm -f out.txt", "rm chained after another command"),
    ("echo y | rm -i out.txt", "rm chained after another command"),
    ("rm -f a.txt; rm -f b.txt", "rm chained after another command"),
    ("cd /tmp/x; (rm -rf build)", "rm chained after another command"),
    ("cd /tmp/x; true && rm -rf build", "rm chained after another command"),
    ("cd /tmp/x; if true; then rm -rf build; fi", "rm chained after another command"),
    # rm -r of /, ~, $HOME (or above it) or a repo root
    ("rm -rf /", "rm -r of / (the root folder)"),
    ("rm -rf /*", "rm -r of /* (the root folder)"),
    ("rm -r ~", "rm -r of ~ (the home folder"),
    ("rm -rf ~/", "rm -r of ~/ (the home folder"),
    ("rm -rf $HOME", "rm -r of $HOME (the home folder"),
    ('rm -rf "${HOME}"/', "rm -r of ${HOME}/ (the home folder"),
    ('rm -rf "${HOME:?}"', "rm -r of ${HOME:?} (the home folder"),
    ("rm -rf {home}", "(the home folder"),
    ("rm -rf {home}/..", "(the home folder, or a folder above it)"),
    ("rm -rf .", "rm -r of . (a repo root: {repo} holds .git)"),
    ("rm -rf ./*", "rm -r of ./* (a repo root"),
    ("rm -rf *", "rm -r of * (a repo root"),
    ("rm -R {repo}/", "(a repo root: {repo} holds .git)"),
    ("rm --recursive --force ../repo", "(a repo root: {repo} holds .git)"),
    ("rm -rf ~/projects/repo", "(a repo root: {repo} holds .git)"),
    ("rm -rf {home}/projects/wt", "(a repo root: {home}/projects/wt holds .git)"),  # a worktree: .git is a file
    ('R={repo} && rm -rf "${R:?}"', "(a repo root: {repo} holds .git)"),
    # the same reading through a wrapper, a shell's -c, eval, or a command substitution's body
    ("sudo rm -rf $X", "an unguarded variable"),
    ("timeout -k 5 60 rm -rf $X", "an unguarded variable"),
    ("nice -n 5 rm -rf $X", "an unguarded variable"),
    ("bash -c 'rm -rf $X'", "an unguarded variable in an rm target ($X in $X): write \"${X:?}\" and set X earlier in the same command (inside bash -c)"),
    ('sh -c "for f in *; do rm \\"$f\\"; done"', "rm inside a for/while/until loop: each path is built at run time (inside sh -c)"),
    ("eval rm -rf $X", "(inside eval)"),
    ("echo $(rm -rf $X)", "an unguarded variable"),
    ("/bin/rm -rf $X", "an unguarded variable"),
    ("\\rm -rf $X", "an unguarded variable"),
    # what the review found getting through (2026-12-20)
    ("find . -exec sh -c 'rm -rf \"$1\"' _ {} \\;", "rm as find -exec"),
    ("xargs -0 sh -c 'rm -rf \"$@\"' _ < list.txt", "rm through xargs"),
    ("xargs -I{} rm -f {} < list.txt", "rm through xargs"),
    ("rm -rf $'/'", "rm -r of / (the root folder)"),
    ("rm -rf /{,}", "a brace expansion in an rm target"),
    ("rm -f a{1..3}.txt", "a brace expansion in an rm target"),
    ("rm -rf ~+", "an rm target ~+: only ~ and ~/... name a folder"),
    ("rm -rf ~root/x", "an rm target ~root/x"),
    ("rm -rf .*", "rm -r of .* (a .* glob can reach ..)"),
    ("c=rm; $c -rf /", "a command name computed at run time ($c)"),
    ('"$RM" -rf build', "a command name computed at run time ($RM)"),
    ("c=$(which rm) && $c -f a.txt", "a command name computed at run time ($c)"),
    ("(ls); rm -f a.txt", "rm chained after another command"),
    ("if true; then ls; fi; rm -f a.txt", "rm chained after another command"),
    ("{ ls; }; rm -f a.txt", "rm chained after another command"),
    ('echo "$(cat <<EOF\nit\'s here\nEOF\n)"; rm -f x.txt', "rm chained after another command"),
    ("for f in a; do echo; done; rm -f a.txt", "rm chained after another command"),
]

PASS = [
    # a literal path typed out
    "rm -rf /tmp/x",
    "rm -f a.txt b.txt c.txt",
    "rm -rf build",
    'rm -rf "/tmp/a b"',
    "rm -rf ~/projects/repo/build",
    "rm -rf {repo}/build",
    "rm -f -- -odd-name",
    "rm '$X'",
    "rm -f x.txt 2>/dev/null",
    # "${VAR:?}" of a variable set earlier in the same command
    'D=/tmp/x && rm -rf "${D:?}"',
    'D=/tmp/x; rm -rf "${D:?}"',
    'export D=/tmp/x; rm -rf "${D:?}/sub"',
    'D=/tmp/x\nrm -rf "${D:?}"',
    'D=$(mktemp -d) && rm -rf "${D:?}"',
    'D=/tmp/x && rm -rf "${D:?must be set}"',
    # && after another command, rm first, rm under a condition
    "cd /tmp/x && rm -rf build",
    "mkdir -p d && rm -rf d/old",
    "rm -f x.txt; echo done",
    "rm a.txt && rm b.txt",
    "if [ -d build ]; then rm -rf build; fi",
    "(cd /tmp/x && rm -rf build)",
    "timeout 60 rm -f x.txt",
    # not rm at all
    "git rm --cached f.txt",
    "git rm -r --cached $X",
    "echo rm -rf /",
    'grep -n "rm -rf" notes.md',
    "cat > f.sh <<'EOF'\nfor f in *; do rm -rf $f; done\nEOF\nchmod +x f.sh",
    "cat <<-EOF\n\trm -rf $X\n\tEOF",
    "ls  # rm -rf $X",
    'git commit -m "fix: rm -rf $X in a loop"',
    "command -v rm",
    "ls; echo done",
    "for f in a b; do echo $f; done",
    "find . -name '*.pyc' -delete",
    "python3 -c 'import os'",
    "git ls-files | xargs grep -l rm",
    "xargs -I{} grep -w rm {} < list.txt",
    "find . -name '*.md' -exec grep -l rm {} +",
    "rm -f 'a{1,2}.txt'",
    "$PYTHON -m pytest -q",
    'N="python3 cli.py" && $N status x resolved',
    "V=/tmp/venv/bin/substrate; $V validate scenario.yaml # then rm the copy",
    "(cd /tmp/x && rm -rf build); echo done",
    'git commit -qm "$(cat <<\'EOF\'\nControl\'s two changes (rm the old one)\nEOF\n)" && git log -1',
]


class RmRuleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "home"
        self.repo = self.home / "projects" / "repo"
        (self.repo / ".git").mkdir(parents=True)
        (self.repo / "build").mkdir()
        wt = self.home / "projects" / "wt"
        wt.mkdir()
        (wt / ".git").write_text("gitdir: elsewhere\n")
        p = mock.patch.dict(os.environ, {"HOME": str(self.home)})
        p.start()
        self.addCleanup(p.stop)

    def fill(self, text: str) -> str:
        return text.replace("{home}", str(self.home)).replace("{repo}", str(self.repo))

    def test_every_deny_case_is_refused_and_names_its_rule(self):
        for cmd, words in DENY:
            cmd, words = self.fill(cmd), self.fill(words)
            with self.subTest(cmd=cmd):
                reason = guards.rm_check(cmd, self.repo)
                self.assertIsNotNone(reason, "allowed")
                self.assertIn(words, reason)

    def test_every_pass_case_is_allowed(self):
        for cmd in PASS:
            cmd = self.fill(cmd)
            with self.subTest(cmd=cmd):
                self.assertIsNone(guards.rm_check(cmd, self.repo))

    def test_a_repo_root_is_judged_from_where_the_command_runs(self):
        self.assertIsNotNone(guards.rm_check("rm -rf .", self.repo))
        self.assertIsNone(guards.rm_check("rm -rf .", self.repo / "build"))
        self.assertIsNone(guards.rm_check("rm -rf .", None), "no cwd: a relative target cannot be judged")
        self.assertIsNotNone(guards.rm_check(f"rm -rf {self.repo}", None), "an absolute one can")

    def test_a_command_it_cannot_read_is_refused_when_it_mentions_rm(self):
        with mock.patch.object(guards, "_read", side_effect=IndexError("x")):
            self.assertIn("mentions rm and could not be read", guards.rm_check("rm -f x.txt"))
            self.assertIsNone(guards.rm_check("ls -l"))


class RmRuleInTheHookTests(Project):
    extra_toml = """
        [[guard.rules]]
        check = "rm"
        message = 'rm takes a literal path, or "${VAR:?}" of a variable set in the same command (RULES.md § Safety)'
        """

    def setUp(self):
        super().setUp()
        sys.path.insert(0, str(TOOLS / "hooks"))
        import factory_guard
        self.check = factory_guard.check
        self.ident = state.Identity("w", "worker")

    def test_the_hook_refuses_with_the_case_and_the_rule(self):
        reason = self.check(self.cfg, self.ident, "for f in a b; do rm $f; done", str(self.root))
        self.assertEqual(reason, 'rm inside a for/while/until loop: each path is built at run time. rm takes a '
                                 'literal path, or "${VAR:?}" of a variable set in the same command (RULES.md § Safety)')
        self.assertIsNone(self.check(self.cfg, self.ident, "rm -rf /tmp/x", str(self.root)))
        self.assertEqual(state.check(self.cfg), [])

    def test_end_to_end_the_event_s_cwd_decides_a_repo_root(self):
        repo = self.root / "repo"
        (repo / ".git").mkdir(parents=True)
        hook = TOOLS / "hooks" / "factory_guard.py"
        env = {**os.environ, "FACTORY_CONFIG": str(self.cfg_path), "FACTORY_SESSION": "w"}
        env.pop("TMUX", None)

        def decide(command: str, cwd: Path) -> str:
            ev = {"session_id": "x1", "tool_name": "Bash", "cwd": str(cwd), "tool_input": {"command": command}}
            out = subprocess.run([sys.executable, str(hook)], input=json.dumps(ev), env=env,
                                 capture_output=True, text=True, timeout=20)
            self.assertEqual(out.returncode, 0, out.stderr)
            return json.loads(out.stdout)["hookSpecificOutput"]["permissionDecisionReason"] if out.stdout else ""

        self.assertIn("factory rule: rm -r of . (a repo root", decide("rm -rf .", repo))
        self.assertEqual(decide("rm -rf .", self.root), "")

    def test_factory_check_names_a_rule_that_could_never_block(self):
        self.cfg.guard += [config.GuardRule(pattern="", message="m", roles=[], check="nope"),
                           config.GuardRule(pattern="x", message="m", roles=[], check="rm"),
                           config.GuardRule(pattern="", message="m", roles=[])]
        problems = state.check(self.cfg)
        self.assertIn("guard rule 2 names no known check ('nope'; known: release, rm), so it never blocks", problems)
        self.assertIn("guard rule 3 needs a pattern or a check (one of them), so it never blocks", problems)
        self.assertIn("guard rule 4 needs a pattern or a check (one of them), so it never blocks", problems)
        self.assertIsNone(self.check(self.cfg, self.ident, "for f in a; do echo; done"))
        self.cfg.guard = [config.GuardRule(pattern="", message="m", roles=[], check="nope")]
        self.assertIsNone(self.check(self.cfg, self.ident, "rm -rf $X"), "an unknown check fails open...")
        self.assertTrue(any("'nope' is not a known check" in e["message"] for e in state.recent_errors()),
                        "...and leaves a trace for `factory check` and the page")


if __name__ == "__main__":
    unittest.main()
