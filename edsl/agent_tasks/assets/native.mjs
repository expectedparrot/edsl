// Runs exclusively inside the interview sandbox, with Pi's native tools.
import { createInterface } from "node:readline";
import { mkdtempSync } from "node:fs";
import { relative, resolve } from "node:path";
import { execFileSync, spawnSync } from "node:child_process";
import {
  createAgentSession, DefaultResourceLoader, ModelRuntime, SessionManager, SettingsManager, VERSION,
} from "@earendil-works/pi-coding-agent";

const lines = createInterface({ input: process.stdin, terminal: false })[Symbol.asyncIterator]();
const send = message => process.stdout.write(JSON.stringify(message) + "\n");
const cwd = process.cwd();
const agentDir = mkdtempSync("/tmp/pi-");
const { provider, model: id, limit, traceFiles = [], resume, builtinTools, customTools = [] } =
  JSON.parse((await lines.next()).value);
// Only the trusted runtime supplies commands. Model input stays on stdin.
// Execute serially so two calls cannot race on the same workspace files.
const definitions = customTools.map(({name, description, parameters, command}) => ({
  name, label: name, description, parameters,
  async execute(_id, args) {
    const result = spawnSync(command[0], command.slice(1), {
      input: JSON.stringify(args), encoding: "utf8", maxBuffer: 128 * 1024,
      timeout: 90000, killSignal: "SIGKILL",
    });
    if (result.status !== 0) throw new Error(name + " failed in the sandbox");
    return {content: [{type: "text", text: result.stdout}], details: {}};
  },
}));
const tools = [...builtinTools, ...definitions.map(t => t.name)];
const runtime = await ModelRuntime.create({ authPath: agentDir + "/auth.json", modelsPath: null });
await runtime.setRuntimeApiKey(provider, "modal-injected");
const model = runtime.getModel(provider, id);
if (!model) throw new Error("Unknown Pi model");
const settingsManager = SettingsManager.inMemory({
  compaction: { enabled: false }, retry: { enabled: false },
});
let remaining = limit;
// Record only explicitly nominated demonstration files. Shell arguments,
// environment variables, unrelated files and model reasoning stay out.
const traced = new Set();
function actionFor(event) {
  if (customTools.some(t => t.name === event.toolName && t.trace)) {
    traced.add(event.toolCallId);
    const args = JSON.stringify(event.input);
    return {arguments: args.slice(0, 8192), truncated: args.length > 8192};
  }
  if (!["read", "write", "edit"].includes(event.toolName)) return;
  const input = event.input;
  const path = relative(cwd, resolve(cwd, input.path));
  if (!traceFiles.includes(path)) return;
  traced.add(event.toolCallId);
  const action = { path };
  if (event.toolName === "write") action.content = input.content;
  if (event.toolName === "edit") {
    action.edits = (input.edits ?? [input]).map(({oldText, newText}) => ({oldText, newText}));
  }
  return JSON.stringify(action).length <= 8192 ? action : {path, truncated:true};
}
const resourceLoader = new DefaultResourceLoader({
  cwd, agentDir, settingsManager, noExtensions: true, noContextFiles: true,
  noSkills: true, noThemes: true, noPromptTemplates: true,
  extensionFactories: [pi => {
    pi.on("tool_call", event => {
      if (remaining <= 0) {
        send({ type: "error", message: "Interview tool limit reached" });
        return { block: true, reason: "Interview tool limit reached" };
      }
      remaining -= 1;
      send({ type: "tool", name: event.toolName, id: event.toolCallId, action: actionFor(event) });
    });
  }],
  systemPrompt: "You are a coding agent participating in one EDSL interview. " +
    "Follow the respondent and question instructions. Files persist in /work. " +
    "Use only the available tools to complete the requested work. " +
    "Never read or print credentials. Answer only with a JSON object keyed by the " +
    "question name, containing the raw answer. No markdown.",
});
await resourceLoader.reload();
const sessionManager = SessionManager.inMemory(cwd);
if (resume !== undefined) {
  const messages = JSON.parse(Buffer.from(resume, "base64").toString("utf8"));
  for (const message of messages) sessionManager.appendMessage(message);
}
const { session } = await createAgentSession({
  cwd, agentDir, model, modelRuntime: runtime, settingsManager, resourceLoader, tools, customTools: definitions,
  sessionManager, thinkingLevel: "off",
});
session.subscribe(event => {
  if (event.type === "tool_execution_end") {
    let output;
    if (traced.delete(event.toolCallId) && !event.isError) {
      const text = event.result?.content?.filter(c => c.type === "text").map(c => c.text).join("\n");
      if (text) output = text.length > 8192 ? text.slice(0,8192) + "\n[truncated]" : text;
    }
    send({ type: "tool_result", id: event.toolCallId, error: event.isError, output });
  }
  if (event.type === "message_end" && event.message.role === "assistant") {
    const { usage, stopReason } = event.message;
    send({ type: "usage", stopReason, input: usage?.input, output: usage?.output,
      cost: usage?.cost?.total, cacheRead: usage?.cacheRead, cacheWrite: usage?.cacheWrite });
  }
});
try {
  const receipt = JSON.parse(execFileSync("ep", ["info"], { encoding: "utf8", timeout: 15000 }));
  if (receipt.status !== "ok" || receipt.warnings?.length) throw new Error("EDSL startup failed");
  send({ type: "ready", pi: VERSION, edsl: receipt.data.version });
  for (;;) {
    const line = await lines.next();
    if (line.done) break;
    const turn = JSON.parse(line.value);
    if (turn.checkpoint) {
      // Restore messages as history. Replaying a tool call could repeat an
      // external side effect, such as submitting a paid job.
      const state = Buffer.from(JSON.stringify(session.messages)).toString("base64");
      if (state.length > 960 * 1024) {
        send({type:"error", message:"Pi checkpoint exceeds channel limit"});
      } else {
        send({type:"checkpoint", state});
      }
      continue;
    }
    // A resumed role can only lose allowance to other roles between turns.
    if (Number.isSafeInteger(turn.remaining)) remaining = Math.min(remaining, turn.remaining);
    const active = turn.tools ? tools : [];
    session.setActiveToolsByName(active);
    if (session.getActiveToolNames().sort().join() !== [...active].sort().join())
      throw new Error("Unexpected active Pi tools");
    await session.prompt(turn.prompt, { expandPromptTemplates: false });
    const last = session.messages.at(-1);
    if (last?.role !== "assistant" || last.stopReason !== "stop") {
      const status = last?.errorMessage?.match(/\b[45]\d\d\b/)?.[0];
      send({ type: "error", message: "Pi turn failed: " + (status ?? last?.stopReason) });
      break;
    }
    send({ type: "answer", text: session.getLastAssistantText() });
  }
} finally {
  session.dispose();
}
