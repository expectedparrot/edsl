# User-input adapter contract

`ep ask` administers a saved EDSL Survey to the person using the agent. EDSL
owns the Survey snapshot, answer validation, persistence and retry handling.
The host owns question rendering, collecting human input, pausing dependent
agent work and resuming it with the saved receipt. No publication or model
inference is involved in administering the Survey.

The CLI contract is available independently of the Coopr adapter. A Pi terminal
adapter is included in `edsl/harnesses/pi/user-input.ts` and installed by
`harnesses/install.sh pi`. Codex remains follow-up work; installing EDSL skills
alone does not connect a host's input interface.

## Session setup and request

The host creates a private mailbox per session and sets `EP_USER_INPUT_DIR`
and `EP_WORKSPACE_ROOT` in the agent's environment. Use a directory accessible
only to the current user. Keep it across restarts of that session to retain
pending requests and completed-response retry history. Do not share it between
unrelated sessions or delete its contents while a response may be retried.

The agent creates a small Survey with native `ep surveys` commands, then runs:

```bash
ep ask brief.ep --output brief.answers.json
```

Parse the normal JSON envelope and inspect `status` and `warnings`. On success,
`data.state` is `awaiting_user`. The agent must stop work that depends on the
answers. There is one pending request per mailbox; another `ep ask` returns
`USER_INPUT_PENDING`. Without `EP_USER_INPUT_DIR`, it returns
`USER_INPUT_UNAVAILABLE`. Setting that variable alone does not create a UI.

## Read the pending Survey

```bash
ep user-input pending
ep user-input pending --directory /path/to/session-mailbox
```

Both host commands accept `--directory` to override `EP_USER_INPUT_DIR`.
`pending` returns `data` with these fields:

```json
{
  "state": "awaiting_user",
  "request": {
    "protocol": "edsl.user-input.v1",
    "request_id": "a UUID",
    "survey": {"edsl_class_name": "Survey", "questions": []},
    "survey_sha256": "SHA-256 of the frozen Survey",
    "survey_path": "/workspace/brief.ep",
    "output": "/workspace/brief.answers.json",
    "workspace_root": "/workspace"
  }
}
```

This is a schematic example: the actual `survey` is the full serialized EDSL
Survey with its nonempty question list and other metadata. Render that frozen
snapshot, not the source file, which may have changed since the request. Use
the Survey's question names as answer identifiers and preserve option labels
exactly. When no request exists, the result is `{"state":"idle","request":null}`;
reading an absent mailbox does not create it. A missing mailbox configuration
is an error, not an idle result.

The initial contract accepts static `free_text`, `multiple_choice` and
`checkbox` questions with string options. It rejects custom routing, memory,
templating, randomization, sampling, shared-state steps and probabilistic
responses. Hosts must preserve supported question constraints such as minimum
and maximum checkbox selections. If the host cannot represent a question
faithfully, report that limitation instead of silently changing the Survey.

## Submit the user's response

```bash
ep user-input respond --file response.json
ep user-input respond --file - < response.json
ep user-input respond --json '{"request_id":"ACTUAL_REQUEST_UUID","status":"cancelled"}'
```

Supply exactly one of `--file` or `--json`. Stdin is read only with `--file -`.
The input is a raw response object, not a CLI status envelope:

```json
{
  "request_id": "ACTUAL_REQUEST_UUID",
  "status": "answered",
  "answers": {
    "goal": {"status": "answered", "value": "Improve service"},
    "topics": {"status": "answered", "value": ["Bread, cakes", "Service"]},
    "notes": {"status": "skipped"}
  }
}
```

Use the actual request UUID and question names. For an answered request, every
question must have an `answered` or `skipped` entry. Free text and multiple
choice values are strings; checkbox values are arrays of labels. Never split
checkbox values on commas. Submit labels even when a question configures an
answer enumeration; EDSL handles the conversion for validation. Skipping is
distinct from an empty string or empty selection, which still must satisfy
the question's constraints.

For cancellation, send `status: cancelled` and omit `answers` or set it to
`{}`. A timeout, disconnect or selected default is not a submitted answer or
consent. Submit only input actually provided by the user.

On success, `data` contains `path`, `request_id`, `status`, `answers` and
`skipped`. The saved JSON receipt also contains the frozen Survey, protocol
and Survey hash. It is not an EDSL Results object. The host resumes the agent
with the receipt path and completion status only after a successful response.

## Errors and recovery

- Invalid JSON returns `INVALID_JSON` (exit 2); missing input files return
  `FILE_NOT_FOUND` (exit 3).
- Invalid, stale or conflicting responses return `VALIDATION_ERROR` (exit 5).
  Validation failures leave the pending request available for correction.
- Mailbox filesystem failures return `USER_INPUT_IO_ERROR` (exit 1); lock
  contention returns `USER_INPUT_BUSY` (exit 1). Report the error and retain
  collected input for a safe retry.
- An identical response can be submitted again after a lost acknowledgement,
  including after the pending request was cleared. It returns the saved
  result. A conflicting retry cannot replace saved answers, and an old retry
  cannot clear a newer pending request.
- On host restart, read `pending` before starting new dependent work. The
  host should retain an unacknowledged response and its request UUID so it can
  retry submission rather than asking the user again.

Adapters should use these commands instead of parsing or writing mailbox
files directly. File names, locks and completion archives are implementation
details; the versioned request and response contract is the integration API.

## Pi terminal lifecycle

The Pi adapter uses the public CLI for requests and responses. It has a separate
adapter-owned `draft.json` next to its mailbox to retain completed answers and
an exact submitted response until acknowledgement. It does not parse or write
EDSL's mailbox files. Completed question drafts survive pause and restart;
text still being edited when the process exits has not yet been saved.

During an agent turn, the adapter waits inside Pi's `tool_result` hook after a
bash command and appends the validated response receipt to that tool result.
The next model call cannot start until this hook finishes. The agent is told
to call `ep ask` alone in its tool batch and shell invocation: the adapter
cannot undo commands that already ran concurrently or later in the same shell
script. Pausing or a submission error aborts the active turn while preserving
the pending request; `/edsl-respond` can finish it, and a subsequent user
message resumes the conversation.

The adapter enables its environment only in Pi terminal mode, after checking
that `ep user-input pending` is available. RPC and headless modes, and hosts
that already configured `EP_USER_INPUT_DIR`, retain their own integration.

## Testing the Pi adapter

Use Pi 1.8+ and a Python environment containing the EDSL dependencies and
`pexpect`. From the repository root:

```bash
python harnesses/tests/pi_user_input_smoke.py --pi /path/to/pi
python -m pytest tests/test_cli_ask.py -q
```

The smoke test drives the real Pi terminal through a pseudo-terminal and a
local OpenAI-compatible stub. It makes no external model calls and uses an
isolated agent directory and workspace. It checks all supported question
types, checkbox bounds, multiline/Unicode values, waiting before model
continuation, explicit empty/skipped answers, cancellation, session isolation,
restart recovery and retry after a lost acknowledgement. It requires loopback
network access for the stub server.

For a manual smoke test, install from this checkout, start Pi, and run
`/edsl-ask path/to/brief.ep`. Complete the survey, inspect the saved receipt,
then repeat with a pause and resume. To exercise an actual model, ask Pi to
administer the saved Survey with `ep ask` and summarize the resulting receipt.

## OpenCode terminal lifecycle

The OpenCode package has separate server and TUI entry points. Install both
with `opencode plugin file:///absolute/path/to/edsl/harnesses/opencode`, or use
the EDSL installer to bind them to the installed `ep` executable. The standalone
plugin uses `ep` on PATH; plugin options can specify `ep` and `stateRoot`.
Tested against OpenCode 1.19.6; other plugin API versions need verification.

The server supplies a separate mailbox per session through `shell.env` and
waits in `tool.execute.after` for bash/shell calls. It also checks pending work
before the next model call. The TUI renders native dialogs, maintains private
completed-question drafts and exact submissions, and sends responses through
`ep user-input respond`. A small adapter-owned cue/acknowledgement bridge
connects these processes; neither parses EDSL mailbox files. The server
revalidates the submitted response using the CLI's idempotent retry contract.

Escape, pause, or submission failure interrupts the active model turn before
releasing the waiting hook. `/edsl-respond` can finish the retained request;
send a new message to continue after manual recovery. Text still being edited
and unconfirmed checkbox selections are not saved drafts. A terminal heartbeat
lets the server stop when the terminal disconnects. Use one local terminal per
session; remote attach, browser clients, and headless execution are outside
this adapter's scope. Run `ep ask` alone in its shell invocation and tool batch:
hooks cannot undo other commands that already ran.

The test requires EDSL dependencies, `pexpect`, `pyte`, loopback access, and an
OpenCode 1.19.6 executable:

```bash
python harnesses/tests/opencode_user_input_smoke.py --opencode /path/to/opencode
```

It drives the actual terminal with a local model stub and isolated configuration,
checking rendering, validation, model continuation, pause/restart, cancellation,
and retry after a lost acknowledgement. No external model calls are made.

## Claude Code terminal lifecycle

The Claude adapter generates a plugin with a SessionStart environment hook,
a PostToolUse MCP hook for Bash, and a UserPromptSubmit MCP hook for recovery.
The MCP server reads `ep user-input pending`, translates the frozen question
into a native form, and submits only the client's form response through
`ep user-input respond`. There is no tool argument for model-generated answers.
The CLI remains responsible for object validation and the durable receipt.

Each question has an answer field and a separate Navigation field. Choice
labels and checkbox arrays pass through unchanged. Skipping is explicit;
accepting empty text is distinct from skipping. The final review and cancel
confirmation are also native forms. Dismissing a form returns `continue: false`
from the hook, stopping the active turn while leaving the request pending.
Completed questions and exact unacknowledged submissions survive restart.

Command guards stop dependent tool calls or completion while a request remains
pending. Hook failures are configured to block the turn; this requires Claude
Code 2.1.328 or newer. The tests use 2.1.337. An unavailable MCP server is an
error, never an implicit answer. One terminal per session is supported. As with
the other adapters, `ep ask` must run alone in its tool batch and shell command.

The Python MCP SDK is needed only in the plugin's interpreter, not for the EDSL
CLI. The installer installs `mcp>=1.27,<2` there. To run the tests, additionally
install `pexpect` and `pyte` in the test environment:

```bash
python -m pytest tests/test_claude_user_input_adapter.py tests/test_cli_ask.py -q
python harnesses/tests/claude_user_input_smoke.py --claude /path/to/claude
```

The first suite exercises CLI validation and persisted recovery drafts with
scripted form replies. The terminal test uses actual native forms and a local
Anthropic-compatible stub to check that model calls wait for user submission.
It makes no external model calls and requires loopback access.
