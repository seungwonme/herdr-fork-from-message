// Panel Fork for the Herdr desktop app.
//
// `mod.open:panel-fork` (Cmd+Option+F in keys.json) opens this mod as an invisible overlay. It forks
// the focused Claude Code, Codex, Grok, Cursor Agent or Antigravity conversation into a new pane on the
// right and closes itself. Only a refusal shows a dialog, with the reason.
//
// The mod stays thin. The Python engine decides everything: it reads the terminal as `hc get` reports
// it, finds the live session ID from the harness's own files, and returns the exact command to run.
// Cursor and Antigravity forks need a copy made first. The engine says so (`commit_required`) without
// making it; the mod confirms the source pane is unchanged, then asks again with `--commit`.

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

async function plan(script, snapshot, commit = false, screen = null) {
	let failure = "No Python 3.10+ interpreter could be started";
	for (const python of PYTHONS) {
		let r;
		try {
			const args = [script, "plan", "--snapshot-json", snapshot];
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
		// `herdr-app check` runs init for real and must not fork anything.
		if (checking() || props()?.reason) return;
		cx.spawn(async (cx) => {
			let reason = null;
			try {
				reason = await this.fork();
			} catch (e) {
				reason =
					e instanceof Refusal
						? e.message
						: `Panel Fork failed: ${e?.message ?? e}`;
			}
			const overlay = props()?.overlay;
			if (reason) {
				// The invisible overlay cannot grow, so the reason opens in its own dialog.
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
	async fork() {
		const f = focused();
		if (!f?.pane || !f.terminal)
			throw new Refusal(
				"Focus a Claude Code, Codex, Grok, Cursor Agent or Antigravity pane first.",
			);
		const script = await engineScript();
		const first = await readTerminal(f.terminal);
		const screen = await readScreen(f.terminal);
		let result = await plan(script, first.text, false, screen);
		if (result.status === "refused") return result.reason;
		// The plan describes the terminal as it was a moment ago: confirm it, and the focus, still hold.
		const again = await readTerminal(f.terminal);
		if (!sameSource(result, again.json) || focused()?.pane !== f.pane) {
			throw new Refusal(
				"The source pane changed while the fork was being prepared. Nothing was started.",
			);
		}
		if (result.mode) {
			// The plan read something from the screen (a mode, or Cursor being idle): the screen now has to say the same.
			const now = await plan(
				script,
				again.text,
				false,
				await readScreen(f.terminal),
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
			result = await plan(script, first.text, true, screen);
			if (result.status === "refused") return result.reason;
		}
		// `awaiting_selection` is a Codex picker pane: a command to run like `ready`.
		const runnable = ["ready", "awaiting_selection"].includes(result.status);
		if (!runnable || !result.argv?.length) {
			throw new Refusal(
				`The fork engine gave no command to run (status ${result.status}). Nothing was started.`,
			);
		}
		run("pane.split", { pane: f.pane, direction: "right", argv: result.argv });
		return null;
	}

	render() {
		const reason = props()?.reason;
		if (!reason) return div().id("panel-fork-idle").size(1);
		const t = theme();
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
