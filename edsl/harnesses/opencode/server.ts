import { randomUUID } from "node:crypto";
import { cli, delay, heartbeatPath, paths, prepare, readJSON, saveJSON, settings, type Options } from "./shared.ts";

/** OpenCode 1.19 local server hooks. UI and recovery state belong to tui.ts. */
export default {
    id: "edsl.user-input.server",
    server: async ({ client, directory }, options: Options = {}) => {
        const { ep, root } = settings(options);
        const active = new Map<string, Promise<unknown>>();
        let disposed = false;
        const stopped = new Set<string>();
        async function connected() {
            const heartbeat = await readJSON(heartbeatPath(root, directory));
            return heartbeat && Date.now() - heartbeat.time < 6000;
        }
        async function wait(sessionID: string) {
            const state = await prepare(root, sessionID);
            const pending = await cli(ep, directory, ["user-input", "pending", "--directory", state.mailbox]);
            const draft = await readJSON(state.draft);
            if (!pending.data.request && !draft?.submission) return;
            if (!await connected()) throw new Error("EDSL survey is pending. Reopen this local session with the EDSL terminal plugin.");
            stopped.delete(sessionID);
            const nonce = randomUUID();
            await saveJSON(state.cue, { nonce, sessionID, cwd: directory });
            for (;;) {
                if (disposed || stopped.has(sessionID)) throw new Error("EDSL survey paused; use /edsl-respond to resume.");
                const reply = await readJSON(state.reply);
                if (reply?.nonce === nonce) {
                    if (reply.kind !== "completed") throw new Error("EDSL survey paused; use /edsl-respond to resume.");
                    // Revalidate the UI submission via the CLI, using its idempotent retry contract.
                    return await cli(ep, directory, ["user-input", "respond", "--directory", state.mailbox,
                                                     "--json", JSON.stringify(reply.response)]);
                }
                if (!await connected()) {
                    void client.session.abort({ path: { id: sessionID } }).catch(() => {});
                    throw new Error("EDSL terminal disconnected. The pending survey is retained.");
                }
                await delay(200);
            }
        }
        async function collect(sessionID: string) {
            if (!active.has(sessionID)) active.set(sessionID, wait(sessionID).finally(() => active.delete(sessionID)));
            return active.get(sessionID);
        }
        return {
            dispose: async () => { disposed = true; },
            event: async ({ event }) => {
                if (event.type === "session.status" && event.properties.status.type === "idle") stopped.add(event.properties.sessionID);
            },
            "shell.env": async (input, output) => {
                if (!input.sessionID || !await connected()) return;
                if (output.env.EP_USER_INPUT_DIR || process.env.EP_USER_INPUT_DIR) return;
                const state = await prepare(root, input.sessionID);
                output.env.EP_USER_INPUT_DIR = state.mailbox;
                output.env.EP_WORKSPACE_ROOT = directory;
            },
            "tool.execute.after": async (input, output) => {
                if (!["bash", "shell"].includes(input.tool)) return;
                const result = await collect(input.sessionID);
                if (result) {
                    output.output += "\n" + JSON.stringify({ user_survey_response: result });
                    output.metadata = { ...output.metadata, edslUserInput: result.data };
                }
            },
            "experimental.chat.system.transform": async (input, output) => {
                if (!input.sessionID || !await connected()) return;
                const result = await collect(input.sessionID);
                if (result) output.system.push(`The user completed an EDSL survey: ${JSON.stringify(result.data)}`);
                output.system.push(`EDSL user-input forms are connected. Use ${JSON.stringify(ep)} ask SURVEY.ep --output ANSWERS.json to ask the user a saved Survey. Use an existing Survey unchanged when requested. Run ep ask alone in its shell invocation and tool batch; the terminal collects real answers before your next turn. Never invent or submit answers yourself. Cancellation and skipping are not answers. Use ep inspect for .ep packages, never read them as text.`);
            },
        };
    },
};
