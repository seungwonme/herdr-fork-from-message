# Contributing

Issues and focused pull requests are welcome.

## Development setup

Requirements are Python 3.10 or newer, Bun and Biome. Live verification requires
Herdr 0.9.5 or newer and the selected agent CLI.

```sh
git clone https://github.com/seungwonme/herdr-fork-from-message.git
cd herdr-fork-from-message
./scripts/check.sh
```

The project intentionally has no third-party runtime or test dependencies.

## Making changes

1. Add or update a focused unit test for behavior changes.
2. Keep native agent forking intact. Do not modify an existing agent transcript or session file. Cursor's fork may create a new session directory from a read-only snapshot; it must not write the source store.
3. Preserve clear failures and leave partially started destinations available.
4. Run `./scripts/check.sh`.
5. Review the diff for unrelated changes before opening a pull request.

Live tests must reuse one disposable tab, with one source and at most one child
pane at a time. Record the owned tab/pane IDs before launching. Verify the child
and unchanged source identity, collect the evidence, then close the owned child
before the next case. On failure, inspect and collect the preserved destination
before cleaning it up; do not accumulate failed panes. Close the owned source and
tab at the end, and verify unrelated panes and focus are unchanged. Never close
a pre-existing user pane or leave a test agent running after evidence collection.

`scripts/e2e.py` automates these rules against an isolated Herdr server
(`herdr --session pfe2e-*`, its own socket and `HERDR_PANEL_FORK_STATE_DIR`). It
makes real model calls, so `check.sh` and CI never run it:

```sh
python3 scripts/e2e.py --agents claude,codex,omp
```

Run the wrapper cases (`claude-proxy`, `codex-proxy`) from a human terminal; from
an agent session they report `skipped`. See README "Live E2E".

The isolated Herdr server does not isolate the harnesses. Grok, Cursor Agent and
Antigravity (`agy`) write sessions, trust entries, settings and caches into their
own homes, and may update themselves. Live tests that start them must use a
disposable home and an allowlisted environment (`env -i`), call the binary by
absolute path so shell aliases do not add flags, and make no model call unless the
test needs one:

| Harness | Disposable home | Auto-update off |
| --- | --- | --- |
| Grok | `HOME` and `GROK_HOME` | `--no-auto-update` and `GROK_DISABLE_AUTOUPDATER=1` |
| Cursor Agent | `HOME`, `CURSOR_CONFIG_DIR` and `CURSOR_DATA_DIR`; `AGENT_CLI_CREDENTIAL_STORE=file` keeps credentials out of the Keychain | `--disable-auto-update` (hidden flag) |
| Antigravity | `HOME` only | `AGY_CLI_DISABLE_AUTO_UPDATE=true` |

- Verified by running (isolated launch to the sign-in screen, no credentials, real
  homes diffed before and after): Grok `GROK_HOME` (config, logs, agent id) plus
  `HOME` (`$HOME/.grok/runtime`); Cursor Agent `CURSOR_CONFIG_DIR`
  (`cli-config.json`), `CURSOR_DATA_DIR` (`projects/`) and `HOME`
  (`.cursor/agent-cli-state.json`, which ignores both variables). Cursor chats
  (`chats/<md5 of cwd>`) live under `CURSOR_CONFIG_DIR` according to the bundle, not
  observed.
- Not run: Antigravity. It has no relocation variable (`GEMINI_CLI_HOME` is not read
  by the binary); it resolves its home from `HOME`, which is the Go default and
  unverified here. Its update flag is confirmed only from its own logs: with the
  variable set it logs "Auto-update disabled", without it the updater replaces the
  installed binary in place, which `HOME` cannot redirect. The Homebrew `agy`
  wrapper sets the variable; launching the binary directly or from a scrubbed
  environment does not. Grok update flags are documented only.
- Cursor Agent also drops a `.running/<pid>` marker in its real install directory
  even when its home is isolated; remove your stale marker after killing the test
  process. Its background updater can also switch the `cursor-agent`, `agent` and
  `grok` commands in `~/.local/bin`; `--disable-auto-update` gates it.
- Grok warns when `GROK_HOME` is under `/tmp`, which macOS clears; use a path from
  `mktemp -d` and keep it short for Cursor Agent.
- `CLAUDE_CONFIG_DIR` and `CODEX_HOME` relocate Claude Code and Codex, and
  `scripts/e2e.py` reads them; they were not re-verified here.

If a test must use a real home, for example to make logged-in model calls, back up
the files it can change first (Grok `config.toml`, `trusted_folders.toml` and
`active_sessions.json`; Cursor `cli-config.json` and `agent-cli-state.json`;
Antigravity `settings.json` and `history.jsonl`), never toggle modes or settings
there (Grok's Shift+Tab rewrites `[ui] permission_mode` in `config.toml`), and
delete the sessions the test created (Grok session, lease and writer entries;
Cursor chat bucket; Antigravity conversations, brain, annotations and presence).

Use a conventional commit subject such as `fix: handle changed picker marker`.

## Pull requests

Describe the user-visible change, the failure case it addresses, and the exact
verification performed. Avoid bundling formatting or unrelated refactors with a
behavior change.

## Releasing

1. Update `version` in `herdr-plugin.toml`.
2. Move the relevant changelog entries under a dated version heading.
3. Run `./scripts/check.sh` and verify a disposable live fork when behavior changed.
4. Commit the release, create the matching `v<version>` tag, and publish that tag.
