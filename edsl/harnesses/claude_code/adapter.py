"""Claude hook envelope around the shared native-form survey engine."""
import json
if __package__:
    from edsl.harnesses.mcp_forms import forms
else:
    import forms

CLIError = forms.CLIError
state_directory = forms.state_directory
binding_path = forms.binding_path
bound_workspace = forms.bound_workspace
save = forms.save
read = forms.read
run_cli = forms.run_cli
paused = forms.paused
question_schema = forms.question_schema
valid_answer = forms.valid_answer


class Adapter(forms.Adapter):
    def __init__(self, ep, root):
        super().__init__(ep, root, run_cli_func=lambda *a, **kw: run_cli(*a, **kw))

    async def collect(self, session_id, cwd, elicit, event="PostToolUse"):
        return await super().collect(session_id, cwd, elicit, event)

    def format_receipt(self, receipt, warnings, event):
        data = super().format_receipt(receipt, warnings, event)
        return {"hookSpecificOutput": {"hookEventName": event,
                "additionalContext": json.dumps(data, ensure_ascii=False)}}
