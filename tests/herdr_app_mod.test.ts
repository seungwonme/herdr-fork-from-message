import { beforeEach, describe, expect, mock, test } from "bun:test";

// The mod runs inside the Herdr app against its `herdr` module. Replace that
// module with a recorder so the mod's decisions can be checked without a window.

type Terminal = {
	address: string;
	foreground: { pid: number; argv: string[] };
	status: { state: string } | null;
};
type Call = [string, ...unknown[]];

const state = {
	calls: [] as Call[],
	focused: null as { pane: string | null; terminal: string | null } | null,
	focusedAfter: null as { pane: string | null } | null,
	terminals: [] as Terminal[],
	screens: [] as string[],
	engine: {} as Record<string, unknown>,
	engines: [] as Record<string, unknown>[],
	failStart: new Set<string>(),
	enginePathFile: null as string | null,
	checking: false,
	props: { overlay: "ov1" } as Record<string, unknown>,
	focusReads: 0,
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
	focused: () => {
		state.focusReads += 1;
		// The first read starts the fork; the later one is the recheck.
		return state.focusReads === 1
			? state.focused
			: (state.focusedAfter ?? state.focused);
	},
	readTextFile: async (path: string) => {
		state.calls.push(["readTextFile", path]);
		return state.enginePathFile;
	},
	hc: async (args: string[]) => {
		state.calls.push(["hc", ...args]);
		if (args[0] === "read") {
			return { code: 0, stdout: state.screens.shift() ?? "screen", stderr: "" };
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
	run: (name: string, args: unknown) => state.calls.push(["run", name, args]),
	openOverlay: (spec: unknown) => state.calls.push(["openOverlay", spec]),
	closeOverlay: (id: string) => state.calls.push(["closeOverlay", id]),
}));

const { default: PanelFork } = await import(
	"../herdr-app/mods/panel-fork/main.js"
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

async function start() {
	let task: Promise<unknown> = Promise.resolve();
	const view = new (
		PanelFork as new () => {
			init: (props: unknown, cx: unknown) => void;
		}
	)();
	view.init(
		{},
		{
			spawn: (fn: (cx: unknown) => Promise<unknown>) => {
				task = fn({ notify: () => {} });
			},
			notify: () => {},
		},
	);
	await task;
}

const called = (name: string) => state.calls.filter((call) => call[0] === name);
const reads = (what: string) => called("hc").filter((call) => call[1] === what);

beforeEach(() => {
	Object.assign(state, {
		calls: [],
		focused: { pane: "p1", terminal: "t9" },
		focusedAfter: null,
		terminals: [terminal(), terminal()],
		screens: [],
		engine: plan(),
		engines: [],
		failStart: new Set<string>(),
		enginePathFile: null,
		checking: false,
		props: { overlay: "ov1" },
		focusReads: 0,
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

	test("nothing focused refuses before reading any terminal", async () => {
		state.focused = { pane: null, terminal: null };
		await start();
		expect(called("hc")).toEqual([]);
		expect(called("exec")).toEqual([]);
		expect(called("run")).toEqual([]);
		expect(called("openOverlay").length).toBe(1);
	});

	test("a source that changed while planning is not forked", async () => {
		for (const changed of [terminal("idle", 8), terminal("working")]) {
			state.calls = [];
			state.focusReads = 0;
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
		const view = new (PanelFork as new () => { render: () => unknown })();
		expect(() => view.render()).not.toThrow();
		state.props = { overlay: "ov1" };
		expect(() => view.render()).not.toThrow();
	});
});
