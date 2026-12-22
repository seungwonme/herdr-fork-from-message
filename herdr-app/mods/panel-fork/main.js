// Panel Fork for the Herdr desktop app.
//
// `mod.open:panel-fork` (Cmd+Option+Shift+F in keys.json) opens a small chooser over the focused Claude Code, Codex,
// Grok, Cursor Agent or Antigravity pane: fork right (the default, Enter), fork down, fork into a new tab,
// fork read-only, or fork from an earlier message. The TUI plugin has the same five actions. Cmd+Option+F forks right at
// once, with no chooser: that is the small `panel-fork-now` mod, which opens this mod's worker below.
//
// Choosing a row does the work in the chooser itself: the dialog stays open with a status line until the fork has started,
// then closes (a refusal shows its reason in the same dialog). `panel-fork-now` (Cmd+Option+F, no chooser) opens this
// mod's `props.action` worker, a 4 px window overlay that does the same work and closes itself on every path (success,
// refusal, error and a two-minute watchdog). It is never `keep: true`. Do not size such a window 1x1: a `width` or
// `height` of 1 or less is a share of the window, so 1 covers all of it.
//
// The mod stays thin. The Python engine decides everything: it reads the terminal as `hc get` reports
// it, finds the live session ID from the harness's own files, and returns the exact command to run for the
// kind of fork asked for (`--mode fork|read-only|message`). Cursor and Antigravity forks need a copy made
// first. The engine says so (`commit_required`) without making it; the mod confirms the source pane is
// unchanged, then asks again with `--commit`. A from-message fork also needs the earlier-message picker opened
// in the NEW pane: once that pane's agent is idle the mod presses the keys the engine named on that terminal
// only (`hc keys <new terminal>`, never `terminal.send_key`, which defaults to the focused one).

import { h_flex, v_flex } from "gpui-base";
import { div, View } from "gpui-kit";
import {
	appHome,
	checking,
	closeOverlay,
	exec,
	focused,
	hc,
	home,
	openOverlay,
	panes,
	props,
	readTextFile,
	run,
	theme,
} from "herdr";

// Where the engine lives when `engine-path` (next to this file) does not name another one.
const DEFAULT_ENGINE =
	"/.agents/plugins/herdr-fork-from-message/scripts/herdr_app_fork.py";
// A GUI app may not have the shell PATH, and the system python3 is older than the engine needs.
const PYTHONS = [
	"/opt/homebrew/bin/python3",
	"/usr/local/bin/python3",
	"python3",
	"/usr/bin/python3",
];

class Refusal extends Error {}

// The five actions of the TUI plugin. `mode` is the engine's kind of fork, `dest` the split direction or a new tab.
const ACTIONS = [
	{
		id: "fork",
		key: "r",
		mode: "fork",
		dest: "right",
		label: "Fork right",
		hint: "Split to the right",
	},
	{
		id: "fork-down",
		key: "d",
		mode: "fork",
		dest: "down",
		label: "Fork down",
		hint: "Split below",
	},
	{
		id: "fork-tab",
		key: "t",
		mode: "fork",
		dest: "tab",
		label: "Fork into a new tab",
		hint: "Open the fork in its own tab",
	},
	{
		id: "read-only",
		key: "o",
		mode: "read-only",
		dest: "right",
		label: "Fork read-only",
		hint: "Claude Code and Codex: read tools only",
	},
	{
		id: "from-message",
		key: "m",
		mode: "message",
		dest: "right",
		label: "Fork from an earlier message",
		hint: "Claude Code and Codex: opens their message picker",
	},
];
// The new pane's agent has this long to become idle before the picker keys are given up on (the TUI plugin waits 45 s).
const START_WAIT_MS = 45000;
const START_POLL_MS = 250;
const KEY_GAP_MS = 200;
// A fork that is still not done after this long is given up on and its window closed, whatever it is waiting for.
const WATCHDOG_MS = 120000;
const FOCUS_REASON =
	"Focus a Claude Code, Codex, Grok, Cursor Agent or Antigravity pane first.";

const GAVE_UP =
	"Panel Fork gave up after two minutes. No further key was sent; a new pane that was already started was left as it is.";

const sleep = (cx, ms) => new Promise((resolve) => cx.timer.after(ms, resolve));

// Does the new pane's program look like the command the engine planned? Claude carries its own new session ID;
// Codex has none, so its arguments after the program name must match.
function isPlannedChild(terminal, planned) {
	const argv = terminal?.foreground?.argv;
	if (!Array.isArray(argv)) return false;
	if (planned.child_session_id) return argv.includes(planned.child_session_id);
	return (
		JSON.stringify(argv.slice(1)) === JSON.stringify(planned.command?.slice(1))
	);
}

// "done" turns into "idle" when the person looks at the pane, which is how they got here.
// Cursor Agent reports no state (`status: null`): both sides then read as null.
const settled = (state) => (state === "done" ? "idle" : (state ?? null));

function sameSource(plan, terminal) {
	const fg = terminal?.foreground ?? {};
	const s = plan.source ?? {};
	return (
		terminal?.address === s.terminal &&
		fg.pid === s.pid &&
		JSON.stringify(fg.argv) === JSON.stringify(s.argv) &&
		settled(terminal?.status?.state) === settled(s.state)
	);
}

async function engineScript() {
	const configured = await readTextFile(
		`${appHome()}/mods/panel-fork/engine-path`,
	);
	const path = configured?.trim();
	return path ? path : `${home()}${DEFAULT_ENGINE}`;
}

async function readTerminal(address) {
	const r = await hc(["get", address, "--json"]);
	if (r.code !== 0)
		throw new Refusal(
			`Cannot read terminal ${address}: ${r.stderr.trim() || `hc exited ${r.code}`}`,
		);
	try {
		return { text: r.stdout.trim(), json: JSON.parse(r.stdout) };
	} catch {
		throw new Refusal(`hc returned unreadable data for terminal ${address}`);
	}
}

// Grok and Antigravity show their approval mode only on screen, and Cursor Agent shows whether it is working only there.
// Only the bottom lines carry that, and only they are passed on.
async function readScreen(address) {
	const r = await hc(["read", address]);
	if (r.code !== 0) return null;
	return r.stdout
		.split("\n")
		.filter((line) => line.trim())
		.slice(-12)
		.join("\n");
}

function requireKind(planned, action) {
	if ((planned.fork_mode ?? "fork") !== action.mode) {
		throw new Refusal(
			`The fork engine planned a "${planned.fork_mode ?? "fork"}" fork where "${action.mode}" was asked. Nothing was started.`,
		);
	}
}

// A read-only plan must carry the restrictions it names, whatever else the engine says.
function restricted(planned) {
	const c = planned.command ?? [];
	const sandbox = c.indexOf("--sandbox");
	return Boolean(
		planned.restrictions &&
			(c[c.indexOf("--tools") + 1] === "Read,Grep,Glob" ||
				(sandbox >= 0 && c[sandbox + 1] === "read-only")),
	);
}

// The pane the split or tab just made: the one terminal pane that was not there before.
async function findChild(cx, before, sourceTerminal) {
	for (let i = 0; i < 20; i++) {
		const added = panes().filter((p) => p.terminal && !before.has(p.pane));
		if (added.length > 1)
			throw new Refusal(
				"The fork was started, but more than one new pane appeared, so the new pane could not be identified. No key was sent.",
			);
		if (added.length === 1) {
			if (added[0].terminal === sourceTerminal)
				throw new Refusal(
					"The new pane shows the source terminal. No key was sent.",
				);
			return added[0];
		}
		await sleep(cx, 150);
	}
	return null;
}

// Waits for the new pane's agent to be idle, then opens its own earlier-message picker by pressing the keys the
// engine named. Nothing is pressed if the child is blocked, ended, not the planned program, or the source changed.
async function openPicker(cx, planned, source, child, cancelled) {
	let ready = false;
	const deadline = Date.now() + START_WAIT_MS;
	while (!ready && Date.now() < deadline) {
		if (cancelled()) throw new Refusal(GAVE_UP);
		const r = await hc(["get", child.terminal, "--json"]);
		let terminal = null;
		try {
			terminal = r.code === 0 ? JSON.parse(r.stdout) : null;
		} catch {}
		if (terminal) {
			const state = terminal.status?.state ?? null;
			if (terminal.state !== "live")
				throw new Refusal(
					"The forked agent ended before it was ready. No key was sent.",
				);
			if (state === "blocked")
				throw new Refusal(
					"The forked agent is waiting for login, trust or permission input. No key was sent and no approval was answered; the new pane was left as it is.",
				);
			ready = isPlannedChild(terminal, planned) && settled(state) === "idle";
		}
		if (!ready) await sleep(cx, START_POLL_MS);
	}
	if (!ready)
		throw new Refusal(
			"The forked agent was not idle and ready within 45 seconds (a dialog such as Codex's hooks review does not report as blocked). No key was sent; the new pane was left as it is. Answer what it shows and open the message picker there yourself.",
		);
	if (cancelled()) throw new Refusal(GAVE_UP);
	// The source must still be the conversation that was forked.
	const now = await readTerminal(source.terminal);
	if (!sameSource(planned, now.json))
		throw new Refusal(
			"The source pane changed during the fork. No key was sent; the new pane was left as it is.",
		);
	for (const [i, key] of planned.after_start_keys.entries()) {
		if (i) await sleep(cx, KEY_GAP_MS);
		const r = await hc(["keys", child.terminal, key]);
		if (r.code !== 0)
			throw new Refusal(
				`Could not press ${key} in the new pane: ${r.stderr.trim() || `hc exited ${r.code}`}`,
			);
	}
}

async function plan(script, snapshot, mode, commit = false, screen = null) {
	let failure = "No Python 3.10+ interpreter could be started";
	for (const python of PYTHONS) {
		let r;
		try {
			const args = [
				script,
				"plan",
				"--snapshot-json",
				snapshot,
				`--mode=${mode}`,
			];
			if (screen !== null) args.push(`--screen=${screen}`);
			if (commit) args.push("--commit");
			r = await exec(python, args, { timeout: 60000 });
		} catch (e) {
			failure = `Cannot start ${python}: ${e?.message ?? e}`;
			continue;
		}
		try {
			return JSON.parse(r.stdout);
		} catch {
			throw new Refusal(
				`The fork engine failed (${python} ${script}): ${(r.stderr || r.stdout).trim().slice(0, 300)}`,
			);
		}
	}
	throw new Refusal(failure);
}

export default class PanelFork extends View {
	init(_props, cx) {
		const p = props() ?? {};
		this.at = 0;
		this.reason = null;
		this.working = null;
		this.timedOut = false;
		// A refusal dialog only shows its reason. `herdr-app check` runs init for real and must not fork anything.
		if (p.reason) return;
		if (p.action) {
			if (!checking()) this.work(cx, p);
			return;
		}
		// The chooser. Read the focus before taking the keyboard: the fork is of the pane that was focused when it opened.
		const f = focused();
		this.source =
			f?.pane && f.terminal
				? { pane: f.pane, terminal: f.terminal, space: f.space }
				: null;
		this.handle = cx.focus_handle();
		this.handle.focus();
	}

	// The 4 px overlay that does the work for one chosen action.
	work(cx, p) {
		let finished = false;
		cx.timer.after(WATCHDOG_MS, () => {
			if (finished) return;
			finished = true;
			this.timedOut = true;
			const overlay = props()?.overlay;
			if (overlay) closeOverlay(overlay);
			openOverlay({
				mod: "panel-fork",
				props: { reason: GAVE_UP },
				kind: "dialog",
				width: 480,
			});
		});
		cx.spawn(async (cx) => {
			let reason = null;
			try {
				const action = ACTIONS.find((a) => a.id === p.action);
				if (!action || !p.source?.pane || !p.source.terminal)
					throw new Refusal("Panel Fork was opened without a valid source.");
				reason = await this.fork(cx, action, p.source);
			} catch (e) {
				reason =
					e instanceof Refusal
						? e.message
						: `Panel Fork failed: ${e?.message ?? e}`;
			}
			if (finished) return; // the watchdog already closed this window and showed its own dialog
			finished = true;
			const overlay = props()?.overlay;
			if (reason) {
				// The overlay is a few pixels wide and cannot grow, so the reason opens in its own dialog.
				if (overlay) closeOverlay(overlay);
				openOverlay({
					mod: "panel-fork",
					props: { reason },
					kind: "dialog",
					width: 480,
				});
			} else if (overlay) {
				closeOverlay(overlay);
			}
			cx.notify();
		});
	}

	// Returns null after starting the fork, or the reason it was refused.
	async fork(cx, action, source, say = () => {}) {
		say("Reading the pane...");
		const script = await engineScript();
		const first = await readTerminal(source.terminal);
		const screen = await readScreen(source.terminal);
		let result = await plan(script, first.text, action.mode, false, screen);
		if (result.status === "refused") return result.reason;
		requireKind(result, action);
		// The plan describes the terminal as it was a moment ago: confirm it, and the focus, still hold.
		const again = await readTerminal(source.terminal);
		if (!sameSource(result, again.json) || focused()?.pane !== source.pane) {
			throw new Refusal(
				"The source pane changed while the fork was being prepared. Nothing was started.",
			);
		}
		if (result.mode) {
			// The plan read something from the screen (a mode, or Cursor being idle): the screen now has to say the same.
			const now = await plan(
				script,
				again.text,
				action.mode,
				false,
				await readScreen(source.terminal),
			);
			if (now.status === "refused") return now.reason;
			if (now.mode !== result.mode) {
				throw new Refusal(
					"The pane's mode changed while the fork was being prepared. Nothing was started.",
				);
			}
		}
		if (result.status === "commit_required") {
			// Only now is the copy made, from the snapshot the plan was made for.
			result = await plan(script, first.text, action.mode, true, screen);
			if (result.status === "refused") return result.reason;
			requireKind(result, action);
		}
		// `awaiting_selection` is a Codex picker pane: a command to run like `ready`, but only for a plain fork.
		const runnable =
			result.status === "ready" ||
			(result.status === "awaiting_selection" && action.mode === "fork");
		if (!runnable || !result.argv?.length) {
			throw new Refusal(
				`The fork engine gave no command to run (status ${result.status}). Nothing was started.`,
			);
		}
		if (action.mode === "read-only" && !restricted(result)) {
			throw new Refusal(
				"The fork engine's command has no read-only restrictions, so it was not started.",
			);
		}
		if (action.mode === "message" && !result.after_start_keys?.length) {
			throw new Refusal(
				"The fork engine named no keys for the message picker. Nothing was started.",
			);
		}
		if (this.timedOut) throw new Refusal(GAVE_UP);
		say("Starting the fork...");
		const before = new Set(panes().map((pane) => pane.pane));
		if (action.dest === "tab") {
			run("tab.new", {
				...(source.space ? { space: source.space } : {}),
				argv: result.argv,
			});
		} else {
			run("pane.split", {
				pane: source.pane,
				direction: action.dest,
				argv: result.argv,
			});
		}
		if (action.mode === "fork") return null;
		const child = await findChild(cx, before, source.terminal);
		if (action.mode === "read-only") {
			// Only a label, so a failure to find the pane is not worth a refusal.
			if (child) {
				run("pane.rename", {
					pane: child.pane,
					name: "Panel Fork (read-only)",
				});
			}
			return null;
		}
		if (!child) {
			throw new Refusal(
				"The fork was started, but its new pane could not be identified, so no key was sent to it. Open the message picker there yourself.",
			);
		}
		say("Waiting for the new pane's agent to be idle (up to 45 seconds)...");
		await openPicker(cx, result, source, child, () => this.timedOut);
		return null;
	}

	// Chooser: do one action in this very dialog, which stays open and shows what it is doing until the fork has started, and
	// then closes itself (or shows the reason). No window is left behind.
	choose(id, cx) {
		if (this.working) return;
		const action = ACTIONS.find((a) => a.id === id);
		if (!action || !this.source) {
			this.reason = FOCUS_REASON;
			cx?.notify();
			return;
		}
		const source = this.source;
		this.working = action;
		this.status = "Reading the pane...";
		let finished = false;
		cx.timer.after(WATCHDOG_MS, () => {
			if (finished) return;
			finished = true;
			this.timedOut = true;
			this.working = null;
			this.reason = GAVE_UP;
			cx.notify();
		});
		cx.spawn(async (cx) => {
			let reason = null;
			try {
				reason = await this.fork(cx, action, source, (text) => {
					this.status = text;
					cx.notify();
				});
			} catch (e) {
				reason =
					e instanceof Refusal
						? e.message
						: `Panel Fork failed: ${e?.message ?? e}`;
			}
			if (finished) return;
			finished = true;
			this.working = null;
			if (reason) {
				this.reason = reason;
				cx.notify();
			} else {
				const overlay = props()?.overlay;
				if (overlay) closeOverlay(overlay);
			}
		});
	}

	// Returns true when the key was used.
	onKey(e, cx) {
		const m = e.modifiers ?? {};
		if (m.control || m.alt || m.platform) return false;
		const k = e.key;
		const close = () => closeOverlay(props()?.overlay);
		if (this.working) return true; // a fork is being started in this dialog: keys do nothing until it ends
		if (this.reason) return false;
		if (k === "escape") close();
		else if (k === "down" || k === "j") {
			this.at = (this.at + 1) % ACTIONS.length;
			cx?.notify();
		} else if (k === "up" || k === "k") {
			this.at = (this.at + ACTIONS.length - 1) % ACTIONS.length;
			cx?.notify();
		} else if (k === "enter") this.choose(ACTIONS[this.at].id, cx);
		else {
			const typed = (e.key_char ?? k ?? "").toLowerCase();
			const hit = ACTIONS.find(
				(a, i) => a.key === typed || String(i + 1) === typed,
			);
			if (!hit) return false;
			this.choose(hit.id, cx);
		}
		return true;
	}

	render() {
		const p = props() ?? {};
		if (p.action) return div().id("panel-fork-idle").size(1);
		const reason = p.reason ?? this.reason;
		const t = theme();
		if (reason) return this.renderReason(t, reason);
		if (this.working) return this.renderWorking(t);
		return v_flex()
			.id("panel-fork-chooser")
			.track_focus(this.handle)
			.on_key_down((e, cx) => {
				if (this.onKey(e, cx)) cx.stop_propagation();
			})
			.size_full()
			.min_h(0)
			.p(18)
			.gap(12)
			.rounded(8)
			.bg(t.popover)
			.text_color(t.foreground)
			.child(
				h_flex()
					.items_center()
					.child(
						div()
							.flex_1()
							.text_size(15)
							.font_semibold()
							.child("Fork this conversation"),
					)
					.child(div().text_size(11).text_color(t.dim).child("Esc")),
			)
			.child(
				v_flex()
					.gap(2)
					.children(
						ACTIONS.map((a, i) =>
							h_flex()
								.id(`pf-${a.id}`)
								.h(44)
								.px(10)
								.gap(10)
								.items_center()
								.rounded(6)
								.cursor_pointer()
								.when(i === this.at, (el) => el.bg(t.selected))
								.hover((s) => s.bg(t.hover))
								.on_click((_e, cx) => this.choose(a.id, cx))
								.child(
									v_flex()
										.flex_1()
										.min_w(0)
										.child(div().text_size(13).child(a.label))
										.child(
											div()
												.text_size(11)
												.text_color(t.muted)
												.truncate()
												.child(a.hint),
										),
								)
								.child(
									div()
										.text_size(11)
										.text_color(t.dim)
										.child(`${a.key.toUpperCase()}  ${i + 1}`),
								),
						),
					),
			);
	}

	renderWorking(t) {
		return v_flex()
			.id("panel-fork-working")
			.track_focus(this.handle)
			.on_key_down((e, cx) => {
				if (this.onKey(e, cx)) cx.stop_propagation();
			})
			.size_full()
			.min_h(0)
			.p(18)
			.gap(12)
			.rounded(8)
			.bg(t.popover)
			.text_color(t.foreground)
			.child(
				h_flex()
					.items_center()
					.gap(8)
					.child(
						div()
							.text_size(15)
							.text_color(t.muted)
							.frames(["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"], 90),
					)
					.child(
						div()
							.flex_1()
							.text_size(15)
							.font_semibold()
							.child(`${this.working.label}...`),
					),
			)
			.child(
				div()
					.text_size(12.5)
					.text_color(t.muted)
					.child(this.status ?? ""),
			)
			.child(
				div()
					.text_size(11)
					.text_color(t.dim)
					.child(
						"This window closes when the fork has started. Closing it earlier can stop the fork before it begins.",
					),
			);
	}

	renderReason(t, reason) {
		// Esc closes a dialog natively, so this view takes no keyboard of its own.
		return v_flex()
			.id("panel-fork-refused")
			.w_full()
			.p(18)
			.gap(12)
			.bg(t.popover)
			.text_color(t.foreground)
			.child(
				h_flex()
					.items_center()
					.justify_between()
					.child(
						div()
							.text_size(15)
							.font_semibold()
							.child("Panel Fork could not fork"),
					)
					.child(div().text_size(11).text_color(t.dim).child("Esc")),
			)
			.child(
				div()
					.text_size(12.5)
					.line_height("19px")
					.text_color(t.muted)
					.child(reason),
			)
			.child(
				h_flex()
					.justify_end()
					.child(
						h_flex()
							.id("pf-close")
							.h(32)
							.px(14)
							.items_center()
							.rounded(8)
							.border_1()
							.border_color(t.input)
							.bg(t.raised)
							.text_color(t.foreground)
							.text_size(12)
							.cursor_pointer()
							.hover((s) => s.opacity(0.88))
							.on_click(() => closeOverlay(props().overlay))
							.child("Close"),
					),
			);
	}
}
