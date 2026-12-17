"""Identify a missing two-row slider order in balanced experimental variants."""

from .choices import simple_order
from .parallel_shuffles import infer_parallel_shuffle


def _profile(items):
    """Compare scale, response rules, row IDs and the sequence of follow-ups."""
    if len(items) < 2 or any(q.get(k) for q in items for k in (
        "ChoiceDisplayLogic", "DisplayLogic", "InPageDisplayLogic", "SkipLogic",
        "DefaultChoices", "DynamicChoices", "DynamicChoicesData", "AnswerRandomization",
        "ChoiceRandomization", "QuestionJS", "GradingData", "Language",
    )):
        return
    slider = items[0]
    config = slider.get("Configuration")
    if (slider.get("QuestionType") != "Slider" or slider.get("Selector") != "HSLIDER"
            or not isinstance(config, dict) or not isinstance(slider.get("Choices"), dict)
            or len(slider["Choices"]) != 2
            or "CSSliderMin" not in config or "CSSliderMax" not in config):
        return
    # A shuffled binary decision follows the ratings in every arm.
    if (items[-1].get("Selector") not in ("SAHR", "SAVR")
            or not isinstance(items[-1].get("Choices"), dict) or len(items[-1]["Choices"]) != 2
            or not simple_order(items[-1].get("Randomization"), "All")):
        return
    signature = []
    for i, q in enumerate(items):
        if i and q.get("QuestionType") != "MC":
            return
        order, choices = q.get("ChoiceOrder"), q.get("Choices")
        if (not isinstance(order, list) or not isinstance(choices, dict)
                or sorted(map(str, order)) != sorted(choices)
                or any(not isinstance(c, dict) or set(c) != {"Display"}
                       or not isinstance(c["Display"], str) or not c["Display"].strip()
                       for c in choices.values())):
            return
        signature.append((q.get("Selector"), q.get("SubSelector"), list(map(str, order)),
                          q.get("Validation"), q.get("Labels"), q.get("DataVisibility"),
                          q.get("Randomization") if i else None))
    # Keep each row's own start. It need not match starts in another arm.
    return signature, {k: v for k, v in config.items() if k != "SliderStartPositions"}


def infer_slider_shuffles(source, data, placements, layouts):
    """Allow nested draws while keeping the comparison within one set of variants."""
    return infer_parallel_shuffle(
        source, data, placements, layouts, question_type="Slider", profile=_profile, nested=True
    )
