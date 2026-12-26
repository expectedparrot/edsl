/** Pi terminal adapter for the public EDSL user-input CLI (Pi 1.8+). */
import { getAgentDir, type ExtensionAPI, type ExtensionContext } from "@earendil-works/pi-coding-agent";
import { Key, matchesKey, wrapTextWithAnsi } from "@earendil-works/pi-tui";
import { createHash, randomUUID } from "node:crypto";
import { mkdir, readFile, rename, writeFile, unlink } from "node:fs/promises";
import { basename, join, resolve } from "node:path";

type Answer = { status: "answered"; value: string | string[] } | { status: "skipped" };
type Response = { request_id: string; status: "answered" | "cancelled"; answers: Record<string, Answer> };
type Question = {
    question_name: string; question_text: string; question_type: string;
    question_options?: string[]; min_selections?: number; max_selections?: number;
};
type Request = {
    protocol: string; request_id: string; workspace_root: string; output: string;
    survey: { questions: Question[] };
};
type Draft = { request_id: string; answers: Record<string, Answer>; submission?: Response };
type Choice = Answer | "pause" | "cancel";

// This is adapter-owned recovery state, separate from the CLI's mailbox files.
async function savePrivate(path: string, data: unknown) {
    const temporary = `${path}.${randomUUID()}.tmp`;
    try {
        await writeFile(temporary, JSON.stringify(data), { mode: 0o600, flag: "wx" });
        await rename(temporary, path);
    } finally {
        await unlink(temporary).catch((error) => { if (error.code !== "ENOENT") throw error; });
    }
}

async function loadDraft(path: string): Promise<Draft | undefined> {
    try { return JSON.parse(await readFile(path, "utf8")); }
    catch (error) { if (error.code === "ENOENT") return undefined; throw error; }
}

/** Selection UI preserves labels verbatim and requires explicit confirmation. */
export async function chooseQuestion(ctx: ExtensionContext, question: Question, index: number, total: number,
                                     previous?: Answer): Promise<Choice> {
    return ctx.ui.custom<Choice>((tui, theme, _keys, done) => {
        const options = question.question_options ?? [];
        const checkbox = question.question_type === "checkbox";
        const selected = new Set<string>(previous?.status === "answered" && Array.isArray(previous.value) ? previous.value : []);
        let cursor = Math.max(0, options.indexOf(previous?.status === "answered" && typeof previous.value === "string" ? previous.value : ""));
        let warning = "";
        const abort = () => done("pause");
        ctx.signal?.addEventListener("abort", abort, { once: true });
        return {
            render(width: number) {
                const lines: string[] = [];
                const add = (text: string) => lines.push(...wrapTextWithAnsi(text, Math.max(1, width)));
                add(theme.fg("accent", `EDSL survey — question ${index + 1}/${total}`));
                add(question.question_text);
                if (checkbox) add(`Select ${question.min_selections ?? 0}–${question.max_selections ?? options.length} options.`);
                // Keep the cursor visible even for surveys with many choices.
                const start = Math.max(0, cursor - 5);
                if (start) add(`  ↑ ${start} earlier options`);
                options.slice(start, start + 10).forEach((option, offset) => {
                    const n = start + offset;
                    add(`${n === cursor ? ">" : " "} ${checkbox ? (selected.has(option) ? "[x] " : "[ ] ") : ""}${option}`);
                });
                if (start + 10 < options.length) add("  ↓ more options");
                if (warning) add(theme.fg("warning", warning));
                add(checkbox ? "↑↓ move · Space toggle · Enter confirm" : "↑↓ move · Enter select");
                add("Ctrl+S skip question · Ctrl+X cancel survey · Esc pause");
                return lines;
            },
            invalidate() {},
            dispose() { ctx.signal?.removeEventListener("abort", abort); },
            handleInput(data: string) {
                if (matchesKey(data, Key.escape)) return done("pause");
                if (matchesKey(data, Key.ctrl("x"))) return done("cancel");
                if (matchesKey(data, Key.ctrl("s"))) return done({ status: "skipped" });
                if (matchesKey(data, Key.up)) cursor = Math.max(0, cursor - 1);
                if (matchesKey(data, Key.down)) cursor = Math.min(options.length - 1, cursor + 1);
                if (checkbox && data === " ") {
                    if (selected.has(options[cursor])) selected.delete(options[cursor]);
                    else selected.add(options[cursor]);
                }
                if (matchesKey(data, Key.enter)) {
                    if (!checkbox) return done({ status: "answered", value: options[cursor] });
                    if (selected.size < (question.min_selections ?? 0) || selected.size > (question.max_selections ?? options.length)) {
                        warning = "Please choose the required number of options, or explicitly skip.";
                    } else return done({ status: "answered", value: options.filter(option => selected.has(option)) });
                }
                tui.requestRender();
            },
        };
    }, { blocked: { kind: "question", message: question.question_text } });
}

export default function registerUserInput(pi: ExtensionAPI, ep = "ep") {
    let directory: string | undefined;
    let statePath: string;
    let active: Promise<Record<string, unknown> | undefined> | undefined;
    let waiting = false;
    let previousEnv: { mailbox?: string; root?: string };

    async function cli(ctx: ExtensionContext, args: string[]) {
        const result = await pi.exec(ep, args, { cwd: ctx.cwd, timeout: 45000, maxBuffer: 4 * 1024 * 1024 });
        let envelope;
        try { envelope = JSON.parse(result.stdout); }
        catch { throw new Error("EDSL did not return JSON. Check the configured ep executable and version."); }
        if (result.code !== 0 || result.killed || envelope.status !== "ok") {
            throw Object.assign(new Error(`${envelope.error?.code ?? "EDSL_ERROR"}: ${envelope.error?.message ?? "Command failed"}${envelope.error?.suggestion ? ` (${envelope.error.suggestion})` : ""}`), { code: envelope.error?.code });
        }
        for (const warning of envelope.warnings ?? []) ctx.ui.notify(typeof warning === "string" ? warning : JSON.stringify(warning), "warning");
        return envelope.data;
    }

    async function submit(ctx: ExtensionContext, draft: Draft) {
        try {
            const receipt = await cli(ctx, ["user-input", "respond", "--directory", directory!, "--json", JSON.stringify(draft.submission)]);
            await unlink(statePath);
            status(ctx, false);
            return receipt;
        } catch (error) {
            // A validation rejection was acknowledged: allow review/edit on retry.
            // I/O or transport failures retain the exact submission for replay.
            if (error.code === "VALIDATION_ERROR") {
                delete draft.submission;
                await savePrivate(statePath, draft);
            }
            throw error;
        }
    }

    function status(ctx: ExtensionContext, pending: boolean) {
        waiting = pending;
        ctx.ui.setStatus("edsl-user-input", pending ? "Survey waiting · /edsl-respond" : undefined);
    }

    async function administer(ctx: ExtensionContext): Promise<Record<string, unknown> | undefined> {
        if (!directory || ctx.mode !== "tui") return;
        let draft = await loadDraft(statePath);
        // Persist before submission so a lost acknowledgement can be retried exactly.
        if (draft?.submission) {
            return submit(ctx, draft);
        }
        const { request } = await cli(ctx, ["user-input", "pending", "--directory", directory]) as { request: Request | null };
        status(ctx, request !== null);
        if (!request) return;
        if (request.protocol !== "edsl.user-input.v1" || resolve(request.workspace_root) !== resolve(ctx.cwd)) {
            throw new Error("The pending survey does not match this workspace or supported protocol.");
        }
        const questions = request.survey.questions;
        if (!questions.length || questions.some(q => !["free_text", "multiple_choice", "checkbox"].includes(q.question_type))) {
            throw new Error("This Pi adapter cannot display the pending survey faithfully.");
        }
        if (draft?.request_id !== request.request_id) draft = { request_id: request.request_id, answers: {} };
        let cancelled = false;
        for (;;) {
            for (const [index, question] of questions.entries()) {
                if (draft.answers[question.question_name]) continue;
                if (ctx.signal?.aborted) return;
                let answer: Choice;
                if (question.question_type === "free_text") {
                    const action = await ctx.ui.select(`Question ${index + 1}/${questions.length}: ${question.question_text}`,
                        ["Write an answer", "Skip this question", "Cancel survey", "Pause for later"], { signal: ctx.signal });
                    if (action === "Write an answer") {
                        const value = await ctx.ui.editor(question.question_text);
                        if (value === undefined || ctx.signal?.aborted) return;
                        answer = { status: "answered", value };
                    } else if (action === "Skip this question") answer = { status: "skipped" };
                    else answer = action === "Cancel survey" ? "cancel" : "pause";
                } else answer = await chooseQuestion(ctx, question, index, questions.length);
                if (answer === "pause" || ctx.signal?.aborted) return;
                if (answer === "cancel") { cancelled = true; break; }
                draft.answers[question.question_name] = answer;
                await savePrivate(statePath, draft);
            }
            if (cancelled) {
                const confirmed = await ctx.ui.confirm("Cancel this survey?", "No answers will be submitted.", { signal: ctx.signal });
                if (!confirmed || ctx.signal?.aborted) return;
                break;
            }
            const summary = questions.map(q => {
                const answer = draft.answers[q.question_name];
                const text = answer.status === "skipped" ? "(Skipped)" : Array.isArray(answer.value)
                    ? answer.value.map(value => `• ${value}`).join("\n") || "(No selections)" : answer.value || "(Empty answer)";
                return `${q.question_text}\n${text}`;
            }).join("\n\n");
            const action = await ctx.ui.select(`Review your answers\n\n${summary}`,
                ["Submit answers", "Edit answers", "Cancel survey", "Pause for later"], { signal: ctx.signal });
            if (ctx.signal?.aborted) return;
            if (action === "Submit answers") break;
            if (action === "Cancel survey") {
                cancelled = true;
                // Confirm explicitly on the next iteration, without changing saved drafts.
                continue;
            }
            if (action !== "Edit answers") return;
            draft.answers = {};
            await savePrivate(statePath, draft);
        }
        draft.submission = { request_id: request.request_id, status: cancelled ? "cancelled" : "answered",
                             answers: cancelled ? {} : draft.answers };
        await savePrivate(statePath, draft);
        return submit(ctx, draft);
    }

    async function collect(ctx: ExtensionContext) {
        if (!active) active = administer(ctx).finally(() => { active = undefined; });
        try { return await active; }
        catch (error) {
            status(ctx, true);
            ctx.ui.notify(`EDSL survey: ${error.message}. Input retained; use /edsl-respond to retry.`, "error");
            return undefined;
        }
    }

    function announce(receipt: Record<string, unknown>) {
        pi.sendMessage({ customType: "edsl-user-input", content: `The user ${receipt.status === "cancelled" ? "cancelled" : "answered"} the EDSL survey. Receipt: ${receipt.path}. Read it before continuing.`,
                         display: true, details: receipt });
    }

    pi.on("session_start", async (_event, ctx) => {
        // Coopr/RPC hosts already own their UI and mailbox lifecycle.
        if (ctx.mode !== "tui" || process.env.EP_USER_INPUT_DIR) return;
        const id = createHash("sha256").update(JSON.stringify([ctx.sessionManager.getSessionId(), resolve(ctx.cwd)])).digest("hex");
        const stateDir = join(getAgentDir(), "edsl-user-input", id);
        const mailbox = join(stateDir, "mailbox");
        try {
            await mkdir(stateDir, { recursive: true, mode: 0o700 });
            statePath = join(stateDir, "draft.json");
            const pending = await cli(ctx, ["user-input", "pending", "--directory", mailbox]);
            previousEnv = { mailbox: process.env.EP_USER_INPUT_DIR, root: process.env.EP_WORKSPACE_ROOT };
            directory = mailbox;
            process.env.EP_USER_INPUT_DIR = mailbox;
            process.env.EP_WORKSPACE_ROOT = resolve(ctx.cwd);
            status(ctx, pending.state === "awaiting_user" || Boolean((await loadDraft(statePath))?.submission));
            if (waiting) ctx.ui.notify("EDSL survey restored. Use /edsl-respond to continue.", "info");
        } catch (error) { ctx.ui.notify(`EDSL user-input unavailable: ${error.message}`, "error"); }
    });

    pi.on("session_shutdown", async () => {
        if (!directory) return;
        if (process.env.EP_USER_INPUT_DIR === directory) {
            if (previousEnv.mailbox === undefined) delete process.env.EP_USER_INPUT_DIR;
            else process.env.EP_USER_INPUT_DIR = previousEnv.mailbox;
            if (previousEnv.root === undefined) delete process.env.EP_WORKSPACE_ROOT;
            else process.env.EP_WORKSPACE_ROOT = previousEnv.root;
        }
        directory = undefined;
    });

    pi.on("before_agent_start", async (_event, ctx) => {
        if (!directory) return;
        if (waiting) {
            const receipt = await collect(ctx);
            if (receipt) announce(receipt);
            if (waiting) { void ctx.abort(); return; }
        }
        return { message: { customType: "edsl-user-input-guidance", display: false,
            content: `EDSL user-input cards are connected. Use them only when you need the user of this conversation to answer questions. If the user asks to see, show, or preview a survey, display it with edsl_preview_survey instead. If they ask for feedback on a survey, give your findings in a reply; never run ask on a survey written for other respondents unless the user asks to answer it here. To ask the user, create a small .ep Survey, then run ${JSON.stringify(ep)} ask SURVEY.ep --output ANSWERS.json as a standalone bash call, alone in its tool batch. The terminal adapter collects real user answers and saves a receipt before your next model turn. Never submit answers on the user's behalf or run dependent commands in the same shell invocation. Cancellation and skipping are not answers.` } };
    });

    pi.on("tool_result", async (event, ctx) => {
        if (!directory || event.toolName !== "bash") return;
        const receipt = await collect(ctx);
        if (waiting) void ctx.abort();
        if (receipt) return { content: [...event.content, { type: "text", text: JSON.stringify({ user_survey_response: receipt }) }] };
    });

    pi.registerCommand("edsl-respond", {
        description: "Resume a pending EDSL survey or retry saving its collected response",
        handler: async (_args, ctx) => {
            if (!directory) return ctx.ui.notify("EDSL terminal adapter is not connected.", "warning");
            const receipt = await collect(ctx);
            if (receipt) announce(receipt);
            else if (!waiting) ctx.ui.notify("No EDSL survey is pending.", "info");
        },
    });
    pi.registerCommand("edsl-ask", {
        description: "Try a saved .ep Survey in the terminal without a model call: /edsl-ask PATH",
        handler: async (args, ctx) => {
            if (!directory) return ctx.ui.notify("EDSL terminal adapter is not connected.", "warning");
            if (!args.trim()) return ctx.ui.notify("Usage: /edsl-ask path/to/survey.ep", "info");
            try {
                const path = resolve(ctx.cwd, args.trim());
                const output = join(ctx.cwd, `${basename(path, ".ep")}.answers.${randomUUID().slice(0, 8)}.json`);
                await cli(ctx, ["ask", path, "--output", output]);
                const receipt = await collect(ctx);
                if (receipt) announce(receipt);
            } catch (error) { ctx.ui.notify(error.message, "error"); }
        },
    });
}
