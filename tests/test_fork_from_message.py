from __future__ import annotations

import json
import io
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import fork_from_message as module
from agent_contracts import ContractError, READ_ONLY_POLICY, fork_launch, safe_launch_flags
from runtime_registry import RegistryError, read_record, state_root, write_record

SOURCE = "019fe92d-2396-7f40-8dfe-bdb1ae3d4e27"
CHILD = "019fe92e-1111-7222-8333-444455556666"


class FakeClient:
    def __init__(self, cwd, agent="claude"):
        self.cwd, self.agent, self.calls = cwd, agent, []
        self.fail_start = False
        self.blocked = False
        self.same_id = False
        self.missing_session = False
        self.changed_source = False
        self.source_reads = 0
        self.argv = [agent, "--model", "chosen-model"]
        self.child_argv = []
        self.store = None  # saved Herdr session.json content, or None when absent
        self.shell_runs = []
        self.picker_screen = "enter fork   esc start new   ctrl+c quit"

    def screen(self, pane_id):
        self.calls.append(("pane", "read", pane_id))
        return self.picker_screen

    def sessions(self):
        if self.store is None:
            return []
        path = Path(self.cwd) / "herdr-session" / "session.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(self.store))
        return [{"session_dir": str(path.parent), "socket_path": "/socket"}]

    def pane(self, child=False):
        sid = SOURCE if not child or self.same_id else CHILD
        if not child:
            self.source_reads += 1
            if self.changed_source and self.source_reads > 1:
                sid = CHILD
        value = {"pane_id": "w:p2" if child else "w:p1", "workspace_id": "w", "tab_id": "w:t1",
                 "terminal_id": "child-terminal" if child else "source-terminal", "agent": self.agent,
                 "agent_status": "blocked" if self.blocked and child else "idle", "cwd": self.cwd,
                 "foreground_cwd": self.cwd}
        if not self.missing_session:
            value["agent_session"] = {"agent": self.agent, "kind": "id", "source": "herdr:" + self.agent, "value": sid}
        return value

    def json(self, args, timeout=15):
        self.calls.append(tuple(args))
        op = tuple(args[:2])
        if op == ("pane", "get"):
            return {"pane": self.pane(args[2] == "w:p2")}
        if op == ("pane", "process-info"):
            child = args[-1] == "w:p2"
            launched = bool(self.child_argv)
            argv = self.child_argv if child else self.argv
            if child and argv and argv[0] == "env":
                argv = argv[argv.index(self.agent):]
            proc = {"pid": 200 if child else 100, "name": self.agent, "argv": argv}
            if child and not launched:
                proc = {"pid": 2, "name": "zsh", "argv": ["zsh"]}
            return {"process_info": {"shell_pid": 2, "foreground_processes": [proc]}}
        if op == ("pane", "split"):
            return {"pane": {"pane_id": "w:p2", "tab_id": "w:t1", "workspace_id": "w"}}
        if op in (("tab", "create"), ("workspace", "create")):
            return {"root_pane": {"pane_id": "w:p2"}, "tab": {"tab_id": "w:t2"}, "workspace": {"workspace_id": "new-w"}}
        if op == ("agent", "start"):
            if self.fail_start:
                raise module.ForkError("agent_not_ready")
            self.child_argv = [self.agent, *args[args.index("--") + 1:]]
            if self.agent == "claude" and "--session-id" in self.child_argv:
                self.child_argv[self.child_argv.index("--session-id") + 1] = CHILD
            return {"type": "agent_started"}
        if op == ("pane", "run"):
            script = Path(args[-1])
            launcher = script.read_text().splitlines()[-1] if script.exists() else ""
            script.unlink(missing_ok=True)
            self.shell_runs.append(launcher)
            if self.agent in ("claude", "codex"):
                words = shlex.split(launcher)
                # The wrapper runs the native agent with the same fork arguments.
                self.child_argv = [self.agent, *words[1:]]
                if "--session-id" in self.child_argv:
                    self.child_argv[self.child_argv.index("--session-id") + 1] = CHILD
            else:
                self.child_argv = [self.agent, "--tools", "read"]
            return {}
        if op in (("pane", "rename"), ("agent", "focus"), ("agent", "send-keys")):
            return {}
        raise AssertionError(args)


class ContractTests(unittest.TestCase):
    def launch(self, agent, **options):
        return fork_launch(agent, SOURCE, options.pop("argv", [agent]), options.pop("env", {}),
                           read_only=options.pop("read_only", True), bridge=Path("/plugin/runtime_bridge.ts"),
                           omp_overlay=Path("/plugin/read-only-omp.yml"), **options)

    def test_claude_tools_hooks_mcp_and_prompt_boundary(self):
        args = self.launch("claude").argv
        self.assertEqual(args[1:4], ("--resume", SOURCE, "--fork-session"))
        self.assertEqual(args[args.index("--tools") + 1], "Read,Grep,Glob")
        self.assertIn("--strict-mcp-config", args)
        self.assertIn('{"disableAllHooks":true}', args)
        self.assertIn(" ".join(READ_ONLY_POLICY.split()), args)
        self.assertNotIn("--dangerously-skip-permissions", args)

    def test_codex_read_only_never_approval_and_all_mcp_disabled(self):
        args = self.launch("codex", mcp_servers=[("normal", "stdio"), ("http-server", "streamable_http")]).argv
        self.assertEqual(args[1:3], ("fork", SOURCE))
        self.assertIn("read-only", args)
        self.assertIn("never", args)
        self.assertIn('mcp_servers.normal={command="false",enabled=false}', args)
        self.assertIn('mcp_servers.http-server={url="http://127.0.0.1:1/disabled",enabled=false}', args)

    def test_unsupported_mcp_name_or_transport_fails_closed(self):
        for servers in ([("odd.name", "stdio")], [("normal", "unknown")]):
            with self.subTest(servers=servers), self.assertRaises(ContractError):
                self.launch("codex", mcp_servers=servers)

    def test_omp_child_disables_discovery_and_loads_only_guard(self):
        args = self.launch("omp").argv
        self.assertIn("--no-extensions", args)
        self.assertIn("/plugin/runtime_bridge.ts", args)
        self.assertIn("/plugin/read-only-omp.yml", args)
        self.assertIn("read,grep,glob", args)

    def test_secrets_and_parent_goal_and_prompts_never_copied(self):
        args = self.launch("omp", argv=["omp", "--api-key", "secret", "--goal", "old-task", "prompt", "--model=new"]).argv
        self.assertNotIn("secret", args)
        self.assertNotIn("old-task", args)
        self.assertNotIn("prompt", args)
        self.assertIn("new", args)

    def test_only_allowlisted_environment_is_relayed(self):
        launch = self.launch("omp", env={"PI_CODING_AGENT_DIR": "/agent", "PRIVATE_CAPABILITY": "secret", "TOKEN": "secret"})
        self.assertEqual(launch.environment["PI_CODING_AGENT_DIR"], "/agent")
        self.assertNotIn("TOKEN", launch.environment)
        self.assertNotIn("PRIVATE_CAPABILITY", launch.environment)

    def test_normal_fork_has_no_added_restrictions_for_any_agent(self):
        expected = {
            "claude": ("claude", "--resume", SOURCE, "--fork-session"),
            "codex": ("codex", "fork", SOURCE),
            "omp": ("omp", "--fork", SOURCE),
        }
        for agent, argv in expected.items():
            with self.subTest(agent=agent):
                launch = self.launch(agent, read_only=False, env={"HERDR_PANEL_FORK_READ_ONLY": "1"})
                self.assertEqual(launch.argv, argv)
                self.assertEqual(launch.environment["HERDR_PANEL_FORK_READ_ONLY"], "0")

    def test_missing_flag_value_is_rejected(self):
        with self.assertRaises(ContractError):
            safe_launch_flags("omp", ["omp", "--model"])

    def test_positional_separator_stops_flag_relay(self):
        self.assertEqual(safe_launch_flags("omp", ["omp", "--", "--model", "fake"]), [])

    def test_inherit_thinking_is_not_passed_as_invalid_effort(self):
        args = self.launch("omp", runtime={"thinking": "inherit"}).argv
        self.assertNotIn("--thinking", args)


class WorkflowTests(unittest.TestCase):
    def workflow(self, client, env=None, **options):
        uuid_patch = patch.object(module.uuid, "uuid4", return_value=module.uuid.UUID(CHILD))
        uuid_patch.start()
        self.addCleanup(uuid_patch.stop)
        return module.ForkWorkflow(client, {"focused_pane_id": "w:p1", "workspace_id": "w"},
                                   {"HERDR_SOCKET_PATH": "/socket", "HERDR_PLUGIN_STATE_DIR": "/state", **(env or {})}, **options)

    def test_default_panel_fork_is_right_unrestricted_and_never_inputs_parent(self):
        with tempfile.TemporaryDirectory() as cwd:
            client = FakeClient(cwd)
            result = self.workflow(client).execute()
        self.assertEqual(result.fork_session_id, CHILD)
        split = next(call for call in client.calls if call[:2] == ("pane", "split"))
        self.assertIn("right", split)
        self.assertIn("--no-focus", split)
        self.assertNotIn("--tools", client.child_argv)
        self.assertNotIn("--append-system-prompt", client.child_argv)
        self.assertIn("native permissions", result.restrictions)
        self.assertIn(("pane", "rename", "w:p2", "Panel Fork · Claude Code"), client.calls)
        self.assertFalse(any(call[:2] == ("agent", "send-keys") for call in client.calls))
        self.assertFalse(any(call[1:2] == ("close",) for call in client.calls))

    def saved_store(self, argv, source="custom:claude", agent="claude", pane_number=2, workspace="w"):
        # Herdr public pane w:p1 is public number 1; the internal key is opaque.
        return {"version": 3, "workspaces": [{"id": workspace, "public_pane_numbers": {"7": pane_number},
                "tabs": [{"panes": {"7": {"agent_resume": {"source": source, "agent": agent, "argv": argv}}}}]}]}

    def test_registered_wrapper_launcher_starts_the_fork(self):
        with tempfile.TemporaryDirectory() as cwd:
            client = FakeClient(cwd)
            client.store = self.saved_store(["claude-proxy", "--resume", SOURCE], pane_number=1)
            result = self.workflow(client).execute()
        self.assertEqual(result.fork_session_id, CHILD)
        (launcher,) = client.shell_runs
        words = shlex.split(launcher)
        self.assertEqual(words[:4], ["claude-proxy", "--resume", SOURCE, "--fork-session"])
        self.assertIn("--session-id", words)
        self.assertFalse(any(call[:2] == ("agent", "start") for call in client.calls))

    def test_registered_codex_wrapper_forks_without_a_second_profile_flag(self):
        with tempfile.TemporaryDirectory() as cwd:
            client = FakeClient(cwd, "codex")
            client.argv = ["codex", "--profile", "company-proxy", "-c", "model_catalog_json=\"/tmp/x.json\""]
            client.store = self.saved_store(["codex-proxy", "resume", SOURCE], source="custom:codex", agent="codex", pane_number=1)
            result = self.workflow(client).execute()
        self.assertEqual(result.fork_session_id, CHILD)
        (launcher,) = client.shell_runs
        self.assertEqual(shlex.split(launcher), ["codex-proxy", "fork", SOURCE])
        self.assertFalse(any(call[:2] == ("agent", "start") for call in client.calls))

    def test_codex_binding_must_use_the_codex_resume_verb(self):
        for argv in (["codex-proxy", "--resume", SOURCE], ["codex-proxy", "resume", CHILD], ["codex", "resume", SOURCE]):
            with self.subTest(argv=argv), tempfile.TemporaryDirectory() as cwd:
                client = FakeClient(cwd, "codex")
                client.store = self.saved_store(argv, source="custom:codex", agent="codex", pane_number=1)
                result = self.workflow(client).execute()
                self.assertEqual(result.fork_session_id, CHILD)
                self.assertEqual(client.shell_runs, [])
                self.assertTrue(any(call[:2] == ("agent", "start") for call in client.calls))

    def test_plain_or_unusable_bindings_keep_the_native_agent_start(self):
        cases = {
            "no store": None,
            "native agent": self.saved_store(["claude", "--resume", SOURCE], pane_number=1),
            "stale session": self.saved_store(["claude-proxy", "--resume", CHILD], pane_number=1),
            "other pane": self.saved_store(["claude-proxy", "--resume", SOURCE], pane_number=2),
            "foreign reporter": self.saved_store(["claude-proxy", "--resume", SOURCE], source="custom:pi", pane_number=1),
            "extra arguments": self.saved_store(["claude-proxy", "--resume", SOURCE, "--model", "x"], pane_number=1),
            "path launcher": self.saved_store(["/tmp/evil", "--resume", SOURCE], pane_number=1),
            "shell syntax": self.saved_store(["a;b", "--resume", SOURCE], pane_number=1),
            "unknown schema": {"version": 99},
        }
        for name, store in cases.items():
            with self.subTest(case=name), tempfile.TemporaryDirectory() as cwd:
                client = FakeClient(cwd)
                client.store = store
                result = self.workflow(client).execute()
                self.assertEqual(result.fork_session_id, CHILD)
                self.assertEqual(client.shell_runs, [])
                self.assertTrue(any(call[:2] == ("agent", "start") for call in client.calls))

    def test_unreadable_session_list_keeps_the_native_agent_start(self):
        with tempfile.TemporaryDirectory() as cwd:
            client = FakeClient(cwd)
            client.sessions = lambda: (_ for _ in ()).throw(module.ForkError("down"))
            result = self.workflow(client).execute()
        self.assertEqual(result.fork_session_id, CHILD)
        self.assertEqual(client.shell_runs, [])

    def test_read_only_requires_explicit_mode(self):
        with tempfile.TemporaryDirectory() as cwd:
            client = FakeClient(cwd)
            self.workflow(client, mode="read-only").execute()
            self.assertIn("--tools", client.child_argv)
            self.assertIn("--append-system-prompt", client.child_argv)

    def test_read_only_codex_lists_mcp_servers_from_the_source_folder(self):
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as home:
            self.codex_rollout(home, cwd)
            (Path(cwd) / ".codex").mkdir()
            (Path(cwd) / ".codex" / "config.toml").write_text('[mcp_servers.projsrv]\ncommand = "x"\n', encoding="utf-8")
            asked = []

            def codex_list(command, **kwargs):
                asked.append(kwargs)
                found = kwargs.get("cwd") or os.getcwd()
                entries = [{"name": "global", "transport": {"type": "stdio"}}]
                if (Path(found) / ".codex" / "config.toml").is_file():
                    entries.append({"name": "projsrv", "transport": {"type": "stdio"}})
                return subprocess.CompletedProcess(command, 0, stdout=json.dumps(entries))

            client = FakeClient(cwd, "codex")
            with patch.object(module.subprocess, "run", side_effect=codex_list):
                self.workflow(client, env={"CODEX_HOME": home}, mode="read-only").execute()
        self.assertEqual(asked[0]["cwd"], cwd)
        self.assertEqual(asked[0]["env"]["HERDR_SOCKET_PATH"], "/socket")
        joined = " ".join(client.child_argv)
        self.assertIn("mcp_servers.projsrv=", joined)
        self.assertIn("mcp_servers.global=", joined)

    def test_read_only_codex_refuses_an_unreadable_mcp_entry(self):
        for output in ('[{"junk": 1}]', '["x"]', '[{"name": "x", "transport": {}}]', '[{"name": "x", "transport": {"type": "stdio"}}, null]', "{}", "no"):
            with self.subTest(output=output), tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as home:
                self.codex_rollout(home, cwd)
                client = FakeClient(cwd, "codex")
                done = subprocess.CompletedProcess([], 0, stdout=output)
                with patch.object(module.subprocess, "run", return_value=done) as run:
                    with self.assertRaisesRegex(module.ForkError, "Cannot enumerate configured Codex MCP servers"):
                        self.workflow(client, env={"CODEX_HOME": home}, mode="read-only").execute()
                run.assert_called_once()
                self.assertFalse(any(c[:2] == ("pane", "split") for c in client.calls))

    def codex_rollout(self, home, folder, *, meta=None):
        path = Path(home) / "sessions" / "2026" / "12" / "22"
        path.mkdir(parents=True)
        entries = [{"type": "session_meta", "payload": {"id": SOURCE, "cwd": meta or folder}},
                   {"type": "turn_context", "payload": {"cwd": folder, "approval_policy": "never"}}]
        (path / f"rollout-2026-12-22T10-00-00-{SOURCE}.jsonl").write_text("".join(json.dumps(e) + "\n" for e in entries), encoding="utf-8")

    def read_only_codex(self, client, home, argv=None):
        client.argv = argv or ["codex", "--model", "chosen-model"]
        done = subprocess.CompletedProcess([], 0, stdout="[]")
        with patch.object(module.subprocess, "run", return_value=done) as run:
            self.workflow(client, env={"CODEX_HOME": home}, mode="read-only").execute()
        return run

    def test_read_only_codex_pins_the_folder_it_listed_servers_in(self):
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as launch:
            self.codex_rollout(home, launch)
            client = FakeClient(cwd, "codex")
            run = self.read_only_codex(client, home, ["codex", "--cd", launch, "--model", "chosen-model"])
        self.assertEqual(run.call_args.kwargs["cwd"], launch)  # --cd, not the pane's folder
        self.assertEqual(client.child_argv[-2:], ["--cd", launch])
        split = next(c for c in client.calls if c[:2] == ("pane", "split"))
        self.assertEqual(split[split.index("--cwd") + 1] if "--cwd" in split else None, launch)

    def test_read_only_codex_without_cd_passes_the_pane_folder(self):
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as home:
            self.codex_rollout(home, cwd)
            client = FakeClient(cwd, "codex")
            run = self.read_only_codex(client, home)
        self.assertEqual(run.call_args.kwargs["cwd"], cwd)
        self.assertEqual(client.child_argv[-2:], ["--cd", cwd])

    def test_read_only_codex_refuses_a_conversation_recorded_elsewhere_or_unfindable(self):
        for label in ("recorded elsewhere", "newer turn elsewhere", "no rollout", "relative cd"):
            with self.subTest(label), tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as other:
                if label == "recorded elsewhere":
                    self.codex_rollout(home, other)
                elif label == "newer turn elsewhere":
                    self.codex_rollout(home, other, meta=cwd)
                elif label == "relative cd":
                    self.codex_rollout(home, cwd)
                client = FakeClient(cwd, "codex")
                with patch.object(module.subprocess, "run", side_effect=AssertionError("no MCP query before the folder is proven")):
                    with self.assertRaisesRegex(module.ForkError, "refusing read-only mode"):
                        client.argv = ["codex", "--cd", "relative/dir"] if label == "relative cd" else ["codex"]
                        self.workflow(client, env={"CODEX_HOME": home}, mode="read-only").execute()
                self.assertFalse(any(c[:2] == ("pane", "split") for c in client.calls))

    def test_each_destination_and_no_focus(self):
        for destination in ("tab", "workspace", "pane"):
            with self.subTest(destination=destination), tempfile.TemporaryDirectory() as cwd:
                client = FakeClient(cwd)
                result = self.workflow(client, destination=destination, focus=False).execute()
                self.assertEqual(result.destination, destination)
                self.assertFalse(any(c[:2] == ("agent", "focus") for c in client.calls))

    def test_unsupported_agent_fails_before_split(self):
        with tempfile.TemporaryDirectory() as cwd:
            client = FakeClient(cwd, "unknown")
            with self.assertRaisesRegex(module.ForkError, "Supported agents"):
                self.workflow(client).execute()
        self.assertFalse(any(c[:2] == ("pane", "split") for c in client.calls))

    def test_missing_session_never_falls_back_to_new_conversation(self):
        with tempfile.TemporaryDirectory() as cwd:
            client = FakeClient(cwd)
            client.missing_session = True
            with self.assertRaisesRegex(module.ForkError, "No trusted"):
                self.workflow(client).execute()
        self.assertFalse(any(c[:2] == ("agent", "start") for c in client.calls))

    def test_plain_codex_without_session_opens_native_picker_without_selecting(self):
        with tempfile.TemporaryDirectory() as cwd:
            client = FakeClient(cwd, "codex")
            client.argv = ["codex"]
            client.missing_session = True
            result = self.workflow(client, focus=False).execute()
        self.assertEqual(result.status, "awaiting_selection")
        self.assertIsNone(result.source_session_id)
        self.assertIsNone(result.fork_session_id)
        self.assertEqual(client.child_argv, ["codex", "fork"])
        self.assertFalse(any(c[:2] in (("agent", "send-keys"), ("pane", "run"), ("agent", "focus")) for c in client.calls))
        self.assertIn(("pane", "rename", "w:p2", "Panel Fork · Codex (select session)"), client.calls)

    def test_codex_picker_accepts_compact_footer_in_split_pane(self):
        with tempfile.TemporaryDirectory() as cwd:
            client = FakeClient(cwd, "codex")
            client.argv = ["codex"]
            client.missing_session = True
            client.picker_screen = "enter fork   esc new   ctrl+c quit   tab focus"
            result = self.workflow(client).execute()
        self.assertEqual(result.status, "awaiting_selection")

    def test_missing_codex_identity_does_not_weaken_restricted_or_message_mode(self):
        for mode in ("read-only", "message"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as cwd:
                client = FakeClient(cwd, "codex")
                client.argv = ["codex"]
                client.missing_session = True
                with self.assertRaisesRegex(module.ForkError, "No trusted"):
                    self.workflow(client, mode=mode).execute()
                self.assertFalse(any(c[:2] == ("pane", "split") for c in client.calls))

    def test_unbound_codex_with_launch_options_or_registered_wrapper_is_not_replaced(self):
        for wrapper in (False, True):
            with self.subTest(wrapper=wrapper), tempfile.TemporaryDirectory() as cwd:
                client = FakeClient(cwd, "codex")
                client.missing_session = True
                if wrapper:
                    client.argv = ["codex"]
                    client.store = self.saved_store(["codex-proxy", "resume", SOURCE], source="custom:codex", agent="codex", pane_number=1)
                with self.assertRaisesRegex(module.ForkError, "requires plain codex"):
                    self.workflow(client).execute()
                self.assertFalse(any(c[:2] == ("pane", "split") for c in client.calls))

    def test_codex_picker_does_not_accept_foreign_or_malformed_reference(self):
        for reference in ({}, {"agent": "codex", "kind": "id", "source": "herdr:claude", "value": SOURCE}):
            with self.subTest(reference=reference), tempfile.TemporaryDirectory() as cwd:
                client = FakeClient(cwd, "codex")
                client.argv = ["codex"]
                original = client.pane
                client.pane = lambda child=False: original(child) | {"agent_session": reference}
                with self.assertRaisesRegex(module.ForkError, "No trusted"):
                    self.workflow(client).execute()
                self.assertFalse(any(c[:2] == ("pane", "split") for c in client.calls))

    def test_missing_identity_with_foreground_wrapper_does_not_open_bare_picker(self):
        with tempfile.TemporaryDirectory() as cwd:
            client = FakeClient(cwd, "codex")
            client.argv = ["codex"]
            client.missing_session = True
            original = client.json
            def wrapped(args, **kwargs):
                result = original(args, **kwargs)
                if args[:2] == ["pane", "process-info"]:
                    result["process_info"]["foreground_processes"].append({"pid": 99, "argv": ["bash", "codex-proxy"]})
                return result
            client.json = wrapped
            with self.assertRaisesRegex(module.ForkError, "requires plain codex"):
                self.workflow(client).execute()
        self.assertFalse(any(c[:2] == ("pane", "split") for c in client.calls))

    def test_picker_preserves_blocked_child_without_answering_approval(self):
        with tempfile.TemporaryDirectory() as cwd:
            client = FakeClient(cwd, "codex")
            client.argv = ["codex"]
            client.missing_session = client.blocked = True
            with self.assertRaisesRegex(module.ForkError, "requires login.*Destination preserved"):
                self.workflow(client).execute()
        self.assertFalse(any(c[:2] in (("agent", "send-keys"), ("pane", "close")) for c in client.calls))

    def test_codex_picker_requires_visible_picker_and_preserves_failed_destination(self):
        with tempfile.TemporaryDirectory() as cwd, patch.object(module, "START_SECONDS", 0.001), patch.object(module.time, "sleep"):
            client = FakeClient(cwd, "codex")
            client.argv = ["codex"]
            client.missing_session = True
            client.picker_screen = "Ask Codex to do anything"
            with self.assertRaisesRegex(module.ForkError, "picker could not be verified.*Destination preserved"):
                self.workflow(client).execute()
        self.assertFalse(any(c[1:2] == ("close",) for c in client.calls))

    def test_codex_picker_rejects_source_switch_before_creating_destination(self):
        with tempfile.TemporaryDirectory() as cwd:
            client = FakeClient(cwd, "codex")
            client.argv = ["codex"]
            client.missing_session = True
            original = client.pane
            def switched(child=False):
                pane = original(child)
                if client.source_reads > 1:
                    pane["agent_session"] = {"agent": "codex", "kind": "id", "source": "herdr:codex", "value": CHILD}
                return pane
            client.pane = switched
            with self.assertRaisesRegex(module.ForkError, "Source changed"):
                self.workflow(client).execute()
        self.assertFalse(any(c[:2] == ("pane", "split") for c in client.calls))

    def test_in_process_source_switch_is_rejected(self):
        with tempfile.TemporaryDirectory() as cwd:
            client = FakeClient(cwd)
            client.changed_source = True
            with self.assertRaisesRegex(module.ForkError, "switched"):
                self.workflow(client).execute()
        self.assertFalse(any(c[:2] == ("pane", "split") for c in client.calls))

    def test_start_not_ready_is_failure_and_destination_is_preserved(self):
        with tempfile.TemporaryDirectory() as cwd:
            client = FakeClient(cwd)
            client.fail_start = True
            with self.assertRaisesRegex(module.ForkError, "Destination preserved: w:p2"):
                self.workflow(client).execute()
        self.assertFalse(any(c[1:2] == ("close",) for c in client.calls))

    def test_same_parent_identity_is_rejected(self):
        with tempfile.TemporaryDirectory() as cwd:
            client = FakeClient(cwd)
            client.same_id = True
            with self.assertRaisesRegex(module.ForkError, "parent session ID"):
                self.workflow(client).execute()

    def test_blocked_child_preserves_approval_and_never_answers_it(self):
        with tempfile.TemporaryDirectory() as cwd:
            client = FakeClient(cwd)
            client.blocked = True
            with self.assertRaisesRegex(module.ForkError, "requires login"):
                self.workflow(client).execute()
        self.assertFalse(any(c[:2] == ("agent", "send-keys") for c in client.calls))

    def test_message_picker_runs_only_in_child(self):
        with tempfile.TemporaryDirectory() as cwd, patch.object(module.time, "sleep"):
            client = FakeClient(cwd)
            self.workflow(client, mode="message").execute()
        calls = [c for c in client.calls if c[:2] == ("agent", "send-keys")]
        self.assertEqual(calls, [("agent", "send-keys", "w:p2", "esc"), ("agent", "send-keys", "w:p2", "esc")])

    def test_omp_requires_fresh_owner_registration_before_creating_pane(self):
        with tempfile.TemporaryDirectory() as cwd, patch.object(module, "read_record", side_effect=RegistryError("expired")):
            client = FakeClient(cwd, "omp")
            with self.assertRaisesRegex(module.ForkError, "expired"):
                self.workflow(client).execute()
        self.assertFalse(any(c[:2] == ("pane", "split") for c in client.calls))

    def test_omp_uses_shell_launch_not_unsupported_agent_start(self):
        with tempfile.TemporaryDirectory() as cwd:
            client = FakeClient(cwd, "omp")
            records = [dict(session_id=SOURCE, bridge_version=1, environment={"XDG_CACHE_HOME": "/owner-cache"}), dict(session_id=SOURCE), dict(session_id=CHILD, read_only_ready=True), dict(session_id=SOURCE)]
            with patch.object(module, "read_record", side_effect=records), patch.object(module.ForkWorkflow, "_start_shell", autospec=True) as start:
                def launch(workflow, pane, argv):
                    client.child_argv = list(argv)
                start.side_effect = launch
                workflow = self.workflow(client)
                workflow.env = {**workflow.env, "PI_CODING_AGENT_DIR": "/wrong-caller-root", "XDG_CACHE_HOME": "/wrong-cache"}
                result = workflow.execute()
            self.assertEqual(result.fork_session_id, CHILD)
            self.assertIn("-u", client.child_argv)
            self.assertIn("PI_CODING_AGENT_DIR", client.child_argv)
            self.assertIn("XDG_CACHE_HOME=/owner-cache", client.child_argv)
            self.assertFalse(any("wrong" in argument for argument in client.child_argv))
            self.assertFalse(any(c[:2] == ("agent", "start") for c in client.calls))


class RegistrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.client = FakeClient(self.tmp.name, "omp")
        self.env = {"HERDR_PANE_ID": "w:p1", "HERDR_SOCKET_PATH": "/fixture/socket",
                    "HERDR_PANEL_FORK_STATE_DIR": self.tmp.name,
                    "PRIVATE_INHERITED_OWNER": '{"pid":99999,"paneId":"old:pane"}'}
        self.payload = {"pid": 100, "agent": "omp", "session_id": SOURCE, "cwd": self.tmp.name}
        self.parents = patch.object(module.os, "getppid", return_value=100)
        self.start = patch.object(module, "process_start", return_value="fixture-start")
        self.write = patch.object(module, "write_record", return_value=Path(self.tmp.name) / "owner.json")
        self.ancestry = patch.object(module, "registration_ancestor", return_value=None)
        for item in (self.parents, self.start, self.write, self.ancestry):
            item.start()
            self.addCleanup(item.stop)

    def register(self):
        return module.register(self.client, self.env, self.payload)

    def process_list(self, processes):
        original = self.client.json
        return patch.object(self.client, "json", side_effect=lambda args, **kw:
                            {"process_info": {"foreground_processes": processes}}
                            if args[:2] == ["pane", "process-info"] else original(args, **kw))

    def test_zero_candidates_returns_readiness_without_writing(self):
        with self.process_list([]), patch.object(module, "write_record") as write:
            self.assertEqual(self.register()["status"], "not_ready")
            write.assert_not_called()

    def test_native_label_not_ready_does_not_claim_a_visible_process(self):
        original = self.client.pane
        with patch.object(self.client, "pane", side_effect=lambda child=False: original(child) | {"agent": None}), patch.object(module, "write_record") as write:
            receipt = self.register()
        self.assertEqual(receipt["status"], "not_ready")
        self.assertEqual(receipt["reason"], "pane_owner_not_visible")
        self.assertEqual(receipt["diagnostics"]["candidate_pids"], [100])
        write.assert_not_called()

    def test_claimed_agent_with_missing_arguments_is_not_startup_readiness(self):
        with self.process_list([{"pid": 100, "name": "omp", "argv": []}]), patch.object(module, "write_record") as write:
            with self.assertRaisesRegex(ContractError, "unverifiable"):
                self.register()
            write.assert_not_called()

    def test_duplicate_and_foreign_candidates_remain_hard_failures(self):
        for processes in ([{"pid": 100, "argv": ["omp"]}, {"pid": 200, "argv": ["omp"]}],
                          [{"pid": 100, "argv": ["codex"]}]):
            with self.subTest(processes=processes), self.process_list(processes), patch.object(module, "write_record") as write:
                with self.assertRaises(ContractError) as caught:
                    self.register()
                self.assertIn("candidate_count", str(caught.exception))
                self.assertNotIn("argv", str(caught.exception))
                write.assert_not_called()

    def test_proven_nested_non_owner_is_ignored_without_writing(self):
        self.payload["pid"] = 200
        with patch.object(module.os, "getppid", return_value=200), patch.object(module, "registration_ancestor", return_value=100), patch.object(module, "write_record") as write:
            self.assertEqual(self.register()["status"], "ignored")
            write.assert_not_called()

    def test_nested_ancestor_outside_foreground_group_cannot_publish(self):
        with patch.object(module, "registration_ancestor", return_value=50), patch.object(module, "write_record") as write:
            self.assertEqual(self.register()["status"], "ignored")
            write.assert_not_called()

    def test_nested_runtime_is_ignored_even_when_parent_and_child_are_both_listed(self):
        self.payload["pid"] = 200
        processes = [{"pid": 100, "argv": ["omp"]}, {"pid": 200, "argv": ["omp"]}]
        with self.process_list(processes), patch.object(module.os, "getppid", return_value=200), patch.object(module, "registration_ancestor", return_value=100), patch.object(module, "write_record") as write:
            self.assertEqual(self.register()["status"], "ignored")
            write.assert_not_called()

    def test_foreign_pane_metadata_is_not_readiness(self):
        original = self.client.pane
        with patch.object(self.client, "pane", side_effect=lambda child=False: original(child) | {"agent": "codex"}), patch.object(module, "write_record") as write:
            with self.assertRaisesRegex(module.ForkError, "does not match"):
                self.register()
            write.assert_not_called()

    def test_changed_terminal_before_publication_blocks_write(self):
        original = self.client.pane
        reads = 0

        def changed(child=False):
            nonlocal reads
            reads += 1
            return original(child) | {"terminal_id": "original" if reads == 1 else "changed"}

        with patch.object(self.client, "pane", side_effect=changed), patch.object(module, "write_record") as write:
            with self.assertRaisesRegex(module.ForkError, "changed before"):
                self.register()
            write.assert_not_called()

    def test_stale_inherited_marker_does_not_block_real_foreground_owner(self):
        self.assertEqual(self.register()["status"], "registered")

    def test_unrelated_pid_and_forged_parent_cannot_register(self):
        self.payload["pid"] = 200
        with patch.object(module.os, "getppid", return_value=200), patch.object(module, "write_record") as write:
            with self.assertRaises(module.ForkError):
                self.register()
            write.assert_not_called()
        with patch.object(module.os, "getppid", return_value=300), patch.object(module, "write_record") as write:
            with self.assertRaises(module.ForkError):
                self.register()
            write.assert_not_called()


class AncestryTests(unittest.TestCase):
    def test_outer_coding_agent_is_identified_without_trusting_environment(self):
        for parent_command, expected in (("omp --resume /fixture.jsonl", 50), ("omp user's prompt", 50), ("zsh", None)):
            rows = {100: "50 omp", 50: "2 " + parent_command}
            with self.subTest(parent=parent_command), patch.object(module.subprocess, "run", side_effect=lambda argv, **kwargs: type("Result", (), {"stdout": rows[int(argv[2])]})()):
                self.assertEqual(module.registration_ancestor(100, 2), expected)

    def test_unrelated_or_cyclic_ancestry_is_rejected(self):
        for rows in ({100: "1 omp"}, {100: "50 omp", 50: "100 zsh"}):
            with self.subTest(rows=rows), patch.object(module.subprocess, "run", side_effect=lambda argv, **kwargs: type("Result", (), {"stdout": rows[int(argv[2])]})()):
                with self.assertRaisesRegex(module.ForkError, "does not reach"):
                    module.registration_ancestor(100, 2)


class EntrypointTests(unittest.TestCase):
    def test_manifest_primary_actions_use_the_normal_cli_default(self):
        manifest = (Path(__file__).resolve().parents[1] / "herdr-plugin.toml").read_text()
        self.assertIn('id = "seungwonme.panel-fork"', manifest)
        self.assertIn('name = "Panel Fork"', manifest)
        blocks = manifest.split("[[actions]]")[1:]
        for block in blocks:
            action_id = re.search(r'^id = "([^"]+)"', block, re.MULTILINE).group(1)
            command = json.loads(re.search(r'^command = (.+)$', block, re.MULTILINE).group(1))
            with self.subTest(action=action_id), patch.dict(os.environ, {"HERDR_ENV": "1", "HERDR_PLUGIN_CONTEXT_JSON": "{}"}), patch.object(module, "ForkWorkflow") as workflow, patch.object(module, "asdict", return_value={}), patch("sys.stdout", new_callable=io.StringIO):
                self.assertEqual(module.main(command[2:]), 0)
                mode = workflow.call_args.args[4]
                self.assertEqual(mode, "read-only" if action_id == "read-only" else "message" if action_id == "from-message" else "fork")


class RegistryTests(unittest.TestCase):
    def test_runtime_and_plugin_state_use_herdr_state_root_not_config_root(self):
        with patch("runtime_registry.Path.home", return_value=Path("/home/test")):
            self.assertEqual(state_root({}), Path("/home/test/.local/state/herdr/plugins/seungwonme.panel-fork"))
            expected = Path("/state/herdr/plugins/seungwonme.panel-fork")
            self.assertEqual(state_root({"XDG_STATE_HOME": "/state", "XDG_CONFIG_HOME": "/wrong"}), expected)
            self.assertEqual(state_root({"HERDR_PLUGIN_STATE_DIR": str(expected)}), expected)

    def test_exact_binding_and_private_permissions(self):
        with tempfile.TemporaryDirectory() as cwd:
            root = Path(cwd)
            pane = {"pane_id": "w:p1", "terminal_id": "t", "agent": "omp", "cwd": cwd}
            data = {**pane, "pid": os.getpid(), "process_start": "start", "session_id": SOURCE}
            path = write_record(root, "/socket", data)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with patch("runtime_registry.process_start", return_value="start"):
                result = read_record(root, "/socket", pane, os.getpid())
                self.assertEqual(result["session_id"], SOURCE)
                with self.assertRaises(RegistryError):
                    read_record(root, "/socket", {**pane, "terminal_id": "other"}, os.getpid())
                with patch("runtime_registry.time.time", return_value=result["updated_at"] + 100):
                    with self.assertRaisesRegex(RegistryError, "expired"):
                        read_record(root, "/socket", pane, os.getpid())

    def test_symlink_record_is_rejected(self):
        with tempfile.TemporaryDirectory() as cwd:
            root = Path(cwd)
            pane = {"pane_id": "w:p1", "terminal_id": "t", "agent": "omp", "cwd": cwd}
            data = {**pane, "pid": os.getpid(), "process_start": "start", "session_id": SOURCE}
            path = write_record(root, "/socket", data)
            target = root / "foreign"
            path.rename(target)
            path.symlink_to(target)
            with self.assertRaises(RegistryError):
                read_record(root, "/socket", pane, os.getpid())

    def test_canonical_uuid_rejects_shell_input(self):
        with self.assertRaises(module.ForkError):
            module.native_id("$(touch /tmp/not-allowed)")


if __name__ == "__main__":
    unittest.main()
