"""Antigravity uses native MCP choices, checkbox arrays and text fields."""

from pathlib import Path

if __package__:
    from edsl.harnesses.mcp_forms.session import SurveySession
else:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mcp_forms"))
    from session import SurveySession


class Adapter(SurveySession):
    pass
