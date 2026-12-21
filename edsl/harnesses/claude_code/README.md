# EDSL user surveys for Claude Code

This experimental local terminal plugin renders saved EDSL Surveys using
Claude Code's native MCP forms. EDSL remains responsible for freezing the
questionnaire, validating responses, and saving the response receipt.

Requires Claude Code 2.1.328 or newer (tested with 2.1.337), an EDSL CLI with
`ep ask` and `ep user-input`, and `mcp>=1.27,<2` in the Python environment that
runs the plugin. The newer Claude version provides fail-closed MCP hooks.

Generate a plugin bound to your installed executable:

```bash
python configure.py --ep /absolute/path/to/ep --target /path/to/generated-plugin
claude --plugin-dir /path/to/generated-plugin
```

Ask Claude to administer an existing Survey, or use
`/edsl-user-input:ask path/to/survey.ep`. Claude invokes `ep ask`; its post-command
hook then collects your answers before another model call. These slash commands
use the model, unlike Pi's direct terminal commands.

Use the native form's arrow keys to move between fields. Right expands a choice
field. Space selects an option; Enter selects and moves to the next field.
Select Accept to submit the current question. The Navigation field provides
explicit skip, cancel, and pause choices. Escape or Decline pauses without
submitting answers. Review and confirm the completed survey before it is saved.

Send another message or use `/edsl-user-input:respond` to reopen a pending form.
Resume the same Claude session after a restart to retain completed questions.
Unsubmitted edits are not saved. Exact submissions are retained until EDSL
acknowledges them, so a lost acknowledgement can be retried without answering
again. Separate session/workspace mailboxes live under
`$XDG_STATE_HOME/edsl/claude-code`, defaulting to `~/.local/state/edsl/claude-code`.

The plugin does not configure model credentials or approve the agent's tools.
It uses only the public EDSL CLI to access the mailbox; its own recovery drafts
are separate. Run `ep ask` alone in a shell invocation and tool batch: a hook
cannot undo commands that already ran alongside it. Use one local terminal per
session. Headless, remote, and browser interfaces have not been verified.
