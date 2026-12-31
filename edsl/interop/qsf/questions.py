"""Translate Qualtrics question definitions to native EDSL questions."""

import re
from html import unescape
from collections import Counter
from decimal import Decimal
from math import isfinite

from ...questions import (
    QuestionBudget,
    QuestionRank,
    QuestionCheckBox,
    QuestionCheckBoxWithOther,
    QuestionFreeText,
    QuestionMatrix,
    QuestionCheckboxMatrix,
    QuestionMultipleChoice,
    QuestionMultipleChoiceWithOther,
    QuestionNumerical,
    SurveyMessage,
)
from ...utilities.utilities import is_valid_variable_name
from .choices import choice_definitions, flagged
from .rankings import fixed_rank_count, rank_choice_fields


def display(value):
    """Keep media references and paragraph breaks when converting HTML to text."""

    def media(match):
        attrs = dict(
            (k.lower(), unescape(v))
            for k, _, v in re.findall(
                r"""([\w:-]+)\s*=\s*(["'])(.*?)\2""", match[0], re.S
            )
        )
        return " [{}] ".format(
            " ".join(v for v in (attrs.get("alt"), attrs.get("src")) if v)
            or match[0].split()[0].lstrip("<")
        )

    value = re.sub(
        r"<(?:img|iframe|video|audio|source)\b[^>]*>",
        media,
        str(value or ""),
        flags=re.I,
    )
    value = re.sub(r"<(?:br\b[^>]*|/(?:p|div|tr|li|h[1-6]))>", "\n", value, flags=re.I)
    value = re.sub(r"</(?:td|th)>", " | ", value, flags=re.I)
    value = unescape(re.sub(r"</?[a-zA-Z][^>]*>", "", value))
    return "\n".join(
        " ".join(line.split()) for line in value.splitlines() if line.strip()
    )


def make_name(tag, qid, used):
    base = re.sub(r"\W+", "_", str(tag or qid)).strip("_")
    if (
        not is_valid_variable_name(base)
        or base in {"agent", "scenario", "model"}
        or base.endswith(("_comment", "_generated_tokens"))
    ):
        base = re.sub(r"\W+", "_", str(qid).lower())
        if not is_valid_variable_name(base) or base in {"agent", "scenario", "model"}:
            base = "qsf_item"
    name = base
    number = 2
    while name in used:
        name = f"{base}_{number}"
        number += 1
    used.add(name)
    return name


def labels(choices):
    texts = [display(c.text) for c in choices]
    counts = Counter(texts)
    return [
        f"{text} [{c.id}]".strip() if not text or counts[text] > 1 else text
        for c, text in zip(choices, texts)
    ]


def numerical_entry_bounds(raw: dict) -> dict[str, float] | None:
    """Return native bounds only when they cover the entire text-entry rule."""
    if raw.get("QuestionType") != "TE" or raw.get("Selector") != "SL":
        return None
    validation = raw.get("Validation")
    if not isinstance(validation, dict) or set(validation) != {"Settings"}:
        return None
    settings = validation["Settings"]
    supported = {
        "Type",
        "ContentType",
        "ValidNumber",
        "ForceResponse",
        "ForceResponseType",
    }
    if (
        not isinstance(settings, dict)
        or settings.get("Type") != "ContentType"
        or settings.get("ContentType") != "ValidNumber"
        or settings.get("ForceResponse") != "ON"
        or settings.get("ForceResponseType", "ON") != "ON"
        or settings.keys() - supported
    ):
        return None
    limits = settings.get("ValidNumber")
    if not isinstance(limits, dict) or limits.keys() - {"Min", "Max"}:
        return None

    bounds = {}
    for key, parameter in (("Min", "min_value"), ("Max", "max_value")):
        value = limits.get(key, "")
        if value == "":
            continue
        if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", str(value)):
            return None
        # QuestionNumerical compares against float bounds. Do not silently
        # round a source limit to a different decimal at import time.
        literal = Decimal(str(value))
        number = float(literal)
        if not isfinite(number) or Decimal(str(number)) != literal:
            return None
        bounds[parameter] = number
    if len(bounds) == 2 and bounds["min_value"] > bounds["max_value"]:
        return None
    return bounds or None


def convert_item(q, raw, name, notes, *, option_sample_size=None, numeric_bounds=None):
    prompt = display(q.raw_text)
    opts = labels(q.choices)
    qtype = raw.get("QuestionType")
    validation = (
        q.validation.raw if q.validation and isinstance(q.validation.raw, dict) else {}
    )
    if qtype == "CS" and validation.get("Type") == "ChoicesTotal" and opts and prompt:
        total = str(validation.get("ChoiceTotal", ""))
        if (
            total.isdecimal()
            and int(total) > 0
            and validation.get("EnforceRange", "OFF") == "OFF"
        ):
            notes.append(
                "Fixed total retained as an EDSL budget; review any browser input constraints"
            )
            return [
                QuestionBudget(
                    question_name=name,
                    question_text=prompt,
                    question_options=opts,
                    budget_sum=int(total),
                )
            ]
    if qtype == "RO" and raw.get("Selector") in ("DND", "VR") and opts and prompt:
        if raw.get("DynamicChoices") or raw.get("DynamicChoicesData"):
            raise ValueError("Dynamic rank choices require source-specific resolution")
        names = {c.id: label for c, label in zip(q.choices, opts)}
        fields = rank_choice_fields(q.id, raw, names, validation)
        if (
            fields
            and validation.get("Type") in (None, "None", "CustomValidation")
            and raw.get("Selector") == "DND"
        ):
            count = len(opts)
            notes.append(
                "Draft uses a full ranking. Verify required rank count and optional submission against source responses."
            )
        else:
            count = fixed_rank_count(validation, len(opts))
        return [
            QuestionRank(
                question_name=name,
                question_text=prompt,
                question_options=opts,
                num_selections=count,
                choice_fields=fields,
                use_code=True,
            )
        ]
    if q.type == "descriptive":
        if not prompt:
            notes.append("Display item omitted because it has no static text")
            return []
        return [SurveyMessage(question_name=name, question_text=prompt)]
    if q.type == "slider" or raw.get("Selector") == "FORM":
        sliders = q.type == "slider"
        result = []
        for c in q.choices:
            text = "\n".join(x for x in (prompt, display(c.text)) if x)
            key = name if len(q.choices) == 1 else f"{name}_{c.id}"
            if sliders:
                config = raw["Configuration"]
                result.append(
                    QuestionNumerical(
                        question_name=key,
                        question_text=text,
                        min_value=float(config["CSSliderMin"]),
                        max_value=float(config["CSSliderMax"]),
                    )
                )
            else:
                result.append(QuestionFreeText(question_name=key, question_text=text))
        return result
    if raw.get("QuestionType") == "Matrix" and raw.get("Selector") == "TE":
        result = []
        for row, row_label in zip(q.choices, opts):
            for col, col_label in zip(q.scale, labels(q.scale)):
                text = "\n".join(v for v in (prompt, row_label, col_label) if v)
                result.append(
                    QuestionFreeText(
                        question_name=f"{name}_{row.id}_{col.id}", question_text=text
                    )
                )
        if not result:
            raise ValueError(f"No text-entry cells in source matrix {q.id}")
        notes.append(
            "Text-entry matrix expanded into one free-text question per source cell"
        )
        return result
    if q.type == "matrix_multi" and raw.get("Selector") == "Likert":
        notes.append(
            "Review missing or partially answered matrix rows against source validation"
        )
        return [
            QuestionCheckboxMatrix(
                question_name=name,
                question_text=prompt or "Select applicable options.",
                question_items=opts,
                question_options=labels(q.scale),
            )
        ]
    if q.type == "matrix_single" or (
        raw.get("QuestionType") == "Matrix" and raw.get("Selector") == "Bipolar"
    ):
        if raw.get("Selector") == "Bipolar":
            notes.append(
                "Bipolar endpoints retained in row text; verify scale presentation"
            )
        choices = labels(q.scale)
        if not prompt and len(opts) == 1:
            return [
                QuestionMultipleChoice(
                    question_name=name, question_text=opts[0], question_options=choices
                )
            ]
        force = validation.get("ForceResponse")
        force_type = validation.get("ForceResponseType")
        request = force == "RequestResponse" or force_type == "RequestResponse"
        optional_rows = (
            raw.get("Selector") == "Likert"
            and raw.get("SubSelector") in ("SingleAnswer", "DL")
            and set(raw.get("Validation") or {}) == {"Settings"}
            and (force == "OFF" or (request and force in ("ON", "RequestResponse")))
            and validation.get("Type") in (None, "None")
            and force_type in (None, "ON", "OFF", "RequestResponse")
            and not (set(validation) - {"ForceResponse", "ForceResponseType", "Type"})
        )
        if optional_rows:
            notes.append(
                "The source lets respondents leave rows blank, but the imported matrix "
                "requires every row. For human surveys, set optional in the humanize schema"
            )
        if request and optional_rows:
            notes.append(
                "Review the Qualtrics request-response reminder before using a human runner."
            )
        if raw.get("SubSelector") == "DL":
            notes.append("Dropdown matrix rendered as a single-choice grid")
        if not optional_rows:
            notes.append(
                "Review missing or partially answered matrix rows against source validation"
            )
        return [
            QuestionMatrix(
                question_name=name,
                question_text=prompt or "Rate each item.",
                question_items=opts,
                question_options=choices,
            )
        ]
    if q.type in ("single_choice", "multi_choice"):
        if not prompt:
            prompt = (
                "Select an option."
                if q.type == "single_choice"
                else "Select all that apply."
            )
            notes.append("Source has no separate question stem")
        cls = QuestionMultipleChoice if q.type == "single_choice" else QuestionCheckBox
        values = choice_definitions(raw)
        entry = [
            i
            for i, c in enumerate(q.choices)
            if flagged(values.get(c.id, {}).get("TextEntry"))
        ]
        for i in entry:
            cid = q.choices[i].id
            choice = values[cid]
            checks = []
            if flagged(choice.get("TextEntryForceResponse")):
                checks.append("TextEntryForceResponse")
            rule = choice.get("TextEntryValidation")
            if rule not in (None, "", "None"):
                checks.append(f"TextEntryValidation={rule!r}")
            if checks:
                notes.append(
                    f"Choice {cid} ({opts[i]}): write-in checks require review "
                    f"({', '.join(checks)})"
                )
        if len(entry) > 1:
            notes.append("Additional write-in choice fields require review")
        kwargs = (
            {"option_sample_size": option_sample_size} if option_sample_size else {}
        )
        if q.type == "multi_choice":
            exclusive = [
                choice.id
                for choice in q.choices
                if flagged(values.get(choice.id, {}).get("ExclusiveAnswer"))
            ]
            if exclusive:
                notes.append(
                    "Choices that must be selected alone are imported as ordinary "
                    f"choices. Source IDs: {', '.join(exclusive)}. For human surveys, "
                    "set exclusive_options in the humanize schema"
                )
        if entry:
            cls = (
                QuestionMultipleChoiceWithOther
                if q.type == "single_choice"
                else QuestionCheckBoxWithOther
            )
            other = opts[entry[0]]
            kwargs["other_option_text"] = other
            if q.type == "multi_choice" and len(opts) > 1:
                opts = [label for label in opts if label != other]
        return [
            cls(
                question_name=name,
                question_text=prompt,
                question_options=opts,
                **kwargs,
            )
        ]
    if q.type == "text" and numeric_bounds is not None:
        return [
            QuestionNumerical(
                question_name=name,
                question_text=prompt or "Enter a number.",
                **numeric_bounds,
            )
        ]
    if q.type == "text":
        return [
            QuestionFreeText(
                question_name=name, question_text=prompt or "Enter your response."
            )
        ]
    if raw["QuestionType"] in ("Timing", "Meta", "Captcha"):
        notes.append("Qualtrics " + raw["QuestionType"] + " behavior omitted")
        return []
    raise ValueError(f"Unsupported active item {q.id}: {raw['QuestionType']}")
