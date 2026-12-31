"""Recognize a fixed provider widget without forwarding HTML or a frame URL."""

import re

from .prompt_content import styled_prompt
from .questions import display

_FRAME = re.compile(
    r"""<iframe\s+src=(['"])https://(?i:www\.turkprime\.com|app\.cloudresearch\.com)/TakeLaunchedSurvey/DynamicKey\1"""
    r"""\s+width=(['"])100%\2\s+height=(['"])200\3\s*>\s*</iframe>\s*\Z"""
)


def completion_code(raw, name):
    """Read static instructions followed by one provider-managed code."""
    text = raw.get("QuestionText")
    if not isinstance(text, str) or "DynamicKey" not in text:
        return None
    if (raw.get("QuestionType"), raw.get("Selector")) not in {("DB", "TB"), ("MC", "SAVR")}:
        return None
    if (raw.get("SubSelector") not in (None, "TX") or any(raw.get(k) for k in (
            "Choices", "ChoiceOrder", "Answers", "AnswerOrder", "DynamicChoices", "DynamicChoicesData",
            "DynamicAnswers", "ChoiceDisplayLogic", "DefaultChoices", "SkipLogic", "Language",
            "Randomization", "RecodeValues", "Graphics", "GradingData", "QuestionJS", "InPageDisplayLogic",
    ))):
        return None
    check = raw.get("Validation") or {}
    if not isinstance(check, dict) or check.keys() - {"Settings"}:
        return None
    settings = check.get("Settings", {})
    if (not isinstance(settings, dict) or settings.keys() - {"Type", "ForceResponse", "ForceResponseType"}
            or settings.get("Type") not in (None, "None") or settings.get("ForceResponse") not in (None, "OFF")):
        return None
    match = _FRAME.search(text)
    if not match:
        return None
    instructions = text[:match.start()]
    if not display(instructions) or re.search(r"<(?:iframe|object|script|embed|img)\b", instructions, re.I):
        return None
    try:
        nodes, css = styled_prompt(instructions, name, passage=True)
    except ValueError:
        return None
    return display(instructions), nodes, css
