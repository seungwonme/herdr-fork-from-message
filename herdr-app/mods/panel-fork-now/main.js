// Panel Fork, fork right now: the instant key.
//
// `mod.open:panel-fork-now` (Cmd+Option+F in keys.json) forks the focused Claude Code, Codex, Grok, Cursor Agent or
// Antigravity conversation into a new pane on the right, with no chooser: exactly what Cmd+Option+F did before the chooser
// existed. `mod.open` takes no props, so two keys that behave differently need two mods. This one is only the entry: it reads the
// focus, opens the `panel-fork` mod's worker for the plain fork action (the same overlay the chooser opens), and
// closes itself. Everything else, including every refusal dialog and the two-minute watchdog that closes the worker's window,
// is `panel-fork`'s. The worker window is four pixels and is never `keep: true`.
import { div, View } from "gpui-kit";
import { checking, closeOverlay, focused, openOverlay, props } from "herdr";

// A `width` or `height` of 1 or less is a SHARE of the window, so 1x1 would cover all of it: the window is four pixels.
const WORKER_PX = 4;
const FOCUS_REASON =
	"Focus a Claude Code, Codex, Grok, Cursor Agent or Antigravity pane first.";

export default class PanelForkNow extends View {
	init(_props, cx) {
		// `herdr-app check` runs init for real and must not fork anything.
		if (checking()) return;
		cx.spawn(async (cx) => {
			const f = focused();
			if (f?.pane && f.terminal) {
				openOverlay({
					mod: "panel-fork",
					props: {
						action: "fork",
						source: { pane: f.pane, terminal: f.terminal, space: f.space },
					},
					kind: "window",
					frame: "none",
					width: WORKER_PX,
					height: WORKER_PX,
				});
			} else {
				openOverlay({
					mod: "panel-fork",
					props: { reason: FOCUS_REASON },
					kind: "dialog",
					width: 480,
				});
			}
			const overlay = props()?.overlay;
			if (overlay) closeOverlay(overlay);
			cx.notify();
		});
	}

	render() {
		return div().id("panel-fork-now").size(1);
	}
}
