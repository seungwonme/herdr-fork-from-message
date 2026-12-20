// Panel Fork for the Herdr desktop app.
//
// `mod.open:panel-fork` (Cmd+Option+F in keys.json) opens this mod as an invisible overlay. It forks
// the focused Claude Code or Codex conversation into a new pane on the right and closes itself.
// Only a refusal shows a dialog, with the reason.
//
// The mod stays thin. The Python engine decides everything: it reads the terminal as `hc get` reports
// it, finds the live session ID from the harness's own files, and returns the exact command to run.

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
const settled = (state) => (state === "done" ? "idle" : state);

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

async function plan(script, snapshot) {
	let failure = "No Python 3.10+ interpreter could be started";
	for (const python of PYTHONS) {
		let r;
		try {
			r = await exec(python, [script, "plan", "--snapshot-json", snapshot], {
				timeout: 30000,
			});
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
			throw new Refusal("Focus a Claude Code or Codex pane first.");
		const first = await readTerminal(f.terminal);
		const result = await plan(await engineScript(), first.text);
		if (result.status === "refused") return result.reason;
		// The plan describes the terminal as it was a moment ago: confirm it, and the focus, still hold.
		const again = await readTerminal(f.terminal);
		if (!sameSource(result, again.json) || focused()?.pane !== f.pane) {
			throw new Refusal(
				"The source pane changed while the fork was being prepared. Nothing was started.",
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
