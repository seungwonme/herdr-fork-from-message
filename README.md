# Panel Fork for Herdr

Personal fork of [dmangla3/herdr-fork-from-message](https://github.com/dmangla3/herdr-fork-from-message), MIT.
One Herdr action opens an independent copy using the agent's native fork operation.
When a plain Codex pane has no reported session ID, it opens the
native conversation picker in the new panel instead. Choose the source there to fork.
Claude Code, Codex, Grok, OMP, Pi and OMO have native launch paths. Cursor
gets a read-only store snapshot and resumes only the new id. OpenCode and
Copilot adapters require the prerequisites below. Antigravity and Hermes
are recognized but safely rejected, not silently resumed.

This repository has two front ends for the same rules: the Herdr **TUI plugin**
(everything below until "Herdr desktop app") and a mod for the **Herdr desktop
app** (`herdr-app/`: Claude Code, Codex, Grok, Cursor Agent and Antigravity).

The parent receives no keystrokes or automatic child replies. Native bookkeeping
can still append fork metadata, notably Copilot's source `session.info` fork event.
Normal forks use native permissions and tools. Read-only mode is a separate option.
Both panels share files; a conversation fork is **not a Git worktree**.

## Harness compatibility

| Harness / inspected version | Automatic Panel Fork | Requirements / evidence |
| --- | --- | --- |
| Claude Code 2.1.310 | Native | Trusted Herdr ID; explicit new UUID |
| Codex 0.164.0 | Native | Trusted Herdr ID; child identity can remain pending until a new prompt |
| Grok 1.0.92 | Native | `grok --resume ID --fork-session`; trusted Herdr ID. Grok chooses the child ID: 2.0.25 rejects `--session-id` together with `--fork-session`, and the plugin does not pass it. TUI provider E2E unverified (the app path was run on 2.0.25) |
| OMP 18.16.0 | Native launch contract | Fresh owner bridge; installed CLI flags checked, current provider E2E unverified |
| Pi 1.3.0 | Verified native fixture | Owner bridge; distinct IDs, all fixture entries inherited, parent ID unchanged |
| OMO 5.1.46 | Verified native fixture | Owner bridge; original OMO launcher/config roots/extensions retained, not replaced by Pi |
| OpenCode 2.1.4 | Conditional adapter | `mini --session ID --fork`; installed Herdr integration must report `ses_...` ID. Local integration absent; full panel E2E unverified |
| Copilot CLI 1.0.80 | Conditional adapter | Experimental headless `sessions.fork`; durable source in matching storage root and trusted Herdr integration. Native event survived restart; full TUI/provider E2E unverified |
| Cursor Agent 2026.11.22 | Store snapshot | No `--fork` flag. The source store is read, including its WAL, into a new session id. The child runs `cursor --resume NEW_ID`. `/fork` is not sent. Read-only and historical modes stay rejected |
| Antigravity 1.4.7 | Blocked before destination | Interactive `/fork` exists; no documented offline fork API without concurrent source resume |
| Hermes, local installation | Blocked before destination | Dependency environment unavailable; native branch drops tool history, portability import can repair storage or omit metadata |

Recognition is not a support claim. Blocked harnesses create no destination and
receive no input. Antigravity still offers manual `/fork`, which switches the
invoking terminal; this is not the plugin's independent-panel workflow. Cursor's
panel fork does not use that command. No Hermes
dependency repair, storage clone or service restart is attempted. Same-ID resume is
never a substitute for a fork. See the limitations under Verification.

## Actions

| Action | Qualified ID | Behavior |
| --- | --- | --- |
| Fork pane | `seungwonme.panel-fork.fork` | Native current-point fork in a new panel, default |
| Fork pane down | `seungwonme.panel-fork.fork-down` | Native fork below |
| Fork into new tab | `seungwonme.panel-fork.fork-tab` | Native fork in a new tab |
| Fork read-only | `seungwonme.panel-fork.read-only` | Optional restricted fork, Claude/Codex/OMP only |
| Fork from message | `seungwonme.panel-fork.from-message` | Historical picker, Claude/Codex only |

Herdr 0.9.5's pane context menu does **not** list plugin actions. Right-click
passthrough does not invoke the plugin. Use a configured shortcut while the source
pane is focused, or the CLI. Do not create an empty pane first.

The approved local setup uses **Ctrl+B, release, then F** (`prefix+f` with the
default prefix). The plugin never changes keybindings. After checking conflicts,
the corresponding `~/.config/herdr/config.toml` entry is:

```toml
[[keys.command]]
key = "prefix+f"
type = "plugin_action"
command = "seungwonme.panel-fork.fork"
description = "Fork pane"
```

Validate with `herdr config check`, then `herdr --session default server reload-config`.
No restart is required. A shortcut change does not load bridges into existing agents.

### When the session ID is missing

The normal action can open `codex fork` without a source ID. This is
only available for plain `codex` processes without launch arguments,
additional foreground processes, or a registered custom launcher. Existing proxy
and configured launch paths still require their trusted session binding.

The new panel is labelled **select session**, and the result is
`awaiting_selection`, not a completed fork. Select the intended conversation in
the native picker. No conversation is chosen automatically, no keys are sent to
the source, and neither the normal CLI commands nor global hooks are changed.
In Codex, use Enter to fork; its Esc action starts a new conversation instead.

Malformed or foreign session references still fail closed. Read-only and historical
message modes also require a trusted source ID and do not use this fallback.
Claude Code keeps its existing direct-fork behavior and trusted identity requirement.

```sh
herdr --session default plugin action invoke fork --plugin seungwonme.panel-fork
```

Automation must select the server and pane explicitly:

```sh
python3 scripts/fork_from_message.py --session default --pane <pane-id> --no-focus
```

## Herdr desktop app

The desktop app (`herdr-app`, terminals hosted by herdr-core `hc`) has no plugin
API and none of the `HERDR_*` context the TUI plugin relies on. The `panel-fork` mod
in `herdr-app/mods/panel-fork/` does the same job there: with a Claude Code, Codex, Grok,
Cursor Agent or Antigravity pane focused, `Cmd+Option+F` forks that conversation at once into a new pane to the right, in the
source session's folder, as it always did. `Cmd+Option+Shift+F` opens a small chooser with the TUI plugin's five actions (next
section). A dialog appears when a fork is refused, and it states the reason.

### Actions in the app

| Chooser row (keys) | TUI action | What it does in the app |
| --- | --- | --- |
| Fork right (`R`, `1`, Enter) | `fork` | `pane.split` to the right: what `Cmd+Option+F` does without the chooser |
| Fork down (`D`, `2`) | `fork-down` | The same fork, `pane.split` below |
| Fork into a new tab (`T`, `3`) | `fork-tab` | The same fork in a new tab of the source's space (`tab.new`) |
| Fork read-only (`O`, `4`) | `read-only` | Claude Code and Codex only: the TUI plugin's read-only launch (see below), to the right, in a pane titled `Panel Fork (read-only)` |
| Fork from an earlier message (`M`, `5`) | `from-message` | Claude Code and Codex only: a normal fork to the right, then the agent's own earlier-message picker is opened in the new pane |

Up/Down or `J`/`K` move, Esc closes. Every action runs the normal checks first (idle source, live session
proof, source unchanged while planning), and all five use the same engine: `herdr_app_fork.py plan --mode fork|read-only|message`.
The mod asks for one kind and refuses an answer that is another kind, so an engine that does not know a
mode (an old checkout) can never turn a read-only request into a normal fork.

Read-only is exactly the TUI plugin's `fork_launch(read_only=True)`. Claude Code: `--tools Read,Grep,Glob
--permission-mode plan --strict-mcp-config --mcp-config {"mcpServers":{}} --settings {"disableAllHooks":true}` plus the
read-only policy prompt. Codex: `--sandbox read-only --ask-for-approval never`, network, apps, hooks, multi-agent and the
shell tool off, and every configured MCP server disabled (listed with `codex mcp list --json`, as the TUI plugin does,
in the source's folder and with the fork's environment, because a trusted project's `.codex/config.toml` adds servers;
when that list cannot be read, or an entry has no readable name and transport, the fork is refused). The read-only fork works in one
folder: the source's `--cd` if it had one (a relative `--cd` is refused), else its process folder. The MCP list is asked there, the child
is started there and told `--cd` that folder, and the conversation's recorded folder (newest `turn_context`, else the session header)
must be the same folder or the fork is refused. The TUI plugin's read-only Codex fork does the same, finding the conversation file in `CODEX_HOME`. A read-only fork does not inherit the source's permission mode, so
a bypass source never reaches it and an unreadable recorded mode cannot block it. The mod also refuses to start a read-only
plan whose command lacks the restrictions. Grok, Cursor Agent and Antigravity are refused, as in the TUI plugin
(`Read-only mode is not supported ...: native guard support has not been verified`), before any chat copy or conversation branch is made.
A plain `codex` with no proven thread (the native picker case) is refused for read-only and from-message, because the picker
would start the child without the restrictions or the keys.

From-message needs the earlier-message picker, which only Claude Code (rewind menu, `esc esc`) and Codex
(transcript overlay in backtrack mode, `ctrl+t` then `esc`) have; the other three harnesses are refused, as in the TUI plugin.
The app has no API for choosing a message, so, as in the TUI plugin, the person picks the message in the new
pane. After the split the mod finds the one new pane, waits (up to 45 seconds) until its terminal runs the planned command
and reports `idle` or `done`, checks the source pane is still the same, and presses the engine's keys with
`hc keys <new terminal>` (never `terminal.send_key`, which would go to the focused pane). It sends nothing, and leaves the pane
as it is, when the child is `blocked`, ended, not the planned program, the source changed, the new pane cannot be
identified, or 45 seconds pass. Codex's "Hooks need review" dialog does not report as blocked, so a Codex fork from a configuration
with untrusted hooks times out with that explanation; answer the dialog and press `ctrl+t`, `esc` yourself. The read-only action is
unaffected because it turns hooks off.

| Harness | In the app | Live session ID comes from |
| --- | --- | --- |
| Claude Code | Native fork | `~/.claude/sessions/<pid>.json` of the foreground process (checked against the process start time, `interactive` kind, `idle` status and an existing transcript) |
| Codex | Native fork | The `thread-writer-locks/<thread>.lock` files the foreground process holds open (`lsof`), accepted only when exactly one root thread is held |
| Plain `codex` with no thread held | Native picker, reported as `awaiting_selection` | Same rule as the TUI fallback |
| Grok 2.0.25 | Native fork: `grok --resume ID --fork-session` | The row of `~/.grok/active_sessions.json` for the process (pid and start stamp must match, same folder), confirmed by the one `agent-host/session-leases/<session>.lock` the process holds open. The child ID is chosen by Grok (`--session-id` cannot be combined with `--fork-session` in 2.0.25) |
| Cursor Agent 2026.12.04 | Store snapshot, then `cursor-agent --resume NEW_ID` | The one `chats/<workspace>/<chat>/store.db` the process holds open (`lsof`). The copy is the TUI plugin's `cursor_store.py` |
| Antigravity 1.5.26, 1.6.1 | Protocol fork: `agy acp` `session/fork`, then `agy --conversation NEW_ID` | The one `presence/<conversation>.lock` the process holds open |
| Every other harness | Refused before any pane exists | Their identity needs the TUI integration or the owner bridge, which the app does not provide |

Grok, Cursor Agent and Antigravity are told apart by the program the kernel started (`lsof`
`txt`), never by `argv[0]`: `~/.local/bin/cursor-agent` can be a link to Grok's binary. The fork
command starts the same absolute path the source was started from, never a bare name.
The newest session of the folder is never used as a guess; a process that holds several
sessions (`/new`, `/resume`, sub-agents) is refused for Grok and Antigravity (and Cursor, which releases the old chat
when it switches).

The launch arguments of the source (`--resume ID`) are never used as the fork source:
they go stale after `/clear`, `/resume` and account copies. The source must report
`idle` or `done`; `working` and `blocked` sources are refused and receive no input. The app reports no state
for Cursor Agent, so its screen decides: a braille spinner line above the input box (`⠠⠛ Running`) means a turn is
running, and an input box that is not there (an approval prompt) is not idle either. A chat whose files were written in the
last 5 seconds is also treated as working. The files alone are not enough: they stayed untouched for 30 seconds
of a 35 second shell command. The mod reads the screen again just before the copy is made.

How it works. `main.js` is thin. It reads the focused terminal with the app's own
`hc(["get", ...])` and the last lines of its screen with `hc(["read", ...])`, runs
`scripts/herdr_app_fork.py plan --snapshot-json ... --screen=...` through `exec()`
and receives a plan: refused with a reason, or the exact command to start. It re-reads
the terminal, and if the process, its arguments, its state and the focus still match it
runs `pane.split {pane, direction: "right", argv}`. A plan that took its mode from the screen (Grok, Antigravity) is
made again from the screen as it is then, and the fork starts only if the mode is the same. A Cursor or Antigravity fork needs a copy first:
the plan says `commit_required` without making it, and only after that second check does the mod call
the engine again with `--commit`, which copies the chat or branches the conversation and returns the command.
`plan` alone never writes anything, so it is safe to run against a real terminal. The engine reuses `agent_contracts`
and `harness_identity`, so the TUI and the app share launch-option and product rules.
The app has no folder argument for `pane.split`, so the command is wrapped as
`/bin/sh -c 'cd "$0" && exec "$@"' <folder> <agent command>`.

Native commands. Claude: `claude --resume SOURCE_ID --fork-session --model ... --session-id NEW_ID`.
Grok: `/path/to/grok --resume SOURCE_ID --fork-session --model ...`. Cursor Agent: `/path/to/cursor-agent --resume NEW_ID`.
Antigravity: `/path/to/antigravity --conversation NEW_ID`.
Codex: `codex --no-daemon fork SOURCE_ID --model ... --profile ...`. The engine's
allowlisted launch options are copied (see "Native launches"): `--model`/`--effort` for Claude,
`--model`/`--profile` for Codex. `--no-daemon` is always added to Codex, as the app starts it.

**App-only difference: the source's current permission mode is copied.** The TUI engine never relays
permission flags. In the app the fork keeps the source conversation's permission mode (a design choice
of the person using it). The mode comes from what the harness recorded at the source's **last turn**,
not from the launch arguments: a source launched with bypass and later switched to a narrower mode
(Shift+Tab) must not fork back into bypass. Two limits remain, and either can make a fork wider than its source:

1. A switch made after the last message is not visible, because neither harness records a switch until the
   next turn. After a resume that means a switch made before the first message: the fork then gets the launch mode.
2. The process start proves an entry was written after this process started, not that this process wrote it.
   A conversation opened with `/resume` inside a running process, or open in two processes at once, can take the
   recorded mode of another process. Checked with Claude 2.1.353: `/resume` keeps the running process's mode and
   writes no mode entry, and the first message after it is followed by a `permission-mode` entry that still holds the
   conversation's earlier mode (a `user` entry `auto`, then `permission-mode` `bypassPermissions`). No session-file or
   transcript field says when a process adopted its conversation (`nameSince` follows the name, not the conversation),
   so the engine cannot tell whose entry is whose. Instead of guessing, it forks with the **narrower** mode when the
   newest `user` entry and the newest `permission-mode` entry, both written since the process start, name different
   modes, and the plan's note names both. The order, narrowest first, is `dontAsk`, `plan`, `default`, `acceptEdits`,
   `auto`, `bypassPermissions` (`CLAUDE_MODE_RANK`, from Claude Code's "Choose a permission mode" page, which lists
   what each mode runs without asking): `dontAsk` denies what would prompt, so what it runs is contained in every
   other mode's; `plan` blocks the file-edit tools until a plan is approved, where `default` asks for each edit
   (a planning shell command can run unprompted, so those two are the closest call); `acceptEdits` adds edits and
   filesystem commands, `auto` hands the review to a classifier, and `bypassPermissions` skips the checks. A
   disagreement involving a mode outside that list is refused. The trade-off: the two records also differ when the
   person switched mode (Shift+Tab) after the last message, so a switch to a wider mode forks at the older, narrower
   mode until the next message; a switch to a narrower mode is kept. A fork of a pane that shares its conversation
   with another pane in a different mode is still a guess: the narrower record is the source's own only when the
   source is the narrower pane.

A recorded mode is used only if the process wrote it. A resumed Claude process
(`claude --allow-dangerously-skip-permissions --permission-mode auto --resume ID`) writes nothing until its first
message, so the transcript's newest mode is the earlier process's, possibly bypass. The engine compares the
mode entry's timestamp (UTC) with the verified process start (`procStart`, checked against `ps`). A
`permission-mode` entry has no timestamp, so the nearest timestamped entry before it dates it. A mode written
before the process started is not used; the `--permission-mode` on the live launch arguments is, and with none
the fork starts in your configured default, as the source did. Slash commands such as `/context` write
timestamped entries but no mode entry, so a newer timestamp alone does not make the recorded mode current. If the
timestamps are missing or unreadable, the launch `--permission-mode` is used, and with none the fork is refused
rather than guessed. The code is `claude_permission_flags` and
`codex_permission_flags` in `herdr_app_fork.py`. The file is read backward and stops at the newest match, and never more than the last 64 MiB.

| Harness | Recorded value (newest wins) | Passed to the fork |
| --- | --- | --- |
| Claude Code | `permissionMode` of the newest `type: "user"` or `type: "permission-mode"` transcript entry, in file order; when the newest of each, both written since the process start, differ, the narrower of the two (limit 2 above). One of `default`, `acceptEdits`, `plan`, `auto`, `dontAsk`, `bypassPermissions`; anything else is refused | `--permission-mode <recorded>`, plus `--allow-dangerously-skip-permissions` only when it is on the source's launch arguments. Entry older than the process start, no entry, or timestamps unreadable: the `--permission-mode` on the launch arguments, if any (an unknown value is refused); with none, no `--permission-mode` and the fork uses your configured default (refused when the timestamps are unreadable) |
| Grok | The window's mode from the bottom edge of its input box (`Grok 4.7 (high) · plan`): no suffix is Agent, otherwise `always-approve`, `auto-review`, `plan` or `ask`. The mod reads the screen (`hc read`); only a line that starts with `╰`, ends with `╯`, sits right under a `│ ... │` box line of the same width and is among the last rows counts, so the same words printed in a message do not. Only Plan and Ask are also recorded for the session (`grok-picked-mode`); the two must agree or the fork is refused. **The screen is used only within the launch ceiling** (below) | `--always-approve`, `--permission-mode auto`, `--permission-mode default` (Agent) or `--permission-mode plan`; Ask has no flag, and Grok's own `--fork-session` keeps the recorded mode. They replace the `--always-approve`/`--yolo`/`--permission-mode` on the launch arguments. `--sandbox`, `--allow`, `--deny`, `--tools` and `--disallowed-tools` are copied from the launch arguments (a missing or unknown value is refused). Grok itself may save a mode switch made in a window (Shift+Tab) to `[ui] permission_mode` in `~/.grok/config.toml`; starting a fork with `--permission-mode` or `--always-approve` did not change that file in tests |
| Cursor Agent | The chat's store metadata: `mode` (`default`, `plan`, `debug`, `search`; anything else is refused) travels with the copy, and a resumed chat opens in it. `isRunEverything` and `approvalMode` (`allowlist`, `unrestricted`, `auto-review`) say the approval state | The metadata follows `/run-everything` and `/auto-review` in the window at once. `--force` for Run Everything, `--auto-review` for Auto-review. No option can narrow the `approvalMode` configured in `~/.cursor/cli-config.json`: a chat in command approval (allowlist) is refused unless the configuration is allowlist too, and an Auto-review chat is refused when the configuration is `unrestricted` (`--auto-review` was observed to open Run Everything there). `--sandbox enabled\|disabled` and `--approve-mcps` are copied from the launch arguments |
| Antigravity | The window's mode from the right side of the footer (`auto · Gemini Neon · high`, also `plan` and `accept-edits`). The mod reads the screen (`hc read`); the footer has to be the last row, right under the rule above it, in exactly that layout. The conversation file does not record the mode (a Shift+Tab change leaves it byte-identical). The Shift+Tab stop that shows no mode label cannot be started with `--mode`, so it is refused, as is a screen that is not read or shows a dialog. **The screen is used only within the launch ceiling** (below) | `--mode auto\|plan\|accept-edits` from the screen, replacing the `--mode` on the launch arguments. `--dangerously-skip-permissions` and `--sandbox` are copied from the launch arguments, in `-x` and `--x` spellings. The mode is checked before the conversation is branched |
| Codex | `approval_policy` and `sandbox_policy.type` of the newest `turn_context` rollout entry (`on-request`/`never`, `read-only`/`workspace-write`/`danger-full-access`; anything else is refused) | `--ask-for-approval` and `--sandbox` with those values, always, even when the source was launched without permission options: it may have relied on the Codex configuration and been narrowed in the session (`/approvals`), and the fork would otherwise start at the configured, possibly wider, policy. `--dangerously-bypass-approvals-and-sandbox` only when it is on the launch arguments and the recorded policy is still `never` plus `danger-full-access` (full access is otherwise passed as the two values). No recorded turn: the `--ask-for-approval` and `--sandbox` values on the launch arguments, if any (an unknown value is refused, the bypass switch is not passed); with none, nothing and the fork reads the Codex configuration |

**Launch ceiling for modes read from the screen (Grok, Antigravity).** Screen text is partly program output, so it can only narrow
a fork, never widen it. The launch arguments are the ceiling. With the harness's widest switch on them (Grok `--always-approve`
or `--yolo`, Antigravity `--dangerously-skip-permissions`) any window mode is within it. Without it, the window mode may not be
wider than the mode the launch arguments declare, or the harness default when they declare none, in this order: Grok Plan and Ask
(equal) < Agent < Auto-review < Always-approve (`--permission-mode default|acceptEdits` count as Agent, `plan|dontAsk` as Plan,
`auto` as Auto-review, `bypassPermissions` as Always-approve; with none, Grok starts in Agent); Antigravity `plan` < `accept-edits` < `auto`
(a new window starts in `auto`; a `--mode` on the arguments sets the ceiling). A wider window is refused with the mode it showed and the
launch option that would allow it, for example a Grok started without `--always-approve` whose box says Always-approve. The widest switch is
never added to a launch that did not have it. A Grok started plainly whose configuration makes it open in another mode is
therefore refused, not guessed; start it with the option.

A recorded `bypassPermissions` is passed on only if the source was launched with `--allow-dangerously-skip-permissions`
or `--permission-mode bypassPermissions`; otherwise the fork is refused, because that mode cannot be verified.
The launch arguments still decide which options apply at all. A listed option with a missing or malformed value
is refused. Prompts, credentials, `--resume`/`--continue`/`--session-id` values and every unknown flag are
never copied, and an option's value is never read as a flag. A read-only fork does not inherit any of this (see
"Actions in the app"). The TUI plugin's `safe_launch_flags` contract is unchanged.

Why the keys open overlays. `mod.open:<mod>` opens a mod as the overlay its `mod.json` describes, and takes no props, so two keys that
behave differently are two mods: `panel-fork-now` (a 4 px window that reads the focus, opens `panel-fork`'s worker for the plain
fork and closes itself) and `panel-fork` (a dialog, the chooser). That works with plain key bindings and needs no layout change or docked
copy. A `<mod>.<command>` binding would need a shown copy listening on `nextCommand()` in every layout.

The chooser does its work in its own dialog. Choosing a row keeps the dialog open with a spinner and a status line ("Reading the pane...",
"Starting the fork...", "Waiting for the new pane's agent to be idle (up to 45 seconds)...") until the fork has started, then closes it; a
refusal shows its reason in the same dialog. No window is left behind. Keys do nothing while it works, and closing the dialog earlier
(clicking away, or `mod.open` again, which toggles) can stop the fork before it begins, because `herdr-app check` reports that a reload
strands a mod's pending timers and async calls. A two-minute watchdog ends a fork that is still not done and shows why.

Window overlays are the exception, and are kept small. `openOverlay` takes `width`/`height` "in px, or up to 1: a share of the window", so
`width: 1, height: 1` is 100% of the window, not one pixel: measured on an isolated app instance with a visible background, a 1x1 `window`
overlay covered the whole 2560x1640 window, while 3, 4, 6 and 10 gave 6, 8, 12 and 20 physical pixels (2x display) centered in the
window, and 2 showed nothing. The original `panel-fork` `mod.json` declared such a 1x1 window; whether a full-window transparent overlay
takes mouse clicks was not tested (no OS clicks are sent to a real window). The only window left is the `panel-fork-now` worker, which is 4x4,
never `keep: true`, and closes itself on every path: success, refusal, error and the same two-minute watchdog (the reason then opens as a
dialog). The focus is read when the key is pressed (`panel-fork-now`) or the chooser opens, and the work stops if the focus has moved by the
time the fork is planned.

### Install

Requires the Herdr app with herdr-core 0.1.23+ (`herdr-app --version`), Python 3.10+
(the mod tries `/opt/homebrew/bin/python3`, `/usr/local/bin/python3`, `python3`, then
`/usr/bin/python3`; macOS's own `python3` may be 3.9 and then refuses with that reason),
and `/usr/sbin/lsof` for Codex, Grok, Cursor Agent and Antigravity.

```sh
git clone https://github.com/seungwonme/herdr-fork-from-message.git ~/.agents/plugins/herdr-fork-from-message
~/.agents/plugins/herdr-fork-from-message/herdr-app/install.sh
herdr-app check ~/.config/herdr-app/mods/panel-fork
```

The script copies `main.js` and `mod.json` of both mods into `~/.config/herdr-app/mods/panel-fork/` and `.../panel-fork-now/`
(`HERDR_APP_HOME` selects another home). The mod looks for the engine at
`~/.agents/plugins/herdr-fork-from-message/scripts/herdr_app_fork.py`; when you install from a
checkout elsewhere the script writes that checkout's engine path to
`mods/panel-fork/engine-path`. Rerun the script after changing `herdr-app/mods/`.
Engine changes apply immediately. The script never edits `keys.json`; it prints these lines, and you bind them yourself:

```json
{ "global": { "cmd-alt-f": "mod.open:panel-fork-now", "cmd-alt-shift-f": "mod.open:panel-fork" } }
```

An older `"cmd-alt-f": "mod.open:panel-fork"` line now opens the chooser: change it to `mod.open:panel-fork-now` to keep the instant fork on that key.
Both mods also add a command palette entry. To remove them, delete `~/.config/herdr-app/mods/panel-fork` and `.../panel-fork-now` and the key bindings.

### Limits

- Claude Code, Codex, Grok, Cursor Agent and Antigravity only, on this computer. Remote machines (`machine/t7` addresses) are refused.
  Pi, OMP, OMO, OpenCode, Copilot and Hermes are refused (see the harness table).
- Codex keeps an earlier thread's lock for a few minutes after `/new`, `/resume` or a sub-agent
  spawn. While the process holds several root threads the live one is not provable, so the fork
  is refused (or opens the picker for a plain `codex`) rather than guessing.
- A Codex run through the shared daemon (no `--no-daemon`) holds no files in the client process, so it
  cannot be identified. A source launched with custom `CLAUDE_CONFIG_DIR`/`CODEX_HOME`
  that differs from the app's environment is refused.
- A conversation with no saved messages yet (a fresh Claude after `/clear`, a new Codex thread)
  has nothing to fork and is refused.
- The new pane runs the agent as its own process, so closing the agent closes that pane.
  Codex's "Hooks need review" dialog, when your Codex configuration has an untrusted hook,
  appears in the fork as in any new Codex process. The fork never answers it.
- Grok's fork closes nothing in the source, but a Grok that has run `/new`, `/resume` or `/fork` in the same window
  keeps the earlier session's lease, so it holds several and is refused. A Grok whose session is kept by a
  separate background service holds no lease in the pane's process and is refused.
- Cursor Agent: the copy is a new chat titled "... (forked)" in Cursor's history. If the pane cannot be
  split after the copy is made, that chat stays; delete it from Cursor's chat list. A chat is copied from its files
  while the process has them open: the engine hashes them before and after and discards the copy if they changed.
- Antigravity: `session/fork` is served by a second `agy acp` process, which can fold the source conversation's
  write-ahead log into its main file when it closes the file. The bytes change, the content does not (compared
  table by table in a test run). A fork that fails leaves no pane.
- Grok's and Antigravity's modes and whether Cursor Agent is working are read from the text on the screen (Grok 2.0.25's box
  border, Antigravity 1.5.26 and 1.6.1's footer, Cursor Agent 2026.12.04's spinner line and input box). A release that words
  them differently, or a pane too narrow to show them, is refused, not guessed. Cursor and Grok panes squeezed to a few columns by
  many splits are refused for the same reason.
- Both panes share files; a conversation fork is **not a Git worktree**.

### Verification

Verified live for the actions in this section on an isolated app instance and core (`HERDR_APP_HOME`, `HC_SESSION`, scratch
`XDG_*`, started with `open -g -n`), with a Claude Code (`--model haiku`) and a Codex source that had each been given a codeword:
fork down and fork into a tab (Claude: new tab and pane in the source folder, argv exactly as planned), read-only for both
(Claude: plan mode with the restricted tools, a `Panel Fork (read-only)` pane title; Codex: `--sandbox read-only` with every MCP server
disabled), from-message for Claude (the Rewind menu opened in the new pane, the source untouched), and Codex's picker keys
(`ctrl+t`, `esc` opened Codex's "Browsing ... rewind" view, pressed by hand because the hooks dialog stopped the automatic path).
Codex from-message was refused by the wait and sent no key, as described above. The chooser's focus capture was checked with a probe mod
(a dialog holding the keyboard leaves `focused()` on the source pane) and its layout with `herdr-app shot`. The chooser's
own key handling is verified by the mod tests only: OS key events were not sent to the window. `tab.new` was also run with a folder containing a space, a quote and `$HOME` and arguments with spaces, quotes, `$HOME` and JSON: all arrived literally. Not run: Codex from-message with the hooks dialog answered, and `mod.open` pressed again while a from-message wait is running (it toggles, so it most likely closes the waiting overlay and with it the key presses).

`./scripts/check.sh` runs the engine tests (`tests/test_herdr_app_fork.py`, `tests/test_herdr_app_harnesses.py`), the mod test with a
recorded `herdr` module (`tests/herdr_app_mod.test.ts`) and `herdr-app check` on the mod. The window
path was exercised on an isolated app instance and core (`HERDR_APP_HOME` plus `HC_SESSION`), never on a
real window: a fork through `mod.open` of a Claude and a Codex conversation, the source folder, a new
session ID with inherited history and an unchanged parent, plus refusals for a shell pane and a working
source that create no pane. Inherited history was observed for both harnesses; a Claude fork also
answered a question about a throwaway codeword from the parent, and a Codex fork was not asked.

## Installation and identity

Requires Herdr 0.9.5+, Python 3.10+, and the selected agent CLI. Tests also require
Bun and Biome. No runtime SDK packages, service, provider key copying or remote
callback endpoint are installed.

```sh
git clone https://github.com/seungwonme/herdr-fork-from-message.git ~/.agents/plugins/herdr-fork-from-message
herdr --session default plugin link ~/.agents/plugins/herdr-fork-from-message
```

Claude, Codex, Grok, Cursor, OpenCode and Copilot need their matching Herdr
integration enabled in the **parent**. Do not disable parent hooks before identity
is reported. Grok's hook is `herdr integration install grok` after the `grok`
binary exists. Cursor's installed hook reports the session id this fork reads.
Every Claude fork receives an explicit new `--session-id`; only its optional
read-only child disables hooks. OpenCode/Copilot use configuration roots from the
invoking environment, not an owner snapshot: custom XDG/config roots must match the
source. This equivalence has not been established for arbitrary existing sources.

### OMP, Pi and OMO owner bridge

All three Pi-family sources require the plugin bridge, even when Pi reports a Herdr
path. The private owner descriptor additionally proves live model/thinking/settings
and configuration roots. It binds the exact session, transcript path, cwd,
PID/process start, server socket and terminal. Owner-only records expire after
20 seconds and refresh every five seconds. No log globbing, recent-file guessing,
process-environment scraping or transcript rewriting is used.

Startup registration waits up to ten seconds for the native pane label or
foreground owner to become visible, retrying on the existing heartbeat. A
persistent readiness failure warns once; duplicate/foreign owners and invalid
registration fail immediately with bounded candidate counts and PIDs, not argv.
A helper launched directly by a nested runtime proves its foreground ancestor
and skips registration without changing the parent's record. Inherited owner
markers alone never grant or deny ownership.

For a single new Pi/OMO process, add `--extension <absolute-bridge-path>` to its
normal launch command. No global configuration change is required for that process:

```text
~/.agents/plugins/herdr-fork-from-message/scripts/runtime_bridge.ts
```

The plugin explicitly adds this bridge to Pi/OMO children and preserves OMO's native
launcher and plugin. Before global registration, review the bridge and obtain approval;
append its path to existing extension arrays with the CLI's official configuration
interface, never replace other entries. Start a **new** source process afterward.
Existing processes are not remotely restarted or modified.

State lives at `~/.local/state/herdr/plugins/seungwonme.panel-fork/owners/`, or the
Herdr plugin state directory. `HERDR_PANEL_FORK_STATE_DIR` explicitly relocates it.
Child registration pins that root rather than inheriting an unrelated plugin root.

## Native launches and failure semantics

The source must be idle. Its foreground process and session are rechecked before
launch and its identity is checked after child startup. Native paths are:

```text
claude --resume ID --fork-session --session-id NEW_ID
grok --resume ID --fork-session
cursor --resume NEW_ID
codex fork ID
omp --fork PATH
pi --fork PATH
omo --fork PATH
opencode mini --session ID --fork
# Copilot: private sessions.fork({sessionId: ID}), then:
copilot --resume NEW_ID
```

Wrapper launchers: when the source pane's `custom:claude` or `custom:codex`
reporter saved `LAUNCHER --resume ID` (Claude) or `LAUNCHER resume ID` (Codex) as
its Herdr restart command, the fork starts with that launcher through a shell
launch: `LAUNCHER --resume ID --fork-session --session-id NEW_ID` for Claude and
`LAUNCHER fork ID` for Codex. Only an exact binding for the current session ID with
a plain command name is used; anything else keeps the native agent start. The
contract a wrapper must meet is in the next section.

### Wrapper launcher contract

Any command that starts Claude or Codex on a user's behalf (a proxy or gateway
launcher, an `ssh host codex` wrapper, a container entrypoint) can make Herdr
restart recovery and Panel Fork reopen its panes through the same command. Panel
Fork relies only on Herdr's public custom-integration API plus Herdr's saved
state; it does not know any particular wrapper. The wrapper has to:

1. **Run the agent on the pane's TTY.** Herdr recognises the pane's agent through
   the process on the pane terminal. An agent moved to another TTY, for example
   under `script(1)`, is invisible to Herdr, and once the agent's own Herdr hook
   reports a `herdr:<agent>` session the wrapper's `custom:<agent>` reports stop
   being honoured (`resume_not_accepted`). Credential injection that pipes the
   agent's stdout must therefore be avoided or done without re-terminalling.
2. **Register the resume command in the agent CLI's own shape, from the pane.**
   With `HERDR_ENV=1`, `HERDR_SOCKET_PATH` and `HERDR_PANE_ID` set (Herdr sets them
   in every pane shell):

   ```sh
   herdr pane report-agent --source custom:claude --agent claude --state idle \
     --seq "$(date +%s%N)" "$HERDR_PANE_ID" -- LAUNCHER --resume SESSION_ID
   herdr pane report-agent --source custom:codex --agent codex --state idle \
     --seq "$(date +%s%N)" "$HERDR_PANE_ID" -- LAUNCHER resume THREAD_ID
   ```

   `LAUNCHER` is a plain command name on `PATH` (letters, digits, `.`, `_`, `-`),
   not the agent's own name, and it must pass extra arguments through to the agent
   so that `LAUNCHER --resume ID --fork-session --session-id NEW_ID` and
   `LAUNCHER fork ID` work. Re-register whenever the session ID changes (Claude
   `/clear`, a new Codex thread).
3. **Report the agent's session reference too**, with
   `herdr pane report-agent-session --source herdr:<agent> --agent <agent> --seq N
   --agent-session-id ID PANE`, unless the agent's own Herdr hook already does.
   Panel Fork reads the source session from that reference.
4. **Keep reporting state, then release.** Once a custom reporter holds a pane,
   Herdr shows only the state that reporter sends (`idle`, `working`, `blocked`,
   `unknown`), so mirror the agent's lifecycle, and release when the agent exits
   so the pane returns to Herdr's own detection:

   ```sh
   herdr pane release-agent "$HERDR_PANE_ID" --source custom:codex --agent codex --seq "$(date +%s%N)"
   ```

   Herdr 0.9.5 accepts `release-agent` options only after the pane ID; options
   first fail with `unknown option` and the pane stays claimed.

Known trade-offs: Herdr's API does not expose the saved resume command, so Panel
Fork reads the owning session's `session.json` (format version 3) found through
`herdr session list --json`; another format version disables wrapper forks and
keeps the native start. For Codex the relayed `--profile`/`-p` is dropped because a
registered wrapper is assumed to select its own profile; a wrapper that wants the
pane's profile relayed must read it from its own configuration.

Allowlisted launch settings and live bridge values are relayed, not secret
arguments, inherited prompts or permission-bypass flags. OpenCode `--standalone`
is retained. Pi-family shell launches use owner-only temporary POSIX scripts with
shell-neutral paths. Unknown/ambiguous foreground identities fail closed, including
an OMO process advertised to Herdr as Pi. Exact Node process titles are supported
when Node hides argv; owner registration supplies live settings in that case.

Copilot uses a private headless process with a 30-second operation deadline, bounded
stdio frames, no client tool/auth/permission callbacks and private-process-group
cleanup. It does not resume the parent. The native API adds a source fork-info event;
this is bookkeeping, not a child answer or automatic model turn. An RPC acknowledgement
alone does not prove complete durable history. TUI startup must report the expected
new ID. The native CLI can still perform its own normal authentication/network startup.

A failed/login/trust/approval destination is **preserved**, never closed or answered
automatically. Parent resources are never closed. Failures are not replaced by fresh
conversations. A missing-ID native picker is reported separately as
`awaiting_selection`. Codex may delay its new ID until the first post-fork prompt; this is
`started_identity_pending`, not verified identity. Claude can verify its explicit
UUID from argv when read-only child hooks are disabled.

The optional historical picker sends keys only to the child (Codex Ctrl+T then Esc,
Claude Esc twice). Selection is manual. Claude code-restoration choices can modify
shared files; use conversation-only restoration.

## Optional read-only mode

Normal forks add no tool allowlist, read-only sandbox, question policy, goal pause
or MCP/hook restrictions. Native restored goals or automation can resume.
Only `--mode read-only` or the read-only action applies these controls:

- Claude: built-in `Read/Grep/Glob`, plan permissions, no MCP/hooks, appended policy.
- Codex: native read-only sandbox, no approval escalation; apps/hooks/multi-agent/shell
  feature disabled and transport-valid MCP overrides. Punctuated MCP names fail closed.
- OMP: `read/grep/glob`, explicit guard extension only, goal-disabled child overlay;
  every other tool call is denied, including dynamically introduced names.

New Pi/OMO/OpenCode/Copilot/Cursor/Grok read-only modes are **unverified and
rejected before creating a destination**. Native fork support does not imply
read-only support.
The child policy treats inherited work as background and forbids contacting the parent.
These are model-tool restrictions, not an OS filesystem sandbox. Shared files,
trusted runtime extensions, user terminal commands and changed permissions remain
outside that boundary.

### Live E2E

`scripts/e2e.py` forks real agents on a throw-away Herdr server and checks that the
child inherited the conversation. It is stdlib-only, makes model calls, and is not
part of `check.sh` or CI.

```sh
python3 scripts/e2e.py --agents claude,codex,omp   # the default set also adds claude-proxy,codex-proxy
python3 scripts/e2e.py --agents claude --args 'claude=--model sonnet' --keep
```

Per agent it starts a source in one disposable tab, gives it a random codeword, runs
`fork_from_message.py --pane ... --no-focus` against the test socket, then asserts:
status `ready` or `started_identity_pending`; the child pane exists; the source
session ID and transcript line count are unchanged; the child's session ID differs and
its last assistant message contains the codeword. A plain shell pane must fail without
creating a pane. The server, panes and temp dirs are removed afterwards (`--keep`
leaves them); the `default` session and the real owner state are not touched.

Defaults use cheap models: Claude `--model haiku`, OMP `--model
company-proxy/gpt-6.1-terra:low`, Codex your configured default. Override with
`--args AGENT=ARGS`. Codex starts with `--no-daemon`: with the shared app-server
daemon, its SessionStart hook runs in the daemon's environment, so a test pane never
reports a session ID. `claude-proxy` and `codex-proxy` need a human terminal because
the launchers refuse agent sessions; the tester reports `skipped` and never clears
agent markers. It never answers trust or approval dialogs: a blocked pane fails the
case with a screen excerpt. Pi, OMO, OpenCode, Copilot, Cursor and Grok are not covered. Live runs of Grok, Cursor Agent and Antigravity need a disposable harness home; see CONTRIBUTING "Live tests".

## Verification

```sh
./scripts/check.sh
```

Tests cover manifest-to-CLI defaults, argv/policy, owner settings, stale records,
source races, missing/wrong IDs, placements, failure preservation, interpreter and
Node-title identities, OMO launcher selection, blocked harnesses, navigation/goal
controls, and bounded RPC framing/callbacks/timeouts/private-process cleanup.

Earlier restricted-mode QA on macOS/Herdr 0.9.5 established OMP distinct
IDs/guard readiness/history, but its configured model returned 403. OMP 18.16.0
CLI flags have been checked locally; current provider behavior is not verified by
these tests. Claude's explicit UUID was observed in earlier QA. Earlier Claude
recall and Codex startup/MCP outcomes are not re-established by this change.

Additional model-free QA reused one disposable tab with one source and at most one
child at a time. Pi and OMO produced distinct child IDs with equal inherited native
fixture entries and unchanged parent IDs. Copilot's native logged event survived a
fork and a new headless process; its parent gained the native fork notification.
An initial log-only Copilot session without a native fork was not discoverable after
restart, so source persistence is a real prerequisite. OpenCode's isolated native API
rejected an empty-session fork; its missing Herdr integration prevented panel E2E.
It was not installed as part of QA.

No provider prompts were submitted. Model recall, complete tool-event fidelity and
Copilot/OpenCode TUI E2E are not claimed. These fixtures contain no private parent
content. Compatibility diagnostics and static API evidence do not mean every
recognized harness is fully supported. Cursor's snapshot is checked against the
installed 2026.11.22 store shape, not by a model-recall run. Grok's flags were
checked on 1.0.92; a live provider fork was not.

## Remove

Remove the bridge from extension arrays you configured, preserving other entries,
and start new processes. Then unlink:

```sh
herdr --session default plugin unlink seungwonme.panel-fork
```

The upstream `forkr` plugin can remain installed separately. No transcripts,
credentials, global rules, skills, existing hooks or keybindings are deleted.

## References

- [Base implementation](https://github.com/dmangla3/herdr-fork-from-message).
- [forkr](https://github.com/t4t5/herdr-forkr): direct current-point Herdr actions.
- [OMP native fork](https://github.com/can1357/oh-my-pi/blob/v18.12.6/docs/session-operations-export-share-fork-resume.md#fork).
- [Copilot fork schema](https://github.com/github/copilot-sdk/blob/v0.2.2/nodejs/src/generated/rpc.ts#L394-L410): omit `toEventId` for all events.
- [OpenCode session selection](https://github.com/anomalyco/opencode/blob/v2.1.4/packages/cli/src/session-target.ts).
- [Cursor slash commands](https://cursor.com/docs/cli/reference/slash-commands). Cursor 2026.11.22 still has no `--fork` flag; `/fork` switches the current process.
- [Grok sessions](https://docs.x.ai/build/features/sessions). Checked against Grok 1.0.92 `--resume --fork-session`; Grok 2.0.25 rejects `--session-id` with `--fork-session`.
- [Antigravity conversations](https://antigravity.google/docs/cli/conversations).

[MIT license](LICENSE). Upstream attribution retained.
