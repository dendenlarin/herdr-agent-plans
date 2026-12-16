"""Tests for hook/plan.py. Run from the repo root: python3 -m unittest discover tests"""
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch
import tempfile
import time
import unittest

HOOK = os.path.join(os.path.dirname(__file__), "..", "mods", "agent-plans", "hook", "plan.py")
sys.path.insert(0, os.path.dirname(HOOK))
import plan  # noqa: E402
from plan import parse_markdown_plan  # noqa: E402


def stages(text):
    return [s["text"] for s in parse_markdown_plan(text)[1]]


class Parse(unittest.TestCase):
    def test_explicit_stages_and_verification(self):
        text = "# T\n## Context\n- c\n## Step 1. Schema\n- a\n## Notes\n## Step 2. API\n## Verification\n- v\n"
        self.assertEqual(stages(text), ["Step 1. Schema", "Step 2. API", "Verification"])
        text = "# T\n## Контекст\n## Этап 1. Схема\n## Этап 2. API\n## Проверка\n"
        self.assertEqual(stages(text), ["Этап 1. Схема", "Этап 2. API", "Проверка"])

    def test_sections_without_explicit_stages(self):
        self.assertEqual(stages("# T\n## Context\n## Schema\n## API\n"), ["Schema", "API"])

    def test_container_heading_expands(self):
        for container in ("Steps", "Шаги"):
            with self.subTest(container):
                text = f"# T\n## Context\n## {container}\n### 1. A\n- a\n### 2. B\n"
                self.assertEqual(stages(text), ["1. A", "2. B"])

    def test_code_blocks_are_skipped(self):
        text = "# T\n## Step 1. Run\n```\n## Step 9. Not a stage\n- not a point\n```\n- point\n"
        self.assertEqual(parse_markdown_plan(text)[1],
                         [{"text": "Step 1. Run", "status": "pending", "items": ["point"]}])

    def test_numbered_list_without_headings(self):
        self.assertEqual(stages("# T\n1. First.\n2. Second\n"), ["First", "Second"])


class Hook(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.plans = os.path.join(self.home.name, "data", "agent-plans")
        self.env = {**os.environ, "HERDR_APP_HOME": self.home.name, "HC_TERMINAL_ID": "t1"}

    def tearDown(self):
        self.home.cleanup()

    @unittest.skipIf(os.name == "nt", "POSIX permissions")
    def test_debug_log_is_opt_in_and_private(self):
        log = Path(self.plans) / ".log" / "events.jsonl"
        self.env.pop("AGENT_PLANS_DEBUG", None)
        self.approve()
        self.assertFalse(log.exists())
        self.env["AGENT_PLANS_DEBUG"] = "1"
        self.approve()
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(log.read_text())["data"]["tool_name"], "ExitPlanMode")

    def run_hook(self, event):
        r = subprocess.run([sys.executable, HOOK, "claude"], input=json.dumps(event),
                           capture_output=True, text=True, env=self.env, check=True)
        return r.stdout

    def test_approved_plan_lists_parsed_stages(self):
        out = self.run_hook({"hook_event_name": "PostToolUse", "tool_name": "ExitPlanMode", "session_id": "s",
                             "tool_input": {"plan": "# T\n## Step 1. Schema\n## Step 2. API\n"}})
        text = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("1. Step 1. Schema\n2. Step 2. API\n", text)
        self.assertIn(" set --title ", text)
        self.assertIn(" next", text)

    def test_old_plans_are_pruned(self):
        os.makedirs(self.plans)
        old, fresh = os.path.join(self.plans, "t9.json"), os.path.join(self.plans, "t8.json")
        for path in (old, fresh):
            with open(path, "w") as f:
                f.write("{}")
        week_ago = time.time() - 8 * 86400
        os.utime(old, (week_ago, week_ago))
        self.run_hook({"hook_event_name": "PostToolUse", "tool_name": "TodoWrite", "session_id": "s",
                       "tool_input": {"todos": [{"content": "a", "status": "pending"}]}})
        self.assertEqual(sorted(n for n in os.listdir(self.plans) if n.endswith(".json")), ["t1.json", "t8.json"])

    def plan(self):
        with open(os.path.join(self.plans, "t1.json")) as f:
            return [s["status"] for s in json.load(f)["steps"]]

    def cli(self, *args):
        return subprocess.run([sys.executable, HOOK, *args], capture_output=True, text=True,
                              env=self.env, check=True).stdout

    def approve(self, session="s"):
        self.run_hook({"hook_event_name": "PostToolUse", "tool_name": "ExitPlanMode", "session_id": session,
                       "tool_input": {"plan": "# T\n## Step 1. A\n## Step 2. B\n## Verification\n"}})

    def test_claude_stop_leaves_last_stage_open(self):
        self.approve()
        self.cli("next")
        self.cli("next")
        self.run_hook({"hook_event_name": "Stop", "session_id": "s"})
        self.assertEqual(self.plan(), ["completed", "completed", "in_progress"])

    def test_stop_leaves_todos_alone(self):
        self.run_hook({"hook_event_name": "PostToolUse", "tool_name": "TodoWrite", "session_id": "s",
                       "tool_input": {"todos": [{"content": "a", "status": "in_progress"}]}})
        self.run_hook({"hook_event_name": "Stop", "session_id": "s"})
        self.assertEqual(self.plan(), ["in_progress"])

    def test_done_and_toggle(self):
        self.approve()
        self.env.pop("HC_TERMINAL_ID")
        self.cli("--terminal", "t1", "toggle", "1")  # the current stage done, the next one current
        self.assertEqual(self.plan(), ["completed", "in_progress", "pending"])
        self.cli("--terminal", "t1", "toggle", "1")  # back to not done; stage 2 stays current
        self.assertEqual(self.plan(), ["pending", "in_progress", "pending"])
        self.cli("--terminal", "t1", "done")
        self.assertEqual(self.plan(), ["completed", "completed", "completed"])
        self.cli("--terminal", "t1", "toggle", "3")  # reopened last stage becomes current
        self.assertEqual(self.plan(), ["completed", "completed", "in_progress"])
        self.cli("--terminal", "t1", "clear")
        self.assertFalse(os.path.exists(os.path.join(self.plans, "t1.json")))


class Codex(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(plan, "PLANS", home))

    def event(self, event, session="original", **fields):
        plan.from_codex({"hook_event_name": event, "session_id": session, **fields}, "t1")

    def proposal(self):
        self.event("Stop", last_assistant_message="<proposed_plan>\n# Old\n## Build\n- old detail\n</proposed_plan>")

    def test_stop_without_proposal_leaves_last_stage_open(self):
        self.proposal()
        for session in ("original", "other"):
            self.event("Stop", session, last_assistant_message="Done.")
        self.assertEqual(plan.load("t1")["steps"][0]["status"], "in_progress")
        self.assertFalse(plan.codex_needs_terminal({"hook_event_name": "Stop"}))

    def test_reminder_is_session_bound_but_implementation_can_start_a_new_thread(self):
        self.proposal()
        with patch.object(plan, "emit_context") as emit:
            self.event("UserPromptSubmit", "other", prompt="Hello")
            emit.assert_not_called()
            self.assertEqual(plan.load("t1")["session"], "original")
            prompt = plan.IMPLEMENT + ".\n# Fresh\n## Implement\n- New detail"
            self.event("UserPromptSubmit", "new", prompt=prompt)
            self.event("UserPromptSubmit", "new", prompt="Continue")
            emit.assert_called_once()
        saved = plan.load("t1")
        self.assertEqual((saved["session"], saved["title"]), ("new", "Fresh"))
        self.assertEqual(saved["steps"][0]["items"], ["New detail"])

    def test_update_plan_does_not_inherit_matching_steps_from_another_session(self):
        self.proposal()
        updates = {"tool_name": "update_plan",
                   "tool_input": {"plan": [{"step": "Build", "status": "completed"}]}}
        self.event("PostToolUse", **updates)
        self.assertEqual(plan.load("t1")["steps"][0]["items"], ["old detail"])
        self.event("PostToolUse", "new", **updates)
        saved = plan.load("t1")
        self.assertEqual((saved["session"], saved["title"]), ("new", ""))
        self.assertNotIn("items", saved["steps"][0])

    def resolve(self, folders, *, name=None, cwd="/project"):
        # hc ls reports the agent. hc get has foreground cwd and a potentially stale launch cwd.
        entries = [{"address": address, "agent": "codex", "state": "live"} for address in folders]

        def run(args, **kwargs):
            result = {"terminals": entries}
            if args[1] == "get":
                address = args[2]
                folder, title = folders[address]
                result = {"state": "live", "cwd": "/project", "foreground": {"cwd": folder},
                          "title": title, "status": {"state": "working" if address == "t1" else "idle"}}
            return subprocess.CompletedProcess(args, 0, json.dumps(result))

        with (patch.dict(os.environ, {"HC_TERMINAL_ID": "t1"}),
              patch.object(plan.subprocess, "run", side_effect=run),
              patch.object(plan, "thread_name", return_value=name)):
            return plan.codex_terminal({"cwd": cwd})

    def test_inherited_terminal_with_wrong_foreground_cwd_is_ignored(self):
        self.assertEqual(self.resolve({"t1": ("/elsewhere", ""), "t2": ("/project", "")}), "t2")
        self.assertIsNone(self.resolve({"t1": (None, "")}))
        self.assertIsNone(self.resolve({"t1": ("/project", "")}, cwd=""))

    def test_same_folder_requires_unambiguous_title(self):
        folders = {"t1": ("/project", "⠋ Existing work | project"),
                   "t2": ("/project", "⠙ Current thread | project")}
        self.assertIsNone(self.resolve(folders))
        self.assertEqual(self.resolve(folders, name="current thread"), "t2")
        self.assertIsNone(self.resolve({**folders, "t3": folders["t2"]}, name="current thread"))


class Connect(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.claude = home / "settings.json"
        self.codex = home / "config.toml"
        self.enterContext(patch.multiple(plan, CLAUDE_CFG=str(self.claude), CODEX_CFG=str(self.codex),
                                         CODEX_HOME=str(home)))

    def test_claude_mixed_group_preserves_foreign_commands_and_metadata(self):
        groups = plan.hook_groups("claude")
        foreign = {"type": "command", "command": "echo agent-plans/hook/plan.py"}
        mixed = {"matcher": "something-else", "extra": True, "hooks": [plan.command_hook("claude"), foreign]}
        self.claude.write_text(json.dumps({"hooks": {**groups, "Stop": [mixed]}}))
        self.assertTrue(plan.hook_status()["claude"]["outdated"])
        plan.claude_set(True)
        self.assertFalse(plan.hook_status()["claude"]["outdated"])
        plan.claude_set(False)
        self.assertEqual(json.loads(self.claude.read_text()),
                         {"hooks": {"Stop": [{**mixed, "hooks": [foreign]}]}})

    def test_codex_round_trip_preserves_foreign_lines_and_crlf(self):
        foreign = ('model = "x"\r\n\r\n\r\n# custom\r\n'
                   '[[hooks.Stop]]\r\n[[hooks.Stop.hooks]]\r\n'
                   'type = "command"\r\ncommand = "echo foreign"\r\n')
        self.codex.write_bytes(foreign.encode())
        plan.codex_set(True)
        self.assertTrue(self.codex.read_bytes().startswith(foreign.encode()))
        plan.codex_set(False)
        self.assertEqual(self.codex.read_bytes()[:len(foreign)], foreign.encode())
        self.assertEqual(self.codex.read_bytes()[len(foreign):].strip(), b"")

    def test_codex_mixed_groups_and_tables_inside_markers_survive_update_and_disconnect(self):
        block = plan.codex_block().replace("timeout = 5", "timeout = 9", 1)
        foreign = '[[hooks.Stop.hooks]] # foreign command\ntype = "command"\ncommand = "echo foreign"\n'
        block = block.replace("\n\n[[hooks.UserPromptSubmit]]", "\n" + foreign + "\n[[hooks.UserPromptSubmit]]")
        tail = '[hooks.state]\n\n[mcp_servers.repl]\ncommand = "node"\n'
        text = block.replace(plan.CODEX_END, tail + plan.CODEX_END) + "\n"
        self.codex.write_text(text)
        self.assertTrue(plan.hook_status()["codex"]["outdated"])
        plan.codex_set(True)
        self.assertFalse(plan.hook_status()["codex"]["outdated"])
        self.assertIn(foreign, self.codex.read_text())
        plan.codex_set(False)
        self.assertIn(foreign, self.codex.read_text())
        self.assertIn(tail, self.codex.read_text())
        self.assertEqual(plan.parse_codex(self.codex.read_text()), {
            "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo foreign"}]}], "state": {}},
            "mcp_servers": {"repl": {"command": "node"}},
        })

    def test_codex_unsafe_edits_leave_config_and_backup_untouched(self):
        block = plan.codex_block()
        for text, on in (
            ('broken = [\n' + block, True),
            ('broken = [\n' + block, False),
            (block.replace("timeout = 5", "timeout = 5 # keep this"), False),
            (block + "\n" + plan.CODEX_END, False),
            ('hooks.Stop = []\n', True),
            ("notes = '''\n" + block + "\n'''\n" + block, False),
        ):
            self.codex.write_text(text)
            with self.subTest(text=text[:50], on=on), self.assertRaises(ValueError):
                plan.codex_set(on)
            self.assertEqual(self.codex.read_text(), text)
            self.assertFalse(Path(str(self.codex) + ".bak-agent-plans").exists())

    def test_codex_mutation_requires_tomllib(self):
        with patch.dict(sys.modules, {"tomllib": None}):
            for on in (True, False):
                with self.assertRaisesRegex(ValueError, "Python 3.11"):
                    plan.codex_set(on)
        self.assertFalse(self.codex.exists())

    @unittest.skipIf(os.name == "nt", "POSIX permissions and symlinks")
    def test_config_symlink_mode_and_first_backup_survive(self):
        target = self.codex.with_name("dotfiles.toml")
        target.write_text('model = "x"\n')
        target.chmod(0o640)
        self.codex.symlink_to(target.name)
        plan.codex_set(True)
        plan.codex_set(False)
        backup = Path(str(self.codex) + ".bak-agent-plans")
        self.assertTrue(self.codex.is_symlink())
        self.assertEqual(target.stat().st_mode & 0o777, 0o640)
        self.assertEqual(backup.stat().st_mode & 0o777, 0o640)
        self.assertEqual(backup.read_text(), 'model = "x"\n')


if __name__ == "__main__":
    unittest.main()
