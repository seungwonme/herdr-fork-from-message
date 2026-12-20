from __future__ import annotations

import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import herdr_app_fork as module

SOURCE = "11111111-2222-4333-8444-555555555555"
STALE = "99999999-8888-4777-8666-555555555555"
OTHER = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
SUBAGENT = "01a00000-0000-7000-8000-000000000001"
THREAD = "01a00000-0000-7000-8000-00000000a001"
THREAD_2 = "01a00000-0000-7000-8000-00000000a002"
SEGMENT = "01a00000-0000-7000-8000-00000000b001"
STARTED = "Sun Dec 20 16:59:54 2026"
PID = 4242


def terminal(argv, *, address="t9", state="idle", app="claude-code", cwd="/", pid=PID, **extra):
    return {"address": address, "state": "live", "argv": ["/bin/zsh", "-l"],
            "foreground": {"argv": argv, "cwd": cwd, "name": Path(argv[0]).name, "pid": pid},
            "status": {"app": app, "state": state}, **extra}


class ClaudeFixture:
    def __init__(self, test: unittest.TestCase, **record):
        self.root = tempfile.TemporaryDirectory()
        test.addCleanup(self.root.cleanup)
        base = Path(self.root.name)
        self.config = base / "claude"
        self.cwd = base / "work space" / "it's here"
        self.cwd.mkdir(parents=True)
        (self.config / "sessions").mkdir(parents=True)
        self.record = {"pid": PID, "sessionId": SOURCE, "cwd": str(self.cwd), "procStart": STARTED,
                       "kind": "interactive", "status": "idle", **record}
        self.write()
        self.transcript = self.config / "projects" / module.claude_project_dir(str(self.cwd)) / f"{SOURCE}.jsonl"
        self.transcript.parent.mkdir(parents=True)
        self.transcript.write_text("{}\n", encoding="utf-8")
        self.env = {"CLAUDE_CONFIG_DIR": str(self.config)}

    def write(self):
        (self.config / "sessions" / f"{PID}.json").write_text(json.dumps(self.record), encoding="utf-8")

    def plan(self, argv=None, **options):
        argv = argv or ["claude", "--allow-dangerously-skip-permissions", "--permission-mode", "bypassPermissions",
                        "--model", "opus", "--resume", STALE]
        state = options.pop("state", "idle")
        return module.plan_fork(terminal(argv, state=state, cwd=str(self.cwd)), self.env, start_time=lambda pid: STARTED)


class ClaudePlanTests(unittest.TestCase):
    def test_forks_the_live_session_from_its_own_file_in_its_own_folder(self):
        fixture = ClaudeFixture(self)
        plan = fixture.plan()
        self.assertEqual(plan.status, "ready", plan.reason)
        self.assertEqual(plan.agent, "claude")
        self.assertEqual(plan.source_session_id, SOURCE)
        self.assertEqual(plan.cwd, str(fixture.cwd))
        self.assertEqual(plan.command[:4], ["claude", "--resume", SOURCE, "--fork-session"])
        self.assertNotIn(STALE, plan.command)
        self.assertEqual(plan.command[-2], "--session-id")
        self.assertNotIn(plan.child_session_id, (SOURCE, STALE))
        self.assertEqual(plan.command[-1], plan.child_session_id)
        self.assertEqual(plan.argv[:5], ["/bin/sh", "-c", 'cd "$0" && exec "$@"', str(fixture.cwd), "claude"])
        self.assertEqual(plan.source, {"terminal": "t9", "pid": PID, "state": "idle",
                                       "argv": ["claude", "--allow-dangerously-skip-permissions", "--permission-mode",
                                                "bypassPermissions", "--model", "opus", "--resume", STALE]})

    def test_a_bypass_source_forks_into_a_bypass_child(self):
        plan = ClaudeFixture(self).plan()
        self.assertEqual(plan.command, ["claude", "--resume", SOURCE, "--fork-session", "--model", "opus",
                                        "--permission-mode", "bypassPermissions", "--allow-dangerously-skip-permissions",
                                        "--session-id", plan.child_session_id])
        self.assertIn("--permission-mode bypassPermissions", plan.note)

    def test_a_source_without_permission_options_forks_without_them(self):
        plan = ClaudeFixture(self).plan(argv=["claude", "--model", "opus", "--resume", STALE])
        self.assertEqual(plan.command[:6], ["claude", "--resume", SOURCE, "--fork-session", "--model", "opus"])
        for name in ("--permission-mode", "--allow-dangerously-skip-permissions"):
            self.assertNotIn(name, plan.command)
        self.assertIn("no permission options", plan.note)

    def test_only_listed_options_are_copied(self):
        plan = ClaudeFixture(self).plan(argv=[
            "claude", "--permission-mode=acceptEdits", "--dangerously-skip-permissions", "--add-dir", "/elsewhere",
            "--settings", "{}", "--mcp-config", "x.json", "--allowedTools", "Bash", "--session-id", OTHER,
            "--continue", "--resume", STALE, "--system-prompt", "secret prompt", "do the thing"])
        self.assertEqual(plan.command[4:-2], ["--permission-mode", "acceptEdits"])
        for dropped in ("--dangerously-skip-permissions", "/elsewhere", "--settings", "x.json", "Bash", OTHER, STALE,
                        "secret prompt", "do the thing", "--continue"):
            self.assertNotIn(dropped, plan.command)

    def test_option_values_are_never_read_as_flags(self):
        plan = ClaudeFixture(self).plan(argv=["claude", "--append-system-prompt", "--permission-mode bypassPermissions",
                                              "--model", "opus", "--", "--permission-mode", "bypassPermissions"])
        self.assertNotIn("--permission-mode", plan.command)
        self.assertNotIn("bypassPermissions", plan.command)

    def test_a_repeated_option_keeps_the_last_value_once(self):
        plan = ClaudeFixture(self).plan(argv=["claude", "--permission-mode", "plan", "--permission-mode=auto"])
        self.assertEqual(plan.command.count("--permission-mode"), 1)
        self.assertEqual(plan.command[plan.command.index("--permission-mode") + 1], "auto")

    def test_missing_or_malformed_permission_values_are_refused_before_any_pane(self):
        for argv in (["claude", "--permission-mode"], ["claude", "--permission-mode", "--model", "opus"],
                     ["claude", "--permission-mode="], ["claude", "--permission-mode", "plan; rm"],
                     ["claude", "--permission-mode", "bypass Permissions"], ["claude", "--permission-mode", "-x"]):
            with self.subTest(argv=argv):
                plan = ClaudeFixture(self).plan(argv=argv)
                self.assertEqual(plan.status, "refused")
                self.assertEqual(plan.argv, [])
                self.assertIn("--permission-mode", plan.reason)

    def test_read_only_forks_never_inherit_permission_options(self):
        for agent, argv in (("claude", ["claude", "--permission-mode", "bypassPermissions", "--allow-dangerously-skip-permissions"]),
                            ("codex", ["codex", "-s", "danger-full-access", "-a", "never", "--dangerously-bypass-approvals-and-sandbox"])):
            with self.subTest(agent=agent):
                self.assertEqual(module.permission_flags(agent, argv, read_only=True), [])
                self.assertNotEqual(module.permission_flags(agent, argv), [])

    def test_agents_without_an_allowlist_copy_nothing(self):
        self.assertEqual(module.permission_flags("cursor", ["cursor-agent", "--permission-mode", "plan"]), [])

    def test_only_the_model_and_effort_are_relayed_besides_permissions(self):
        plan = ClaudeFixture(self).plan(argv=["claude", "--model", "opus", "--effort", "high", "--name", "x"])
        self.assertEqual(plan.command[4:-2], ["--model", "opus", "--effort", "high"])

    def test_a_done_source_may_fork(self):
        self.assertEqual(ClaudeFixture(self).plan(state="done").status, "ready")

    def test_refuses_unless_the_source_is_idle(self):
        for state in ("working", "blocked", "error", None):
            with self.subTest(state=state):
                plan = ClaudeFixture(self).plan(state=state)
                self.assertEqual(plan.status, "refused")
                self.assertEqual(plan.argv, [])
                self.assertIn("idle", plan.reason)

    def test_refuses_when_the_session_file_says_busy_or_waiting(self):
        for status in ("busy", "waiting"):
            with self.subTest(status=status):
                self.assertIn("not idle", ClaudeFixture(self, status=status).plan().reason)

    def test_refuses_stale_or_foreign_session_files(self):
        cases = {"stale": dict(procStart="Mon Jan  1 00:00:00 2001"), "other pid": dict(pid=PID + 1),
                 "headless": dict(kind="sdk"), "bad id": dict(sessionId="not-a-uuid"),
                 "missing folder": dict(cwd="/nonexistent/folder")}
        for name, record in cases.items():
            with self.subTest(name):
                plan = ClaudeFixture(self, **record).plan()
                self.assertEqual(plan.status, "refused")
                self.assertEqual(plan.argv, [])

    def test_day_padding_in_the_start_time_is_not_a_difference(self):
        for recorded, shown in (("Sun  Dec  20 16:59:54  2026", STARTED), ("Sun Dec 06 01:02:03 2026", "Sun Dec 6 01:02:03 2026"),
                                ("Sun Dec  6 01:02:03 2026", "Sun Dec 06 01:02:03 2026")):
            with self.subTest(recorded=recorded):
                fixture = ClaudeFixture(self, procStart=recorded)
                plan = module.plan_fork(terminal(["claude"], cwd=str(fixture.cwd)), fixture.env, start_time=lambda pid: shown)
                self.assertEqual(plan.status, "ready", plan.reason)

    def test_unparseable_start_times_are_stale(self):
        fixture = ClaudeFixture(self, procStart="yesterday")
        plan = module.plan_fork(terminal(["claude"], cwd=str(fixture.cwd)), fixture.env, start_time=lambda pid: STARTED)
        self.assertIn("stale", plan.reason)

    def test_refuses_without_a_session_file_or_transcript(self):
        fixture = ClaudeFixture(self)
        fixture.transcript.unlink()
        self.assertIn("no saved messages", fixture.plan().reason)
        (fixture.config / "sessions" / f"{PID}.json").unlink()
        self.assertIn("No live Claude session file", fixture.plan().reason)

    def test_refuses_when_the_session_changes_while_planning(self):
        fixture = ClaudeFixture(self)
        reads = []

        def start_time(pid):
            # The first read of the session file is done; the person runs /clear before the second.
            reads.append(pid)
            if len(reads) == 1:
                fixture.record["sessionId"] = OTHER
                fixture.write()
            return STARTED

        plan = module.plan_fork(terminal(["claude"], cwd=str(fixture.cwd)), fixture.env, start_time=start_time)
        self.assertEqual(plan.status, "refused")
        self.assertIn("changed while planning", plan.reason)

    def test_project_folder_name_matches_claude(self):
        self.assertEqual(module.claude_project_dir("/home/a.b/c d/e"), "-home-a-b-c-d-e")


def codex_files(test: unittest.TestCase, *threads, subagents=(), home=None, lock_only=()):
    root = tempfile.TemporaryDirectory()
    test.addCleanup(root.cleanup)
    base = Path(home or root.name)
    paths = []
    (base / "thread-writer-locks").mkdir(parents=True, exist_ok=True)
    for thread in (*threads, *subagents, *lock_only):
        paths.append(str(base / "thread-writer-locks" / f"{thread}.lock"))
    for thread in (*threads, *subagents):
        folder = base / "sessions" / "2026" / "12" / "21"
        folder.mkdir(parents=True, exist_ok=True)
        rollout = folder / f"rollout-2026-12-21T02-01-11-{thread}_{SEGMENT}.jsonl"
        source = "subagent" if thread in subagents else "user"
        rollout.write_text(json.dumps({"type": "session_meta", "payload": {"id": thread, "thread_source": source}}) + "\n",
                           encoding="utf-8")
        paths.append(str(rollout))
    return str(base), paths


class CodexPlanTests(unittest.TestCase):
    def plan(self, paths, home, argv=None, state="idle", env=None, list_paths=None):
        cwd = tempfile.mkdtemp()
        self.addCleanup(lambda: Path(cwd).rmdir())
        argv = argv or ["codex", "--no-daemon", "resume", STALE]
        return module.plan_fork(terminal(argv, state=state, app="codex", cwd=cwd), env or {"CODEX_HOME": home},
                                list_paths=list_paths or (lambda pid: paths))

    def test_forks_the_one_held_thread_not_the_launch_argument(self):
        home, paths = codex_files(self, THREAD)
        plan = self.plan(paths, home)
        self.assertEqual(plan.status, "ready", plan.reason)
        self.assertEqual(plan.command, ["codex", "--no-daemon", "fork", THREAD])
        self.assertEqual(plan.source_session_id, THREAD)
        self.assertNotIn(STALE, plan.command)
        self.assertEqual(plan.argv[:3], ["/bin/sh", "-c", 'cd "$0" && exec "$@"'])
        self.assertEqual(plan.argv[4:], plan.command)

    def test_keeps_model_profile_and_permissions_and_ignores_the_prompt(self):
        home, paths = codex_files(self, THREAD)
        plan = self.plan(paths, home, argv=["codex", "--no-daemon", "--profile", "work", "-m", "gpt-x", "-c", "x=1",
                                            "-s", "danger-full-access", "--ask-for-approval=never",
                                            "--dangerously-bypass-approvals-and-sandbox", "--add-dir", "/elsewhere",
                                            "write the thing"])
        self.assertEqual(plan.command, ["codex", "--no-daemon", "fork", THREAD, "--profile", "work", "-m", "gpt-x",
                                        "--sandbox", "danger-full-access", "--ask-for-approval", "never",
                                        "--dangerously-bypass-approvals-and-sandbox"])

    def test_a_codex_source_without_permission_options_forks_without_them(self):
        home, paths = codex_files(self, THREAD)
        plan = self.plan(paths, home, argv=["codex", "--no-daemon", "resume", STALE])
        self.assertEqual(plan.command, ["codex", "--no-daemon", "fork", THREAD])

    def test_malformed_codex_permission_values_are_refused(self):
        home, paths = codex_files(self, THREAD)
        for argv in (["codex", "--no-daemon", "--sandbox"], ["codex", "--no-daemon", "-a", "--model", "x"],
                     ["codex", "--no-daemon", "--sandbox=", "x"], ["codex", "--no-daemon", "-s", "read only"]):
            with self.subTest(argv=argv):
                plan = self.plan(paths, home, argv=argv)
                self.assertEqual(plan.status, "refused")
                self.assertEqual(plan.argv, [])

    def test_sub_agent_threads_are_not_candidates(self):
        home, paths = codex_files(self, THREAD, subagents=(SUBAGENT,))
        plan = self.plan(paths, home)
        self.assertEqual(plan.status, "ready", plan.reason)
        self.assertEqual(plan.source_session_id, THREAD)

    def test_two_root_threads_are_ambiguous_and_never_guessed(self):
        home, paths = codex_files(self, THREAD, THREAD_2)
        plan = self.plan(paths, home)
        self.assertEqual(plan.status, "refused")
        self.assertIn("several conversations", plan.reason)
        self.assertEqual(plan.argv, [])

    def test_a_fresh_thread_after_new_makes_the_old_one_ambiguous(self):
        home, paths = codex_files(self, THREAD, lock_only=(THREAD_2,))
        self.assertIn("several conversations", self.plan(paths, home).reason)

    def test_a_thread_without_messages_has_nothing_to_fork(self):
        home, paths = codex_files(self, lock_only=(THREAD,))
        self.assertIn("no saved messages", self.plan(paths, home).reason)

    def test_a_different_codex_home_is_refused(self):
        home, paths = codex_files(self, THREAD)
        plan = self.plan(paths, home, env={"CODEX_HOME": "/somewhere/else"})
        self.assertEqual(plan.status, "refused")
        self.assertIn("CODEX_HOME", plan.reason)

    def test_unreadable_or_mismatched_rollout_headers_refuse(self):
        home, paths = codex_files(self, THREAD)
        rollout = next(Path(path) for path in paths if path.endswith(".jsonl"))
        rollout.write_text(json.dumps({"type": "session_meta", "payload": {"id": THREAD_2}}) + "\n", encoding="utf-8")
        self.assertIn("does not match", self.plan(paths, home).reason)
        rollout.write_text("not json\n", encoding="utf-8")
        self.assertEqual(self.plan(paths, home).status, "refused")
        rollout.unlink()
        self.assertIn("cannot be read", self.plan(paths, home).reason)
        without_rollout = [path for path in paths if not path.endswith(".jsonl")]
        self.assertIn("no saved messages", self.plan(without_rollout, home).reason)

    def test_plain_codex_without_a_held_thread_opens_the_native_picker(self):
        for argv in (["codex"], ["codex", "--no-daemon"]):
            with self.subTest(argv=argv):
                plan = self.plan([], "/unused", argv=argv)
                self.assertEqual(plan.status, "awaiting_selection")
                self.assertEqual(plan.command, ["codex", "--no-daemon", "fork"])
                self.assertIsNone(plan.source_session_id)

    def test_codex_with_launch_arguments_and_no_held_thread_is_refused(self):
        for argv in (["codex", "--no-daemon", "resume", STALE], ["codex", "--model", "x"], ["codex", "a prompt"]):
            with self.subTest(argv=argv):
                plan = self.plan([], "/unused", argv=argv)
                self.assertEqual(plan.status, "refused")
                self.assertEqual(plan.argv, [])

    def test_ambiguity_with_a_plain_codex_opens_the_picker_not_a_guess(self):
        home, paths = codex_files(self, THREAD, THREAD_2)
        self.assertEqual(self.plan(paths, home, argv=["codex", "--no-daemon"]).status, "awaiting_selection")

    def test_refuses_unless_idle(self):
        home, paths = codex_files(self, THREAD)
        for state in ("working", "blocked", None):
            with self.subTest(state=state):
                self.assertEqual(self.plan(paths, home, state=state).status, "refused")

    def test_refuses_when_the_held_thread_changes_while_planning(self):
        home, first = codex_files(self, THREAD)
        _, second = codex_files(self, THREAD_2, home=home)
        calls = []

        def list_paths(pid):
            calls.append(pid)
            return first if len(calls) == 1 else second

        plan = self.plan(first, home, list_paths=list_paths)
        self.assertEqual(plan.status, "refused")


class RefusalTests(unittest.TestCase):
    def plan(self, raw):
        return module.plan_fork(raw, {}, start_time=lambda pid: STARTED, list_paths=lambda pid: [])

    def test_remote_and_stopped_terminals_are_refused(self):
        self.assertIn("this computer", self.plan(terminal(["claude"], address="box/t7")).reason)
        self.assertIn("not running", self.plan({**terminal(["claude"]), "state": "finished"}).reason)

    def test_malformed_terminal_descriptions_are_refused_without_raising(self):
        broken = [None, [], {}, {"address": "t1", "state": "live"}, {"address": "t1", "state": "live", "foreground": {"pid": 5}},
                  {**terminal(["claude"]), "foreground": {"pid": 1, "argv": ["claude"]}},
                  {**terminal(["claude"]), "foreground": {"pid": PID, "argv": [1]}}]
        for raw in broken:
            with self.subTest(raw=raw):
                plan = self.plan(raw)
                self.assertEqual(plan.status, "refused")
                self.assertEqual(plan.argv, [])

    def test_a_plain_shell_is_not_an_agent(self):
        plan = self.plan(terminal(["/bin/zsh", "-l"], app=None))
        self.assertEqual(plan.status, "refused")
        self.assertIn("not running Claude Code or Codex", plan.reason)

    def test_other_harnesses_are_refused_before_any_pane(self):
        for argv in (["cursor-agent"], ["grok"], ["omp"], ["pi"], ["opencode"], ["copilot"]):
            with self.subTest(argv=argv):
                plan = self.plan(terminal(argv, app=None))
                self.assertEqual(plan.status, "refused")
                self.assertEqual(plan.argv, [])
                self.assertIn("cannot be forked from the Herdr app", plan.reason)
        for argv in (["agy"], ["hermes"]):
            with self.subTest(argv=argv):
                self.assertIn("unavailable", self.plan(terminal(argv, app=None)).reason)

    def test_reported_agent_must_match_the_process(self):
        plan = self.plan(terminal(["codex"], app="claude-code"))
        self.assertEqual(plan.status, "refused")


class LaunchTests(unittest.TestCase):
    def test_the_wrapper_starts_in_the_folder_and_keeps_arguments_literal(self):
        with tempfile.TemporaryDirectory() as base:
            folder = Path(base) / 'odd "name" $HOME `x`'
            folder.mkdir()
            argv = module.launch_in(str(folder), ["/bin/sh", "-c", 'printf "%s|%s" "$PWD" "$1"', "sh", "a b;$(echo no)"])
            out = subprocess.run(argv, capture_output=True, text=True, check=True, cwd="/").stdout
            shown, _, argument = out.partition("|")
            self.assertEqual(os.path.realpath(shown), os.path.realpath(folder))
            self.assertEqual(argument, "a b;$(echo no)")

    def test_a_missing_folder_fails_instead_of_running_elsewhere(self):
        result = subprocess.run(module.launch_in("/nonexistent/folder", ["/usr/bin/true"]), capture_output=True, cwd="/")
        self.assertNotEqual(result.returncode, 0)


class CommandLineTests(unittest.TestCase):
    def run_main(self, *argv):
        out = io.StringIO()
        with redirect_stdout(out):
            code = module.main(list(argv))
        return code, json.loads(out.getvalue())

    def test_plan_prints_one_json_object_for_a_refusal(self):
        code, plan = self.run_main("plan", "--snapshot-json", json.dumps(terminal(["/bin/zsh"], app=None)))
        self.assertEqual(code, 0)
        self.assertEqual(plan["status"], "refused")
        self.assertEqual(plan["argv"], [])

    def test_unparseable_input_is_a_refusal_not_a_crash(self):
        code, plan = self.run_main("plan", "--snapshot-json", "{nope")
        self.assertEqual(code, 0)
        self.assertEqual(plan["status"], "refused")


if __name__ == "__main__":
    unittest.main()
