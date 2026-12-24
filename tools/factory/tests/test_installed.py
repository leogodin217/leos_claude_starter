"""`factory check` says which hooks of the guide's settings block are missing from the owner's Claude settings, or differ."""

from __future__ import annotations

import copy
import json
import re

from factory import installed
from factory.tests._kit import Kit

HOOKS = installed.KIT / "hooks"


class InstalledTests(Kit):
    def setUp(self):
        super().setUp()
        self.block = installed.block()

    def found(self, change=lambda hooks: None, **settings) -> list[str]:
        s = {**copy.deepcopy(self.block), **settings}
        change(s["hooks"])
        self.settings.write_text(json.dumps(s))
        before = self.settings.read_bytes()
        out = [re.sub(r" \(\S+; the block: .*", "", p) for p in installed.problems()]
        self.assertEqual(self.settings.read_bytes(), before, "it only reads")
        return out

    def test_the_block_names_every_hook_the_kit_has_for_every_session_and_only_files_that_exist(self):
        scripts = {script for _, script in installed._hooks(self.block)}
        self.assertEqual(scripts, {p.name for p in HOOKS.glob("factory_*.py")})
        told = {event for event, script in installed._hooks(self.block) if script == "factory_heartbeat.py"}
        self.assertLessEqual({"StopFailure", "Interrupt", "PostToolUseFailure"}, told)

    def test_settings_as_the_block_says_are_right_however_they_are_written(self):
        self.assertEqual(self.found(), [])

        def as_the_owner_has_them(hooks):
            text = json.dumps(hooks).replace("~/", f"{installed.Path.home()}/")
            hooks.clear()
            hooks.update(json.loads(text))
            hooks["Stop"] = [{"hooks": [h for g in hooks["Stop"] for h in g["hooks"]]}]  # one group for all
            hooks["PostToolUse"][0]["matcher"] = ""  # the same as "*"
            hooks["Notification"][0].pop("matcher")
            hooks["PreToolUse"].append({"matcher": "Bash", "hooks": [{"type": "command", "command": "python3 /mine/lint.py"}]})
            hooks["PreCompact"] = [{"hooks": [{"type": "http", "url": "http://localhost/x"}]}]
        self.assertEqual(self.found(as_the_owner_has_them, model="opus"), [], "other hooks are not the kit's business")

    def test_each_fault_is_named_with_its_events(self):
        listener = "exec python3 <kit>/tools/hooks/factory_listener.py"

        def without_the_fields(hooks):
            for event in ("SessionStart", "Stop"):
                h = next(h for g in hooks[event] for h in g["hooks"] if "listener" in h["command"])
                del h["timeout"]

        def not_exec(hooks):
            h = next(h for g in hooks["Stop"] for h in g["hooks"] if "listener" in h["command"])
            h["command"] = h["command"].replace("exec ", "")
        for change, expected in (
                (lambda h: (h.pop("StopFailure"), h.pop("Interrupt")), ["hook factory_heartbeat.py is missing on StopFailure, Interrupt"]),
                (without_the_fields, ["hook factory_listener.py differs on SessionStart, Stop: timeout is not set, not 2000000"]),
                (not_exec, [f'hook factory_listener.py differs on Stop: command is "{listener[5:]}", not "{listener}"']),
                (lambda h: h["PreToolUse"][1].update(matcher="Edit"),
                 ['hook factory_guard.py differs on PreToolUse: matcher is "Edit", not "Bash"']),
                (lambda h: h["Interrupt"].append(h["Stop"][2]),
                 ["hook factory_listener.py is on Interrupt, where the kit has no use for it"]),
                (lambda h: h["Stop"].append(h["Stop"][0]), ["hook factory_heartbeat.py is there more than once on Stop"])):
            with self.subTest(expected):
                self.assertEqual(self.found(change), expected)

    def test_a_hook_from_another_copy_of_the_kit_is_named_and_one_from_this_copy_is_right(self):
        def at(folder):
            def change(hooks):
                text = json.dumps(hooks["Stop"][0]).replace("~/projects/leos_claude_starter", str(folder))
                hooks["Stop"][0] = json.loads(text)
            return change
        self.assertEqual(self.found(at("/old/kit")), ["hook factory_heartbeat.py runs from another copy of the kit on Stop: /old/kit"])
        self.assertEqual(self.found(at("${NOT_SET}/{x}")), ["hook factory_heartbeat.py runs from another copy of the kit on Stop: "
                                                            "${NOT_SET}/{x}"])
        self.assertEqual(self.found(at(installed.KIT.parent)), [])

    def test_hooks_switched_off_and_settings_that_cannot_be_read(self):
        self.assertEqual(self.found(disableAllHooks=True), ["every hook is switched off: disableAllHooks"])
        for text in ("{", "[]", '{"hooks": {"Stop": ["x"]}}'):
            with self.subTest(text):
                self.settings.write_text(text)
                self.assertRegex(installed.problems()[0], "^no hook of the kit runs: cannot read ")
        self.settings.write_text("{}")
        self.assertIn("is missing on SessionStart, UserPromptSubmit, PreToolUse", installed.problems()[0])

    def test_check_and_status_say_it(self):
        self.assertEqual(self.factory("check")[0], 0)
        self.found(lambda h: h.pop("Interrupt"))
        code, out = self.factory("check")
        self.assertEqual(code, 1)
        for text in (out, self.factory("status")[1]):
            self.assertIn("! hook factory_heartbeat.py is missing on Interrupt (", text)
