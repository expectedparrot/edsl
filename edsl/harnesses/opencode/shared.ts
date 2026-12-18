import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { createHash, randomUUID } from "node:crypto";
import { mkdir, readFile, rename, writeFile, unlink } from "node:fs/promises";
import { homedir } from "node:os";
import { join, resolve } from "node:path";

export type Answer = { status: "answered"; value: string | string[] } | { status: "skipped" };
export type Response = { request_id: string; status: "answered" | "cancelled"; answers: Record<string, Answer> };
export type Question = { question_name: string; question_type: string; question_text: string;
    question_options?: string[]; min_selections?: number; max_selections?: number };
export type Request = { protocol: string; request_id: string; workspace_root: string; output: string;
    survey: { questions: Question[] } };
export type Draft = { request_id: string; answers: Record<string, Answer>; submission?: Response };
export type Options = { ep?: string; stateRoot?: string };
const exec = promisify(execFile);
const hash = (value: string) => createHash("sha256").update(value).digest("hex");

export function settings(options: Options = {}) {
    return { ep: options.ep ?? "ep", root: options.stateRoot ?? join(
        process.env.XDG_STATE_HOME ?? join(homedir(), ".local", "state"), "edsl", "opencode") };
}
export function paths(root: string, sessionID: string) {
    const directory = join(root, "sessions", hash(sessionID));
    return { directory, mailbox: join(directory, "mailbox"), draft: join(directory, "draft.json"),
             cue: join(directory, "cue.json"), reply: join(directory, "reply.json") };
}
export function heartbeatPath(root: string, cwd: string) { return join(root, "hosts", hash(resolve(cwd)) + ".json"); }
export async function readJSON(path: string) {
    try { return JSON.parse(await readFile(path, "utf8")); }
    catch (error) { if (error.code === "ENOENT") return undefined; throw error; }
}
export async function saveJSON(path: string, value: unknown) {
    const tmp = `${path}.${randomUUID()}.tmp`;
    try {
        await writeFile(tmp, JSON.stringify(value), { mode: 0o600, flag: "wx" });
        await rename(tmp, path);
    } finally { await unlink(tmp).catch(error => { if (error.code !== "ENOENT") throw error; }); }
}
export async function prepare(root: string, sessionID: string) {
    const state = paths(root, sessionID);
    await mkdir(state.directory, { recursive: true, mode: 0o700 });
    return state;
}
export async function cli(ep: string, cwd: string, args: string[], env = process.env) {
    let stdout: string;
    let failed = false;
    try { ({ stdout } = await exec(ep, args, { cwd, env, timeout: 45000, maxBuffer: 4 * 1024 * 1024, encoding: "utf8" })); }
    catch (error) {
        failed = true;
        if (typeof error.stdout !== "string" || !error.stdout) throw new Error(`Could not run EDSL: ${error.message}`);
        stdout = error.stdout;
    }
    let result;
    try { result = JSON.parse(stdout); }
    catch { throw new Error("EDSL returned invalid JSON. Check the configured ep executable."); }
    if (failed || result.status !== "ok") throw Object.assign(new Error(
        `${result.error?.code}: ${result.error?.message}${result.error?.suggestion ? ` (${result.error.suggestion})` : ""}`),
        { code: result.error?.code });
    return result;
}
export const delay = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));
