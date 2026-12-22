"""Grok, Cursor Agent and Antigravity in the Herdr app fork engine (synthetic IDs and paths only)."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile
import textwrap
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import herdr_app_fork as engine  # noqa: E402
import herdr_app_harnesses as harness  # noqa: E402
from native_sessions import NativeSessionError  # noqa: E402

GROK_EXE = "/home/u/.grok/downloads/agent-host-2.0.25-macos-aarch64"  # what the kernel started for a Grok pane
PID = 4242
SOURCE = "01a00000-0000-7000-8000-00000000c001"
OTHER = "01a00000-0000-7000-8000-00000000c002"
CHILD = "01a00000-0000-7000-8000-00000000c003"
STARTED = "Sun Dec 20 16:59:54 2026"  # as `ps` prints it, in UTC
STARTED_MICROS = 1797785994000000  # the same instant, as the harness stamps it


def terminal(argv, *, app=None, state="idle", cwd="/", pid=PID, name=None):
    status = {"app": app, "state": state} if app or state else None
    return {"address": "t9", "state": "live", "argv": ["/bin/zsh", "-l"],
            "foreground": {"argv": argv, "cwd": cwd, "name": name or Path(argv[0]).name, "pid": pid},
            "status": status}


def program(root: Path, name: str) -> str:
    path = root / "bin" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


def grok_screen(label=None, model="Grok 4.7 (high)", width=80):
    """The bottom of a Grok window: the input box's border carries the model and, unless it is Agent, the mode."""
    title = model + (f" · {label}" if label else "")
    edge = f" {title} ─╯"
    return "\n".join(["  Hooks loaded with 7 errors. See /hooks or grok inspect.", "  ╭" + "─" * (width - 4) + "╮",
                      "  │" + " ❯".ljust(width - 4) + "│", "  ╰" + "─" * (width - 3 - len(edge)) + edge,
                      "  Shift+Tab:mode  │  Ctrl+.:shortcuts      [unified]", ""])


def agy_screen(label="auto", model="Gemini Neon · high"):
    """The bottom of an Antigravity window: the footer's right side carries the mode, except in the Shift+Tab stop with no label."""
    right = f"{label} · {model}" if label else model
    return "\n".join(["> Auto mode: edits & safe commands auto-approved (shift+tab to cycle)", "─" * 100,
                      "? for shortcuts" + " " * (85 - len(right)) + right, ""])


def cursor_screen(working=False, tip=True, composer=True, prompt=False):
    """The bottom of a Cursor Agent window. A running turn shows a braille spinner line above the input box."""
    rule = " " + "▄" * 120
    lines = ["  $ ls 1s", "  done"]
    if working:
        lines += ["    ctrl+b twice to send to background", " ⠠⠛ Running  62 tokens"]
    if tip:
        lines.append("    Tip: Cursor CLI is now Grok Build! Run `cursor-agent update` to switch.")
    if prompt:
        lines += ["  Run this command?", "  → Run (once) (y)", "  Skip (esc)"]
    elif composer:
        lines += [rule, "  → Add a follow-up", " " + "▀" * 120]
    lines += ["  Grok 4.7 256K High Fast · MAX · 7.9%    Run Everything", "  /work"]
    return "\n".join(lines) + "\n"


class Workspace(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(os.path.realpath(self.folder.name))
        self.cwd = self.root / "work"
        self.cwd.mkdir()
        self.paths: list[str] = []

    def plan(self, raw, *, executable, env=None, **options):
        options.setdefault("start_time", lambda pid: STARTED)
        return engine.plan_fork(raw, env or {}, list_paths=lambda pid: self.paths, executable_of=lambda pid: executable, **options)


# --- Which program is it ---------------------------------------------------------------------------------------

class ProgramTests(unittest.TestCase):
    def test_the_started_program_decides_not_the_name_in_argv(self):
        grok = GROK_EXE
        cursor = "/opt/homebrew/Caskroom/cursor-cli/2026.12.04-abc/dist-package/node"
        agy = "/opt/homebrew/Caskroom/antigravity-cli/1.5.26,1/antigravity"
        index = "/opt/homebrew/Caskroom/cursor-cli/2026.12.04-abc/dist-package/index.js"
        cases = (
            (["/home/u/.local/bin/cursor-agent"], grok, "grok"),  # the link that leads to Grok
            (["/home/u/.local/bin/grok"], grok, "grok"),
            (["/opt/homebrew/bin/cursor-agent", "--use-system-ca", index, "--resume", SOURCE], cursor, "cursor"),
            ([agy, "--dangerously-skip-permissions"], agy, "agy"),
            ([agy], agy + ".1797857029434842000.old", "agy"),  # the program updated itself while the pane ran
            ([agy], agy + ".bak", None),
            (["/opt/homebrew/bin/cursor-agent"], cursor, None),  # a node under cursor-cli without its script is not proof
            (["/bin/zsh"], "/bin/zsh", None),
            (["/home/u/.local/bin/grok"], "/usr/local/bin/other-agent-host", None),
        )
        for argv, executable, expected in cases:
            with self.subTest(argv=argv[:1], executable=executable):
                process = {"pid": PID, "argv": argv}
                self.assertEqual(harness.program_product(process, lambda pid: executable), expected)

    def test_a_cursor_name_that_runs_grok_is_planned_as_grok(self):
        grok = GROK_EXE
        raw = terminal(["/home/u/.local/bin/cursor-agent"], app="grok")
        plan = engine.plan_fork(raw, {}, list_paths=lambda pid: [], executable_of=lambda pid: grok)
        self.assertEqual(plan.agent, "grok")

    def test_an_unverifiable_program_is_refused_for_the_named_harnesses(self):
        for argv in (["/opt/homebrew/bin/cursor-agent"], ["/home/u/.local/bin/grok"]):
            with self.subTest(argv=argv):
                plan = engine.plan_fork(terminal(argv), {}, executable_of=lambda pid: "/bin/zsh")
                self.assertEqual(plan.status, "refused")
                self.assertIn("could not be verified", plan.reason)
                self.assertEqual(plan.argv, [])

    def test_a_failed_program_lookup_is_a_refusal_not_a_guess(self):
        def fail(pid):
            raise engine.Refused("Cannot look up the program the pane is running (lsof failed). Nothing was started")
        plan = engine.plan_fork(terminal(["/home/u/.local/bin/grok"]), {}, executable_of=fail)
        self.assertEqual(plan.status, "refused")
        self.assertIn("Cannot look up", plan.reason)

    def test_shells_and_other_harnesses_are_not_looked_up(self):
        def fail(pid):
            raise AssertionError("lsof must not run for a pane that is not one of these harnesses")
        for argv in (["/bin/zsh", "-l"], ["omp"], ["pi"], ["opencode"]):
            self.assertEqual(engine.plan_fork(terminal(argv), {}, executable_of=fail).status, "refused")

    def test_the_reported_app_names_are_hints_only(self):
        grok = GROK_EXE
        raw = terminal(["/home/u/.local/bin/grok"], app="claude-code")
        plan = engine.plan_fork(raw, {}, list_paths=lambda pid: [], executable_of=lambda pid: grok)
        self.assertEqual(plan.status, "refused")
        self.assertNotEqual(plan.agent, "grok")


# --- Grok ---------------------------------------------------------------------------------------------------------

class GrokTests(Workspace):
    def setUp(self):
        super().setUp()
        self.home = self.root / "grok-home"
        self.grok_exe = program(self.root / ".grok/downloads", "agent-host-2.0.25-macos-aarch64")
        self.exe = str(self.root / "bin" / "grok")  # the launcher on PATH: a link to the agent host
        os.makedirs(self.root / "bin", exist_ok=True)
        os.symlink(self.grok_exe, self.exe)
        self.rows = [{"session_id": SOURCE, "pid": PID, "pid_start": STARTED_MICROS, "cwd": str(self.cwd),
                      "opened_at": "2026-12-20T17:00:00Z"}]
        self.write(mode=None)
        self.paths = [f"{self.home}/agent-host/session-leases/{SOURCE}.lock"]

    def write(self, mode, root="1eb4ed40870f1f08"):
        self.home.mkdir(exist_ok=True)
        (self.home / "active_sessions.json").write_text(json.dumps(self.rows), encoding="utf-8")
        folder = self.home / "agent-host" / "sessions" / SOURCE
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "meta.json").write_text(json.dumps({"sessionId": SOURCE, "latestRootBlobIdHex": root}), encoding="utf-8")
        picked = folder / "grok-picked-mode"
        if mode is None:
            picked.unlink(missing_ok=True)
        else:
            picked.write_text(mode, encoding="utf-8")

    def plan_grok(self, argv=None, **options):
        argv = argv or [self.exe]
        raw = terminal(argv, app="grok", cwd=str(self.cwd))
        options.setdefault("env", {"PATH": str(self.root / "bin")})
        options.setdefault("screen", grok_screen())
        return self.plan(raw, executable=self.grok_exe, **options)

    def test_forks_the_conversation_the_process_holds_not_the_one_on_argv(self):
        plan = self.plan_grok([self.exe, "--resume", OTHER, "--fork-session"])
        self.assertEqual(plan.status, "ready", plan.reason)
        self.assertEqual(plan.agent, "grok")
        self.assertEqual(plan.source_session_id, SOURCE)
        self.assertEqual(plan.command, [self.exe, "--resume", SOURCE, "--fork-session", "--permission-mode", "default"])
        self.assertNotIn(OTHER, plan.command)
        self.assertIsNone(plan.child_session_id)  # Grok picks the child ID itself
        self.assertEqual(plan.argv[:4], ["/bin/sh", "-c", 'cd "$0" && exec "$@"', str(self.cwd)])
        self.assertEqual(plan.argv[4:], plan.command)

    def test_read_only_and_message_forks_are_refused_like_the_tui_plugin(self):
        for mode in ("read-only", "message"):
            with self.subTest(mode=mode):
                plan = self.plan_grok(mode=mode)
                self.assertEqual((plan.status, plan.argv, plan.command), ("refused", [], []))
                self.assertIn("Grok", plan.reason)
                self.assertIn("Nothing was started", plan.reason)
        self.assertEqual(self.plan_grok(mode="fork").status, "ready")

    def test_the_command_starts_the_launcher_the_source_was_started_with_never_a_bare_name(self):
        self.assertEqual(self.plan_grok().command[0], self.exe)
        # A shell starts `grok` with the bare name as argv[0]: the launcher is found by name and proven to be the same file.
        bare = self.plan_grok(["grok", "--yolo"], screen=grok_screen("always-approve"))
        self.assertEqual(bare.status, "ready", bare.reason)
        self.assertEqual(bare.command[0], self.exe)
        self.assertEqual(bare.command[4:], ["--always-approve"])

    def test_a_launcher_that_is_not_the_program_the_kernel_started_is_not_used(self):
        other = program(self.root / "elsewhere", "grok")  # a different program with the same name, first on PATH
        for argv, env in (([other], {"PATH": str(self.root / "bin")}), (["grok"], {"PATH": str(Path(other).parent)}),
                          (["grok"], {"PATH": ""})):
            with self.subTest(argv=argv, path=env["PATH"][-12:]):
                with unittest.mock.patch.object(harness, "search_dirs", lambda e, env=env: [d for d in env["PATH"].split(os.pathsep) if d]):
                    plan = self.plan_grok(argv, env=env)
                self.assertEqual(plan.status, "refused")
                self.assertIn("no longer available", plan.reason)

    def test_a_cursor_named_link_to_the_grok_program_is_a_grok_launcher(self):
        link = str(self.root / "bin" / "cursor-agent")
        os.symlink(self.grok_exe, link)
        plan = self.plan_grok([link])
        self.assertEqual((plan.status, plan.agent, plan.command[0]), ("ready", "grok", link))

    def test_model_and_effort_are_copied_and_prompts_are_not(self):
        plan = self.plan_grok([self.exe, "--model", "grok-x", "--effort", "high", "--system-prompt", "secret", "do the thing"])
        self.assertEqual(plan.command[1:], ["--resume", SOURCE, "--fork-session", "--model", "grok-x", "--effort", "high",
                                            "--permission-mode", "default"])

    def test_the_other_permission_options_on_the_launch_arguments_are_copied_in_their_documented_spelling(self):
        plan = self.plan_grok([self.exe, "--yolo", "--sandbox", "strict", "--deny", "Bash(rm:*)", "--allowedTools", "Read", "--tools",
                               "Read,Grep", "--disallowed-tools", "Bash"], screen=grok_screen("always-approve"))
        self.assertEqual(plan.command[4:], ["--sandbox", "strict", "--deny", "Bash(rm:*)", "--allow", "Read", "--tools", "Read,Grep",
                                            "--disallowed-tools", "Bash", "--always-approve"])

    def test_the_mode_on_the_screen_decides_not_the_one_on_the_launch_arguments(self):
        # Started with --yolo, then cycled with Shift+Tab to Agent: the fork must not be wider than the window.
        for argv in ([self.exe, "--yolo"], [self.exe, "--always-approve", "--permission-mode", "plan"], [self.exe, "--permission-mode=auto"]):
            with self.subTest(argv=argv[1:]):
                plan = self.plan_grok(argv, screen=grok_screen())
                self.assertEqual(plan.status, "ready", plan.reason)
                self.assertEqual(plan.command[4:], ["--permission-mode", "default"])
                self.assertEqual(plan.mode, "agent")
        plan = self.plan_grok([self.exe, "--permission-mode", "auto"], screen=grok_screen("auto-review"))
        self.assertEqual((plan.command[4:], plan.mode), (["--permission-mode", "auto"], "auto-review"))

    def test_every_window_mode_maps_to_options_that_are_not_wider(self):
        for label, picked, expected in ((None, None, ["--permission-mode", "default"]), ("always-approve", None, ["--always-approve"]),
                                        ("auto-review", None, ["--permission-mode", "auto"]), ("plan", "plan", ["--permission-mode", "plan"]),
                                        ("ask", "ask", [])):
            with self.subTest(label=label):
                self.write(mode=picked)
                plan = self.plan_grok([self.exe, "--yolo"], screen=grok_screen(label))
                self.assertEqual((plan.status, plan.command[4:]), ("ready", expected), plan.reason)
                self.assertEqual(plan.mode, label or "agent")

    def test_a_window_mode_that_disagrees_with_the_recorded_one_is_refused(self):
        for label, picked in (("plan", None), ("ask", "plan"), (None, "plan"), ("always-approve", "ask"), ("auto-review", "plan")):
            with self.subTest(label=label, picked=picked):
                self.write(mode=picked)
                plan = self.plan_grok([self.exe, "--yolo"], screen=grok_screen(label))
                self.assertEqual((plan.status, plan.argv), ("refused", []))
                self.assertIn("does not match", plan.reason)

    def test_a_screen_that_does_not_show_the_mode_is_refused(self):
        lines = grok_screen().splitlines()
        no_box_line = "\n".join([lines[0], lines[3], lines[4]])  # the bottom edge with no `│ ... │` line above it
        misaligned = "\n".join([lines[0], lines[1], "  │ ❯ 안녕 │", lines[3], lines[4]])  # a box line, not as wide as the edge
        not_a_box_line = "\n".join([lines[0], lines[1], "x" * 80, lines[3], lines[4]])  # as wide as the edge, but not a box line
        not_an_edge = lines[3].replace("╰", "─").replace("╯", "─")
        for name, screen in (("not read", None), ("empty", ""), ("unknown mode", grok_screen("turbo")),
                             ("two suffixes", grok_screen("plan · extra")), ("another program's box", grok_screen(model="Other 1.0")),
                             ("no box", "just text\nmore text\n"), ("no box line above the edge", no_box_line),
                             ("a box line of another width", misaligned), ("a line of the same width that is no box line", not_a_box_line),
                             ("an edge that is not a corner", "\n".join([*lines[:3], not_an_edge, lines[4]]))):
            with self.subTest(name):
                plan = self.plan_grok([self.exe, "--yolo"], screen=screen)
                self.assertEqual((plan.status, plan.argv), ("refused", []))
                self.assertIn("approval mode", plan.reason)

    def test_a_title_cut_short_by_a_narrow_pane_is_refused_not_read_as_agent(self):
        for tail in ("  ╰─ Grok 4.7 (high) ·…─╯", "  ╰───── Grok 4.7 (high) · … ─╯", "  ╰─ Grok 4.7 (hi… ─╯"):
            with self.subTest(tail=tail):
                plan = self.plan_grok(screen="  ╭────────╮\n  │ ❯      │\n" + tail + "\n                [unified]\n")
                self.assertEqual((plan.status, plan.argv), ("refused", []))

    def test_typed_wide_characters_do_not_hide_the_box(self):
        lines = grok_screen("plan").splitlines()
        typed = " ❯ 안녕하세요"
        lines[2] = "  │" + typed + " " * (76 - harness.display_width(typed)) + "│"  # two columns per Korean character
        self.write(mode="plan")
        plan = self.plan_grok([self.exe, "--yolo"], screen="\n".join(lines))
        self.assertEqual((plan.status, plan.mode), ("ready", "plan"), plan.reason)

    def test_a_fake_border_in_the_output_above_the_real_one_is_ignored(self):
        fake = grok_screen("always-approve").splitlines()[1:4]  # a whole fake box, printed by a program, scrolled up
        for rows in (3, 12):
            with self.subTest(rows_between=rows):
                screen = "\n".join(fake + [f"output {n}" for n in range(rows)]) + "\n" + grok_screen()
                plan = self.plan_grok([self.exe, "--yolo"], screen=screen)
                self.assertEqual((plan.status, plan.command[4:]), ("ready", ["--permission-mode", "default"]), plan.reason)
                self.assertEqual(plan.mode, "agent")

    def test_a_fake_border_as_the_bottom_line_cannot_widen_a_launch_without_the_widest_switch(self):
        fake_edge = grok_screen("always-approve").splitlines()[3]
        for argv in ([self.exe], [self.exe, "--permission-mode", "default"], [self.exe, "--permission-mode", "plan"]):
            with self.subTest(argv=argv[1:]):
                # printed under the real chrome, with and without a box line above it
                for screen in (grok_screen() + fake_edge + "\n", grok_screen().splitlines()[2] + "\n" + fake_edge + "\n"):
                    plan = self.plan_grok(argv, screen=screen)
                    self.assertEqual((plan.status, plan.argv), ("refused", []))
        # a real-looking box that says Always-approve is refused too when the launch had no way to be there
        plan = self.plan_grok([self.exe], screen=grok_screen("always-approve"))
        self.assertEqual(plan.status, "refused")
        self.assertIn("Always-approve", plan.reason)
        self.assertIn("`--always-approve`", plan.reason)

    def test_the_screen_mode_has_to_be_within_what_the_launch_arguments_allow(self):
        # (launch arguments, recorded mode, window label) -> allowed?
        cases = (
            ([], None, None, True),  # nothing declared: Grok starts in Agent
            ([], None, "auto-review", False), ([], None, "always-approve", False),
            ([], "plan", "plan", True), ([], "ask", "ask", True),
            (["--permission-mode", "plan"], None, None, False),  # launched in Plan, shown Agent
            (["--permission-mode", "plan"], "plan", "plan", True), (["--permission-mode", "plan"], "ask", "ask", True),
            (["--permission-mode", "default"], None, "auto-review", False),
            (["--permission-mode", "auto"], None, "auto-review", True), (["--permission-mode", "auto"], None, None, True),
            (["--permission-mode", "auto"], None, "always-approve", False),
            (["--permission-mode", "dontAsk"], None, None, False), (["--permission-mode", "acceptEdits"], None, "auto-review", False),
            (["--permission-mode", "bypassPermissions"], None, "always-approve", True),
            (["--yolo"], None, "always-approve", True), (["--always-approve"], None, "auto-review", True),
            (["--yolo", "--permission-mode", "plan"], None, "always-approve", True),
        )
        for argv, picked, label, allowed in cases:
            with self.subTest(argv=argv, picked=picked, label=label):
                self.write(mode=picked)
                plan = self.plan_grok([self.exe, *argv], screen=grok_screen(label))
                self.assertEqual(plan.status, "ready" if allowed else "refused", plan.reason)
                if not allowed:
                    self.assertIn("wider than this Grok was started with", plan.reason)
                    self.assertEqual(plan.argv, [])
                else:
                    self.assertEqual(plan.mode, label or "agent")

    def test_the_widest_switch_is_never_added_to_a_launch_that_did_not_have_it(self):
        for argv in ([self.exe], [self.exe, "--permission-mode", "auto"], [self.exe, "--permission-mode", "default"]):
            for label in (None, "auto-review", "plan"):
                self.write(mode="plan" if label == "plan" else None)
                plan = self.plan_grok(argv, screen=grok_screen(label))
                self.assertNotIn("--always-approve", plan.command)

    def test_a_narrower_window_than_the_launch_narrows_the_fork(self):
        for argv, label, expected in (([self.exe, "--yolo"], None, ["--permission-mode", "default"]),
                                      ([self.exe, "--yolo"], "auto-review", ["--permission-mode", "auto"]),
                                      ([self.exe, "--always-approve"], "plan", ["--permission-mode", "plan"])):
            with self.subTest(argv=argv[1:], label=label):
                self.write(mode="plan" if label == "plan" else None)
                plan = self.plan_grok(argv, screen=grok_screen(label))
                self.assertEqual((plan.status, plan.command[4:]), ("ready", expected), plan.reason)

    def test_no_options_means_only_the_window_mode(self):
        plan = self.plan_grok()
        self.assertEqual(plan.command[4:], ["--permission-mode", "default"])
        self.assertIn("approval mode copied from the window: agent", plan.note)

    def test_unknown_or_malformed_option_values_are_refused(self):
        for argv in ([self.exe, "--permission-mode", "yolo"], [self.exe, "--permission-mode"], [self.exe, "--sandbox", "a b"],
                     [self.exe, "--deny", "x\ny"], [self.exe, "--tools", ""]):
            with self.subTest(argv=argv[1:]):
                plan = self.plan_grok(argv)
                self.assertEqual(plan.status, "refused")
                self.assertEqual(plan.argv, [])

    def test_an_option_value_is_never_read_as_a_switch(self):
        plan = self.plan_grok([self.exe, "--model", "--yolo", "--system-prompt", "--always-approve"])
        self.assertNotIn("--always-approve", plan.command)

    def test_the_sessions_picked_mode_is_known_or_refused(self):
        for mode, label in (("default", None), ("plan", "plan"), ("ask", "ask")):
            with self.subTest(mode=mode):
                self.write(mode=mode)
                plan = self.plan_grok([self.exe, "--yolo"], screen=grok_screen(label))
                self.assertEqual(plan.status, "ready", plan.reason)
        self.write(mode="turbo")
        self.assertEqual(self.plan_grok().status, "refused")

    def test_several_leases_cannot_be_told_apart(self):
        self.paths.append(f"{self.home}/agent-host/session-leases/{OTHER}.lock")
        self.rows.append({**self.rows[0], "session_id": OTHER})
        self.write(mode=None)
        plan = self.plan_grok()
        self.assertEqual(plan.status, "refused")
        self.assertIn("several conversations", plan.reason)

    def test_no_lease_means_another_process_owns_the_conversation(self):
        self.paths = []
        self.assertIn("No Grok conversation is held", self.plan_grok().reason)

    def test_the_record_must_name_the_held_session_once(self):
        for rows in ([], [{**self.rows[0], "session_id": OTHER}], [self.rows[0], {**self.rows[0], "session_id": OTHER}],
                     [{**self.rows[0], "pid": PID + 1}]):
            with self.subTest(rows=len(rows)):
                self.rows = rows
                self.write(mode=None)
                self.assertEqual(self.plan_grok().status, "refused")

    def test_a_record_from_another_start_of_the_pid_is_stale(self):
        self.rows[0]["pid_start"] = STARTED_MICROS + 60_000_000
        self.write(mode=None)
        self.assertIn("stale", self.plan_grok().reason)
        self.rows[0]["pid_start"] = STARTED_MICROS + 1_500_000  # `ps` has one-second resolution
        self.write(mode=None)
        self.assertEqual(self.plan_grok().status, "ready")

    def test_a_session_opened_elsewhere_is_refused(self):
        self.rows[0]["cwd"] = str(self.root)
        self.write(mode=None)
        self.assertIn("another folder", self.plan_grok().reason)

    def test_a_conversation_without_messages_has_nothing_to_fork(self):
        for root in ("", hashlib.sha256(b"").hexdigest()):
            with self.subTest(root=root[:6]):
                self.write(mode=None, root=root)
                self.assertIn("no saved messages", self.plan_grok().reason)

    def test_a_working_or_blocked_source_is_refused(self):
        for state in ("working", "blocked"):
            raw = terminal([self.exe], app="grok", state=state, cwd=str(self.cwd))
            plan = self.plan(raw, executable=self.grok_exe, env={"PATH": str(self.root / "bin")})
            self.assertEqual(plan.status, "refused")
            self.assertIn("idle", plan.reason)

    def test_unreadable_records_are_refused(self):
        (self.home / "active_sessions.json").write_text("{", encoding="utf-8")
        self.assertEqual(self.plan_grok().status, "refused")


# --- Cursor Agent ------------------------------------------------------------------------------------------------

CURSOR_EXE = "/opt/homebrew/Caskroom/cursor-cli/2026.12.04-abc/dist-package/node"
CURSOR_INDEX = "/opt/homebrew/Caskroom/cursor-cli/2026.12.04-abc/dist-package/index.js"


class CursorTests(Workspace):
    def setUp(self):
        super().setUp()
        self.config = self.root / "cursor-config"
        self.exe = program(self.root, "cursor-agent")
        self.bucket = harness._workspace_bucket(str(self.cwd))
        self.meta = {"agentId": SOURCE, "latestRootBlobId": "ab" * 20, "name": "Chat", "mode": "default",
                     "isRunEverything": True, "approvalMode": "unrestricted", "createdAt": 1, "lastUsedModel": "m",
                     "blobEncryptionKey": "k"}
        self.configured("unrestricted")
        self.store(SOURCE)
        self.paths = [f"{self.config}/chats/{self.bucket}/{SOURCE}/store.db"]
        self.copies: list[str] = []

    def configured(self, approval):
        self.config.mkdir(exist_ok=True)
        (self.config / "cli-config.json").write_text(json.dumps({"approvalMode": approval} if approval else {}), encoding="utf-8")

    def store(self, chat, bucket=None):
        folder = self.config / "chats" / (bucket or self.bucket) / chat
        folder.mkdir(parents=True, exist_ok=True)
        database = sqlite3.connect(folder / "store.db")
        database.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
        database.execute("DELETE FROM meta")
        database.execute("INSERT INTO meta VALUES ('0', ?)", (json.dumps(self.meta).encode().hex(),))
        database.commit()
        database.close()
        os.utime(folder / "store.db", (1, 1))  # long idle

    def copy(self, source, *, cwd, environment):
        self.copies.append(source)
        self.assertEqual(environment, {"CURSOR_CONFIG_DIR": str(self.config)})
        return CHILD

    def plan_cursor(self, argv=None, state=None, **options):
        argv = argv or [self.exe, "--use-system-ca", CURSOR_INDEX, "--resume", OTHER]
        raw = terminal(argv, app=None, state=state, cwd=str(self.cwd), name="node")
        options.setdefault("cursor_copy", self.copy)
        options.setdefault("screen", cursor_screen())
        # Pretend the program is the node under cursor-cli.
        return self.plan(raw, executable=CURSOR_EXE, **options)

    def test_read_only_and_message_forks_are_refused_before_the_chat_is_copied(self):
        for mode in ("read-only", "message"):
            for commit in (False, True):
                with self.subTest(mode=mode, commit=commit):
                    plan = self.plan_cursor(commit=commit, mode=mode)
                    self.assertEqual((plan.status, plan.argv, plan.command), ("refused", [], []))
                    self.assertIn("Cursor", plan.reason)
                    self.assertEqual(self.copies, [])

    def test_the_plan_alone_copies_nothing(self):
        plan = self.plan_cursor()
        self.assertEqual(plan.status, "commit_required", plan.reason)
        self.assertEqual((plan.argv, plan.command), ([], []))
        self.assertEqual(plan.source_session_id, SOURCE)
        self.assertEqual(self.copies, [])

    def test_committing_copies_the_held_chat_and_resumes_the_copy(self):
        plan = self.plan_cursor(commit=True)
        self.assertEqual(plan.status, "ready", plan.reason)
        self.assertEqual(self.copies, [SOURCE])  # not the chat on argv
        self.assertEqual(plan.child_session_id, CHILD)
        self.assertEqual(plan.command, [self.exe, "--resume", CHILD, "--force"])
        self.assertEqual(plan.argv[4:], plan.command)
        self.assertIn("mode default", plan.note)

    def test_the_real_store_copy_makes_a_new_chat_and_leaves_the_source_alone(self):
        before = (self.config / "chats" / self.bucket / SOURCE / "store.db").read_bytes()
        plan = self.plan_cursor(commit=True, cursor_copy=harness.cursor_fork)
        self.assertEqual(plan.status, "ready", plan.reason)
        child = plan.child_session_id
        self.assertNotIn(child, (SOURCE, OTHER))
        self.assertTrue((self.config / "chats" / self.bucket / child / "store.db").is_file())
        self.assertEqual((self.config / "chats" / self.bucket / SOURCE / "store.db").read_bytes(), before)
        copied = harness.cursor_store_meta(self.config / "chats" / self.bucket / child / "store.db")
        self.assertEqual((copied["agentId"], copied["mode"], copied["isRunEverything"]), (child, "default", True))

    def test_the_command_uses_the_path_the_source_started_never_a_bare_name(self):
        plan = self.plan_cursor([self.exe, CURSOR_INDEX, "--resume", OTHER], commit=True)
        self.assertEqual(plan.command[0], self.exe)
        plan = self.plan_cursor(["cursor-agent", "--use-system-ca", CURSOR_INDEX], commit=True)
        self.assertEqual(plan.status, "refused")

    def test_no_held_chat_or_several_are_refused(self):
        self.paths = []
        self.assertIn("No Cursor chat is open", self.plan_cursor().reason)
        self.store(OTHER)
        self.paths = [f"{self.config}/chats/{self.bucket}/{name}/store.db" for name in (SOURCE, OTHER)]
        self.assertIn("several chats", self.plan_cursor().reason)

    def test_a_chat_of_another_workspace_is_refused(self):
        other = "0" * 32
        self.store(SOURCE, bucket=other)
        self.paths = [f"{self.config}/chats/{other}/{SOURCE}/store.db"]
        self.assertIn("another workspace", self.plan_cursor().reason)

    def test_the_recorded_mode_must_be_known(self):
        for mode in ("default", "plan", "debug", "search"):
            with self.subTest(mode=mode):
                self.meta["mode"] = mode
                self.store(SOURCE)
                self.assertEqual(self.plan_cursor().status, "commit_required")
        for mode in ("yolo", None, 3):
            with self.subTest(mode=mode):
                self.meta["mode"] = mode
                self.store(SOURCE)
                self.assertEqual(self.plan_cursor().status, "refused")

    def test_the_approval_state_the_chat_recorded_is_what_the_fork_asks_for(self):
        cases = (
            (dict(isRunEverything=True, approvalMode="unrestricted"), "unrestricted", ["--force"]),
            (dict(isRunEverything=False, approvalMode="unrestricted"), "allowlist", ["--force"]),
            (dict(isRunEverything=False, approvalMode="auto-review"), "allowlist", ["--auto-review"]),
            (dict(isRunEverything=False, approvalMode="auto-review"), "auto-review", ["--auto-review"]),
            (dict(isRunEverything=False, approvalMode="allowlist"), "allowlist", []),
            (dict(isRunEverything=False, approvalMode=None), None, []),
        )
        for recorded, configured, expected in cases:
            with self.subTest(recorded=recorded, configured=configured):
                self.meta.update(recorded)
                self.store(SOURCE)
                self.configured(configured)
                plan = self.plan_cursor(commit=True)
                self.assertEqual(plan.status, "ready", plan.reason)
                self.assertEqual(plan.command[3:], expected)

    def test_a_narrower_state_than_the_configured_default_is_refused_because_no_option_can_ask_for_it(self):
        self.meta.update(isRunEverything=False, approvalMode="allowlist")
        self.store(SOURCE)
        for configured in ("unrestricted", "auto-review"):
            self.configured(configured)
            plan = self.plan_cursor(commit=True)
            self.assertEqual(plan.status, "refused")
            self.assertIn("no option", plan.reason)
        self.assertEqual(self.copies, [])

    def test_auto_review_is_refused_where_the_configuration_would_open_run_everything(self):
        # Seen in a run: `--auto-review` on top of `approvalMode: unrestricted` opened Run Everything, a wider state.
        self.meta.update(isRunEverything=False, approvalMode="auto-review")
        self.store(SOURCE)
        self.configured("unrestricted")
        plan = self.plan_cursor(commit=True)
        self.assertEqual((plan.status, plan.argv, self.copies), ("refused", [], []))
        self.assertIn("does not narrow", plan.reason)

    def test_unknown_approval_values_are_refused(self):
        for recorded in (dict(approvalMode="yolo"), dict(isRunEverything="yes")):
            with self.subTest(recorded=recorded):
                self.meta.update(isRunEverything=False, approvalMode=None)
                self.meta.update(recorded)
                self.store(SOURCE)
                self.assertEqual(self.plan_cursor().status, "refused")
        self.meta.update(isRunEverything=False, approvalMode="allowlist")
        self.store(SOURCE)
        (self.config / "cli-config.json").write_text(json.dumps({"approvalMode": "wild"}), encoding="utf-8")
        self.assertEqual(self.plan_cursor().status, "refused")
        (self.config / "cli-config.json").write_text("{", encoding="utf-8")
        self.assertEqual(self.plan_cursor().status, "refused")

    def test_sub_agent_and_empty_and_foreign_chats_are_refused(self):
        for change in (dict(subagentInfo={"typeName": "x"}), dict(latestRootBlobId=""), dict(agentId=OTHER)):
            with self.subTest(change=list(change)):
                self.meta = {**self.meta, **change}
                self.store(SOURCE)
                self.assertEqual(self.plan_cursor().status, "refused")
                self.meta = {key: value for key, value in self.meta.items() if key not in change} | {
                    "agentId": SOURCE, "latestRootBlobId": "ab" * 20}
                self.meta.pop("subagentInfo", None)

    def test_without_a_reported_state_a_chat_written_a_moment_ago_is_not_idle(self):
        os.utime(self.config / "chats" / self.bucket / SOURCE / "store.db", None)
        plan = self.plan_cursor()
        self.assertEqual(plan.status, "refused")
        self.assertIn("a moment ago", plan.reason)
        self.assertEqual(self.plan_cursor(now=lambda: __import__("time").time() + 60).status, "commit_required")

    def test_without_a_reported_state_the_screen_must_show_an_idle_input_box(self):
        # The files stay quiet for the whole of a long shell command, so a running turn is told from its spinner line.
        for name, screen, text in (("a turn is running", cursor_screen(working=True), "working"),
                                   ("a turn is running with no tip line", cursor_screen(working=True, tip=False), "working"),
                                   ("a prompt instead of the input box", cursor_screen(prompt=True), "input box"),
                                   ("no input box", cursor_screen(composer=False), "input box"),
                                   ("not read", None, "was not read"), ("empty", "", "input box")):
            with self.subTest(name):
                plan = self.plan_cursor(commit=True, screen=screen)
                self.assertEqual((plan.status, plan.argv), ("refused", []))
                self.assertIn(text, plan.reason)
        plan = self.plan_cursor()
        self.assertEqual((plan.status, plan.mode), ("commit_required", "idle"))

    def test_a_narrow_pane_wraps_the_input_box_and_is_still_read(self):
        rows = [" ▄▄▄▄▄▄▄▄", "  → Add a", "  follow-", "  up", " ▀▀▀▀▀▀▀▀", "  Grok 4.7", "  /work"]
        self.assertEqual(self.plan_cursor(screen="\n".join(rows) + "\n").status, "commit_required")
        busy = [" ⠠⠛ Running", *rows]
        self.assertIn("working", self.plan_cursor(screen="\n".join(busy) + "\n").reason)

    def test_an_old_spinner_far_above_the_input_box_is_not_a_running_turn(self):
        old = [" ⠠⠛ Running  62 tokens"] + [f"  line {n}" for n in range(8)]
        plan = self.plan_cursor(screen="\n".join(old) + "\n" + cursor_screen())
        self.assertEqual(plan.status, "commit_required", plan.reason)

    def test_a_reported_state_is_used_instead_of_the_files_and_the_screen(self):
        os.utime(self.config / "chats" / self.bucket / SOURCE / "store.db", None)
        plan = self.plan_cursor(state="idle", screen=None)
        self.assertEqual((plan.status, plan.mode), ("commit_required", None))
        self.assertIn("idle", self.plan_cursor(state="working").reason)

    def test_sandbox_and_mcp_approval_switches_are_copied_and_the_rest_is_not(self):
        plan = self.plan_cursor([self.exe, "--use-system-ca", CURSOR_INDEX, "--sandbox", "enabled", "--approve-mcps", "--model", "m1",
                                 "--api-key", "secret", "--force", "--mode", "plan", "hello"], commit=True)
        self.assertEqual(plan.command, [self.exe, "--resume", CHILD, "--model", "m1", "--force", "--sandbox", "enabled",
                                        "--approve-mcps"])
        self.assertNotIn("secret", plan.argv)
        self.assertEqual(self.plan_cursor([self.exe, CURSOR_INDEX, "--sandbox", "maybe"]).status, "refused")

    def test_a_failed_copy_is_a_refusal_that_starts_nothing(self):
        def fail(source, *, cwd, environment):
            raise NativeSessionError("Cursor session store is unreadable")
        plan = self.plan_cursor(commit=True, cursor_copy=fail)
        self.assertEqual(plan.status, "refused")
        self.assertEqual(plan.argv, [])
        self.assertIn("could not be copied", plan.reason)


# --- Antigravity ---------------------------------------------------------------------------------------------------

AGY_EXE = "/opt/homebrew/Caskroom/antigravity-cli/1.5.26,1/antigravity"


class AntigravityTests(Workspace):
    def setUp(self):
        super().setUp()
        self.home = self.root / "antigravity-cli"
        (self.home / "conversations").mkdir(parents=True)
        (self.home / "conversations" / f"{SOURCE}.db").write_bytes(b"x")
        self.exe = program(self.root / "antigravity-cli", "antigravity")
        self.paths = [f"{self.home}/presence/{SOURCE}.lock", f"{self.home}/conversations"]
        self.branched: list[tuple] = []

    def branch(self, executable, source, *, cwd, environment):
        self.branched.append((executable, source, cwd))
        (self.home / "conversations" / f"{CHILD}.db").write_bytes(b"y")
        return CHILD

    def plan_agy(self, argv=None, state="idle", **options):
        argv = argv or [self.exe]
        raw = terminal(argv, app="antigravity", state=state, cwd=str(self.cwd), name="antigravity")
        options.setdefault("agy_branch", self.branch)
        options.setdefault("screen", agy_screen())
        return self.plan(raw, executable=self.exe, **options)

    def test_read_only_and_message_forks_are_refused_before_the_conversation_is_branched(self):
        for mode in ("read-only", "message"):
            for commit in (False, True):
                with self.subTest(mode=mode, commit=commit):
                    plan = self.plan_agy(commit=commit, mode=mode)
                    self.assertEqual((plan.status, plan.argv, plan.command), ("refused", [], []))
                    self.assertIn("Antigravity", plan.reason)
                    self.assertEqual(self.branched, [])

    def test_the_plan_alone_forks_nothing(self):
        plan = self.plan_agy()
        self.assertEqual(plan.status, "commit_required", plan.reason)
        self.assertEqual(plan.agent, "agy")
        self.assertEqual(plan.source_session_id, SOURCE)
        self.assertEqual((plan.argv, self.branched), ([], []))

    def test_committing_forks_the_held_conversation_and_resumes_the_fork(self):
        plan = self.plan_agy([self.exe, "--conversation", OTHER, "--model", "m1", "--dangerously-skip-permissions"], commit=True)
        self.assertEqual(plan.status, "ready", plan.reason)
        self.assertEqual(self.branched, [(self.exe, SOURCE, str(self.cwd))])  # not the conversation on argv
        self.assertEqual(plan.child_session_id, CHILD)
        self.assertEqual(plan.command, [self.exe, "--model", "m1", "--dangerously-skip-permissions", "--mode", "auto",
                                        "--conversation", CHILD])
        self.assertEqual(plan.mode, "auto")
        self.assertNotIn(OTHER, plan.command)

    def test_the_screen_mode_within_the_launch_ceiling_decides_and_the_other_options_come_from_the_launch_arguments(self):
        for argv, label, expected in (([self.exe, "--mode", "auto"], "plan", ["--mode", "plan"]),  # cycled narrower since the launch
                                      ([self.exe, "-mode=accept-edits"], "plan", ["--mode", "plan"]),
                                      ([self.exe, "--mode", "plan"], "plan", ["--mode", "plan"]),
                                      ([self.exe], "accept-edits", ["--mode", "accept-edits"]),  # a new window starts in Auto
                                      ([self.exe], "auto", ["--mode", "auto"]),
                                      ([self.exe, "-dangerously-skip-permissions", "--sandbox"], "plan",
                                       ["--dangerously-skip-permissions", "--sandbox", "--mode", "plan"]),
                                      ([self.exe, "--dangerously-skip-permissions", "--mode", "plan"], "auto",
                                       ["--dangerously-skip-permissions", "--mode", "auto"])):
            with self.subTest(argv=argv[1:], label=label):
                plan = self.plan_agy(argv, commit=True, screen=agy_screen(label))
                self.assertEqual(plan.status, "ready", plan.reason)
                self.assertEqual(plan.command[1:-2], expected)
                self.assertEqual(plan.mode, label)

    def test_a_screen_mode_wider_than_the_launch_arguments_allow_is_refused_before_a_fork_exists(self):
        for argv, label in (([self.exe, "--mode", "plan"], "auto"), ([self.exe, "--mode", "plan"], "accept-edits"),
                            ([self.exe, "--mode", "accept-edits"], "auto"), ([self.exe, "--sandbox", "--mode", "plan"], "auto")):
            with self.subTest(argv=argv[1:], label=label):
                plan = self.plan_agy(argv, commit=True, screen=agy_screen(label))
                self.assertEqual((plan.status, plan.argv, self.branched), ("refused", [], []))
                self.assertIn(f"The window shows {label} mode, which is wider", plan.reason)
                self.assertIn(f"`--mode {label}` or `--dangerously-skip-permissions`", plan.reason)

    def test_the_skip_switch_is_never_added_to_a_launch_that_did_not_have_it(self):
        for argv in ([self.exe], [self.exe, "--mode", "auto"], [self.exe, "--mode", "plan"]):
            for label in ("plan", "accept-edits", "auto"):
                plan = self.plan_agy(argv, commit=True, screen=agy_screen(label))
                self.assertNotIn("--dangerously-skip-permissions", plan.command)

    def test_a_footer_printed_in_the_output_above_the_real_one_is_ignored(self):
        fake = agy_screen("auto").splitlines()
        screen = "\n".join([*fake, "some output", agy_screen("plan")])
        plan = self.plan_agy([self.exe, "--mode", "plan"], commit=True, screen=screen)
        self.assertEqual((plan.status, plan.mode), ("ready", "plan"), plan.reason)

    def test_a_fake_footer_as_the_last_row_cannot_widen_a_launch(self):
        real, fake = agy_screen("plan"), agy_screen("auto").splitlines()
        for screen in (real + fake[-1] + "\n",  # the footer layout, with no rule above it
                       real + "─" * 40 + "\n" + fake[-1] + "\n"):  # with one: a plausible chrome, but wider than the launch
            plan = self.plan_agy([self.exe, "--mode", "plan"], commit=True, screen=screen)
            self.assertEqual((plan.status, plan.argv, self.branched), ("refused", [], []))
        # with the launch ceiling wide open, only the chrome's own layout stands between a fake row and the fork
        plan = self.plan_agy([self.exe], commit=True, screen=real + fake[-1] + "\n")
        self.assertEqual((plan.status, plan.argv, self.branched), ("refused", [], []))
        for tail in ("? for shortcuts   auto", "? for shortcuts   auto · Gemini Neon", "x ? for shortcuts      auto · Gemini Neon · high",
                     "? for shortcuts      auto · Gemini Neon · high · extra"):
            plan = self.plan_agy([self.exe, "--mode", "plan"], commit=True, screen="─" * 40 + "\n" + tail + "\n")
            self.assertEqual(plan.status, "refused", tail)

    def test_a_screen_that_does_not_show_a_mode_is_refused_before_a_fork_exists(self):
        dialog = "Allow this command?\n  1. Yes\n  2. No\n"
        for name, screen in (("not read", None), ("empty", ""), ("stop with no label", agy_screen(None)),
                             ("unknown mode", agy_screen("yolo")), ("a dialog", dialog)):
            with self.subTest(name):
                plan = self.plan_agy(commit=True, screen=screen)
                self.assertEqual((plan.status, plan.argv, self.branched), ("refused", [], []))
        self.assertIn("no label", self.plan_agy(screen=agy_screen(None)).reason)

    def test_unknown_modes_and_non_switch_values_are_refused_before_a_fork_exists(self):
        for argv in ([self.exe, "--mode", "yolo"], [self.exe, "--mode"], [self.exe, "--sandbox=maybe"]):
            with self.subTest(argv=argv[1:]):
                plan = self.plan_agy(argv, commit=True)
                self.assertEqual(plan.status, "refused")
                self.assertEqual(self.branched, [])

    def test_one_presence_lock_is_needed(self):
        self.paths = [f"{self.home}/presence/{SOURCE}.lock", f"{self.home}/presence/{OTHER}.lock"]
        self.assertIn("several conversations", self.plan_agy().reason)
        self.paths = []
        self.assertIn("No Antigravity conversation is open", self.plan_agy().reason)

    def test_a_conversation_without_a_saved_file_has_nothing_to_fork(self):
        (self.home / "conversations" / f"{SOURCE}.db").unlink()
        self.assertIn("no saved messages", self.plan_agy().reason)

    def test_only_an_idle_or_done_source_is_forked(self):
        for state in ("working", "blocked"):
            self.assertEqual(self.plan_agy(state=state).status, "refused")
        self.assertEqual(self.plan_agy(state="done").status, "commit_required")

    def test_a_fork_that_left_no_conversation_file_is_refused(self):
        def forgetful(executable, source, *, cwd, environment):
            return CHILD
        plan = self.plan_agy(commit=True, agy_branch=forgetful)
        self.assertEqual(plan.status, "refused")
        self.assertIn("did not store", plan.reason)

    def test_a_failed_fork_starts_nothing(self):
        def fail(executable, source, *, cwd, environment):
            raise NativeSessionError("Native session RPC was rejected (code -32602)")
        plan = self.plan_agy(commit=True, agy_branch=fail)
        self.assertEqual((plan.status, plan.argv), ("refused", []))
        self.assertIn("could not be forked", plan.reason)

    def test_a_bare_name_resolves_to_the_program_the_kernel_started(self):
        plan = self.plan_agy(["antigravity", "--mode", "plan"], commit=True, screen=agy_screen("plan"))
        self.assertEqual(plan.status, "ready", plan.reason)
        self.assertEqual(plan.command[0], self.exe)
        gone = self.plan(terminal(["antigravity"], app="antigravity", cwd=str(self.cwd), name="antigravity"),
                         executable=str(self.root / "gone" / "antigravity"), commit=True)
        self.assertEqual(gone.status, "refused")


class AntigravityRpcTests(unittest.TestCase):
    """`agy_fork` against a stand-in for `agy acp` that speaks the same framing."""

    SERVER = textwrap.dedent('''
        import json, os, sys
        log = os.environ["FAKE_LOG"]
        def read():
            header = b""
            while not header.endswith(b"\\r\\n\\r\\n"):
                byte = sys.stdin.buffer.read(1)
                if not byte:
                    sys.exit(0)
                header += byte
            size = int(header.split(b":")[1])
            return json.loads(sys.stdin.buffer.read(size))
        def send(message):
            body = json.dumps(message).encode()
            sys.stdout.buffer.write(b"Content-Length: %d\\r\\n\\r\\n" % len(body) + body)
            sys.stdout.buffer.flush()
        mode = os.environ["FAKE_MODE"]
        while True:
            request = read()
            with open(log, "a") as out:
                out.write(json.dumps({"argv": sys.argv[1:], "method": request["method"], "params": request.get("params"),
                                      "auto_update": os.environ.get("AGY_CLI_DISABLE_AUTO_UPDATE")}) + "\\n")
            if request["method"] == "initialize":
                send({"jsonrpc": "2.0", "id": request["id"], "result": {"protocolVersion": 1}})
            elif mode == "error":
                send({"jsonrpc": "2.0", "id": request["id"], "error": {"code": -32602, "message": "bad"}})
            else:
                child = {"same": request["params"]["sessionId"], "bad": "not-an-id"}.get(mode, "@CHILD@")
                send({"jsonrpc": "2.0", "method": "session/update", "params": {}})
                send({"jsonrpc": "2.0", "id": request["id"], "result": {"sessionId": child}})
    ''').replace("@CHILD@", CHILD)

    def fork(self, mode):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        script = Path(folder.name) / "agy"
        script.write_text(f"#!{sys.executable}\n" + self.SERVER, encoding="utf-8")
        script.chmod(0o755)
        log = Path(folder.name) / "log"
        environment = {"FAKE_LOG": str(log), "FAKE_MODE": mode, "PATH": os.environ["PATH"]}
        try:
            return harness.agy_fork(str(script), SOURCE, cwd=folder.name, environment=environment), log
        except NativeSessionError:
            return None, log

    def test_asks_the_protocols_session_fork_and_nothing_else(self):
        child, log = self.fork("ok")
        self.assertEqual(child, CHILD)
        calls = [json.loads(line) for line in log.read_text().splitlines()]
        self.assertEqual([call["method"] for call in calls], ["initialize", "session/fork"])
        self.assertEqual(calls[0]["argv"], ["acp"])
        self.assertEqual(calls[1]["params"]["sessionId"], SOURCE)
        self.assertEqual(calls[1]["params"]["mcpServers"], [])
        self.assertEqual(calls[1]["auto_update"], "true")

    def test_the_source_id_or_garbage_back_is_an_error_never_a_resume(self):
        for mode in ("same", "bad", "error"):
            with self.subTest(mode=mode):
                self.assertIsNone(self.fork(mode)[0])


if __name__ == "__main__":
    unittest.main()
