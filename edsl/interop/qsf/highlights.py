"""Preserve each occurrence in a Qualtrics Highlight passage as one matrix row."""

from ...coop.coop_humanize_schema import TextHighlight
from ...questions import QuestionMatrix
from .prompt_content import styled_prompt
from .questions import display, static_message_text


def _limits(raw, count):
    validation = raw.get("Validation") or {}
    if not isinstance(validation, dict):
        raise ValueError("Invalid Highlight validation")
    settings = validation.get("Settings") or {}
    if not isinstance(settings, dict):
        raise ValueError("Invalid Highlight validation settings")
    mode = settings.get("Type", "None")
    if (validation.keys() - {"Settings"} or settings.keys() - {
        "Type", "ForceResponse", "ForceResponseType", "MinChoices", "MaxChoices"
    } or settings.get("ForceResponse") not in (None, "OFF", "ON")
            or settings.get("ForceResponseType") not in (None, "OFF", "ON")
            or mode not in ("None", "MinChoices", "MaxChoices", "ChoiceRange")):
        raise ValueError("Unsupported Highlight validation")
    if (mode in ("MinChoices", "ChoiceRange") and settings.get("MinChoices") in (None, "")
            or mode == "MaxChoices" and settings.get("MaxChoices") in (None, "")):
        raise ValueError("Missing Highlight limit")
    low, high = 0, count
    if mode in ("MinChoices", "ChoiceRange") and settings.get("MinChoices") not in (None, ""):
        low = int(str(settings["MinChoices"]))
    if mode in ("MaxChoices", "ChoiceRange") and settings.get("MaxChoices") not in (None, ""):
        high = int(str(settings["MaxChoices"]))
    if settings.get("ForceResponse") == "ON":
        low = max(1, low)
    if not 0 <= low <= high <= count or high == 0:
        raise ValueError("Inconsistent Highlight count")
    return low, high


def highlight(raw, name, css):
    config = raw.get("Configuration") or {}
    if not isinstance(config, dict) or not isinstance(raw.get("DataVisibility") or {}, dict):
        raise ValueError("Invalid Highlight configuration")
    if (raw.get("Selector") != "Text" or config.keys() - {
        "QuestionDescriptionOption", "CustomTextSize", "AutoStopWords"
    } or config.get("CustomTextSize") or config.get("AutoStopWords")
            or any((raw.get("DataVisibility") or {}).values())
            or any(raw.get(key) for key in (
                "Language", "QuestionJS", "Randomization", "AnswerRandomization", "DynamicChoices",
                "DefaultChoices", "GradingData", "ChoiceDisplayLogic", "ExcludedWords", "RecodeValues",
            ))):
        raise ValueError("Unsupported Highlight settings")
    passage = raw["HighlightText"]
    choices, answers = raw["Choices"], raw["Answers"]
    if (not isinstance(choices, dict) or not isinstance(answers, dict)
            or not isinstance(raw["ChoiceOrder"], list) or not isinstance(raw.get("AnswerOrder", []), list)):
        raise ValueError("Invalid Highlight choices")
    order = list(map(str, raw["ChoiceOrder"]))
    categories = list(map(str, raw.get("AnswerOrder", list(answers))))
    if (not isinstance(passage, str) or not order or not categories
            or len(set(order)) != len(order) or set(order) != choices.keys()
            or len(set(categories)) != len(categories) or set(categories) != answers.keys()
            or (raw.get("WordChoiceIds") and list(map(str, raw["WordChoiceIds"])) != order)):
        raise ValueError("Incomplete Highlight word or category order")

    parts, rows = [], []
    # Qualtrics editor offsets count UTF-16 code units. Verify each slice
    # and preserve separators verbatim, including nonbreaking spaces.
    encoded = passage.encode("utf-16-le")
    cursor = 0
    for cid in order:
        choice = choices[cid]
        start, size = choice["WordIndex"], choice["WordLength"]
        if (set(choice) != {"WordIndex", "WordLength", "Word", "Display"}
                or type(start) is not int or type(size) is not int
                or start < cursor or size <= 0 or 2 * (start + size) > len(encoded)):
            raise ValueError("Invalid Highlight word boundaries")
        gap = encoded[2 * cursor:2 * start].decode("utf-16-le")
        cursor = start + size
        word = encoded[2 * start:2 * cursor].decode("utf-16-le")
        if gap.strip() or word != choice["Word"]:
            raise ValueError("Highlight words do not match the passage")
        if gap:
            parts.append(gap)
        rows.append(choice["Display"])
        parts.append({"row": rows[-1], "text": word})
    tail = encoded[2 * cursor:].decode("utf-16-le")
    if tail.strip():
        raise ValueError("Incomplete Highlight passage")
    if tail:
        parts.append(tail)

    colors = {}
    neutral = "Unmarked"
    for key in categories:
        entry = answers[key]
        option = entry["Display"]
        if (set(entry) != {"Display", "BGColor", "TextColor"} or option in colors
                or option == neutral or display(option) != option):
            raise ValueError("Invalid Highlight category")
        colors[option] = {"background": entry["BGColor"], "foreground": entry["TextColor"]}
    if any(token in s for s in [passage, *rows, *colors] for token in ("${", "{{", "{%", "{#")):
        raise ValueError("Dynamic Highlight text requires review")
    low, high = _limits(raw, len(rows))
    prompt = raw["QuestionText"]
    if any(token in prompt for token in ("${", "{{", "{%", "{#")):
        raise ValueError("Dynamic Highlight instructions require review")
    styles, nodes = {}, None
    caption = static_message_text(raw, display(prompt), name, styles)
    if caption is None:
        nodes, styles[name] = styled_prompt(prompt, name, graphic=True)
        caption = display(prompt)
    spec = TextHighlight(parts=parts, colors=colors, prompt_content=nodes)
    item = QuestionMatrix(
        question_name=name, question_text=caption,
        question_items=rows, question_options=[*colors, neutral],
        neutral_option=neutral, min_non_neutral=low, max_non_neutral=high,
    )
    item.question_presentation = (
        str(item.question_presentation) + "\nPassage: " + passage
        + f"\nRate each span in reading order. Mark {low} to {high} spans. Use {neutral} for the rest."
    )
    css.update(styles)
    return item, {"text_highlight": spec.model_dump(mode="json", exclude_none=True), "optional": low == 0}
