from __future__ import annotations

import io
import json
import os
import shutil
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import herdr_app_fork as module

SOURCE = "11111111-2222-4333-8444-555555555555"
STALE = "99999999-8888-4777-8666-555555555555"
OTHER = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
SUBAGENT = "01a00000-0000-7000-8000-000000000001"
THREAD = "01a00000-0000-7000-8000-00000000a001"
THREAD_2 = "01a00000-0000-7000-8000-00000000a002"
SEGMENT = "01a00000-0000-7000-8000-00000000b001"
STARTED = "Sun Dec 20 16:59:54 2026"  # the process start, as `ps` prints it (UTC)
BEFORE = "2026-12-20T16:59:20.000Z"  # written by an earlier process
AFTER = "2026-12-20T17:00:30.250Z"  # written by this process
PID = 4242


def terminal(argv, *, address="t9", state="idle", app="claude-code", cwd="/", pid=PID, **extra):
    return {"address": address, "state": "live", "argv": ["/bin/zsh", "-l"],
            "foreground": {"argv": argv, "cwd": cwd, "name": Path(argv[0]).name, "pid": pid},
            "status": {"app": app, "state": state}, **extra}


def user_entry(mode, at=AFTER):
    return {"type": "user", "permissionMode": mode, "timestamp": at, "message": {"content": "hi"}}


def stamped(at=AFTER, **fields):
    return {"type": "assistant", "timestamp": at, **fields}


def mode_entry(mode):
    return {"type": "permission-mode", "permissionMode": mode, "sessionId": SOURCE}


class ClaudeFixture:
    def __init__(self, test: unittest.TestCase, modes=("bypassPermissions",), **record):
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
        self.write_transcript([mode_entry(modes[0]) if modes else stamped(), *[user_entry(mode) for mode in modes]])
        self.env = {"CLAUDE_CONFIG_DIR": str(self.config)}

    def write(self):
        (self.config / "sessions" / f"{PID}.json").write_text(json.dumps(self.record), encoding="utf-8")

    def write_transcript(self, entries):
        self.transcript.write_text("".join(json.dumps(entry) + "\n" for entry in entries), encoding="utf-8")

    def plan(self, argv=None, **options):
        argv = argv or ["claude", "--allow-dangerously-skip-permissions", "--permission-mode", "bypassPermissions",
                        "--model", "opus", "--resume", STALE]
        state = options.pop("state", "idle")
        return module.plan_fork(terminal(argv, state=state, cwd=str(self.cwd)), self.env, start_time=lambda pid: STARTED, **options)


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
        self.assertIn("bypassPermissions", plan.note)

    def test_the_mode_is_the_recorded_one_not_the_launch_one(self):
        # Launched with bypass, switched to plan since: the fork must not widen it back.
        plan = ClaudeFixture(self, modes=("bypassPermissions", "plan")).plan()
        self.assertEqual(plan.command[4:-2], ["--model", "opus", "--permission-mode", "plan",
                                              "--allow-dangerously-skip-permissions"])
        self.assertNotIn("bypassPermissions", plan.command)

    def test_the_entry_nearest_the_end_wins_whatever_its_type(self):
        fixture = ClaudeFixture(self)
        cases = (
            ([user_entry("acceptEdits"), user_entry("plan")], "plan"),
            ([user_entry("bypassPermissions"), mode_entry("plan")], "plan"),
            ([mode_entry("plan"), user_entry("acceptEdits")], "acceptEdits"),
            ([user_entry("acceptEdits"), mode_entry("acceptEdits"), {"type": "assistant", "permissionMode": "bypassPermissions"}], "acceptEdits"),
            ([mode_entry("bypassPermissions"), user_entry("auto"), mode_entry("auto"), mode_entry("plan")], "plan"),
        )
        for entries, expected in cases:
            with self.subTest(expected=expected, entries=[(e["type"], e.get("permissionMode")) for e in entries]):
                fixture.write_transcript(entries)
                plan = fixture.plan()
                self.assertEqual(plan.command[plan.command.index("--permission-mode") + 1], expected)

    def test_entries_without_a_usable_mode_are_skipped(self):
        fixture = ClaudeFixture(self)
        fixture.write_transcript([user_entry("plan"), {"type": "permission-mode"}, {"type": "permission-mode", "permissionMode": None},
                                  {"type": "user", "permissionMode": 3}, {"type": "summary", "permissionMode": "bypassPermissions"}])
        self.assertEqual(fixture.plan().command[fixture.plan().command.index("--permission-mode") + 1], "plan")

    def test_an_unknown_mode_on_a_permission_mode_entry_is_refused(self):
        fixture = ClaudeFixture(self)
        fixture.write_transcript([user_entry("plan"), mode_entry("yolo")])
        self.assertEqual(fixture.plan().status, "refused")

    def test_disagreeing_records_fork_at_the_narrower_mode_in_both_directions(self):
        fixture = ClaudeFixture(self, modes=())
        argv = ["claude", "--allow-dangerously-skip-permissions", "--permission-mode", "auto", "--resume", SOURCE]
        cases = (("auto", "plan", "plan"), ("plan", "auto", "plan"),
                 ("bypassPermissions", "auto", "auto"), ("auto", "bypassPermissions", "auto"),
                 ("acceptEdits", "default", "default"), ("default", "acceptEdits", "default"),
                 ("dontAsk", "plan", "dontAsk"), ("plan", "dontAsk", "dontAsk"))
        for user, recorded, expected in cases:
            with self.subTest(user=user, permission_mode=recorded):
                # After an in-process /resume the first message is followed by an older mode's `permission-mode` entry.
                fixture.write_transcript([user_entry("bypassPermissions", BEFORE), stamped(BEFORE), user_entry(user), mode_entry(recorded)])
                plan = fixture.plan(argv=argv)
                self.assertEqual(plan.status, "ready", plan.reason)
                self.assertEqual(plan.command[4:-2], ["--permission-mode", expected, "--allow-dangerously-skip-permissions"])
                self.assertIn("narrower", plan.note)
                self.assertIn(f"message says {user}", plan.note)
                self.assertIn(f"permission-mode entry says {recorded}", plan.note)

    def test_the_narrower_mode_follows_the_documented_rank_for_every_pair(self):
        fixture = ClaudeFixture(self, modes=())
        rank = ("dontAsk", "plan", "default", "acceptEdits", "auto", "bypassPermissions")
        self.assertEqual(sorted(rank), sorted(module.CLAUDE_MODES))
        self.assertEqual(sorted(rank, key=module.CLAUDE_MODE_RANK.__getitem__), list(rank))
        argv = ["claude", "--allow-dangerously-skip-permissions", "--permission-mode", "auto"]
        for wide in rank:
            for narrow in rank[:rank.index(wide)]:
                for user, recorded in ((wide, narrow), (narrow, wide)):
                    with self.subTest(user=user, permission_mode=recorded):
                        fixture.write_transcript([user_entry(user), mode_entry(recorded)])
                        plan = fixture.plan(argv=argv)
                        self.assertEqual(plan.command[plan.command.index("--permission-mode") + 1], narrow)

    def test_agreeing_records_are_used_as_they_are(self):
        fixture = ClaudeFixture(self, modes=())
        fixture.write_transcript([user_entry("auto"), mode_entry("auto")])
        plan = fixture.plan(argv=["claude", "--permission-mode", "auto"])
        self.assertEqual(plan.command[4:-2], ["--permission-mode", "auto"])
        self.assertNotIn("narrower", plan.note)
        self.assertIn("as the source's transcript last recorded it", plan.note)

    def test_only_the_records_written_since_the_start_are_compared(self):
        # The other kind's newest entry is an earlier process's (before the start, or never recorded): the entry
        # written since the start stands alone, even when it is the wider one.
        fixture = ClaudeFixture(self, modes=())
        argv = ["claude", "--allow-dangerously-skip-permissions", "--permission-mode", "auto", "--resume", SOURCE]
        cases = (
            ("an older permission-mode entry", [user_entry("plan", BEFORE), stamped(BEFORE), mode_entry("plan"), user_entry("auto")], "auto"),
            ("an older user entry", [user_entry("plan", BEFORE), stamped(AFTER), mode_entry("auto")], "auto"),
            ("no permission-mode entry", [user_entry("plan", BEFORE), user_entry("auto")], "auto"),
            ("no user entry", [stamped(AFTER), mode_entry("acceptEdits")], "acceptEdits"),
        )
        for name, entries, expected in cases:
            with self.subTest(name):
                fixture.write_transcript(entries)
                plan = fixture.plan(argv=argv)
                self.assertEqual(plan.command[4:-2], ["--permission-mode", expected, "--allow-dangerously-skip-permissions"])
                self.assertNotIn("narrower", plan.note)

    def test_a_mode_that_is_not_dated_after_the_start_is_not_compared(self):
        # The `permission-mode` entry cannot be dated here (nothing before it has a readable timestamp), so the
        # newest entry decides as it did before and the launch mode is not overridden by a guess.
        fixture = ClaudeFixture(self, modes=())
        fixture.write_transcript([mode_entry("plan"), user_entry("auto")])
        plan = fixture.plan(argv=["claude", "--permission-mode", "acceptEdits"])
        self.assertEqual(plan.command[4:-2], ["--permission-mode", "auto"])
        fixture.write_transcript([user_entry("plan", "later"), mode_entry("auto")])
        plan = fixture.plan(argv=["claude", "--permission-mode", "acceptEdits"])
        self.assertEqual(plan.command[4:-2], ["--permission-mode", "acceptEdits"])
        self.assertIn("timestamps", plan.note)

    def test_an_unknown_mode_in_a_disagreement_is_refused_not_guessed(self):
        fixture = ClaudeFixture(self, modes=())
        for user, recorded in (("plan", "yolo"), ("yolo", "plan"), ("bypassPermissions", "someNewMode")):
            with self.subTest(user=user, permission_mode=recorded):
                fixture.write_transcript([user_entry(user), mode_entry(recorded)])
                plan = fixture.plan()
                self.assertEqual(plan.status, "refused")
                self.assertEqual(plan.argv, [])
                self.assertIn("narrower cannot be told", plan.reason)
        fixture.write_transcript([user_entry("yolo"), mode_entry("yolo")])
        self.assertEqual(fixture.plan().status, "refused")

    def test_a_disagreement_does_not_unlock_bypass(self):
        fixture = ClaudeFixture(self, modes=())
        fixture.write_transcript([user_entry("bypassPermissions"), mode_entry("bypassPermissions")])
        self.assertEqual(fixture.plan(argv=["claude", "--permission-mode", "auto"]).status, "refused")
        fixture.write_transcript([user_entry("bypassPermissions"), mode_entry("auto")])
        plan = fixture.plan(argv=["claude", "--permission-mode", "auto"])
        self.assertEqual(plan.command[4:-2], ["--permission-mode", "auto"])

    def test_only_a_permission_mode_entry_is_enough(self):
        fixture = ClaudeFixture(self, modes=())
        fixture.write_transcript([stamped(), mode_entry("auto")])
        plan = fixture.plan()
        self.assertEqual(plan.command[plan.command.index("--permission-mode") + 1], "auto")

    def test_a_mode_without_launch_options_is_still_the_recorded_mode(self):
        plan = ClaudeFixture(self, modes=("acceptEdits",)).plan(argv=["claude", "--model", "opus"])
        self.assertEqual(plan.command[4:-2], ["--model", "opus", "--permission-mode", "acceptEdits"])

    def test_no_recorded_mode_and_no_launch_mode_passes_no_mode(self):
        fixture = ClaudeFixture(self, modes=())
        plain = fixture.plan(argv=["claude", "--model", "opus"])
        self.assertEqual(plain.status, "ready", plain.reason)
        self.assertEqual(plain.command[4:-2], ["--model", "opus"])
        self.assertIn("configured default", plain.note)
        switch_only = fixture.plan(argv=["claude", "--allow-dangerously-skip-permissions"])
        self.assertNotIn("--permission-mode", switch_only.command)
        self.assertIn("--allow-dangerously-skip-permissions", switch_only.command)  # it was on the source argv
        fixture.write_transcript([{"type": "user", "message": {}, "timestamp": AFTER}, {"type": "user", "permissionMode": None, "timestamp": AFTER}])
        self.assertNotIn("--permission-mode", fixture.plan(argv=["claude"]).command)

    def test_no_recorded_mode_falls_back_to_the_launch_mode_not_the_configured_default(self):
        fixture = ClaudeFixture(self, modes=())  # the source was just started: no message, so no entry
        for argv in (["claude", "--permission-mode", "plan"], ["claude", "--permission-mode=plan"]):
            with self.subTest(argv=argv):
                plan = fixture.plan(argv=argv)
                self.assertEqual(plan.status, "ready", plan.reason)
                self.assertEqual(plan.command[4:-2], ["--permission-mode", "plan"])
                self.assertIn("launch options", plan.note)
        both = fixture.plan(argv=["claude", "--allow-dangerously-skip-permissions", "--permission-mode", "bypassPermissions"])
        self.assertEqual(both.command[4:-2], ["--permission-mode", "bypassPermissions", "--allow-dangerously-skip-permissions"])

    def test_a_recorded_mode_wins_over_the_launch_mode(self):
        plan = ClaudeFixture(self, modes=("plan",)).plan(argv=["claude", "--permission-mode", "acceptEdits"])
        self.assertEqual(plan.command[4:-2], ["--permission-mode", "plan"])

    def test_an_unknown_launch_mode_is_refused_when_nothing_is_recorded(self):
        fixture = ClaudeFixture(self, modes=())
        for argv in (["claude", "--permission-mode", "yolo"], ["claude", "--permission-mode=BypassPermissions"]):
            with self.subTest(argv=argv):
                plan = fixture.plan(argv=argv)
                self.assertEqual(plan.status, "refused")
                self.assertEqual(plan.argv, [])
                self.assertIn("permission mode", plan.reason)

    def test_an_unknown_recorded_mode_is_refused(self):
        for mode in ("yolo", "BypassPermissions", ""):
            with self.subTest(mode=mode):
                plan = ClaudeFixture(self, modes=(mode,)).plan()
                self.assertEqual(plan.status, "refused")
                self.assertEqual(plan.argv, [])
                self.assertIn("permission mode", plan.reason)

    def test_every_known_mode_is_passed_on(self):
        for mode in ("default", "acceptEdits", "plan", "auto", "dontAsk"):
            with self.subTest(mode=mode):
                plan = ClaudeFixture(self, modes=(mode,)).plan(argv=["claude"])
                self.assertEqual(plan.command[plan.command.index("--permission-mode") + 1], mode)

    def test_a_recorded_bypass_needs_a_bypass_launch_option(self):
        fixture = ClaudeFixture(self, modes=("bypassPermissions",))
        refused = fixture.plan(argv=["claude", "--model", "opus"])
        self.assertEqual(refused.status, "refused")
        self.assertIn("bypass", refused.reason)
        only_mode = fixture.plan(argv=["claude", "--permission-mode=bypassPermissions"])
        self.assertEqual(only_mode.command[4:-2], ["--permission-mode", "bypassPermissions"])
        only_switch = fixture.plan(argv=["claude", "--allow-dangerously-skip-permissions"])
        self.assertEqual(only_switch.command[4:-2], ["--permission-mode", "bypassPermissions",
                                                     "--allow-dangerously-skip-permissions"])
        narrower = fixture.plan(argv=["claude", "--permission-mode", "plan"])
        self.assertEqual(narrower.status, "refused")

    def test_a_resumed_conversation_that_has_not_spoken_uses_the_launch_mode_not_its_old_bypass(self):
        # The user's resume command: allow switch, a narrower mode, nothing sent yet. The transcript still
        # says bypass, but it was written before this process started.
        fixture = ClaudeFixture(self, modes=())
        fixture.write_transcript([user_entry("bypassPermissions", BEFORE), mode_entry("bypassPermissions"), stamped(BEFORE)])
        argv = ["claude", "--allow-dangerously-skip-permissions", "--permission-mode", "auto", "--resume", SOURCE]
        plan = fixture.plan(argv=argv)
        self.assertEqual(plan.status, "ready", plan.reason)
        self.assertEqual(plan.command[4:-2], ["--permission-mode", "auto", "--allow-dangerously-skip-permissions"])
        self.assertNotIn("bypassPermissions", plan.command)
        self.assertIn("earlier process", plan.note)

    def test_a_resumed_conversation_without_a_launch_mode_forks_in_the_default_not_the_old_mode(self):
        fixture = ClaudeFixture(self, modes=())
        fixture.write_transcript([user_entry("bypassPermissions", BEFORE), mode_entry("bypassPermissions"), stamped(BEFORE)])
        for argv in (["claude", "--resume", SOURCE], ["claude", "--allow-dangerously-skip-permissions", "--resume", SOURCE]):
            with self.subTest(argv=argv):
                plan = fixture.plan(argv=argv)
                self.assertEqual(plan.status, "ready", plan.reason)
                self.assertNotIn("--permission-mode", plan.command)
                self.assertIn("configured default", plan.note)
        self.assertIn("--allow-dangerously-skip-permissions", plan.command)

    def test_once_this_process_has_written_the_recorded_mode_is_used_again(self):
        # Resumed in auto, then the person switched to plan and sent a message: that entry is newer than the start.
        fixture = ClaudeFixture(self, modes=())
        fixture.write_transcript([user_entry("bypassPermissions", BEFORE), mode_entry("plan"), user_entry("plan", AFTER)])
        plan = fixture.plan(argv=["claude", "--allow-dangerously-skip-permissions", "--permission-mode", "auto", "--resume", SOURCE])
        self.assertEqual(plan.command[4:-2], ["--permission-mode", "plan", "--allow-dangerously-skip-permissions"])

    def test_a_slash_command_after_resume_does_not_bring_back_the_old_mode(self):
        # Observed with Claude 2.1.353: `/context` writes timestamped `system` and `user` entries and no
        # mode entry, so "something was written since the start" must not mean "the mode is current".
        fixture = ClaudeFixture(self, modes=())
        fixture.write_transcript([user_entry("bypassPermissions", BEFORE), stamped(BEFORE), mode_entry("bypassPermissions"),
                                  {"type": "system", "subtype": "local_command", "timestamp": AFTER},
                                  {"type": "user", "timestamp": AFTER, "message": {"content": "<command-name>/context"}}])
        plan = fixture.plan(argv=["claude", "--allow-dangerously-skip-permissions", "--permission-mode", "auto", "--resume", SOURCE])
        self.assertEqual(plan.command[4:-2], ["--permission-mode", "auto", "--allow-dangerously-skip-permissions"])
        self.assertIn("earlier process", plan.note)

    def test_a_mode_entry_after_this_process_wrote_is_this_processs(self):
        # The `permission-mode` block written around a turn has no timestamp; the entries before it date it.
        fixture = ClaudeFixture(self, modes=())
        fixture.write_transcript([user_entry("bypassPermissions", BEFORE), mode_entry("bypassPermissions"), stamped(BEFORE),
                                  user_entry("plan", AFTER), stamped(AFTER), mode_entry("plan")])
        plan = fixture.plan(argv=["claude", "--allow-dangerously-skip-permissions", "--permission-mode", "auto", "--resume", SOURCE])
        self.assertEqual(plan.command[4:-2], ["--permission-mode", "plan", "--allow-dangerously-skip-permissions"])

    def test_the_start_time_rule_compares_in_utc_at_the_boundary(self):
        fixture = ClaudeFixture(self, modes=())
        argv = ["claude", "--permission-mode", "auto"]
        cases = (("2026-12-20T16:59:53.999Z", "auto"), ("2026-12-20T16:59:54.000Z", "plan"),
                 ("2026-12-20T17:00:30+00:00", "plan"), ("2026-12-21T01:59:53+09:00", "auto"),
                 ("2026-12-21T01:59:54+09:00", "plan"))
        for stamp, expected in cases:
            with self.subTest(stamp=stamp, entry="user"):
                fixture.write_transcript([user_entry("plan", stamp)])
                plan = fixture.plan(argv=argv)
                self.assertEqual(plan.command[plan.command.index("--permission-mode") + 1], expected)
            with self.subTest(stamp=stamp, entry="permission-mode"):
                fixture.write_transcript([stamped(stamp), mode_entry("plan")])
                plan = fixture.plan(argv=argv)
                self.assertEqual(plan.command[plan.command.index("--permission-mode") + 1], expected)

    def test_entries_without_a_top_level_timestamp_do_not_date_a_mode_entry(self):
        fixture = ClaudeFixture(self, modes=())
        argv = ["claude", "--permission-mode", "auto"]
        fixture.write_transcript([stamped(BEFORE), {"type": "file-history-snapshot", "snapshot": {"timestamp": AFTER}},
                                  {"type": "attachment", "message": {"timestamp": AFTER}}, mode_entry("plan")])
        self.assertEqual(fixture.plan(argv=argv).command[4:-2], ["--permission-mode", "auto"])

    def test_missing_or_unreadable_timestamps_use_the_launch_mode_or_refuse(self):
        fixture = ClaudeFixture(self, modes=())
        for name, entries in (("none", [{"type": "user", "permissionMode": "plan"}, mode_entry("plan")]),
                              ("not a string", [user_entry("plan", 1797789812325)]),
                              ("garbage", [user_entry("plan", "yesterday")]),
                              ("no zone", [user_entry("plan", "2026-12-20T17:00:30.250")]),
                              ("mode entry at the top", [mode_entry("plan"), {"type": "system"}]),
                              ("garbage before a mode entry", [user_entry("plan", AFTER), {"type": "system", "timestamp": "later"},
                                                               mode_entry("plan")])):
            with self.subTest(name):
                fixture.write_transcript(entries)
                declared = fixture.plan(argv=["claude", "--permission-mode", "acceptEdits"])
                self.assertEqual(declared.status, "ready", declared.reason)
                self.assertEqual(declared.command[4:-2], ["--permission-mode", "acceptEdits"])
                self.assertIn("timestamps", declared.note)
                for argv in (["claude"], ["claude", "--allow-dangerously-skip-permissions"]):
                    refused = fixture.plan(argv=argv)
                    self.assertEqual(refused.status, "refused")
                    self.assertEqual(refused.argv, [])
                    self.assertIn("Cannot tell", refused.reason)

    def test_a_garbage_timestamp_on_an_entry_that_is_not_the_mode_does_not_matter(self):
        fixture = ClaudeFixture(self, modes=())
        fixture.write_transcript([user_entry("plan", AFTER), {"type": "system", "timestamp": "later"}])
        self.assertEqual(fixture.plan(argv=["claude"]).command[4:-2], ["--permission-mode", "plan"])

    def test_an_unknown_launch_mode_is_refused_when_the_recorded_mode_is_not_trusted(self):
        fixture = ClaudeFixture(self, modes=())
        for entries in ([user_entry("plan", BEFORE)], [{"type": "user", "permissionMode": "plan"}]):
            fixture.write_transcript(entries)
            self.assertEqual(fixture.plan(argv=["claude", "--permission-mode", "yolo"]).status, "refused")

    def test_an_old_unknown_mode_does_not_block_a_resumed_fork_that_does_not_use_it(self):
        fixture = ClaudeFixture(self, modes=())
        fixture.write_transcript([user_entry("someNewMode", BEFORE)])
        plan = fixture.plan(argv=["claude", "--permission-mode", "auto"])
        self.assertEqual(plan.command[4:-2], ["--permission-mode", "auto"])

    def test_the_bypass_switch_is_copied_only_when_the_source_had_it(self):
        plan = ClaudeFixture(self, modes=("plan",)).plan(argv=["claude", "--permission-mode", "bypassPermissions"])
        self.assertEqual(plan.command[4:-2], ["--permission-mode", "plan"])

    def test_a_source_without_permission_options_forks_without_a_switch(self):
        plan = ClaudeFixture(self, modes=("auto",)).plan(argv=["claude", "--model", "opus", "--resume", STALE])
        self.assertEqual(plan.command[:6], ["claude", "--resume", SOURCE, "--fork-session", "--model", "opus"])
        self.assertNotIn("--allow-dangerously-skip-permissions", plan.command)

    def test_only_listed_options_are_copied(self):
        plan = ClaudeFixture(self, modes=("acceptEdits",)).plan(argv=[
            "claude", "--permission-mode=acceptEdits", "--dangerously-skip-permissions", "--add-dir", "/elsewhere",
            "--settings", "{}", "--mcp-config", "x.json", "--allowedTools", "Bash", "--session-id", OTHER,
            "--continue", "--resume", STALE, "--system-prompt", "secret prompt", "do the thing"])
        self.assertEqual(plan.command[4:-2], ["--permission-mode", "acceptEdits"])
        for dropped in ("--dangerously-skip-permissions", "/elsewhere", "--settings", "x.json", "Bash", OTHER, STALE,
                        "secret prompt", "do the thing", "--continue"):
            self.assertNotIn(dropped, plan.command)

    def test_option_values_are_never_read_as_launch_options(self):
        plan = ClaudeFixture(self, modes=("plan",)).plan(argv=[
            "claude", "--append-system-prompt", "--allow-dangerously-skip-permissions", "--model", "opus", "--",
            "--allow-dangerously-skip-permissions"])
        self.assertNotIn("--allow-dangerously-skip-permissions", plan.command)

    def test_missing_or_malformed_launch_values_are_refused_before_any_pane(self):
        for argv in (["claude", "--permission-mode"], ["claude", "--permission-mode", "--model", "opus"],
                     ["claude", "--permission-mode="], ["claude", "--permission-mode", "plan; rm"],
                     ["claude", "--permission-mode", "bypass Permissions"], ["claude", "--permission-mode", "-x"]):
            with self.subTest(argv=argv):
                plan = ClaudeFixture(self).plan(argv=argv)
                self.assertEqual(plan.status, "refused")
                self.assertEqual(plan.argv, [])
                self.assertIn("--permission-mode", plan.reason)

    def test_read_only_forks_never_inherit_permission_options(self):
        flags, note = module.claude_permission_flags(["claude", "--permission-mode", "bypassPermissions",
                                                       "--allow-dangerously-skip-permissions"], "bypassPermissions", read_only=True)
        self.assertEqual(flags, [])
        flags, note = module.codex_permission_flags(["codex", "-s", "danger-full-access", "-a", "never",
                                                      "--dangerously-bypass-approvals-and-sandbox"], ("never", "danger-full-access"),
                                                     read_only=True)
        self.assertEqual(flags, [])

    def test_only_the_model_and_effort_are_relayed_besides_permissions(self):
        plan = ClaudeFixture(self, modes=()).plan(argv=["claude", "--model", "opus", "--effort", "high", "--name", "x"])
        self.assertEqual(plan.command[4:-2], ["--model", "opus", "--effort", "high"])

    def test_only_a_bounded_tail_of_the_transcript_is_read(self):
        fixture = ClaudeFixture(self, modes=())
        filler = stamped(message="x" * 600)
        # The only recorded mode is older than the tail: it cannot be proven absent, so refuse.
        fixture.write_transcript([user_entry("plan"), *([filler] * 20)])
        with patch.object(module, "TAIL_BYTES", 4096):
            plan = fixture.plan()
        self.assertEqual(plan.status, "refused")
        self.assertIn("last part", plan.reason)
        # A mode inside the tail is found, and the cut first line is never parsed.
        fixture.write_transcript([user_entry("plan"), *([filler] * 20), user_entry("acceptEdits")])
        with patch.object(module, "TAIL_BYTES", 4096):
            plan = fixture.plan()
        self.assertEqual(plan.command[plan.command.index("--permission-mode") + 1], "acceptEdits")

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
                fixture = ClaudeFixture(self, modes=("auto",), procStart=recorded)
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
        fixture = ClaudeFixture(self, modes=("auto",))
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

    def test_a_normal_fork_asks_for_nothing_extra(self):
        plan = ClaudeFixture(self).plan()
        self.assertEqual((plan.fork_mode, plan.restrictions, plan.after_start_keys), ("fork", "", []))


class ClaudeKindsOfForkTests(unittest.TestCase):
    """The TUI plugin's `read-only` and `from-message` actions, for Claude Code."""

    def test_read_only_uses_the_tui_restrictions_and_nothing_else_about_permissions(self):
        fixture = ClaudeFixture(self)  # a bypass source: none of that may reach a read-only child
        plan = fixture.plan(mode="read-only")
        self.assertEqual(plan.status, "ready", plan.reason)
        self.assertEqual(plan.fork_mode, "read-only")
        self.assertEqual(plan.command[:4], ["claude", "--resume", SOURCE, "--fork-session"])
        self.assertEqual(plan.command[plan.command.index("--tools") + 1], "Read,Grep,Glob")
        self.assertEqual(plan.command.count("--permission-mode"), 1)
        self.assertEqual(plan.command[plan.command.index("--permission-mode") + 1], "plan")
        self.assertIn("--strict-mcp-config", plan.command)
        self.assertEqual(plan.command[plan.command.index("--settings") + 1], '{"disableAllHooks":true}')
        self.assertNotIn("--allow-dangerously-skip-permissions", plan.command)
        self.assertNotIn("bypassPermissions", plan.command)
        self.assertEqual(plan.command[-2:], ["--session-id", plan.child_session_id])
        self.assertEqual(plan.argv[4:], plan.command)
        self.assertIn("Read/Grep/Glob", plan.restrictions)
        self.assertEqual(plan.after_start_keys, [])

    def test_read_only_matches_the_tui_launch_exactly(self):
        fixture = ClaudeFixture(self)
        argv = ["claude", "--model", "opus", "--effort", "high", "--permission-mode", "bypassPermissions", "--name", "x"]
        plan = fixture.plan(argv=argv, mode="read-only")
        tui = module.fork_launch("claude", SOURCE, argv, {}, read_only=True, bridge=module.ROOT / "scripts/runtime_bridge.ts",
                                 omp_overlay=module.ROOT / "scripts/read-only-omp.yml")
        self.assertEqual(plan.command, [*tui.argv, "--session-id", plan.child_session_id])

    def test_read_only_does_not_depend_on_a_readable_recorded_mode(self):
        # A normal fork refuses an unknown recorded mode; the restrictions replace it entirely.
        fixture = ClaudeFixture(self, modes=("somethingNew",))
        self.assertEqual(fixture.plan().status, "refused")
        self.assertEqual(fixture.plan(mode="read-only").status, "ready")

    def test_read_only_still_needs_an_idle_source_with_a_saved_conversation(self):
        fixture = ClaudeFixture(self)
        self.assertEqual(fixture.plan(mode="read-only", state="working").status, "refused")
        fixture.transcript.unlink()
        self.assertIn("no saved messages", fixture.plan(mode="read-only").reason)

    def test_from_message_is_the_normal_fork_plus_the_picker_keys(self):
        fixture = ClaudeFixture(self)
        normal, message = fixture.plan(), fixture.plan(mode="message")
        self.assertEqual(message.status, "ready", message.reason)
        self.assertEqual(message.fork_mode, "message")
        self.assertEqual(message.command[:-1], normal.command[:-1])  # the child ID is the only difference
        self.assertEqual(message.after_start_keys, ["esc", "esc"])
        self.assertEqual(message.restrictions, "")
        self.assertIn("--permission-mode", message.command)  # the normal fork's permission rules still apply

    def test_an_unknown_kind_of_fork_is_refused(self):
        plan = ClaudeFixture(self).plan(mode="delete")
        self.assertEqual((plan.status, plan.argv), ("refused", []))


def turn(approval="never", sandbox="danger-full-access"):
    return {"type": "turn_context", "payload": {"approval_policy": approval, "sandbox_policy": {"type": sandbox}}}


def codex_files(test: unittest.TestCase, *threads, subagents=(), home=None, lock_only=(), turns=(turn(),), cwd=None, meta_cwd=None):
    """`cwd` is the folder the conversation recorded (session header and each turn); `meta_cwd` overrides the header's alone."""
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
        header = {"id": thread, "thread_source": source, **({"cwd": meta_cwd or cwd} if meta_cwd or cwd else {})}
        recorded = [{**entry, "payload": {**entry["payload"], "cwd": cwd}} if cwd and "cwd" not in entry["payload"] else entry for entry in turns]
        entries = [{"type": "session_meta", "payload": header}, *recorded]
        rollout.write_text("".join(json.dumps(entry) + "\n" for entry in entries), encoding="utf-8")
        paths.append(str(rollout))
    return str(base), paths


class CodexPlanTests(unittest.TestCase):
    def workdir(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(folder, ignore_errors=True))
        return folder

    def plan(self, paths, home, argv=None, state="idle", env=None, list_paths=None, cwd=None, **options):
        cwd = cwd or self.workdir()
        argv = argv or ["codex", "--no-daemon", "resume", STALE]
        return module.plan_fork(terminal(argv, state=state, app="codex", cwd=cwd), env or {"CODEX_HOME": home},
                                list_paths=list_paths or (lambda pid: paths), **options)

    def test_forks_the_one_held_thread_not_the_launch_argument(self):
        home, paths = codex_files(self, THREAD)
        plan = self.plan(paths, home)
        self.assertEqual(plan.status, "ready", plan.reason)
        self.assertEqual(plan.command[:4], ["codex", "--no-daemon", "fork", THREAD])
        self.assertEqual(plan.source_session_id, THREAD)
        self.assertNotIn(STALE, plan.command)
        self.assertEqual(plan.argv[:3], ["/bin/sh", "-c", 'cd "$0" && exec "$@"'])
        self.assertEqual(plan.argv[4:], plan.command)

    def test_keeps_model_profile_and_the_bypass_switch_while_the_live_policy_still_matches(self):
        home, paths = codex_files(self, THREAD)
        plan = self.plan(paths, home, argv=["codex", "--no-daemon", "--profile", "work", "-m", "gpt-x", "-c", "x=1",
                                            "-s", "danger-full-access", "--ask-for-approval=never",
                                            "--dangerously-bypass-approvals-and-sandbox", "--add-dir", "/elsewhere",
                                            "write the thing"])
        self.assertEqual(plan.command, ["codex", "--no-daemon", "fork", THREAD, "--profile", "work", "-m", "gpt-x",
                                        "--dangerously-bypass-approvals-and-sandbox"])

    def test_live_policy_narrower_than_the_launch_options_wins(self):
        for turns, expected in (([turn("on-request", "workspace-write")], ["--ask-for-approval", "on-request", "--sandbox", "workspace-write"]),
                                ([turn("never", "read-only")], ["--ask-for-approval", "never", "--sandbox", "read-only"]),
                                ([turn(), turn("on-request", "read-only")], ["--ask-for-approval", "on-request", "--sandbox", "read-only"])):
            with self.subTest(expected=expected):
                home, paths = codex_files(self, THREAD, turns=turns)
                plan = self.plan(paths, home, argv=["codex", "--no-daemon", "-s", "danger-full-access", "-a", "never",
                                                    "--dangerously-bypass-approvals-and-sandbox"])
                self.assertEqual(plan.command, ["codex", "--no-daemon", "fork", THREAD, *expected])
                self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", plan.command)

    def test_launch_options_with_a_matching_policy_but_no_bypass_switch_map_to_live_values(self):
        home, paths = codex_files(self, THREAD)
        plan = self.plan(paths, home, argv=["codex", "--no-daemon", "-s", "danger-full-access", "-a", "never"])
        self.assertEqual(plan.command[-4:], ["--ask-for-approval", "never", "--sandbox", "danger-full-access"])
        self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", plan.command)

    def test_a_codex_source_without_permission_options_still_gets_its_recorded_policy(self):
        # It relied on config.toml and was narrowed in the session (/approvals): config would be wider.
        home, paths = codex_files(self, THREAD, turns=[turn(), turn("on-request", "read-only")])
        for argv in (["codex", "--no-daemon", "resume", STALE], ["codex", "--no-daemon"]):
            with self.subTest(argv=argv):
                plan = self.plan(paths, home, argv=argv)
                self.assertEqual(plan.command, ["codex", "--no-daemon", "fork", THREAD,
                                                "--ask-for-approval", "on-request", "--sandbox", "read-only"])
                self.assertIn("last turn recorded", plan.note)

    def test_a_recorded_full_access_policy_is_passed_as_values_never_as_the_bypass_switch(self):
        home, paths = codex_files(self, THREAD)  # never + danger-full-access, as in the machine's config
        plan = self.plan(paths, home, argv=["codex", "--no-daemon", "resume", STALE])
        self.assertEqual(plan.command[-4:], ["--ask-for-approval", "never", "--sandbox", "danger-full-access"])
        self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", plan.command)

    def test_no_recorded_turn_and_no_launch_options_pass_nothing(self):
        home, paths = codex_files(self, THREAD, turns=())
        for argv in (["codex", "--no-daemon"], ["codex", "--no-daemon", "--dangerously-bypass-approvals-and-sandbox"]):
            with self.subTest(argv=argv):
                plan = self.plan(paths, home, argv=argv)
                self.assertEqual(plan.status, "ready", plan.reason)
                self.assertEqual(plan.command, ["codex", "--no-daemon", "fork", THREAD])  # the bypass switch cannot be confirmed
                self.assertIn("configured", plan.note)

    def test_no_recorded_turn_falls_back_to_the_launch_values_not_the_configuration(self):
        home, paths = codex_files(self, THREAD, turns=())
        plan = self.plan(paths, home, argv=["codex", "--no-daemon", "-s", "read-only", "--ask-for-approval=on-request"])
        self.assertEqual(plan.command, ["codex", "--no-daemon", "fork", THREAD, "--ask-for-approval", "on-request", "--sandbox", "read-only"])
        self.assertIn("launched with", plan.note)
        half = self.plan(paths, home, argv=["codex", "--no-daemon", "--sandbox", "workspace-write"])
        self.assertEqual(half.command, ["codex", "--no-daemon", "fork", THREAD, "--sandbox", "workspace-write"])

    def test_an_unpassable_launch_value_is_refused_when_no_turn_is_recorded(self):
        home, paths = codex_files(self, THREAD, turns=())
        for argv in (["codex", "--no-daemon", "-a", "untrusted"], ["codex", "--no-daemon", "-s", "external-sandbox"]):
            with self.subTest(argv=argv):
                plan = self.plan(paths, home, argv=argv)
                self.assertEqual(plan.status, "refused")
                self.assertEqual(plan.argv, [])

    def test_unknown_recorded_policies_are_refused(self):
        for approval, sandbox in (("granular", "read-only"), ("never", "external-sandbox"), ("untrusted", "read-only"),
                                  (None, "read-only"), ("never", None)):
            with self.subTest(approval=approval, sandbox=sandbox):
                home, paths = codex_files(self, THREAD, turns=[turn(approval, sandbox)])
                plan = self.plan(paths, home, argv=["codex", "--no-daemon", "-s", "read-only"])
                self.assertEqual(plan.status, "refused")
                self.assertEqual(plan.argv, [])

    def test_only_a_bounded_tail_of_the_rollout_is_read(self):
        home, paths = codex_files(self, THREAD, turns=[turn("on-request", "read-only"),
                                                       *[{"type": "event_msg", "payload": "x" * 600}] * 20])
        with patch.object(module, "TAIL_BYTES", 4096):
            plan = self.plan(paths, home, argv=["codex", "--no-daemon", "-s", "read-only"])
        self.assertEqual(plan.status, "refused")
        self.assertIn("last part", plan.reason)

    def test_malformed_codex_launch_values_are_refused(self):
        home, paths = codex_files(self, THREAD)
        for argv in (["codex", "--no-daemon", "--sandbox"], ["codex", "--no-daemon", "-a", "--model", "x"],
                     ["codex", "--no-daemon", "--sandbox=", "x"], ["codex", "--no-daemon", "-s", "read only"]):
            with self.subTest(argv=argv):
                plan = self.plan(paths, home, argv=argv)
                self.assertEqual(plan.status, "refused")
                self.assertEqual(plan.argv, [])

    def test_codex_model_profile_and_prompt_handling_is_unchanged(self):
        home, paths = codex_files(self, THREAD)
        plan = self.plan(paths, home, argv=["codex", "--no-daemon", "--profile", "work", "-m", "gpt-x", "-c", "x=1",
                                            "--add-dir", "/elsewhere", "write the thing"])
        self.assertEqual(plan.command, ["codex", "--no-daemon", "fork", THREAD, "--profile", "work", "-m", "gpt-x",
                                        "--ask-for-approval", "never", "--sandbox", "danger-full-access"])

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


SERVERS = [("docs", "stdio"), ("web", "streamable_http")]


class CodexKindsOfForkTests(unittest.TestCase):
    """The TUI plugin's `read-only` and `from-message` actions, for Codex."""
    plan = CodexPlanTests.plan
    workdir = CodexPlanTests.workdir

    def test_a_normal_fork_never_asks_for_the_mcp_list(self):
        def fail(argv, cwd, env):
            raise AssertionError("only a read-only fork needs the MCP servers")
        home, paths = codex_files(self, THREAD)
        for mode in ("fork", "message"):
            plan = self.plan(paths, home, mode=mode, codex_mcp=fail)
            self.assertEqual(plan.status, "ready", plan.reason)
            self.assertEqual((plan.restrictions, plan.fork_mode), ("", mode))

    def test_read_only_matches_the_tui_launch_and_disables_every_mcp_server(self):
        cwd = self.workdir()
        home, paths = codex_files(self, THREAD, cwd=cwd)
        argv = ["codex", "--no-daemon", "--model", "m1", "--profile", "work", "--sandbox", "danger-full-access",
                "--dangerously-bypass-approvals-and-sandbox", "resume", STALE]
        asked = []
        plan = self.plan(paths, home, argv=argv, cwd=cwd, mode="read-only",
                         codex_mcp=lambda a, c, e: asked.append((list(a), c)) or SERVERS)
        self.assertEqual(plan.status, "ready", plan.reason)
        self.assertEqual(len(asked), 1)  # asked once, with the source's launch options, in the folder the fork uses
        self.assertEqual(asked[0][0][asked[0][0].index("--profile") + 1], "work")
        self.assertEqual(asked[0][1], cwd)
        tui = module.fork_launch("codex", THREAD, ["codex", "--model", "m1", "--profile", "work"], {}, read_only=True,
                                 bridge=module.ROOT / "scripts/runtime_bridge.ts", omp_overlay=module.ROOT / "scripts/read-only-omp.yml",
                                 mcp_servers=SERVERS)
        self.assertEqual(plan.command, ["codex", "--no-daemon", *tui.argv[1:], "--cd", cwd])
        self.assertEqual(plan.cwd, cwd)
        self.assertEqual(plan.command[:4], ["codex", "--no-daemon", "fork", THREAD])
        self.assertEqual(plan.command[plan.command.index("--sandbox") + 1], "read-only")
        self.assertEqual(plan.command[plan.command.index("--ask-for-approval") + 1], "never")
        self.assertEqual(plan.command.count("--sandbox"), 1)
        self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", plan.command)
        self.assertNotIn("danger-full-access", plan.command)
        self.assertIn('mcp_servers.docs={command="false",enabled=false}', plan.command)
        self.assertIn('mcp_servers.web={url="http://127.0.0.1:1/disabled",enabled=false}', plan.command)
        self.assertIn("features.shell_tool=false", plan.command)
        self.assertEqual(plan.argv[4:], plan.command)
        self.assertEqual((plan.fork_mode, plan.after_start_keys), ("read-only", []))
        self.assertIn("read-only sandbox", plan.restrictions)

    def test_read_only_does_not_depend_on_the_recorded_policy(self):
        cwd = self.workdir()
        home, paths = codex_files(self, THREAD, turns=(turn("somethingNew", "other"),), cwd=cwd)
        self.assertEqual(self.plan(paths, home, cwd=cwd).status, "refused")
        self.assertEqual(self.plan(paths, home, cwd=cwd, mode="read-only", codex_mcp=lambda a, c, e: []).status, "ready")

    def test_a_read_only_fork_that_cannot_list_the_mcp_servers_is_refused(self):
        cwd = self.workdir()
        home, paths = codex_files(self, THREAD, cwd=cwd)

        def fail(argv, cwd, env):
            raise module.Refused("Cannot enumerate the configured Codex MCP servers. Nothing was started")
        plan = self.plan(paths, home, cwd=cwd, mode="read-only", codex_mcp=fail)
        self.assertEqual((plan.status, plan.argv, plan.command), ("refused", [], []))

    def test_an_unnameable_mcp_server_refuses_the_read_only_fork(self):
        cwd = self.workdir()
        home, paths = codex_files(self, THREAD, cwd=cwd)
        plan = self.plan(paths, home, cwd=cwd, mode="read-only", codex_mcp=lambda a, c, e: [("my.server", "stdio")])
        self.assertEqual((plan.status, plan.argv), ("refused", []))
        self.assertIn("punctuation", plan.reason)

    def test_the_mcp_query_uses_the_profile_and_refuses_when_it_fails(self):
        done = subprocess.CompletedProcess([], 0, stdout=json.dumps([{"name": "docs", "transport": {"type": "stdio"}}]))
        with patch.object(module.subprocess, "run", return_value=done) as run:
            servers = module.codex_mcp_servers(["codex", "--no-daemon", "--model", "m1", "-p", "work", "--search", "a prompt"], "/work")
        self.assertEqual(servers, [("docs", "stdio")])
        self.assertEqual(run.call_args.args[0], ["codex", "-p", "work", "mcp", "list", "--json"])
        for failure in (OSError("no codex"), subprocess.CalledProcessError(1, "codex"), subprocess.TimeoutExpired("codex", 15)):
            with patch.object(module.subprocess, "run", side_effect=failure):
                with self.assertRaises(module.Refused):
                    module.codex_mcp_servers(["codex"], "/work")
        for output in ("not json", "{}", '[{"name": "x"}]', '[{"junk": 1}]', '["x"]', '[{"name": "", "transport": {"type": "stdio"}}]',
                       '[{"name": "x", "transport": {"type": 3}}]', '[{"name": "x", "transport": "stdio"}]',
                       '[{"name": "docs", "transport": {"type": "stdio"}}, null]'):
            with patch.object(module.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout=output)):
                with self.assertRaises(module.Refused):
                    module.codex_mcp_servers(["codex"], "/work")

    def test_the_mcp_query_runs_in_the_source_folder_with_the_forks_environment(self):
        done = subprocess.CompletedProcess([], 0, stdout="[]")
        with patch.object(module.subprocess, "run", return_value=done) as run:
            module.codex_mcp_servers(["codex"], "/source folder", {"CODEX_HOME": "/codex home"})
        self.assertEqual(run.call_args.kwargs["cwd"], "/source folder")
        self.assertEqual(run.call_args.kwargs["env"]["CODEX_HOME"], "/codex home")

    def test_a_project_level_mcp_server_in_the_source_folder_is_disabled_in_the_read_only_fork(self):
        project = self.workdir()
        home, paths = codex_files(self, THREAD, cwd=project)
        (Path(project) / ".codex").mkdir()
        (Path(project) / ".codex" / "config.toml").write_text('[mcp_servers.projsrv]\ncommand = "x"\n', encoding="utf-8")

        def codex_list(command, **kwargs):
            # What `codex mcp list` does: the project's config counts only when asked from that folder.
            cwd = kwargs.get("cwd") or os.getcwd()
            entries = [{"name": "global", "transport": {"type": "stdio"}}]
            if (Path(cwd) / ".codex" / "config.toml").is_file():
                entries.append({"name": "projsrv", "transport": {"type": "stdio"}})
            return subprocess.CompletedProcess(command, 0, stdout=json.dumps(entries))

        raw = terminal(["codex", "--no-daemon"], app="codex", cwd=project)
        with patch.object(module.subprocess, "run", side_effect=codex_list):
            plan = module.plan_fork(raw, {"CODEX_HOME": home}, list_paths=lambda pid: paths, mode="read-only")
        self.assertEqual(plan.status, "ready", plan.reason)
        self.assertIn('mcp_servers.projsrv={command="false",enabled=false}', plan.command)
        self.assertIn('mcp_servers.global={command="false",enabled=false}', plan.command)

    def test_the_folder_is_pinned_so_the_listed_servers_are_the_ones_the_child_loads(self):
        # --cd on the source: that folder is asked, passed on, started in and compared with the recorded one.
        launch_dir, process_dir = self.workdir(), self.workdir()
        home, paths = codex_files(self, THREAD, cwd=launch_dir)
        asked = []
        argv = ["codex", "--no-daemon", "--cd", launch_dir, "resume", STALE]
        plan = self.plan(paths, home, argv=argv, cwd=process_dir, mode="read-only",
                         codex_mcp=lambda a, c, e: asked.append(c) or [])
        self.assertEqual(plan.status, "ready", plan.reason)
        self.assertEqual(asked, [launch_dir])
        self.assertEqual(plan.command[-2:], ["--cd", launch_dir])
        self.assertEqual(plan.cwd, launch_dir)
        self.assertEqual(plan.argv[3], launch_dir)  # the wrapper starts in it too
        for spelling in (["-C", launch_dir], [f"--cd={launch_dir}"], [f"-C{launch_dir}"]):
            plan = self.plan(paths, home, argv=["codex", *spelling], cwd=process_dir, mode="read-only", codex_mcp=lambda a, c, e: [])
            self.assertEqual((plan.status, plan.command[-1]), ("ready", launch_dir), spelling)
        # The last --cd wins, and another option's value is not a flag.
        plan = self.plan(paths, home, argv=["codex", "--cd", process_dir, "-C", launch_dir, "--name", "-C"], cwd=process_dir,
                         mode="read-only", codex_mcp=lambda a, c, e: [])
        self.assertEqual((plan.status, plan.command[-1]), ("ready", launch_dir), plan.reason)

    def test_without_cd_the_process_folder_is_passed_explicitly(self):
        cwd = self.workdir()
        home, paths = codex_files(self, THREAD, cwd=cwd)
        plan = self.plan(paths, home, cwd=cwd, mode="read-only", codex_mcp=lambda a, c, e: [])
        self.assertEqual(plan.command[-2:], ["--cd", cwd])

    def test_a_conversation_recorded_elsewhere_is_refused_for_read_only(self):
        cwd, elsewhere = self.workdir(), self.workdir()
        for label, files in (("turns and header", codex_files(self, THREAD, cwd=elsewhere)),
                             ("a newer turn than the header", codex_files(self, THREAD, cwd=elsewhere, meta_cwd=cwd))):
            home, paths = files
            with self.subTest(label):
                plan = self.plan(paths, home, cwd=cwd, mode="read-only", codex_mcp=lambda a, c, e: [])
                self.assertEqual((plan.status, plan.argv, plan.command), ("refused", [], []))
                self.assertIn("recorded in", plan.reason)
        # With --cd the recorded folder is compared with that folder, not the process's.
        home, paths = codex_files(self, THREAD, cwd=elsewhere)
        plan = self.plan(paths, home, argv=["codex", "--cd", cwd], cwd=elsewhere, mode="read-only", codex_mcp=lambda a, c, e: [])
        self.assertEqual(plan.status, "refused")

    def test_the_header_folder_counts_when_no_turn_recorded_one_and_a_symlink_is_the_same_folder(self):
        cwd = self.workdir()
        link = Path(self.workdir()) / "link"
        link.symlink_to(cwd)
        home, paths = codex_files(self, THREAD, turns=(), cwd=cwd)
        self.assertEqual(self.plan(paths, home, cwd=str(link), mode="read-only", codex_mcp=lambda a, c, e: []).status, "ready")
        home, paths = codex_files(self, THREAD, turns=(turn(),), meta_cwd=cwd)  # turns without a folder: the header's stands
        self.assertEqual(self.plan(paths, home, cwd=cwd, mode="read-only", codex_mcp=lambda a, c, e: []).status, "ready")

    def test_a_folder_that_cannot_be_proven_is_refused_for_read_only(self):
        cwd = self.workdir()
        home, paths = codex_files(self, THREAD)  # records no folder at all
        for argv in (None, ["codex", "--cd", "relative/dir"], ["codex", "--cd", "/nonexistent/folder"], ["codex", "--cd"]):
            with self.subTest(argv=argv):
                if argv and argv[-1] != "--cd":
                    home, paths = codex_files(self, THREAD, cwd=cwd)
                plan = self.plan(paths, home, argv=argv, cwd=cwd, mode="read-only", codex_mcp=lambda a, c, e: [])
                self.assertEqual((plan.status, plan.argv), ("refused", []))
                self.assertIn("Nothing was started", plan.reason)

    def test_normal_and_message_forks_do_not_depend_on_the_recorded_folder(self):
        cwd, elsewhere = self.workdir(), self.workdir()
        home, paths = codex_files(self, THREAD, cwd=elsewhere)
        for mode in ("fork", "message"):
            plan = self.plan(paths, home, cwd=cwd, argv=["codex", "--cd", "relative"], mode=mode)
            self.assertEqual(plan.status, "ready", plan.reason)
            self.assertNotIn("--cd", plan.command)
            self.assertEqual(plan.cwd, cwd)

    def test_from_message_is_the_normal_fork_plus_the_picker_keys(self):
        home, paths = codex_files(self, THREAD)
        normal, message = self.plan(paths, home), self.plan(paths, home, mode="message")
        self.assertEqual(message.status, "ready", message.reason)
        self.assertEqual(message.command, normal.command)
        self.assertEqual((message.fork_mode, message.after_start_keys), ("message", ["ctrl+t", "esc"]))

    def test_the_native_picker_is_never_opened_for_the_other_kinds(self):
        for mode in ("read-only", "message"):
            with self.subTest(mode=mode):
                plan = self.plan([], "/unused", argv=["codex", "--no-daemon"], mode=mode, codex_mcp=lambda a, c, e: [])
                self.assertEqual((plan.status, plan.argv, plan.command), ("refused", [], []))
                self.assertIn("Use the plain fork", plan.reason)
        self.assertEqual(self.plan([], "/unused", argv=["codex"]).status, "awaiting_selection")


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
        self.assertIn("not running Claude Code, Codex, Grok, Cursor Agent or Antigravity", plan.reason)

    def test_other_harnesses_are_refused_before_any_pane(self):
        for argv in (["omp"], ["pi"], ["opencode"], ["copilot"]):
            with self.subTest(argv=argv):
                plan = self.plan(terminal(argv, app=None))
                self.assertEqual(plan.status, "refused")
                self.assertEqual(plan.argv, [])
                self.assertIn("cannot be forked from the Herdr app", plan.reason)
        for argv in (["hermes"],):
            with self.subTest(argv=argv):
                self.assertIn("unavailable", self.plan(terminal(argv, app=None)).reason)

    def test_reported_agent_must_match_the_process(self):
        plan = self.plan(terminal(["codex"], app="claude-code"))
        self.assertEqual(plan.status, "refused")


class BackwardLinesTests(unittest.TestCase):
    def file(self, text):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "log.jsonl"
        path.write_bytes(text)
        return path

    def test_yields_every_line_newest_first_across_chunk_boundaries(self):
        lines = [("line %d " % number + "x" * (number % 37)).encode() for number in range(300)]
        path = self.file(b"\n".join(lines) + b"\n")
        with patch.object(module.BackwardLines, "CHUNK", 64):
            reader = module.BackwardLines(path)
            got = list(reader)
        self.assertEqual(got, [b""] + lines[::-1])
        self.assertTrue(reader.complete)

    def test_the_limit_stops_the_scan_and_never_yields_a_cut_line(self):
        lines = [b"entry %04d" % number for number in range(500)]
        path = self.file(b"\n".join(lines) + b"\n")
        with patch.object(module.BackwardLines, "CHUNK", 100):
            reader = module.BackwardLines(path, limit=1000)
            got = list(reader)
        self.assertFalse(reader.complete)
        self.assertTrue(set(got) <= set(lines) | {b""})
        self.assertEqual(got[1], lines[-1])
        self.assertLess(len(got), len(lines))

    def test_a_caller_that_stops_early_reads_only_what_it_needs(self):
        path = self.file(b"old\n" * 100000 + b"newest\n")
        reader = module.BackwardLines(path)
        iterator = iter(reader)
        self.assertEqual([next(iterator), next(iterator)], [b"", b"newest"])
        self.assertFalse(reader.complete)

    def test_empty_files_and_files_without_a_final_newline(self):
        reader = module.BackwardLines(self.file(b""))
        self.assertEqual(list(reader), [b""])
        self.assertTrue(reader.complete)
        self.assertEqual(list(module.BackwardLines(self.file(b"a\nb"))), [b"b", b"a"])

    def test_a_missing_file_is_a_refusal(self):
        with self.assertRaises(module.Refused):
            list(module.BackwardLines("/nonexistent/file"))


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

    def test_the_plan_always_names_its_kind_and_extras(self):
        _, plan = self.run_main("plan", "--snapshot-json", json.dumps(terminal(["/bin/zsh"], app=None)))
        self.assertEqual((plan["fork_mode"], plan["restrictions"], plan["after_start_keys"]), ("fork", "", []))

    def test_mode_selects_the_kind_and_unknown_kinds_are_rejected(self):
        raw = json.dumps(terminal(["claude"], app="claude-code"))
        for mode in module.FORK_MODES:
            code, plan = self.run_main("plan", "--snapshot-json", raw, "--mode", mode)
            self.assertEqual(code, 0)
            self.assertEqual(plan["status"], "refused")  # no Claude session files: refused, but the kind is parsed
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            module.main(["plan", "--snapshot-json", raw, "--mode", "write"])

    def test_unparseable_input_is_a_refusal_not_a_crash(self):
        code, plan = self.run_main("plan", "--snapshot-json", "{nope")
        self.assertEqual(code, 0)
        self.assertEqual(plan["status"], "refused")


if __name__ == "__main__":
    unittest.main()
