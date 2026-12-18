"""Rebind explicitly deleted interactions whose response targets were never supplied."""

from copy import deepcopy
from html import escape, unescape
import re

from .questions import display
from .scale_templates import _import_restored, _restore_question, _static


def _supported(raw):
    if not isinstance(raw, dict):
        return False
    common = {
        "QuestionID", "QuestionType", "Selector", "QuestionText", "QuestionText_Unsafe",
        "QuestionDescription", "DataExportTag", "DataVisibility", "Configuration",
        "Choices", "ChoiceOrder", "Validation", "GradingData", "Language",
        "DefaultChoices", "NextChoiceId", "NextAnswerId",
    }
    config = raw.get("Configuration") or {}
    visibility = raw.get("DataVisibility") or {}
    if (not isinstance(raw.get("QuestionID"), str) or not raw["QuestionID"]
            or raw.get("Choices") not in ([], {}) or raw.get("ChoiceOrder") != []
            or not isinstance(config, dict) or not isinstance(visibility, dict) or any(visibility.values())
            or any(raw.get(k) for k in ("Language", "GradingData", "DefaultChoices"))
            or raw.get("Validation") not in (
                {"Settings": {"Type": "None"}}, {"Settings": {"Type": "None", "ForceResponse": "OFF"}}
            )):
        return False
    for text in (raw.get("QuestionText"), raw.get("QuestionText_Unsafe", raw.get("QuestionText"))):
        if (not isinstance(text, str) or not display(text) or not _static(text)
                or re.search(r"<(?!/?(?:div|p|strong|em|b|i|br)\s*/?>)", unescape(text), re.I)):
            return False
    if raw.get("QuestionType") == "HotSpot":
        return (
            raw.get("Selector") == "LikeDislike" and raw.get("Regions") == []
            and not raw.keys() - common - {"Regions", "Visibility", "Answers"}
            and not config.keys() - {"QuestionDescriptionOption"}
            and raw.get("Visibility") in ("AlwaysVisible", "HiddenUntilHover")
            and raw.get("Answers") == {
                "1": {"Display": "Dislike"}, "2": {"Display": "Neutral"}, "3": {"Display": "Like"}
            }
        )
    groups = raw.get("Groups")
    return (
        raw.get("QuestionType") == "PGR" and raw.get("Selector") == "DragAndDrop"
        and raw.get("SubSelector") == "NoColumns"
        and not raw.keys() - common - {"Groups", "NumberOfGroups", "SubSelector"}
        and not config.keys() - {"QuestionDescriptionOption", "Stack", "StackItemsInGroups"}
        and not config.get("Stack") and not config.get("StackItemsInGroups")
        and isinstance(groups, list) and len(groups) >= 2 and len(groups) == raw.get("NumberOfGroups")
        and all(isinstance(g, str) and g and display(g) == g and _static(g) for g in groups)
        and len(set(groups)) == len(groups)
    )


def deleted_interaction_template(raw, element):
    if element.raw == {"Type": "Question", "QuestionID": raw.get("QuestionID")} and _supported(raw):
        return deepcopy(raw)


def restore_group_rank(template, items):
    """Supply an ordered mapping of source item IDs to labels for an empty ranking."""
    if not _supported(template) or template["QuestionType"] != "PGR":
        raise ValueError("Expected an empty deleted group ranking")
    result = _restore_question(template, items, "row")
    if len(result.group_ranks) != 1:
        raise ValueError("Cannot restore this group ranking")
    columns, = result.group_ranks.values()
    if columns.choices != items or columns.groups != template["Groups"]:
        raise ValueError("Restored group or item labels changed")
    return result


def restore_hot_spot(template, *, graphic_id, image, width, height, regions):
    """Supply a raster and region ID -> (label, pixel vertices) in response order."""
    if (not _supported(template) or template["QuestionType"] != "HotSpot"
            or not isinstance(graphic_id, str) or not re.fullmatch(r"IM_[A-Za-z0-9]+", graphic_id)
            or type(width) is not int or type(height) is not int or min(width, height) <= 0
            or not isinstance(regions, dict) or not regions):
        raise ValueError("Expected a deleted empty Hot Spot, graphic ID, dimensions and regions")
    payload = deepcopy(template)
    payload.update(GraphicID=graphic_id, Width=width, Height=height, Choices={})
    labels = []
    for key, region in regions.items():
        if (not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_]+", key)
                or not isinstance(region, (tuple, list)) or len(region) != 2):
            raise ValueError("Provide region IDs with labels and polygon vertices")
        label, vertices = region
        if (not isinstance(label, str) or not label.strip() or not _static(label) or label in labels
                or not isinstance(vertices, (tuple, list)) or len(vertices) < 3
                or not all(isinstance(v, (tuple, list)) and len(v) == 2 for v in vertices)):
            raise ValueError("Each region needs a distinct label and a polygon")
        labels.append(label)
        payload["Choices"][key] = {"Display": escape(label)}
        payload["ChoiceOrder"].append(key)
        payload["Regions"].append({
            "Type": "Polygon", "ChoiceID": key, "Description": escape(label),
            "Shapes": [[{"X": x, "Y": y} for x, y in vertices]],
        })
    result = _import_restored(payload, graphics={graphic_id: image})
    if len(result.hot_spot_settings) != 1 or result.survey.questions[0].question_items != labels:
        raise ValueError("Cannot restore this image or these regions")
    return result
