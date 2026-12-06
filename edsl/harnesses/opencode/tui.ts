import { mkdir, unlink } from "node:fs/promises";
import { basename, dirname, join, resolve } from "node:path";
import { randomUUID } from "node:crypto";
import { cli, heartbeatPath, paths, prepare, readJSON, saveJSON, settings,
         type Draft, type Options, type Request } from "./shared.ts";

/** Native OpenCode dialogs; no Python imports or direct EDSL mailbox reads. */
export default {
    id: "edsl.user-input.tui",
    tui: async (api, options: Options = {}) => {
        const { ep, root } = settings(options);
        let active = false;
        let checking = false;
        let closed = false;
        const seen = new Set<string>();
        const toast = (message: string, variant = "info") => api.ui.toast({ title: "EDSL survey", message, variant });

        function select(title: string, choices: { title: string; value: string; category?: string }[]): Promise<string | undefined> {
            return new Promise(resolve => {
                let settled = false;
                const finish = (value?: string) => {
                    if (settled) return;
                    settled = true;
                    api.ui.dialog.clear();
                    resolve(value);
                };
                api.ui.dialog.replace(() => api.ui.DialogSelect({ title, options: choices, skipFilter: true,
                    onSelect: option => finish(option.value) }), () => finish());
            });
        }
        function text(title: string, value = ""): Promise<string | undefined> {
            return new Promise(resolve => {
                let settled = false;
                const finish = (value?: string) => {
                    if (settled) return;
                    settled = true;
                    api.ui.dialog.clear();
                    resolve(value);
                };
                api.ui.dialog.replace(() => api.ui.DialogPrompt({ title, value, onConfirm: finish, onCancel: () => finish() }), () => finish());
            });
        }
        async function commandSession() {
            const route = api.route.current;
            if (route.name === "session") return { sessionID: route.params.sessionID, cwd: api.state.path.directory };
            const created = await api.client.session.create({ title: "EDSL survey demo", directory: api.state.path.directory });
            if (!created.data) throw new Error("Could not create an OpenCode session.");
            api.route.navigate("session", { sessionID: created.data.id });
            return { sessionID: created.data.id, cwd: api.state.path.directory };
        }
        async function pause(sessionID: string, state, nonce?: string) {
            // Interrupt the model loop before releasing its waiting tool hook.
            if (nonce) await api.client.session.abort({ sessionID });
            if (nonce) await saveJSON(state.reply, { nonce, kind: "paused" });
            toast("Paused. Use /edsl-respond to resume; no response was submitted.");
        }
        async function administer(sessionID: string, cwd: string, nonce?: string) {
            if (active) return;
            active = true;
            let state: Awaited<ReturnType<typeof prepare>>;
            const run = async (args: string[]) => {
                const envelope = await cli(ep, cwd, args);
                for (const warning of envelope.warnings ?? []) toast(typeof warning === "string" ? warning : JSON.stringify(warning), "warning");
                return envelope.data;
            };
            try {
                state = await prepare(root, sessionID);
                let draft: Draft = await readJSON(state.draft);
                const pending = await run(["user-input", "pending", "--directory", state.mailbox]);
                if (!pending.request && !draft?.submission) { toast("No EDSL survey is pending."); return; }
                if (!draft?.submission) {
                    const request: Request = pending.request;
                    if (request.protocol !== "edsl.user-input.v1" || resolve(request.workspace_root) !== resolve(cwd)) throw new Error("Unsupported survey protocol or workspace.");
                    const questions = request.survey.questions;
                    if (!questions.length || questions.some(q => !["multiple_choice", "checkbox", "free_text"].includes(q.question_type))) throw new Error("This terminal adapter cannot render this survey faithfully.");
                    if (draft?.request_id !== request.request_id) draft = { request_id: request.request_id, answers: {} };
                    let cancelled = false;
                    // Native groups add spacing and a non-selectable heading before navigation.
                    const actions = [{ title: "Skip this question", value: "skip", category: "Navigation" }, { title: "Cancel survey", value: "cancel", category: "Navigation" }, { title: "Pause for later", value: "pause", category: "Navigation" }];
                    for (;;) {
                        for (const [index, q] of questions.entries()) {
                            if (draft.answers[q.question_name]) continue;
                            const title = `Question ${index + 1}/${questions.length}: ${q.question_text}`;
                            let action: string | undefined;
                            let value: string | string[];
                            if (q.question_type === "free_text") {
                                action = await select(title, [{ title: "Write an answer", value: "write" }, ...actions]);
                                if (action === "write") {
                                    value = await text(q.question_text);
                                    action = value === undefined ? "pause" : "answered";
                                }
                            } else if (q.question_type === "multiple_choice") {
                                action = await select(title, [...q.question_options.map((label, i) => ({ title: label, value: `option:${i}` })), ...actions]);
                                if (action?.startsWith("option:")) { value = q.question_options[Number(action.slice(7))]; action = "answered"; }
                            } else {
                                const selected = new Set<number>();
                                for (;;) {
                                    action = await select(`${title}\nChoose ${q.min_selections ?? 0}–${q.max_selections ?? q.question_options.length}; Enter toggles a choice.`, [
                                        ...q.question_options.map((label, i) => ({ title: `${selected.has(i) ? "[x]" : "[ ]"} ${label}`, value: `option:${i}` })),
                                        { title: "Confirm selections", value: "confirm" }, ...actions]);
                                    if (action?.startsWith("option:")) {
                                        const i = Number(action.slice(7));
                                        if (selected.has(i)) selected.delete(i); else selected.add(i);
                                        continue;
                                    }
                                    if (action !== "confirm") break;
                                    if (selected.size < (q.min_selections ?? 0) || selected.size > (q.max_selections ?? q.question_options.length)) {
                                        toast("Choose the required number of options, or explicitly skip.", "warning");
                                        continue;
                                    }
                                    value = q.question_options.filter((_, i) => selected.has(i)); action = "answered"; break;
                                }
                            }
                            if (!action || action === "pause") { await pause(sessionID, state, nonce); return; }
                            if (action === "cancel") { cancelled = true; break; }
                            draft.answers[q.question_name] = action === "skip" ? { status: "skipped" } : { status: "answered", value };
                            await saveJSON(state.draft, draft);
                        }
                        if (cancelled) {
                            const confirmation = await select("Cancel this survey without submitting answers?", [{ title: "Cancel survey", value: "cancel" }, { title: "Keep it pending", value: "pause" }]);
                            if (confirmation !== "cancel") { await pause(sessionID, state, nonce); return; }
                            break;
                        }
                        const summary = questions.map(q => {
                            const a = draft.answers[q.question_name];
                            return `${q.question_text}\n${a.status === "skipped" ? "(Skipped)" : Array.isArray(a.value) ? a.value.map(x => `• ${x}`).join("\n") || "(No selections)" : a.value || "(Empty answer)"}`;
                        }).join("\n\n");
                        const action = await select(`Review your answers\n\n${summary}`, [{ title: "Submit answers", value: "submit" }, { title: "Edit answers", value: "edit" }, ...actions.slice(1)]);
                        if (action === "submit") break;
                        if (action === "cancel") { cancelled = true; continue; }
                        if (action !== "edit") { await pause(sessionID, state, nonce); return; }
                        draft.answers = {}; await saveJSON(state.draft, draft);
                    }
                    draft.submission = { request_id: request.request_id, status: cancelled ? "cancelled" : "answered", answers: cancelled ? {} : draft.answers };
                    await saveJSON(state.draft, draft);
                }
                let receipt;
                try { receipt = await run(["user-input", "respond", "--directory", state.mailbox, "--json", JSON.stringify(draft.submission)]); }
                catch (error) {
                    if (error.code === "VALIDATION_ERROR") { delete draft.submission; await saveJSON(state.draft, draft); }
                    throw error;
                }
                if (nonce) await saveJSON(state.reply, { nonce, kind: "completed", response: draft.submission });
                await unlink(state.draft);
                if (!nonce) await api.client.session.prompt({ sessionID, noReply: true, parts: [{ type: "text", text: `I ${receipt.status} the EDSL survey. The validated response is saved at ${receipt.path}.` }] });
                toast(`Survey ${receipt.status}. Saved: ${receipt.path}`, "success");
            } catch (error) {
                if (nonce && state) await pause(sessionID, state, nonce);
                toast(`${error.message} Input retained; use /edsl-respond to retry.`, "error");
            } finally { active = false; }
        }

        const unregister = api.command.register(() => [
            { title: "Ask an EDSL survey", value: "edsl.ask", category: "EDSL", slash: { name: "edsl-ask" },
              onSelect: async () => {
                  api.ui.dialog.clear();
                  if (active) { toast("Finish or pause the current survey first."); return; }
                  try {
                      const path = await text("Path to the saved EDSL Survey", "bakery-demo.ep");
                      if (!path) return;
                      const { sessionID, cwd } = await commandSession();
                      const state = await prepare(root, sessionID);
                      const output = join(cwd, `${basename(path, ".ep")}.answers.${randomUUID().slice(0, 8)}.json`);
                      await cli(ep, cwd, ["ask", resolve(cwd, path), "--output", output], { ...process.env, EP_USER_INPUT_DIR: state.mailbox, EP_WORKSPACE_ROOT: cwd });
                      await administer(sessionID, cwd);
                  } catch (error) { toast(error.message, "error"); }
              } },
            { title: "Resume an EDSL survey", value: "edsl.respond", category: "EDSL", slash: { name: "edsl-respond" },
              onSelect: async () => { api.ui.dialog.clear(); const { sessionID, cwd } = await commandSession(); await administer(sessionID, cwd); } },
        ]);
        async function check() {
            if (checking || closed) return;
            checking = true;
            try {
                const cwd = api.state.path.directory;
                if (!cwd) return;
                const heartbeat = heartbeatPath(root, cwd);
                await mkdir(dirname(heartbeat), { recursive: true, mode: 0o700 });
                await saveJSON(heartbeat, { time: Date.now() });
                const route = api.route.current;
                if (active || api.ui.dialog.open || route.name !== "session") return;
                const sessionID = route.params.sessionID;
                const cue = await readJSON(paths(root, sessionID).cue);
                if (!cue || seen.has(cue.nonce)) return;
                seen.add(cue.nonce);
                void administer(sessionID, cue.cwd, cue.nonce);
            } catch (error) { toast(error.message, "error"); }
            finally { checking = false; }
        }
        const timer = setInterval(() => void check(), 500);
        await check();
        api.lifecycle.onDispose(() => { closed = true; clearInterval(timer); unregister(); });
    },
};
