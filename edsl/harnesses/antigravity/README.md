# Antigravity native survey adapter — experimental, not ready for use

The adapter uses native MCP forms and the same EDSL survey/receipt engine as
Codex and Claude. It takes no model-generated answer arguments. Scripted
adapter tests pass, but the real Antigravity terminal round trip is blocked.

## Observed compatibility problem

On macOS arm64, Antigravity CLI **1.5.25** returned `action: cancel` immediately
for our external MCP form requests, without displaying a question. This
happened with both a local Gemini-compatible stub and a signed-in Google
account. We tested a basic choice field, checkbox array, and text field;
foreground tool execution, request association, and copying the incoming
progress token did not make the stdio forms display.

The built-in `ask_question` tool does display native single/multiple-choice
controls. Its multi-select UI was exercised with Space and Enter. Thus native
questions are available, but our external MCP bridge does not yet reach them.
The native tool returns a prose answer string, and the documented PostToolUse
hook does not include structured tool outputs. We have not built a reliable
capture path for that alternative. Do not advertise full adapter support or
ask the model to reconstruct user answers to work around this limitation.

A stateless HTTP experiment also failed: after routing the form to the active
request stream, the client returned cancel, and Python MCP 1.27's stateless
session could not match the separate reply POST to the waiting request. This
experiment does not establish whether other HTTP implementations would work.

## Minimal reproduction

Use Python with `mcp>=1.27,<2` and register
`harnesses/tests/antigravity_elicitation_probe.py` as a workspace MCP server:

```json
{
  "mcpServers": {
    "edsl_probe": {
      "command": "/absolute/path/to/python",
      "args": ["/absolute/path/to/edsl/harnesses/tests/antigravity_elicitation_probe.py"],
      "tools": {"probe": {"eager": true, "background": "off"}},
      "timeoutSeconds": 600
    }
  }
}
```

Save this as `<workspace>/.agents/mcp_config.json`, preserving any existing
servers. In Antigravity, open `/mcp` to refresh discovery, close that panel,
and ask it to call `edsl_probe/probe`. Approve only that test call if prompted.
Expected: a choice question appears and waits for the human. Observed in our
runs: the tool immediately returned cancellation. Repeat with `--copy-progress`
in the server's `args` to test progress-token propagation.

For comparison, ask Antigravity to use its built-in `ask_question` tool for a
bakery question with Bread and Cakes as multiple selections. That UI worked.

## Prototype configuration

Once form delivery is fixed, this command registers the full EDSL adapter:

```bash
python edsl/harnesses/antigravity/configure.py \
  --ep /absolute/path/to/ep --workspace /path/to/project
```

It preserves other workspace servers and refuses to overwrite a conflicting
`edsl_user_input` entry. It does not modify global configuration, credentials,
model selection, or approval policy. One active client per workspace is
supported; a process lock prevents simultaneous collection of the same survey.
Tools are `ask_user_survey(survey_path, output_path)` and
`resume_user_survey()`. Only the CLI reads/writes EDSL requests and receipts.
Completed question drafts and exact submissions survive process restarts.

The intended form flow submits each answer directly, keeps skip/pause/cancel
behind Escape, and presents one final review. This flow is covered by adapter
tests, **not validated in Antigravity's UI**. Native checkbox arrays are passed
through, rather than using Codex's boolean workaround.

Verification:

```bash
python -m pytest tests/test_antigravity_user_input_adapter.py tests/test_codex_user_input_adapter.py tests/test_claude_user_input_adapter.py tests/test_cli_ask.py -q
```

References: [MCP configuration](https://antigravity.google/docs/mcp/),
[hook contracts](https://antigravity.google/docs/hooks/),
[CLI releases](https://github.com/google-antigravity/antigravity-cli/releases).
