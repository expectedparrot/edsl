"""Keep explicitly deleted, empty response banks separate from live messages."""

from copy import deepcopy
from html import unescape
import re

from .questions import _static_message_settings, display, form_metadata
from .scale_templates import _restore_question, _static


def _supported(raw):
    if (
        not isinstance(raw, dict) or not isinstance(raw.get("QuestionID"), str)
        or not raw["QuestionID"] or raw.get("Choices") not in ([], {})
        or raw.get("ChoiceOrder") != [] or raw.get("DisplayLogic")
        or not isinstance(raw.get("QuestionText"), str) or not display(raw["QuestionText"])
    ):
        return False
    dropdown = raw.get("QuestionType") == "MC" and raw.get("Selector") == "DL"
    if dropdown:
        # A new drop-down can retain one empty editor group. Keep that
        # metadata in the template and reject any actual group membership.
        clean = dict(raw)
        if raw.get("SubSelector"):
            return False
        if "ChoiceGroups" in raw or "ChoiceGroupOrder" in raw:
            groups = clean.pop("ChoiceGroups", None)
            order = clean.pop("ChoiceGroupOrder", None)
            if (not isinstance(groups, dict) or len(groups) != 1 or order != list(groups)
                    or groups[order[0]] != {"ChoiceGroupOrder": None, "GroupLabel": "Group", "Options": []}):
                return False
    elif raw.get("QuestionType") == "TE" and raw.get("Selector") == "FORM" and not raw.get("SubSelector"):
        clean = form_metadata(raw)
        if not clean:
            return False
        config = clean["Configuration"]
        for key in ("InputWidth", "InputHeight"):
            size = config.pop(key, 1)
            if type(size) is not int or size <= 0:
                return False
    elif (raw.get("QuestionType") == "MC" and raw.get("Selector") == "SAVR"
          and raw.get("SubSelector") == "TX"):
        clean = dict(raw)
    else:
        return False
    validation = raw.get("Validation")
    if not isinstance(validation, dict) or not isinstance(validation.get("Settings"), dict):
        return False
    settings = validation["Settings"]
    force = settings.get("ForceResponse")
    if force not in ("ON", "OFF") or (raw["QuestionType"] == "MC" and not dropdown and force != "ON"):
        return False
    # Required inputs can be restored with supplied options. They must never
    # be presented to a respondent as a display-only passage.
    clean["Validation"] = dict(validation, Settings=dict(settings, ForceResponse="OFF"))
    if not _static_message_settings(clean):
        return False
    for key in ("QuestionText", "QuestionText_Safe", "QuestionText_Unsafe"):
        text = raw.get(key, "")
        if not isinstance(text, str) or not _static(text):
            return False
        tags = re.findall(r"<\s*/?\s*([^\s/>]+)", unescape(text))
        if any(t.lower() not in ("b", "br", "div", "em", "font", "i", "p", "span", "strong", "u") for t in tags):
            return False
        if re.search(r"\bon\w+\s*=|url\s*\(", unescape(text), re.I):
            return False
    return True


def deleted_input_template(raw, element):
    if element.raw == {"Type": "Question", "QuestionID": raw.get("QuestionID")} and _supported(raw):
        return deepcopy(raw)


def restore_input_rows(template, rows):
    """Create a separate multiple-choice question or form with supplied labels."""
    if not _supported(template):
        raise ValueError("Expected a deleted empty form, drop-down or required single-choice question")
    result = _restore_question(template, rows, "row")
    items = result.survey.questions
    if template["QuestionType"] == "MC":
        if (len(items) != 1 or items[0].question_type != "multiple_choice"
                or items[0].question_options != list(rows.values())):
            raise ValueError("Cannot restore these options")
    elif len(items) != len(rows) or any(
        q.question_type != "free_text" or not q.question_text.endswith("\n" + label)
        for q, label in zip(items, rows.values())
    ):
        raise ValueError("Cannot restore these form fields")
    if template["Validation"]["Settings"]["ForceResponse"] == "OFF":
        result.response_reminders.update({q.question_name: False for q in items})
    return result
