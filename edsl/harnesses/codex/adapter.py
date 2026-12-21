"""Use Codex native controls, with booleans for unsupported checkbox arrays."""

from pathlib import Path

if __package__:
    from edsl.harnesses.mcp_forms import forms
    from edsl.harnesses.mcp_forms.native import native_form
    from edsl.harnesses.mcp_forms.session import SurveySession
else:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mcp_forms"))
    import forms
    from native import native_form
    from session import SurveySession


async def codex_form(elicit, message, schema):
    return await native_form(elicit, message, schema, boolean_checkboxes=True)


class Adapter(SurveySession):
    async def render(self, elicit, message, schema):
        return await codex_form(elicit, message, schema)
