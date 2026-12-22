import { afterAll, beforeEach, describe, expect, mock, test } from "bun:test";
import { readFileSync } from "node:fs";

// The mod runs inside the Herdr app against its `herdr` module. Replace that
// module with a recorder so the mod's decisions can be checked without a window.

type Terminal = {
	address: string;
	foreground: { pid: number; argv: string[] };
	status: { state: string } | null;
};
type Call = [string, ...unknown[]];

// The mod's waits run on `Date.now()`: a fake clock the mocked timer advances.
let clock = 0;
const realNow = Date.now;
Date.now = () => clock;
afterAll(() => {
	Date.now = realNow;
});

const SOURCE = { pane: "p1", terminal: "t9", space: "s1" };
const worker = (action = "fork") => ({
	overlay: "ov1",
	action,
	source: SOURCE,
});

const state = {
	calls: [] as Call[],
	focused: null as {
		pane: string | null;
		terminal: string | null;
		space?: string;
	} | null,
	focusedAfter: null as { pane: string | null } | null,
	terminals: [] as Terminal[],
	// What the app lists after a split or tab: the new pane, unless a test says it cannot be found.
	panes: [] as { pane: string; terminal: string | null }[],
	spawnPane: true,
	// A second pane appearing with the first (ambiguous).
	spawnTwo: false,
	timers: [] as (() => void)[],
	// The new pane's terminal as `hc get` reports it, one answer per read (the last one repeats).
	childStates: [] as (Terminal | null)[],
	keysCode: 0,
	screens: [] as string[],
	engine: {} as Record<string, unknown>,
	engines: [] as Record<string, unknown>[],
	failStart: new Set<string>(),
	enginePathFile: null as string | null,
	checking: false,
	props: { overlay: "ov1" } as Record<string, unknown>,
};

const chain: unknown = new Proxy(() => chain, {
	get: () => chain,
	apply: () => chain,
});

mock.module("gpui-kit", () => ({
	View: class {},
	div: () => chain,
}));
mock.module("gpui-base", () => ({ v_flex: () => chain, h_flex: () => chain }));
mock.module("herdr", () => ({
	appHome: () => "/app",
	home: () => "/home/user",
	checking: () => state.checking,
	props: () => state.props,
	theme: () => new Proxy({}, { get: () => "#000000" }),
	focused: () => state.focusedAfter ?? state.focused,
	panes: () => state.panes,
	readTextFile: async (path: string) => {
		state.calls.push(["readTextFile", path]);
		return state.enginePathFile;
	},
	hc: async (args: string[]) => {
		state.calls.push(["hc", ...args]);
		if (args[0] === "read") {
			return { code: 0, stdout: state.screens.shift() ?? "screen", stderr: "" };
		}
		if (args[0] === "keys") {
			return { code: state.keysCode, stdout: "", stderr: "keys failed" };
		}
		if (args[0] === "get" && args[1] === "t10") {
			const next =
				state.childStates.length > 1
					? state.childStates.shift()
					: state.childStates[0];
			return next
				? { code: 0, stdout: JSON.stringify(next), stderr: "" }
				: { code: 1, stdout: "", stderr: "no such terminal" };
		}
		const terminal = state.terminals.shift();
		return { code: 0, stdout: JSON.stringify(terminal), stderr: "" };
	},
	exec: async (command: string, args: string[]) => {
		state.calls.push(["exec", command, ...args]);
		if (state.failStart.has(command)) throw new Error("cannot start");
		const answer = state.engines.shift() ?? state.engine;
		return { code: 0, stdout: JSON.stringify(answer), stderr: "" };
	},
	run: (name: string, args: unknown) => {
		state.calls.push(["run", name, args]);
		if (state.spawnPane && (name === "pane.split" || name === "tab.new")) {
			state.panes.push({ pane: "p2", terminal: "t10" });
			if (state.spawnTwo) state.panes.push({ pane: "p3", terminal: "t11" });
		}
		return null;
	},
	openOverlay: (spec: unknown) => state.calls.push(["openOverlay", spec]),
	closeOverlay: (id: string) => state.calls.push(["closeOverlay", id]),
}));

const { default: PanelFork } = await import(
	"../herdr-app/mods/panel-fork/main.js"
);
const { default: PanelForkNow } = await import(
	"../herdr-app/mods/panel-fork-now/main.js"
);

const terminal = (stateName = "idle", pid = 7): Terminal => ({
	address: "t9",
	foreground: { pid, argv: ["claude", "--model", "opus"] },
	status: { state: stateName },
});
const plan = (overrides: Record<string, unknown> = {}) => ({
	status: "ready",
	argv: [
		"/bin/sh",
		"-c",
		'cd "$0" && exec "$@"',
		"/work",
		"claude",
		"--resume",
		"SRC",
	],
	source: {
		terminal: "t9",
		pid: 7,
		argv: ["claude", "--model", "opus"],
		state: "idle",
	},
	...overrides,
});

type ChooserView = {
	working: unknown;
	status: string | null;
	init: (props: unknown, cx: unknown) => void;
	onKey: (e: unknown, cx: unknown) => boolean;
	choose: (id: string, cx: unknown) => void;
	render: () => unknown;
	at: number;
	reason: string | null;
};
const context = (spawned: { task: Promise<unknown> }) => {
	const cx = {
		spawn: (fn: (cx: unknown) => Promise<unknown>) => {
			spawned.task = fn(cx);
		},
		notify: () => {},
		focus_handle: () => ({ focus: () => state.calls.push(["focus"]) }),
		timer: {
			after: (_ms: number, fn: () => void) => {
				// A watchdog (minutes) does not run by itself: tests fire it from `state.timers`.
				if (_ms >= 60000) {
					state.timers.push(fn);
					return;
				}
				state.calls.push(["sleep", _ms]);
				clock += _ms;
				fn();
			},
		},
	};
	return cx;
};

// Opens the invisible overlay that does the work for one action.
async function start() {
	const spawned = { task: Promise.resolve() as Promise<unknown> };
	const view = new (PanelFork as new () => ChooserView)();
	view.init({}, context(spawned));
	await spawned.task;
}

// Opens the chooser. Keys go to `view.onKey`.
function chooser() {
	state.props = { overlay: "ov1" };
	const spawned = { task: Promise.resolve() as Promise<unknown> };
	const cx = context(spawned);
	const view = new (PanelFork as new () => ChooserView)();
	view.init({}, cx);
	const press = (key: string, modifiers: Record<string, boolean> = {}) =>
		view.onKey(
			{ key, key_char: key.length === 1 ? key : undefined, modifiers },
			cx,
		);
	return { view, press, cx, spawned };
}

const called = (name: string) => state.calls.filter((call) => call[0] === name);
const reads = (what: string) => called("hc").filter((call) => call[1] === what);

beforeEach(() => {
	clock = 0;
	Object.assign(state, {
		calls: [],
		panes: [{ pane: "p1", terminal: "t9" }],
		spawnPane: true,
		spawnTwo: false,
		timers: [],
		childStates: [],
		keysCode: 0,
		focused: { pane: "p1", terminal: "t9", space: "s1" },
		focusedAfter: null,
		terminals: [terminal(), terminal(), terminal()],
		screens: [],
		engine: plan(),
		engines: [],
		failStart: new Set<string>(),
		enginePathFile: null,
		checking: false,
		props: worker(),
	});
});

describe("panel-fork mod", () => {
	test("splits the focused pane right with the planned argv and closes itself", async () => {
		await start();
		expect(called("run")).toEqual([
			[
				"run",
				"pane.split",
				{
					pane: "p1",
					direction: "right",
					argv: (state.engine as { argv: string[] }).argv,
				},
			],
		]);
		expect(called("closeOverlay")).toEqual([["closeOverlay", "ov1"]]);
		expect(called("openOverlay")).toEqual([]);
		const engine = called("exec")[0];
		expect(engine.slice(2, 5)).toEqual([
			"/home/user/.agents/plugins/herdr-fork-from-message/scripts/herdr_app_fork.py",
			"plan",
			"--snapshot-json",
		]);
		expect(JSON.parse(engine[5] as string).address).toBe("t9");
	});

	test("a plan that needs a copy is confirmed first, then committed from the same snapshot", async () => {
		const ready = plan({
			argv: [
				"/bin/sh",
				"-c",
				'cd "$0" && exec "$@"',
				"/work",
				"agent",
				"--resume",
				"NEW",
			],
		});
		state.engine = plan({ status: "commit_required", argv: [] });
		state.engines = [state.engine, ready];
		await start();
		const engines = called("exec");
		expect(engines.length).toBe(2);
		expect(engines[0].slice(3)).not.toContain("--commit");
		expect(engines[1].slice(3)).toContain("--commit");
		expect(engines[1][5]).toBe(engines[0][5]); // the snapshot the plan was made for
		// The pane was read again between the plan and the copy.
		expect(reads("get").length).toBe(2);
		expect(called("run")).toEqual([
			[
				"run",
				"pane.split",
				{ pane: "p1", direction: "right", argv: ready.argv },
			],
		]);
	});

	test("a Cursor pane that reports no state is not a changed source", async () => {
		const cursor = (): Terminal => ({
			address: "t9",
			foreground: { pid: 7, argv: ["/opt/homebrew/bin/cursor-agent"] },
			status: null,
		});
		const source = {
			terminal: "t9",
			pid: 7,
			argv: ["/opt/homebrew/bin/cursor-agent"],
			state: null,
		};
		const ready = plan({
			argv: [
				"/bin/sh",
				"-c",
				'cd "$0" && exec "$@"',
				"/work",
				"cursor-agent",
				"--resume",
				"NEW",
			],
		});
		state.terminals = [cursor(), cursor()];
		state.engines = [
			plan({ status: "commit_required", argv: [], source }),
			ready,
		];
		await start();
		expect(called("exec").length).toBe(2);
		expect(called("run")).toEqual([
			[
				"run",
				"pane.split",
				{ pane: "p1", direction: "right", argv: ready.argv },
			],
		]);
		expect(called("openOverlay")).toEqual([]);
	});

	test("the bottom of the screen goes to the engine, read again for the recheck", async () => {
		const bottom = Array.from({ length: 12 }, (_, i) => `l${i + 1}`);
		const crowded = [...Array(20).fill("older"), "", ...bottom, ""].join("\n");
		state.screens = [crowded, crowded];
		state.engine = plan({ mode: "plan" });
		await start();
		const engines = called("exec");
		expect(engines.length).toBe(2); // the plan, then the plan again for the mode on screen now
		expect(engines[0].some((a) => a === `--screen=${bottom.join("\n")}`)).toBe(
			true,
		);
		expect(reads("read").length).toBe(2);
		expect(called("run").length).toBe(1);
	});

	test("a mode that changed on screen while planning is not forked", async () => {
		state.screens = ["Grok · plan", "Grok"];
		state.engines = [plan({ mode: "plan" }), plan({ mode: "agent" })];
		await start();
		expect(called("run")).toEqual([]);
		expect(called("openOverlay").length).toBe(1);
	});

	test("a mode that can no longer be read on screen starts nothing", async () => {
		state.engines = [
			plan({ mode: "auto" }),
			{ status: "refused", reason: "mode cannot be read from its screen" },
		];
		await start();
		expect(called("run")).toEqual([]);
		expect(
			(called("openOverlay")[0][1] as { props: { reason: string } }).props
				.reason,
		).toBe("mode cannot be read from its screen");
	});

	test("an Antigravity plan needing a copy is checked for its mode before anything is copied", async () => {
		const ready = plan({ mode: "auto" });
		state.engines = [
			plan({ status: "commit_required", argv: [], mode: "auto" }),
			plan({ status: "commit_required", argv: [], mode: "plan" }),
			ready,
		];
		await start();
		expect(called("exec").length).toBe(2); // no commit call after the mode changed
		expect(called("run")).toEqual([]);
	});

	test("an Antigravity plan whose mode still holds is copied and started", async () => {
		const ready = plan({ mode: "auto" });
		state.engines = [
			plan({ status: "commit_required", argv: [], mode: "auto" }),
			plan({ status: "commit_required", argv: [], mode: "auto" }),
			ready,
		];
		await start();
		const engines = called("exec");
		expect(engines.length).toBe(3);
		expect(engines[2].slice(3)).toContain("--commit");
		expect(called("run")).toEqual([
			[
				"run",
				"pane.split",
				{ pane: "p1", direction: "right", argv: ready.argv },
			],
		]);
	});

	test("a pane with no mode on screen needs no second plan", async () => {
		await start();
		expect(called("exec").length).toBe(1);
	});

	test("nothing is copied when the source changed after the plan", async () => {
		state.engines = [plan({ status: "commit_required", argv: [] })];
		state.terminals = [terminal(), terminal("working")];
		await start();
		expect(called("exec").length).toBe(1);
		expect(called("run")).toEqual([]);
		expect(called("openOverlay").length).toBe(1);
	});

	test("a refused copy opens the reason and starts nothing", async () => {
		state.engines = [
			plan({ status: "commit_required", argv: [] }),
			{ status: "refused", reason: "The chat could not be copied" },
		];
		await start();
		expect(called("run")).toEqual([]);
		expect(
			(called("openOverlay")[0][1] as { props: { reason: string } }).props
				.reason,
		).toBe("The chat could not be copied");
	});

	test("a plan without a command never reaches the pane split", async () => {
		state.engine = plan({ status: "commit_required", argv: [] });
		state.engines = [state.engine, state.engine];
		await start();
		expect(called("run")).toEqual([]);
		expect(called("openOverlay").length).toBe(1);
	});

	test("a Codex picker plan is still a command to run", async () => {
		state.engine = plan({ status: "awaiting_selection" });
		await start();
		expect(called("run").length).toBe(1);
	});

	test("engine-path overrides the default script location", async () => {
		state.enginePathFile = "/checkout/scripts/herdr_app_fork.py\n";
		await start();
		expect(called("exec")[0][2]).toBe("/checkout/scripts/herdr_app_fork.py");
	});

	test("a refusal opens a dialog with the reason and starts nothing", async () => {
		state.engine = { status: "refused", reason: "The source must be idle" };
		await start();
		expect(called("run")).toEqual([]);
		expect(reads("get").length).toBe(1);
		expect(called("openOverlay")).toEqual([
			[
				"openOverlay",
				{
					mod: "panel-fork",
					props: { reason: "The source must be idle" },
					kind: "dialog",
					width: 480,
				},
			],
		]);
	});

	test("a source that changed while planning is not forked", async () => {
		for (const changed of [terminal("idle", 8), terminal("working")]) {
			state.calls = [];
			state.terminals = [terminal(), changed];
			await start();
			expect(called("run")).toEqual([]);
			expect(called("openOverlay").length).toBe(1);
		}
	});

	test("done becoming idle is not a change", async () => {
		state.terminals = [terminal("done"), terminal("idle")];
		state.engine = plan({ source: { ...plan().source, state: "done" } });
		await start();
		expect(called("run").length).toBe(1);
	});

	test("moving focus to another pane while planning cancels the fork", async () => {
		state.focusedAfter = { pane: "p2" };
		await start();
		expect(called("run")).toEqual([]);
		expect(called("openOverlay").length).toBe(1);
	});

	test("falls back to the next interpreter when one cannot start", async () => {
		state.failStart = new Set([
			"/opt/homebrew/bin/python3",
			"/usr/local/bin/python3",
		]);
		await start();
		expect(called("exec").map((call) => call[1])).toEqual([
			"/opt/homebrew/bin/python3",
			"/usr/local/bin/python3",
			"python3",
		]);
		expect(called("run").length).toBe(1);
	});

	test("no interpreter at all is a refusal", async () => {
		state.failStart = new Set([
			"/opt/homebrew/bin/python3",
			"/usr/local/bin/python3",
			"python3",
			"/usr/bin/python3",
		]);
		await start();
		expect(called("run")).toEqual([]);
		expect(called("openOverlay").length).toBe(1);
	});

	test("herdr-app check never forks", async () => {
		state.checking = true;
		await start();
		expect(state.calls).toEqual([]);
	});

	test("the refusal dialog renders without throwing", () => {
		state.props = { overlay: "ov2", reason: "nope" };
		const view = new (PanelFork as new () => ChooserView)();
		view.init({}, context({ task: Promise.resolve() }));
		expect(() => view.render()).not.toThrow();
		expect(state.calls).toEqual([]);
		state.props = worker();
		const idle = new (PanelFork as new () => ChooserView)();
		expect(() => idle.render()).not.toThrow();
	});

	test("every engine call names the kind of fork", async () => {
		state.engines = [
			plan({ status: "commit_required", argv: [], mode: "auto" }),
			plan({ status: "commit_required", argv: [], mode: "auto" }),
			plan({ mode: "auto" }),
		];
		await start();
		const modes = called("exec").map((call) =>
			call.filter((a) => typeof a === "string" && a.startsWith("--mode=")),
		);
		expect(modes).toEqual([["--mode=fork"], ["--mode=fork"], ["--mode=fork"]]);
	});

	test("a stale engine that ignores the kind is refused, never run as a plain fork", async () => {
		state.props = worker("read-only");
		state.engine = plan({
			restrictions: "read tools only",
			argv: [
				"/bin/sh",
				"-c",
				'cd "$0" && exec "$@"',
				"/work",
				"claude",
				"--tools",
				"Read,Grep,Glob",
			],
			command: ["claude", "--tools", "Read,Grep,Glob"],
		}); // no fork_mode: the engine did not know the kind
		await start();
		expect(called("run")).toEqual([]);
		expect(
			(called("openOverlay")[0][1] as { props: { reason: string } }).props
				.reason,
		).toContain("Nothing was started");
	});
});

const command = [
	"claude",
	"--resume",
	"SRC",
	"--fork-session",
	"--session-id",
	"CHILD",
];
const forkPlan = (overrides: Record<string, unknown> = {}) =>
	plan({
		fork_mode: "fork",
		command,
		child_session_id: "CHILD",
		argv: ["/bin/sh", "-c", 'cd "$0" && exec "$@"', "/work", ...command],
		restrictions: "",
		after_start_keys: [],
		...overrides,
	});
const child = (
	stateName: string | null,
	argv = command,
): Terminal & { state: string } => ({
	address: "t10",
	state: "live",
	foreground: { pid: 99, argv },
	status: stateName ? { state: stateName } : null,
});
const reason = () =>
	(called("openOverlay")[0]?.[1] as { props: { reason: string } } | undefined)
		?.props.reason;
const keysSent = () => reads("keys").map((call) => call.slice(1));

// Starts the next case of a test that runs the overlay more than once.
const fresh = () => {
	state.calls = [];
	state.terminals = [terminal(), terminal(), terminal()];
	state.panes = [{ pane: "p1", terminal: "t9" }];
	state.spawnPane = true;
	state.spawnTwo = false;
	state.timers = [];
};

describe("destinations", () => {
	test("fork down splits below", async () => {
		state.props = worker("fork-down");
		await start();
		expect(called("run")).toEqual([
			[
				"run",
				"pane.split",
				{
					pane: "p1",
					direction: "down",
					argv: (state.engine as { argv: string[] }).argv,
				},
			],
		]);
		expect(called("closeOverlay")).toEqual([["closeOverlay", "ov1"]]);
		expect(keysSent()).toEqual([]);
	});

	test("fork into a tab opens a tab in the source's space and splits nothing", async () => {
		state.props = worker("fork-tab");
		await start();
		expect(called("run")).toEqual([
			[
				"run",
				"tab.new",
				{ space: "s1", argv: (state.engine as { argv: string[] }).argv },
			],
		]);
		expect(called("closeOverlay")).toEqual([["closeOverlay", "ov1"]]);
	});

	test("down and tab are still checked against the source like a right split", async () => {
		for (const action of ["fork-down", "fork-tab"]) {
			fresh();
			state.props = worker(action);
			state.terminals = [terminal(), terminal("working")];
			await start();
			expect(called("run")).toEqual([]);
			expect(called("openOverlay").length).toBe(1);
		}
	});

	test("an unknown action starts nothing", async () => {
		state.props = worker("fork-up");
		await start();
		expect(
			state.calls.filter((c) => c[0] === "run" || c[0] === "exec"),
		).toEqual([]);
		expect(called("openOverlay").length).toBe(1);
	});
});

describe("read-only", () => {
	const readOnly = (overrides: Record<string, unknown> = {}) =>
		forkPlan({
			fork_mode: "read-only",
			restrictions: "built-in Read/Grep/Glob only; MCP and hooks disabled",
			command: [
				...command,
				"--tools",
				"Read,Grep,Glob",
				"--permission-mode",
				"plan",
			],
			argv: [
				"/bin/sh",
				"-c",
				'cd "$0" && exec "$@"',
				"/work",
				...command,
				"--tools",
				"Read,Grep,Glob",
				"--permission-mode",
				"plan",
			],
			...overrides,
		});

	test("asks the engine for a read-only plan, splits right and labels the new pane", async () => {
		state.props = worker("read-only");
		state.engine = readOnly();
		await start();
		expect(called("exec")[0].some((a) => a === "--mode=read-only")).toBe(true);
		expect(called("run")).toEqual([
			[
				"run",
				"pane.split",
				{
					pane: "p1",
					direction: "right",
					argv: (state.engine as { argv: string[] }).argv,
				},
			],
			["run", "pane.rename", { pane: "p2", name: "Panel Fork (read-only)" }],
		]);
		expect(keysSent()).toEqual([]);
		expect(called("closeOverlay")).toEqual([["closeOverlay", "ov1"]]);
	});

	test("a read-only plan whose command lacks the restrictions is never started", async () => {
		state.props = worker("read-only");
		for (const broken of [
			readOnly({ restrictions: "" }),
			readOnly({
				command: command,
				argv: ["/bin/sh", "-c", "x", "/work", ...command],
			}),
			readOnly({ command: [...command, "--tools", "Bash"] }),
		]) {
			fresh();
			state.engine = broken;
			await start();
			expect(called("run")).toEqual([]);
			expect(reason()).toContain("no read-only restrictions");
		}
	});

	test("a Codex read-only plan is recognised by its sandbox", async () => {
		state.props = worker("read-only");
		const codex = [
			"codex",
			"--no-daemon",
			"fork",
			"T",
			"--sandbox",
			"read-only",
			"--ask-for-approval",
			"never",
		];
		state.engine = readOnly({
			command: codex,
			argv: ["/bin/sh", "-c", "x", "/work", ...codex],
		});
		await start();
		expect(called("run")[0][1]).toBe("pane.split");
		const wide = [
			"codex",
			"--no-daemon",
			"fork",
			"T",
			"--sandbox",
			"danger-full-access",
		];
		fresh();
		state.panes = [{ pane: "p1", terminal: "t9" }];
		state.engine = readOnly({
			command: wide,
			argv: ["/bin/sh", "-c", "x", "/work", ...wide],
		});
		await start();
		expect(called("run")).toEqual([]);
	});

	test("a harness the engine refuses for read-only creates nothing", async () => {
		state.props = worker("read-only");
		state.engine = {
			status: "refused",
			reason: "Read-only fork is not supported for Grok. Nothing was started",
		};
		await start();
		expect(called("run")).toEqual([]);
		expect(reason()).toContain("Read-only fork is not supported for Grok");
	});
});

describe("from an earlier message", () => {
	const message = (overrides: Record<string, unknown> = {}) =>
		forkPlan({
			fork_mode: "message",
			after_start_keys: ["esc", "esc"],
			...overrides,
		});

	test("waits for the idle child, then presses the engine's keys in the new pane only", async () => {
		state.props = worker("from-message");
		state.engine = message();
		// A shell first, then the agent working, then idle.
		state.childStates = [
			child(null, ["/bin/sh", "-c", "x"]),
			child("working"),
			child("idle"),
		];
		await start();
		expect(keysSent()).toEqual([
			["keys", "t10", "esc"],
			["keys", "t10", "esc"],
		]);
		expect(called("run").map((call) => call[1])).toEqual(["pane.split"]);
		expect(
			state.calls.some((c) => c[0] === "run" && c[1] === "terminal.send_key"),
		).toBe(false);
		expect(called("exec")[0].some((a) => a === "--mode=message")).toBe(true);
		// Never the source's terminal.
		expect(keysSent().some((k) => k[1] === "t9")).toBe(false);
		expect(called("closeOverlay")).toEqual([["closeOverlay", "ov1"]]);
		expect(called("openOverlay")).toEqual([]);
	});

	test("a Codex child is told by its arguments and gets Codex's keys", async () => {
		state.props = worker("from-message");
		const codex = ["codex", "--no-daemon", "fork", "THREAD"];
		state.engine = message({
			command: codex,
			child_session_id: null,
			argv: ["/bin/sh", "-c", "x", "/work", ...codex],
			after_start_keys: ["ctrl+t", "esc"],
		});
		state.childStates = [
			child("idle", ["codex", "--no-daemon", "fork", "OTHER"]),
			child("idle", ["/opt/codex", ...codex.slice(1)]),
		];
		await start();
		expect(keysSent()).toEqual([
			["keys", "t10", "ctrl+t"],
			["keys", "t10", "esc"],
		]);
	});

	test("a done child counts as idle", async () => {
		state.props = worker("from-message");
		state.engine = message();
		state.childStates = [child("done")];
		await start();
		expect(keysSent().length).toBe(2);
	});

	test("a child that is blocked gets no key and is left as it is", async () => {
		state.props = worker("from-message");
		state.engine = message();
		state.childStates = [child("blocked")];
		await start();
		expect(keysSent()).toEqual([]);
		expect(reason()).toContain("No key was sent");
		expect(reason()).toContain("no approval was answered");
		expect(called("run").map((c) => c[1])).toEqual(["pane.split"]); // nothing closed
	});

	test("a child that never becomes the planned program gets no key", async () => {
		state.props = worker("from-message");
		state.engine = message();
		state.childStates = [
			child("idle", ["claude", "--resume", "SOMETHING-ELSE"]),
		];
		await start();
		expect(keysSent()).toEqual([]);
		expect(reason()).toContain("within 45 seconds");
		expect(clock).toBeGreaterThanOrEqual(45000);
		expect(clock).toBeLessThan(46000);
	});

	test("a child that ended or cannot be read gets no key", async () => {
		state.props = worker("from-message");
		state.engine = message();
		state.childStates = [{ ...child("idle"), state: "exited" }];
		await start();
		expect(keysSent()).toEqual([]);
		expect(reason()).toContain("ended");
		fresh();
		state.panes = [{ pane: "p1", terminal: "t9" }];
		state.childStates = [null];
		await start();
		expect(keysSent()).toEqual([]);
	});

	test("a source that changed after the split gets no key sent either", async () => {
		state.props = worker("from-message");
		state.engine = message();
		state.childStates = [child("idle")];
		// Reads of the source: the plan, the recheck, then the one before the keys.
		state.terminals = [terminal(), terminal(), terminal("working")];
		await start();
		expect(keysSent()).toEqual([]);
		expect(reason()).toContain("source pane changed during the fork");
	});

	test("a new pane that cannot be identified gets no key", async () => {
		state.props = worker("from-message");
		state.engine = message();
		state.spawnPane = false;
		await start();
		expect(keysSent()).toEqual([]);
		expect(reason()).toContain("could not be identified");
		fresh();
		state.spawnPane = true;
		state.spawnTwo = true;
		await start(); // two panes are new: also ambiguous
		expect(keysSent()).toEqual([]);
		expect(reason()).toContain("more than one new pane");
	});

	test("a failing key press is reported", async () => {
		state.props = worker("from-message");
		state.engine = message();
		state.childStates = [child("idle")];
		state.keysCode = 1;
		await start();
		expect(keysSent().length).toBe(1);
		expect(reason()).toContain("Could not press esc");
	});

	test("a plan without picker keys, or a picker pane, starts nothing", async () => {
		state.props = worker("from-message");
		state.engine = message({ after_start_keys: [] });
		await start();
		expect(called("run")).toEqual([]);
		fresh();
		state.engine = message({ status: "awaiting_selection" });
		await start();
		expect(called("run")).toEqual([]);
		expect(keysSent()).toEqual([]);
	});

	test("the harnesses the engine refuses create nothing", async () => {
		state.props = worker("from-message");
		state.engine = {
			status: "refused",
			reason: "The earlier-message picker supports Claude Code and Codex only",
		};
		await start();
		expect(called("run")).toEqual([]);
		expect(reason()).toContain("Claude Code and Codex only");
	});

	test("the tab destination is not used for the picker", async () => {
		// The TUI plugin's from-message split is to the right; only a plain fork has a tab or down variant.
		state.props = worker("from-message");
		state.engine = message();
		state.childStates = [child("idle")];
		await start();
		expect(called("run")[0]).toEqual([
			"run",
			"pane.split",
			{
				pane: "p1",
				direction: "right",
				argv: (state.engine as { argv: string[] }).argv,
			},
		]);
	});
});

describe("chooser", () => {
	// Runs the chooser's own work (it does the fork in its dialog) to the end.
	const run = async (key: string) => {
		const c = chooser();
		const spawned = c.spawned;
		expect(c.press(key)).toBe(true);
		await spawned.task;
		return c;
	};

	test("Enter forks right in the dialog itself and closes it when the fork has started", async () => {
		const { press, view, spawned } = chooser();
		expect(view.at).toBe(0);
		expect(called("focus").length).toBe(1);
		expect(press("enter")).toBe(true);
		expect(view.working).not.toBeNull();
		expect(view.status).toBeTruthy();
		expect(() => view.render()).not.toThrow(); // the status view
		await spawned.task;
		expect(called("run")).toEqual([
			[
				"run",
				"pane.split",
				{
					pane: "p1",
					direction: "right",
					argv: (state.engine as { argv: string[] }).argv,
				},
			],
		]);
		expect(called("closeOverlay")).toEqual([["closeOverlay", "ov1"]]);
		// No window of any size is opened or left behind by the chooser.
		expect(called("openOverlay")).toEqual([]);
		expect(view.working).toBeNull();
	});

	test("a refusal is shown in the same dialog, which stays open for its Close button", async () => {
		state.engine = { status: "refused", reason: "The source must be idle" };
		const { view } = await run("enter");
		expect(view.reason).toBe("The source must be idle");
		expect(view.working).toBeNull();
		expect(called("openOverlay")).toEqual([]);
		expect(called("closeOverlay")).toEqual([]);
		expect(called("run")).toEqual([]);
		expect(() => view.render()).not.toThrow();
	});

	test("an unexpected error is shown too", async () => {
		state.failStart = new Set([
			"/opt/homebrew/bin/python3",
			"/usr/local/bin/python3",
			"python3",
			"/usr/bin/python3",
		]);
		const { view } = await run("enter");
		expect(view.reason).toContain("Cannot start");
		expect(called("closeOverlay")).toEqual([]);
	});

	test("every row does its action from the chooser", async () => {
		const wanted: Record<string, [string, Record<string, unknown>]> = {
			r: ["pane.split", { pane: "p1", direction: "right" }],
			d: ["pane.split", { pane: "p1", direction: "down" }],
			t: ["tab.new", { space: "s1" }],
		};
		for (const [key, [name, args]] of Object.entries(wanted)) {
			fresh();
			await run(key);
			const first = called("run")[0];
			expect(first[1]).toBe(name);
			expect(first[2]).toMatchObject(args);
			expect(called("openOverlay")).toEqual([]);
		}
		fresh();
		state.engine = forkPlan({
			fork_mode: "read-only",
			restrictions: "read tools only",
			command: [...command, "--tools", "Read,Grep,Glob"],
		});
		await run("o");
		expect(called("run").map((c) => c[1])).toEqual([
			"pane.split",
			"pane.rename",
		]);
		fresh();
		state.engine = forkPlan({
			fork_mode: "message",
			after_start_keys: ["esc", "esc"],
		});
		state.childStates = [child("idle")];
		await run("m");
		expect(keysSent()).toEqual([
			["keys", "t10", "esc"],
			["keys", "t10", "esc"],
		]);
		expect(called("closeOverlay")).toEqual([["closeOverlay", "ov1"]]);
	});

	test("the keys and numbers reach exactly the plugin's action ids", async () => {
		const plugin = readFileSync(
			new URL("../herdr-plugin.toml", import.meta.url),
			"utf8",
		);
		const ids = [...plugin.matchAll(/^id = "([a-z-]+)"$/gm)].map((m) => m[1]);
		const modes: Record<string, string> = {
			fork: "--mode=fork",
			"fork-down": "--mode=fork",
			"fork-tab": "--mode=fork",
			"read-only": "--mode=read-only",
			"from-message": "--mode=message",
		};
		expect(Object.keys(modes).sort()).toEqual([...ids].sort());
		const order = [
			"fork",
			"fork-down",
			"fork-tab",
			"read-only",
			"from-message",
		];
		for (const keys of [
			["r", "d", "t", "o", "m"],
			["1", "2", "3", "4", "5"],
		]) {
			for (const [i, key] of keys.entries()) {
				fresh();
				state.engine = forkPlan({ status: "refused", reason: "stop here" });
				await run(key);
				expect(called("exec")[0].some((a) => a === modes[order[i]])).toBe(true);
			}
		}
	});

	test("arrows and j/k move the selection and wrap, Enter takes the selected one", async () => {
		const { press, view, spawned } = chooser();
		press("down");
		press("j");
		expect(view.at).toBe(2);
		press("up");
		press("k");
		press("k");
		expect(view.at).toBe(4); // wrapped from the top
		state.engine = forkPlan({
			fork_mode: "message",
			after_start_keys: ["esc"],
		});
		state.childStates = [child("idle")];
		press("enter");
		await spawned.task;
		expect(called("exec")[0].some((a) => a === "--mode=message")).toBe(true);
	});

	test("Esc closes without doing anything", () => {
		const { press } = chooser();
		expect(press("escape")).toBe(true);
		expect(called("closeOverlay")).toEqual([["closeOverlay", "ov1"]]);
		expect(called("openOverlay")).toEqual([]);
		expect(called("exec")).toEqual([]);
	});

	test("while a fork is being started every key is taken and a second choice is ignored", async () => {
		const { press, view, spawned } = chooser();
		press("enter");
		expect(press("escape")).toBe(true);
		expect(press("d")).toBe(true);
		expect(press("x")).toBe(true);
		await spawned.task;
		expect(called("run").length).toBe(1);
		expect(called("closeOverlay")).toEqual([["closeOverlay", "ov1"]]); // only the success close
		expect(view.working).toBeNull();
	});

	test("other keys and shortcuts with a modifier are left alone", () => {
		const { press } = chooser();
		expect(press("x")).toBe(false);
		expect(press("r", { platform: true })).toBe(false);
		expect(press("o", { control: true })).toBe(false);
		expect(press("m", { alt: true })).toBe(false);
		expect(state.calls.filter((c) => c[0] !== "focus")).toEqual([]);
	});

	test("with no pane focused it says so and starts nothing", () => {
		state.focused = { pane: null, terminal: null };
		const { press, view } = chooser();
		press("enter");
		expect(view.reason).toContain("Focus a Claude Code");
		expect(called("openOverlay")).toEqual([]);
		expect(called("closeOverlay")).toEqual([]);
		expect(called("exec")).toEqual([]);
		expect(() => view.render()).not.toThrow();
	});

	test("the source is the pane that was focused when it opened, not a later one", async () => {
		const { press, spawned } = chooser();
		state.focused = { pane: "p5", terminal: "t5", space: "s2" };
		state.focusedAfter = null;
		press("enter");
		await spawned.task;
		// The pane read is the one that was focused when the chooser opened, and the focus moved since: nothing is started.
		expect(reads("get")[0][2]).toBe("t9");
		expect(called("run")).toEqual([]);
	});

	test("a fork still not started when the watchdog fires is given up on, and nothing starts later", async () => {
		const { press, view, spawned } = chooser();
		press("enter"); // the fork is now waiting on its first await
		expect(state.timers.length).toBe(1);
		state.timers[0](); // two minutes pass
		expect(view.reason).toContain("gave up after two minutes");
		expect(view.working).toBeNull();
		await spawned.task; // the chain finishes: it must see the timeout before it splits
		expect(called("run")).toEqual([]);
		expect(called("closeOverlay")).toEqual([]);
		expect(view.reason).toContain("gave up after two minutes");
	});

	test("renders without throwing, and herdr-app check opens it without forking", () => {
		const { view } = chooser();
		expect(() => view.render()).not.toThrow();
		state.calls = [];
		state.checking = true;
		state.props = { overlay: "ov1" };
		chooser();
		expect(state.calls.filter((c) => c[0] !== "focus")).toEqual([]);
	});
});

describe("the worker window never stays open", () => {
	const startHeld = () => {
		state.props = worker();
		const spawned = { task: Promise.resolve() as Promise<unknown> };
		const view = new (PanelFork as new () => ChooserView)();
		view.init({}, context(spawned));
		return spawned;
	};

	test("it closes itself on success, refusal and error", async () => {
		await start();
		expect(called("closeOverlay")).toEqual([["closeOverlay", "ov1"]]);
		fresh();
		state.engine = { status: "refused", reason: "no" };
		await start();
		expect(called("closeOverlay")).toEqual([["closeOverlay", "ov1"]]);
		expect(called("openOverlay").length).toBe(1);
		fresh();
		state.engine = forkPlan(); // a plan for the wrong kind of fork: an error path
		state.props = worker("read-only");
		await start();
		expect(called("closeOverlay")).toEqual([["closeOverlay", "ov1"]]);
	});

	test("a watchdog closes it after two minutes and nothing starts afterwards", async () => {
		const spawned = startHeld();
		expect(state.timers.length).toBe(1);
		state.timers[0]();
		expect(called("closeOverlay")).toEqual([["closeOverlay", "ov1"]]);
		expect(
			(called("openOverlay")[0][1] as { props: { reason: string } }).props
				.reason,
		).toContain("gave up after two minutes");
		await spawned.task;
		expect(called("run")).toEqual([]);
		// The chain that finished late neither closes nor opens anything again.
		expect(called("closeOverlay").length).toBe(1);
		expect(called("openOverlay").length).toBe(1);
	});

	test("a watchdog that fires after the work is done does nothing", async () => {
		const spawned = startHeld();
		await spawned.task;
		state.calls = [];
		state.timers[0]();
		expect(state.calls).toEqual([]);
	});

	test("no window overlay in the shipped files is sized as a share of the window or kept", () => {
		for (const file of ["panel-fork/mod.json", "panel-fork-now/mod.json"]) {
			const mod = JSON.parse(
				readFileSync(
					new URL(`../herdr-app/mods/${file}`, import.meta.url),
					"utf8",
				),
			);
			if (mod.overlay.kind === "window") {
				expect(mod.overlay.width).toBeGreaterThan(1);
				expect(mod.overlay.height).toBeGreaterThan(1);
			}
			expect(mod.overlay.keep).toBeUndefined();
		}
		for (const file of ["panel-fork/main.js", "panel-fork-now/main.js"]) {
			const source = readFileSync(
				new URL(`../herdr-app/mods/${file}`, import.meta.url),
				"utf8",
			);
			const code = source
				.split("\n")
				.filter((line) => !line.trim().startsWith("//"))
				.join("\n");
			expect(code).not.toMatch(/width:\s*1,/);
			expect(code).not.toMatch(/keep:\s*true/);
		}
	});
});

describe("panel-fork-now (the instant key)", () => {
	const open = async () => {
		state.props = { overlay: "ov9" };
		const spawned = { task: Promise.resolve() as Promise<unknown> };
		const view = new (PanelForkNow as new () => ChooserView)();
		view.init({}, context(spawned));
		await spawned.task;
	};
	const worker = () =>
		called("openOverlay")[0][1] as {
			props: { action?: string; source?: unknown; reason?: string };
			kind: string;
			width: number;
		};

	test("opens panel-fork's worker for a plain fork and closes itself, with no chooser", async () => {
		await open();
		expect(called("openOverlay")).toEqual([
			[
				"openOverlay",
				{
					mod: "panel-fork",
					props: { action: "fork", source: SOURCE },
					kind: "window",
					frame: "none",
					width: 4,
					height: 4,
				},
			],
		]);
		expect(called("closeOverlay")).toEqual([["closeOverlay", "ov9"]]);
		// It reads and runs nothing itself, and takes no keyboard.
		expect(called("hc")).toEqual([]);
		expect(called("exec")).toEqual([]);
		expect(called("run")).toEqual([]);
		expect(called("focus")).toEqual([]);
	});

	test("its worker forks right exactly as the key did before the chooser existed", async () => {
		await open();
		const opened = worker().props;
		state.calls = [];
		state.props = { overlay: "ov10", ...opened };
		await start();
		expect(called("run")).toEqual([
			[
				"run",
				"pane.split",
				{
					pane: "p1",
					direction: "right",
					argv: (state.engine as { argv: string[] }).argv,
				},
			],
		]);
		expect(called("closeOverlay")).toEqual([["closeOverlay", "ov10"]]);
		expect(called("openOverlay")).toEqual([]);
		expect(called("exec")[0].some((a) => a === "--mode=fork")).toBe(true);
	});

	test("with nothing focused it opens the panel-fork reason dialog and starts nothing", async () => {
		state.focused = { pane: null, terminal: null };
		await open();
		expect(worker().kind).toBe("dialog");
		expect(worker().props.reason).toContain("Focus a Claude Code");
		expect(worker().props.action).toBeUndefined();
		expect(called("hc")).toEqual([]);
		expect(called("run")).toEqual([]);
	});

	test("herdr-app check never forks", async () => {
		state.checking = true;
		await open();
		expect(state.calls).toEqual([]);
	});

	test("renders without throwing", () => {
		const view = new (PanelForkNow as new () => ChooserView)();
		expect(() => view.render()).not.toThrow();
	});
});

describe("keys", () => {
	const bindings = () => {
		const readme = readFileSync(
			new URL("../README.md", import.meta.url),
			"utf8",
		);
		const block = readme.match(/```json\n(\{ "global": \{[^`]*?\} \})\n```/);
		expect(block).not.toBeNull();
		return JSON.parse((block as RegExpMatchArray)[1]).global as Record<
			string,
			string
		>;
	};

	test("the README binds the instant fork to cmd-alt-f and the chooser to cmd-alt-shift-f", () => {
		expect(bindings()).toEqual({
			"cmd-alt-f": "mod.open:panel-fork-now",
			"cmd-alt-shift-f": "mod.open:panel-fork",
		});
	});

	test("every bound mod is shipped, and the installer copies both and prints the same lines", () => {
		for (const action of Object.values(bindings())) {
			const dir = action.replace("mod.open:", "");
			expect(
				readFileSync(
					new URL(`../herdr-app/mods/${dir}/mod.json`, import.meta.url),
					"utf8",
				),
			).toContain("panel");
		}
		const install = readFileSync(
			new URL("../herdr-app/install.sh", import.meta.url),
			"utf8",
		);
		expect(install).toContain("mods/panel-fork-now/$file");
		expect(install).toContain('\\"cmd-alt-f\\": \\"mod.open:panel-fork-now\\"');
		expect(install).toContain(
			'\\"cmd-alt-shift-f\\": \\"mod.open:panel-fork\\"',
		);
		expect(install).not.toMatch(/>\s*"?\$app_home\/keys\.json/);
	});
});
