// pi-status: publish this pi's run state for the pi-agents dashboard, the
// pi-idle picker, the Waybar counter and "needs you" notifications.
//
// Why (2026-11-08): with ~60 agents in tmux, guessing state from the screen
// listed every agent parked on a ci_wait/wait_for as "idle" (57 rows) and could
// not tell "finished, review me" from "stopped on an error" or "asked a
// question". Pi's own events are exact, so publish them.
//
// Writes $XDG_STATE_HOME/pi-status/<pid>.json (atomic rename) on every change:
//   { v, pid, pane, session_file, session_name, cwd, model, state, since,
//     updated, prompt?, error?, question, waits: { ci, wait_for, labels },
//     last }
// state: working | blocked (dialog open) | done | error | idle (aborted,
// fresh start or reload). since: when the state last changed. last: the first
// ~300 chars of the last real assistant text. A wait-for keepalive turn
// ("wait-keepalive" custom message) does not change state, since or last.
// The file is removed on quit; readers ignore files of dead pids.
//
// Notifications: on a transition into blocked, error, or done-with-a-question
// (and any done when PI_STATUS_NOTIFY=all; none when =off), spawns
// `pi-agents notify <pane> <kind> <text>` detached. That helper skips panes
// the operator is looking at and offers a "Jump" action. When the agent
// leaves that state (answered, back to work) it spawns `pi-agents forget
// <pane>`, which closes the notification. Only inside tmux.
//
// Registry ($XDG_STATE_HOME/pi-agents/registry/<session>.json, read by
// `pi-agents resume`): session_start writes the session file, cwd and pane and
// clears <session>.ended/.retired; a deliberate exit (quit by the operator,
// /new, /resume, /fork) writes <session>.ended. SIGHUP/SIGTERM (window killed,
// machine shutdown) also arrive as "quit" but leave the session resumable.
import { execFileSync, spawn } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { basename, join } from "node:path";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

export type State = "working" | "blocked" | "done" | "error" | "idle";

export interface Status {
	v: 1;
	pid: number;
	pane: string;
	session_file: string | null;
	session_name: string | null;
	cwd: string | null;
	model: string | null;
	state: State;
	since: number;
	updated: number;
	prompt?: { kind?: string; title?: string };
	error?: string;
	question: boolean;
	waits: { ci: number; wait_for: number; labels: string[]; items?: WaitItem[] };
	last: string;
}

export interface WaitItem { label: string; kind?: string; since?: number; deadline?: number; command?: string }

export function registryDir(): string {
	const base = process.env.XDG_STATE_HOME || join(homedir(), ".local/state");
	return join(base, "pi-agents", "registry");
}

/** Registry key of a session file: its name without .jsonl. */
export function sessionKey(file: string | null): string | null {
	return file ? basename(file).replace(/\.jsonl$/, "") : null;
}

export function stateDir(): string {
	const base = process.env.XDG_STATE_HOME || join(homedir(), ".local/state");
	return join(base, "pi-status");
}

function textOf(message: any): string {
	const c = message?.content;
	if (typeof c === "string") return c;
	if (!Array.isArray(c)) return "";
	return c.filter((p: any) => p?.type === "text" && typeof p.text === "string").map((p: any) => p.text).join("\n");
}

function firstLine(s: string | undefined): string {
	return (s ?? "").split(/\r?\n/, 1)[0]?.trim().slice(0, 200) || "Error";
}

/** Does the reply end by asking the operator something? */
export function asksQuestion(text: string): boolean {
	const t = text.replace(/```[\s\S]*?```/g, "").trim();
	if (!t) return false;
	const tail = t.slice(-400);
	const lastLine = tail.split(/\n/).map((l) => l.trim()).filter(Boolean).at(-1) ?? "";
	if (/\?\s*\**\s*$/.test(lastLine)) return true;
	return /\b(should I|shall I|do you want|would you like|want me to|let me know|please confirm|which (one|option)|your call|awaiting your|need your (input|decision|approval))\b/i.test(tail);
}

function waitLabel(w: any): string {
	if (!w || typeof w !== "object") return "wait";
	// ci-wait and wait-for publish { id, target } with a readable target.
	if (typeof w.target === "string" && w.target) return w.target.slice(0, 50);
	if (w.pr) return `PR #${w.pr}`;
	if (w.run) return `run ${w.run}`;
	if (w.branch) return `branch ${w.branch}`;
	if (w.pane) return `pane ${w.pane}`;
	if (w.file) return `file ${String(w.file).split("/").pop()}`;
	if (w.pid) return `pid ${w.pid}`;
	if (w.command) return `cmd ${String(w.command).slice(0, 30)}`;
	return String(w.label ?? w.id ?? "wait").slice(0, 40);
}

/** Registry entry: what pi knows, merged over what pi-agents added (PR,
 * parent, state). tmux names come from the pane so a crash right after start
 * still resumes into the right session and window. */
export function registryEntry(old: any, st: Status, key: string, tmux: string, seen: number) {
	const [sess, win, wname] = tmux.trim().split("\t");
	return {
		...(old && typeof old === "object" ? old : {}),
		key, session_file: st.session_file, cwd: st.cwd, pane: st.pane, pid: st.pid,
		session_name: st.session_name, seen,
		...(sess && wname ? { sess, win, wname } : {}),
	};
}

function waitItem(w: any): WaitItem {
	const it: WaitItem = { label: waitLabel(w) };
	if (typeof w?.kind === "string") it.kind = w.kind;
	if (typeof w?.since === "number") it.since = w.since;
	if (typeof w?.deadline === "number") it.deadline = w.deadline;
	if (typeof w?.command === "string") it.command = w.command.slice(0, 300);
	return it;
}

export interface Deps {
	write?: (s: Status) => void;
	remove?: () => void;
	notify?: (pane: string, kind: string, text: string) => void;
	forget?: (pane: string) => void;
	register?: (s: Status, ended: boolean) => void;
	onSignal?: (fn: () => void) => void;
	now?: () => number;
	pid?: number;
	pane?: string;
}

export function setup(pi: ExtensionAPI | any, deps: Deps = {}) {
	const pid = deps.pid ?? process.pid;
	const pane = deps.pane ?? process.env.TMUX_PANE ?? "";
	const now = deps.now ?? Date.now;
	const file = join(stateDir(), `${pid}.json`);
	const write = deps.write ?? ((s: Status) => {
		try {
			mkdirSync(stateDir(), { recursive: true });
			const tmp = `${file}.tmp`;
			writeFileSync(tmp, JSON.stringify(s));
			renameSync(tmp, file);
		} catch { /* best effort */ }
	});
	const remove = deps.remove ?? (() => { try { rmSync(file, { force: true }); } catch { /* ignore */ } });
	const notifyMode = (process.env.PI_STATUS_NOTIFY || "needs").toLowerCase();
	const notify = deps.notify ?? ((p: string, kind: string, text: string) => {
		try {
			spawn("pi-agents", ["notify", p, kind, text], { detached: true, stdio: "ignore" }).unref();
		} catch { /* no helper on PATH */ }
	});

	const forget = deps.forget ?? ((p: string) => {
		try {
			spawn("pi-agents", ["forget", p], { detached: true, stdio: "ignore" }).unref();
		} catch { /* no helper on PATH */ }
	});
	const register = deps.register ?? ((st: Status, ended: boolean) => {
		const key = sessionKey(st.session_file);
		if (!key) return;
		try {
			const dir = registryDir();
			mkdirSync(dir, { recursive: true });
			const base = join(dir, key);
			if (ended) { writeFileSync(`${base}.ended`, `${new Date(now()).toISOString()}\n`); return; }
			for (const ext of [".ended", ".retired"]) if (existsSync(base + ext)) rmSync(base + ext, { force: true });
			let old: any = {};
			try { old = JSON.parse(readFileSync(`${base}.json`, "utf8")); } catch { /* first start */ }
			let names = "";
			try {
				names = execFileSync("tmux", ["display", "-p", "-t", st.pane, "#{session_name}\t#{window_index}\t#{window_name}"],
					{ encoding: "utf8", timeout: 2000, stdio: ["ignore", "pipe", "ignore"] });
			} catch { /* no tmux */ }
			const tmp = `${base}.json.${pid}.tmp`;
			writeFileSync(tmp, JSON.stringify(registryEntry(old, st, key, names, now())));
			renameSync(tmp, `${base}.json`);
		} catch { /* best effort */ }
	});
	let signalled = false;
	const onSignal = deps.onSignal ?? ((fn: () => void) => {
		// Only alongside pi's own handlers: a lone listener would stop the default exit.
		for (const sig of ["SIGHUP", "SIGTERM"] as const) {
			if (process.listenerCount(sig) > 0) process.once(sig, fn);
		}
	});
	onSignal(() => { signalled = true; });

	const s: Status = {
		v: 1, pid, pane, session_file: null, session_name: null, cwd: null, model: null,
		state: "idle", since: now(), updated: now(), question: false,
		waits: { ci: 0, wait_for: 0, labels: [] }, last: "",
	};
	let ciWatches: any[] = [];
	let waitWatches: any[] = [];
	// per-run bookkeeping
	let runError: string | undefined;
	let runText = "";
	let keepaliveRun = false;
	let realMessageInRun = false;
	let beforeBlocked: State = "idle";

	function flush() {
		s.updated = now();
		s.waits = {
			ci: ciWatches.length,
			wait_for: waitWatches.length,
			labels: [...ciWatches, ...waitWatches].map(waitLabel).slice(0, 6),
			items: [...ciWatches, ...waitWatches].map(waitItem).slice(0, 6),
		};
		write({ ...s });
	}

	function needsYou(st: Status): string | null {
		if (st.state === "blocked") return "input";
		if (st.state === "error") return "error";
		if (st.state === "done" && st.question) return "question";
		if (st.state === "done" && notifyMode === "all") return "done";
		return null;
	}

	function setState(next: State, extra: Partial<Status> = {}) {
		const before = needsYou(s);
		const changed = next !== s.state;
		Object.assign(s, extra);
		if (changed) { s.state = next; s.since = now(); }
		if (next !== "blocked") delete s.prompt;
		if (next !== "error") delete s.error;
		flush();
		const after = needsYou(s);
		if (pane && after && after !== before && notifyMode !== "off") {
			const text = after === "input" ? (s.prompt?.title || "waiting for input")
				: after === "error" ? (s.error || "run failed") : (s.last || "finished");
			notify(pane, after, text.slice(0, 200));
		} else if (pane && before && !after) {
			forget(pane);
		}
	}

	function refreshMeta(ctx: any) {
		try { s.session_file = ctx?.sessionManager?.getSessionFile?.() ?? null; } catch { /* ignore */ }
		try { s.session_name = ctx?.sessionManager?.getSessionName?.() ?? pi.getSessionName?.() ?? null; } catch { /* ignore */ }
		try { s.cwd = ctx?.cwd ?? ctx?.sessionManager?.getCwd?.() ?? process.cwd(); } catch { /* ignore */ }
		try { const m = ctx?.model; s.model = m ? `${m.provider ?? ""}/${m.id ?? ""}` : s.model; } catch { /* ignore */ }
	}

	pi.on("session_start", async (_e: any, ctx: any) => {
		refreshMeta(ctx);
		// Recover from the branch so a reload/resume keeps "done, asked you":
		// the last reply, and done/error when the last message is the agent's.
		let next: State = "idle";
		let error: string | undefined;
		try {
			const branch = ctx?.sessionManager?.getBranch?.() ?? [];
			let lastMsg: any;
			for (let i = branch.length - 1; i >= 0; i--) {
				if (branch[i]?.type === "message") { lastMsg = branch[i].message; break; }
			}
			for (let i = branch.length - 1; i >= 0; i--) {
				const m = branch[i]?.message;
				if (branch[i]?.type === "message" && m?.role === "assistant") {
					const t = textOf(m).trim();
					if (t) { s.last = t.slice(0, 300); s.question = asksQuestion(t); break; }
				}
			}
			if (lastMsg?.role === "assistant") {
				if (lastMsg.stopReason === "error") { next = "error"; error = firstLine(lastMsg.errorMessage); }
				else if (lastMsg.stopReason !== "aborted" && lastMsg.stopReason !== "toolUse") next = "done";
			}
		} catch { /* ignore */ }
		if (next !== "done") s.question = false;
		// Restored state is not news: no notification for it.
		Object.assign(s, { state: next, since: now() });
		if (error) s.error = error; else delete s.error;
		delete s.prompt;
		flush();
		if (pane) register(s, false);
	});

	pi.on("session_info_changed", async (_e: any, ctx: any) => { refreshMeta(ctx); flush(); });
	pi.on("model_select", async (_e: any, ctx: any) => { refreshMeta(ctx); flush(); });

	pi.on("agent_start", async (_e: any, ctx: any) => {
		runError = undefined; runText = ""; keepaliveRun = false; realMessageInRun = false;
		if (s.state === "done" || s.state === "idle" || s.state === "error") beforeBlocked = s.state;
		refreshMeta(ctx);
		// Do not flip to working yet: a keepalive turn must not reset since.
	});

	pi.on("message_start", async (e: any) => {
		const m = e?.message;
		if (!m) return;
		if (m.role === "custom" && m.customType === "wait-keepalive") { keepaliveRun = true; return; }
		if (m.role === "user" || (m.role === "custom" && m.customType !== "wait-keepalive")) realMessageInRun = true;
		if (!keepaliveRun || realMessageInRun) {
			if (s.state !== "working" && s.state !== "blocked") setState("working", { question: false });
		}
	});

	pi.on("message_end", async (e: any) => {
		const m = e?.message;
		if (m?.role !== "assistant") return;
		if (keepaliveRun && !realMessageInRun) return;
		if (s.state !== "working" && s.state !== "blocked") setState("working", { question: false });
		if (m.stopReason === "error") runError = firstLine(m.errorMessage);
		else runError = undefined;
		const t = textOf(m).trim();
		if (t) { runText = t; s.last = t.slice(0, 300); flush(); }
	});

	pi.on("session_before_compact", async () => {
		if (s.state !== "blocked") setState("working");
	});

	pi.on("agent_settled", async (e: any) => {
		if (keepaliveRun && !realMessageInRun) {
			// Restore whatever the agent was before the keepalive turn.
			if (s.state === "working") setState(beforeBlocked);
			return;
		}
		if (e?.aborted) setState("idle", { question: false });
		else if (runError) setState("error", { error: runError, question: false });
		else setState("done", { question: asksQuestion(runText || s.last) });
	});

	pi.on("ui_prompt_start", async (e: any) => {
		if (s.state !== "blocked") beforeBlocked = s.state === "working" ? "working" : s.state;
		setState("blocked", { prompt: { kind: e?.kind, title: e?.title } });
	});

	pi.on("ui_prompt_end", async () => {
		if (s.state === "blocked") setState(beforeBlocked === "blocked" ? "idle" : beforeBlocked);
	});

	pi.events?.on?.("ci-wait:state", (st: any) => { ciWatches = Array.isArray(st?.watches) ? st.watches : []; flush(); });
	pi.events?.on?.("wait-for:state", (st: any) => { waitWatches = Array.isArray(st?.watches) ? st.watches : []; flush(); });

	pi.on("session_shutdown", async (e: any) => {
		const reason = e?.reason;
		if (pane && reason !== "reload" && !(reason === "quit" && signalled)) register(s, true);
		if (reason === "quit") remove();
	});

	return { status: () => ({ ...s }) };
}

export default function (pi: ExtensionAPI) {
	if (!process.env.TMUX_PANE) return;
	setup(pi);
}
