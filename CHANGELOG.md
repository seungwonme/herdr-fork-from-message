# Changelog

All notable changes to this project will be documented in this file. The
project follows [Semantic Versioning](https://semver.org/).

## [Unreleased]

- App: `Cmd+Option+F` still forks right at once (new `panel-fork-now` mod; bind it as `mod.open:panel-fork-now`) and `Cmd+Option+Shift+F` (`mod.open:panel-fork`) opens a chooser with the TUI plugin's other actions. `herdr-app/install.sh` installs both mods and prints the key lines without editing `keys.json`; an existing `cmd-alt-f` -> `mod.open:panel-fork` binding now opens the chooser and should be changed.
- App: no overlay covers the app window any more. A `window` overlay with `width`/`height` of 1 is 100% of the window (measured), so the old 1x1 worker was full-window; the chooser now runs the fork in its own dialog with a status line and closes it when the fork has started, and `panel-fork-now`'s worker is 4x4, never `keep: true`, and closes itself on success, refusal, error and a two-minute watchdog.
- App `panel-fork` mod: a chooser with the TUI plugin's five actions: fork right (Enter), fork down, fork into a new tab, fork read-only and fork from an earlier message. Read-only (Claude Code and Codex) uses the TUI plugin's restrictions and ignores the source's permission mode; from-message (Claude Code and Codex) forks, waits for the new pane's agent to be idle, then opens the agent's own message picker in that pane only. Other harnesses are refused for both, before any copy or branch. The engine takes `plan --mode fork|read-only|message`; the mod refuses an answer of another kind. Normal-fork permission rules are unchanged.
- Read-only Codex forks (app and TUI plugin) list MCP servers in the source's folder with the fork's environment, refuse an entry they cannot read, start the child with an explicit `--cd` of that folder (the source's `--cd`, else its process folder), and refuse when the conversation was recorded in another folder.
- App Claude forks start at the narrower permission mode when the newest `user` and `permission-mode` transcript entries, both written since the process start, disagree (for example after an in-process `/resume`). An unranked mode in a disagreement is refused.
- Fork Grok 1.0.92 with `grok --resume ID --fork-session --session-id NEW`. Read-only and historical picker modes stay rejected.
- Fork Cursor Agent 2026.11.22 by reading its session store, including the WAL, into a new session directory and resuming only that id. The source pane is not resumed and `/fork` is not sent. A changed or ambiguous source store discards the copy. Read-only and historical picker modes stay rejected.

- Add `scripts/e2e.py`, a live E2E tester that forks Claude, Codex, OMP and the `claude-proxy`/`codex-proxy` wrappers on an isolated Herdr server and checks codeword recall, child/source identity and an unchanged source transcript. Not run by `check.sh` or CI.

- Remove the retired harness launch and bridge support; keep OMP native fork, owner registration, and optional read-only controls.

- Open the native fork picker for plain Codex panes with no reported session ID; distinguish `awaiting_selection` from completed forks without changing CLI commands or global hooks.

- Start Claude forks with the wrapper launcher a pane registered for Herdr restart recovery (`custom:claude` resume `LAUNCHER --resume ID`), so proxy launchers fork through the same launcher.
- Do the same for Codex (`custom:codex` resume `LAUNCHER resume ID` -> `LAUNCHER fork ID`), dropping the relayed `--profile` the wrapper already sets.
- Document the wrapper launcher contract (pane TTY, registration shape, session reference, state and release, Herdr-state and `--profile` trade-offs).

## [0.6.0] - 2026-10-25

- Add Pi and OMO native forks with owner-bound live settings, original product identity and child bridge registration.
- Add conditional OpenCode `mini --fork` and private Copilot `sessions.fork` adapters; require trusted source IDs and verify independent child IDs.
- Recognize Cursor, Antigravity and Hermes but reject unsafe automatic paths before creating a panel; no concurrent source resume or speculative storage import.
- Keep unverified new read-only modes disabled, and document configuration-root and provider/E2E limitations.
- Handle Node process-title argv truncation, excluded flag values and inherited plugin-state-root conflicts.
- Cover identity, workflow and bounded native RPC branches; validate Pi/OMO fixture inheritance and Copilot native event durability without model calls.

## [0.5.0] - 2026-10-25

- Rename the plugin to Panel Fork, ID `seungwonme.panel-fork`.
- Make normal native forks the CLI and primary-action defaults without question-only restrictions.
- Keep read-only behavior as an explicit separate action and mode.
- Update the approved Ctrl+B, then f binding and cover all primary actions in regression tests.

## [0.4.0] - 2026-10-25

- Personal question-fork actions for Claude, Codex, OMP and GJC.
- Native current-point forks with child-only question policy and read-only tools.
- Exact owner bridge for GJC/OMP, live model settings and stale-identity refusal.
- Preserve failed destinations and distinguish pending Codex identity from success.
- Runtime guard tests and macOS native fork QA; no global rules or existing hook edits.

## [0.3.0] - 2026-08-10

### Added

- Native Codex and Claude Code session forking from Herdr's trusted session ID.
- New-tab, split-pane, and new-workspace destinations.
- Automatic opening and verification of each agent's earlier-message picker.
- Visible failures and destination-specific cleanup without transcript mutation.
- A dependency-free test and verification harness.

[Unreleased]: https://github.com/seungwonme/herdr-fork-from-message/compare/v0.6.0...HEAD
[0.3.0]: https://github.com/dmangla3/herdr-fork-from-message/releases/tag/v0.3.0
