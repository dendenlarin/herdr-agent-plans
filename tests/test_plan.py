"""Tests for hook/plan.py. Run from the repo root: python3 -m unittest discover tests"""
import io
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
        self.enterContext(patch.multiple(plan, PLANS=home, CODEX_HOME=home))
        self.enterContext(patch.dict(os.environ, {"HC_TERMINAL_ID": "t1", "AGENT_PLANS_DEBUG": ""}))

    def event(self, event, session="original", **fields):
        plan.from_codex({"hook_event_name": event, "session_id": session, **fields}, "t1")

    def proposal(self):
        self.event("Stop", last_assistant_message="<proposed_plan>\n# Old\n## Build\n- old detail\n</proposed_plan>")

    def hook(self, **fields):
        data = {"session_id": "original", "cwd": "/project", **fields}
        with (patch.object(sys, "argv", [HOOK, "codex"]),
              patch.object(sys, "stdin", io.StringIO(json.dumps(data))),
              patch.object(sys, "stdout", io.StringIO()) as out,
              self.assertRaises(SystemExit) as exit_hook):
            plan.main()
        self.assertEqual(exit_hook.exception.code, 0)
        return out.getvalue()

    def test_normal_prompts_and_rejections_never_poll_hc_or_nudge_the_agent(self):
        with patch.object(plan.subprocess, "run") as run, patch.object(plan, "emit_context") as emit:
            self.assertEqual(self.hook(hook_event_name="UserPromptSubmit", prompt="Hello"), "")
            self.assertFalse(os.listdir(plan.PLANS))
            self.proposal()
            draft = plan.load("t1")
            self.assertEqual(draft["source"], "proposal")
            self.assertEqual(draft["steps"][0]["status"], "pending")
            for prompt in ("I reject this plan. Make another one.", "Continue", "What does " + plan.IMPLEMENT + " mean?"):
                self.assertEqual(self.hook(hook_event_name="UserPromptSubmit", prompt=prompt), "")
                self.event("UserPromptSubmit", prompt=prompt)
            self.assertEqual(self.hook(hook_event_name="Stop", last_assistant_message="Done."), "")
            self.assertEqual(plan.load("t1"), draft)
            # Earlier versions saved proposals as plan-mode without a reminder.
            plan.save("t1", {**draft, "source": "plan-mode"})
            self.event("UserPromptSubmit", prompt="I reject this plan.")
            emit.assert_not_called()
            run.assert_not_called()

    def test_explicit_cli_edit_starts_manual_tracking_without_a_reminder(self):
        self.proposal()
        with patch.object(sys, "stdout", io.StringIO()), patch.object(plan, "emit_context") as emit:
            plan.cli(["--terminal", "t1", "next"])
            emit.assert_not_called()
        self.assertEqual(plan.load("t1")["source"], "manual")
        self.assertEqual(plan.load("t1")["steps"][0]["status"], "in_progress")

    def test_incomplete_implementation_prompt_cannot_approve_a_saved_draft(self):
        self.proposal()
        draft = plan.load("t1")
        with patch.object(plan, "emit_context") as emit:
            self.event("UserPromptSubmit", prompt=plan.IMPLEMENT)
            emit.assert_not_called()
        self.assertEqual(plan.load("t1"), draft)

    def test_stop_without_proposal_leaves_last_stage_open(self):
        with patch.object(plan, "emit_context"):
            self.event("UserPromptSubmit", prompt=plan.IMPLEMENT + ".\n# T\n## Build")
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
            prompt = "  " + plan.IMPLEMENT + ".\n# Fresh\n## Implement\n- New detail"
            self.event("UserPromptSubmit", "new", prompt=prompt)
            self.event("UserPromptSubmit", "new", prompt="Continue")
            emit.assert_called_once()
            self.assertIn("1. Implement", emit.call_args.args[1])
            self.assertIn("update_plan", emit.call_args.args[1])
        saved = plan.load("t1")
        self.assertEqual((saved["session"], saved["title"]), ("new", "Fresh"))
        self.assertEqual(saved["steps"][0]["status"], "in_progress")
        self.assertEqual(saved["steps"][0]["items"], ["New detail"])

    def test_update_plan_does_not_inherit_matching_steps_from_another_session(self):
        self.proposal()
        updates = {"tool_name": "update_plan",
                   "tool_input": {"plan": [{"step": "Build", "status": "completed"}]}}
        self.event("PostToolUse", **updates)
        self.assertEqual(plan.load("t1")["source"], "update_plan")
        self.assertEqual(plan.load("t1")["steps"][0]["status"], "completed")
        self.assertEqual(plan.load("t1")["steps"][0]["items"], ["old detail"])
        self.event("PostToolUse", "new", **updates)
        saved = plan.load("t1")
        self.assertEqual((saved["session"], saved["title"]), ("new", ""))
        self.assertNotIn("items", saved["steps"][0])

    def mock_hc(self, folders, *, reports=None, direct=False):
        # hc ls reports the agent. hc get has foreground cwd and a potentially stale launch cwd.
        entries = [{"address": address, "agent": "codex", "state": "live"} for address in folders]

        def run(args, **kwargs):
            result = {"terminals": entries}
            if args[1] == "get":
                address = args[2]
                folder, title = folders[address]
                argv = ["codex", "--no-daemon"] if direct else ["codex"]
                result = {"state": "live", "cwd": "/project", "foreground": {"cwd": folder, "argv": argv},
                          "title": title, "status": (reports or {}).get(address, {"app": "codex"})}
            return subprocess.CompletedProcess(args, 0, json.dumps(result))

        return patch.object(plan.subprocess, "run", side_effect=run)

    def resolve(self, folders, *, name=None, cwd="/project", **kwargs):
        data = {"cwd": cwd, "session_id": "original"}
        with self.mock_hc(folders, **kwargs), patch.object(plan, "thread_name", return_value=name):
            return plan.codex_terminal(data)

    def test_cwd_alone_cannot_claim_a_terminal_or_replace_another_plan(self):
        folders = {"t1": ("/project", "")}
        self.assertIsNone(self.resolve(folders))
        for app in ("codex", "claude-code"):
            plan.save("t1", {"app": app, "session": "someone-else", "title": "Keep me"})
            before = plan.load("t1")
            with self.mock_hc(folders):
                self.assertEqual(self.hook(hook_event_name="UserPromptSubmit", prompt=plan.IMPLEMENT + "\n## New"), "")
                self.hook(hook_event_name="PostToolUse", tool_name="update_plan",
                          tool_input={"plan": [{"step": "New", "status": "in_progress"}]})
            self.assertEqual(plan.load("t1"), before)

    def test_live_session_and_app_conflicts_override_saved_session_and_title(self):
        self.proposal()
        folders = {"t1": ("/project", "Current thread"), "t2": ("/project", "")}
        self.assertEqual(self.resolve(folders), "t1")
        for conflict in ({"app": "claude-code"}, {"app": "codex", "session_id": "another"}):
            self.assertIsNone(self.resolve(folders, name="current thread", reports={"t1": conflict}, direct=True))
        self.assertEqual(self.resolve(folders, reports={"t2": {"thread_id": "original"}}), "t2")
        same = {"session_id": "original"}
        self.assertIsNone(self.resolve(folders, reports={"t1": same, "t2": same}))

    def test_no_daemon_implementation_and_update_in_a_new_thread(self):
        self.proposal()
        with self.mock_hc({"t1": ("/project", "")}, direct=True):
            out = self.hook(hook_event_name="UserPromptSubmit", session_id="new",
                            prompt=plan.IMPLEMENT + ".\n# Fresh\n## Build\n- New detail")
            self.assertIn("update_plan", json.loads(out)["hookSpecificOutput"]["additionalContext"])
            self.hook(hook_event_name="PostToolUse", session_id="new", tool_name="update_plan",
                      tool_input=json.dumps({"plan": [{"step": "Build", "status": "completed"}]}))
        saved = plan.load("t1")
        self.assertEqual((saved["session"], saved["title"]), ("new", "Fresh"))
        self.assertEqual(saved["steps"], [{"text": "Build", "status": "completed", "items": ["New detail"]}])

    def test_inherited_terminal_with_wrong_foreground_cwd_is_ignored(self):
        folders = {"t1": ("/elsewhere", ""), "t2": ("/project", "Current thread")}
        self.assertIsNone(self.resolve(folders))
        self.assertEqual(self.resolve(folders, name="current thread"), "t2")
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

    def test_uninstall_cli_removes_only_our_hooks_and_keeps_backups(self):
        home = self.codex.parent
        claude = home / ".claude" / "settings.json"
        claude.parent.mkdir()
        claude.write_text('{"theme":"dark"}\n')
        self.codex.write_text('model = "x"\n')
        env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home), "CODEX_HOME": str(home),
               "HERDR_APP_HOME": str(home / "app")}

        def cli(*args):
            return json.loads(subprocess.check_output([sys.executable, HOOK, *args], env=env, text=True))

        for agent in ("claude", "codex"):
            self.assertTrue(cli("connect", agent)[agent]["connected"])
        for agent in ("claude", "codex"):
            self.assertIs(cli("disconnect", agent)[agent]["connected"], False)
        self.assertEqual([s["connected"] for s in cli("status").values()], [False, False])
        self.assertEqual(json.loads(claude.read_text()), {"theme": "dark"})
        self.assertEqual(plan.parse_codex(self.codex.read_text()), {"model": "x"})
        self.assertEqual(Path(str(claude) + ".bak-agent-plans").read_text(), '{"theme":"dark"}\n')
        self.assertEqual(Path(str(self.codex) + ".bak-agent-plans").read_text(), 'model = "x"\n')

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

    def test_broken_config_is_unknown_and_does_not_hide_the_other_agent(self):
        self.assertIs(plan.hook_status()["codex"]["connected"], False)
        self.claude.write_text(json.dumps({"hooks": plan.hook_groups("claude")}))
        text = plan.codex_block() + "\nbroken = ["
        self.codex.write_text(text)
        status = plan.hook_status()
        self.assertTrue(status["claude"]["connected"])
        self.assertIsNone(status["codex"]["connected"])
        self.assertIn("config.toml", status["codex"]["error"])
        self.assertEqual(self.codex.read_text(), text)
        self.claude.write_text("{")
        self.assertIsNone(plan.hook_status()["claude"]["connected"])
        self.assertIn("settings.json", plan.hook_status()["claude"]["error"])

    def test_codex_status_and_mutation_require_tomllib(self):
        self.codex.write_text(plan.codex_block())
        with patch.dict(sys.modules, {"tomllib": None}):
            status = plan.hook_status()["codex"]
            self.assertIsNone(status["connected"])
            self.assertIn("Python 3.11+", status["error"])
            self.assertIn("tomllib", status["error"])
            for on in (True, False):
                with self.assertRaisesRegex(ValueError, "Python 3.11"):
                    plan.codex_set(on)
        self.assertEqual(self.codex.read_text(), plan.codex_block())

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
