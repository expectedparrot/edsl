# Native EDSL user surveys in Codex

This experimental adapter administers saved EDSL Surveys through Codex's own
terminal question UI. It adds two tools, `ask_user_survey` and
`resume_user_survey`. Ordinary EDSL work continues through `ep` and its skills.
The tool invokes `ep ask`, collects actual human responses through MCP forms,
and saves them using `ep user-input respond`. It accepts no answer arguments.

Requires an EDSL CLI with `ep ask` / `ep user-input`, the optional Python
`mcp>=1.27,<2` dependency, and a form-capable Codex CLI. Tested with
Codex CLI 0.169.0; Desktop, editor, remote, and headless clients are not
covered by this adapter's terminal tests.

From the checkout (using a Python environment with the MCP dependency):

```bash
python edsl/harnesses/codex/launch.py \
  --ep /absolute/path/to/ep \
  --workspace /path/to/project \
  --session customer-interview
```

Inside Codex, ask:

> Use ask_user_survey to administer bakery-demo.ep to me, saving my answers
> to bakery.answers.json. Use the saved survey unchanged.

Approve the survey tool if Codex requests permission. Arrow keys select a
choice; Enter submits the answer and advances directly. Text fields accept
typed or pasted text. There is no per-question confirmation; review the whole
survey once before saving.

Press Escape while answering to open skip, pause, cancel, and back actions.
Escape again pauses. Then ask Codex to call `resume_user_survey` when ready.
Use the same workspace and `--session` value after restarting to recover
completed questions. Unsubmitted edits are not saved. Omit `--session` for a
fresh randomly named survey session; the launcher prints its ID.

Codex 0.169's terminal form renderer does not render array/multi-select fields.
Checkbox questions therefore use native True/False controls, one per option.
All options require an explicit decision when submitting an answer; omitted
fields never silently become False. EDSL validates selection bounds. Single
choice and free-text questions use the corresponding native controls directly.

The launcher registers the server for that invocation, binds its workspace,
and sets a long human-input timeout. It does not change global configuration,
credentials, model selection, or approval policy. Use only one running client
per EDSL session; a process lock prevents concurrent collection. State defaults
to `$XDG_STATE_HOME/edsl/codex`, or `~/.local/state/edsl/codex`.

Unlike Claude's post-command hook, this adapter requires the explicit survey
tool; a bare shell `ep ask` does not open a Codex form. During form collection,
the tool waits for the human. On pause/error it returns an explicit instruction
to stop and await the user, but it does not install a global guard against the
agent running other tools afterward. Resume is explicit. An unavailable form
must not be treated as a completed answer.

The shared engine in `../mcp_forms/forms.py` handles drafts, final review,
validation and exact-submission recovery for Claude and Codex. Host-specific
code handles the native controls and tool/hook envelope. Other hosts should
prefer their own native question controls, using MCP forms only when those
forms reach the host's native UI.

## Verification

```bash
python -m pytest tests/test_codex_user_input_adapter.py tests/test_claude_user_input_adapter.py tests/test_cli_ask.py -q
python harnesses/tests/codex_native_forms.py --ep /absolute/path/to/ep
```

The terminal smoke test also needs `pexpect` and `pyte`. It starts a local
Responses API stub, uses a separate temporary Codex configuration, approves
only its known demo tool call, and types scripted demo answers through the real
Codex UI. It makes no external model calls. It checks choice controls,
checkbox-to-boolean mapping, multiline text, final review, saved receipt, and
continuation after the tool returns. The unit tests cover pause/resume,
cancellation, skipped answers, invalid selections, session isolation and
recovery after a lost acknowledgement. A normal-model interactive session
remains a separate user trial.
