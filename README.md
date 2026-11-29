# Panel Fork for Herdr

Personal fork of [dmangla3/herdr-fork-from-message](https://github.com/dmangla3/herdr-fork-from-message), MIT.
One Herdr action opens an independent copy using the agent's native fork operation.
When a plain Codex pane has no reported session ID, it opens the
native conversation picker in the new panel instead. Choose the source there to fork.
Claude Code, Codex, Grok, OMP, Pi and OMO have native launch paths. Cursor
gets a read-only store snapshot and resumes only the new id. OpenCode and
Copilot adapters require the prerequisites below. Antigravity and Hermes
are recognized but safely rejected, not silently resumed.

The parent receives no keystrokes or automatic child replies. Native bookkeeping
can still append fork metadata, notably Copilot's source `session.info` fork event.
Normal forks use native permissions and tools. Read-only mode is a separate option.
Both panels share files; a conversation fork is **not a Git worktree**.

## Harness compatibility

| Harness / inspected version | Automatic Panel Fork | Requirements / evidence |
| --- | --- | --- |
| Claude Code 2.1.310 | Native | Trusted Herdr ID; explicit new UUID |
| Codex 0.164.0 | Native | Trusted Herdr ID; child identity can remain pending until a new prompt |
| Grok 1.0.92 | Native | `grok --resume ID --fork-session --session-id NEW`; trusted Herdr ID. Provider E2E unverified |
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
grok --resume ID --fork-session --session-id NEW_ID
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
case with a screen excerpt. Pi, OMO, OpenCode, Copilot, Cursor and Grok are not covered.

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
- [Grok sessions](https://docs.x.ai/build/features/sessions). Checked against Grok 1.0.92 `--resume --fork-session --session-id`.
- [Antigravity conversations](https://antigravity.google/docs/cli/conversations).

[MIT license](LICENSE). Upstream attribution retained.
