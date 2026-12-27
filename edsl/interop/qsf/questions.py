"""Translate Qualtrics question definitions to native EDSL questions."""

import json
import re
from decimal import Decimal, InvalidOperation
from html import unescape
from collections import Counter

from ...questions import (
    QuestionBudget,
    QuestionRank,
    QuestionCheckBox,
    QuestionCheckBoxWithOther,
    QuestionFreeText,
    QuestionDrawing,
    QuestionFileUpload,
    QuestionMatrix,
    QuestionLinearScale,
    QuestionCheckboxMatrix,
    QuestionMultipleChoice,
    QuestionMultipleChoiceWithOther,
    QuestionNumerical,
    SurveyMessage,
)
from ...utilities.utilities import is_valid_variable_name
from .prompt_content import styled_field_passage, styled_prompt
from .static_messages import (
    empty_formatting,
    markdown_passage,
    render_styled_passage,
    styled_passage,
    supported_markup,
)
from .choices import simple_order, shuffles_budget, choice_definitions, flagged, matrix_row_layout, matrix_reversal, single_response_matrix
from .rankings import fixed_rank_count, rank_choice_fields, shuffles_all_choices


def ordered_matrix_items(q, raw, labels):
    """Resolve both kinds of Likert grid by source ID before shuffling rows."""
    layout = matrix_row_layout(q, raw)
    if layout is None:
        return labels, False, []
    ordered, fixed = layout
    by_id = dict(zip((choice.id for choice in q.choices), labels))
    shuffle = len(ordered) - len(fixed) > 1
    pins = [by_id[cid] for cid in ordered if cid in fixed] if shuffle else []
    return [by_id[cid] for cid in ordered], shuffle, pins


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


def transcription_prompt(raw):
    """Retire V1 image-entry instructions, keeping surrounding survey text for review."""
    html = raw.get("QuestionText")
    config = raw.get("Configuration") or {}
    if (
        not isinstance(html, str) or not isinstance(config, dict)
        or config.keys() - {"QuestionDescriptionOption"}
        or any(raw.get(k) for k in (
            "QuestionJS", "Choices", "Answers", "DefaultChoices", "DynamicChoices",
            "Graphics", "GradingData", "Language", "InPageDisplayLogic", "SkipLogic",
        ))
        or any(raw.get(k, html) != html for k in ("QuestionText_Safe", "QuestionText_Unsafe"))
        or re.search(r"<(?!/?(?:span|p|div|br|strong|b|i|em|u)\b)|\bon\w+\s*=", html, re.I)
    ):
        return None
    text = display(html)
    if re.search(r"<|\$\{|\{\{|\{%", text):
        return None
    # A V1 prompt may include unrelated study instructions. Replace only
    # the transcription request and its optional parenthesized help.
    token = r"(?:letters?|digits?|characters?|numbers?|words?|text|code)"
    instruction = re.compile(
        rf"\b(?:enter|type|transcribe)\s+(?:in\s+)?(?:the\s+)?{token}"
        rf"(?:\s*(?:/|and|or)\s*{token})*"
        r"(?=[^.!?\n]{0,80}\b(?:see|shown|displayed|image|picture|box|above|below)\b)"
        r"(?:\s+(?:that\s+)?(?:you see|shown|displayed))?"
        r"(?:\s+(?:in|on|from)\s+(?:the\s+)?(?:image|picture|box))?"
        r"(?:\s+(?:above|below))?(?=[.!?\n]|$)", re.I,
    )
    # A retry hint from the old widget would be misleading for Turnstile.
    help_text = re.compile(
        r"\((?:note:\s*)?(?:[^().!?]{1,80}\bseparated by (?:a )?spaces?\.\s*)?"
        r"(?:please )?(?:refresh|reload)\b[^().!?]{0,80}\b"
        r"(?:illegible|unreadable|read|see)\b[^().!?]{0,40}[.!]?\)\.?", re.I,
    )
    text, count = instruction.subn(
        lambda m: ("Complete" if m[0][0].isupper() else "complete") + " the verification",
        help_text.sub("", text).strip(),
    )
    if count != 1 or re.search(r"\b(?:refresh|reload|illegible|unreadable)\b", text, re.I):
        return None
    return text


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


def checkbox_column_limits(q, raw):
    """Translate conjunctions of exact column counts bounded from above."""
    from .logic import boolean_expression

    if (q.type != "matrix_multi" or raw.get("Selector") != "Likert"
            or raw.get("SubSelector") != "MultipleAnswer"
            or not q.validation or q.validation.type != "CustomValidation"
            or q.validation.force_response or not q.choices or not q.scale
            or any(raw.get(k) for k in ("AnswerDisplayLogic", "DynamicAnswers", "DynamicChoices",
                                        "ChoiceDisplayLogic", "ChoiceGroups", "AnswerRandomization"))):
        return None
    settings = q.validation.raw
    custom = settings.get("CustomValidation")
    if (not isinstance(custom, dict) or custom.keys() - {"Logic", "Message"}
            # Qualtrics can retain inactive choice counts when the selected
            # validator is CustomValidation. Only its logic tree is active.
            or settings.keys() - {"Type", "ForceResponse", "ForceResponseType", "CustomValidation",
                                  "MinChoices", "MaxChoices"}
            or any(not re.fullmatch("[0-9]+", str(settings[k]))
                   for k in ("MinChoices", "MaxChoices") if k in settings)
            or settings.get("ForceResponse") not in ("OFF", None)
            or settings.get("ForceResponseType") not in ("ON", "OFF", "RequestResponse", None)):
        return None
    columns = dict(zip((c.id for c in q.scale), labels(q.scale)))
    answers = raw.get("Answers")
    if (len(set(columns.values())) != len(q.scale) or not isinstance(answers, dict)
            or set(answers) != set(columns)
            or any(not isinstance(v, dict) or v.get("DisplayLogic") for v in answers.values())
            or any(not col or re.search(r"[{}]", col) for col in columns.values())):
        return None

    def count(test):
        locator = test.get("ChoiceLocator")
        match = re.fullmatch(r"q://([^/]+)/SelectedAnswerCount/([0-9]+)", str(locator))
        threshold = str(test.get("RightOperand"))
        op = test.get("Operator")
        if (not match or match[1] != q.id or match[2] not in columns
                or test.get("LeftOperand", locator) != locator
                or test.get("Type") != "Expression" or test.get("LogicType") != "Question"
                or test.get("QuestionID") != q.id or test.get("QuestionIDFromLocator", q.id) != q.id
                or test.get("QuestionIsInLoop") not in (None, "no")
                or not re.fullmatch("[0-9]{1,6}", threshold)
                or op not in ("LessThan", "LessThanOrEqual")):
            return None
        maximum = int(threshold) - (op == "LessThan")
        if 0 <= maximum <= len(q.choices):
            return {columns[match[2]]: maximum}
        return None

    def combine(operator, parts):
        if operator != "and" or not all(parts):
            return None
        caps = {}
        for part in parts:
            for key, value in part.items():
                caps[key] = min(caps.get(key, value), value)
        return caps

    return boolean_expression(custom.get("Logic"), count, combine)


def has_numeric_validation(raw, validation):
    return (
        raw.get("QuestionType") == "TE"
        and raw.get("Selector") == "SL"
        and isinstance(validation, dict)
        and validation.get("Type") == "ContentType"
        and validation.get("ContentType") == "ValidNumber"
    )


def source_number(value):
    """Read a finite literal without rounding a source threshold or bound."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError("expected a literal numeric value")
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("expected a literal numeric value") from exc
    if not number.is_finite() or number.adjusted() > 308:
        raise ValueError("unsupported numeric magnitude")
    if number == number.to_integral_value():
        return int(number)
    result = float(number)
    if Decimal(str(result)) != number:
        raise ValueError("numeric literal would lose precision")
    return result


def nps_scale(q, raw, name, prompt, opts, notes):
    scores = list(range(11))
    if not prompt or opts != [str(score) for score in scores]:
        raise ValueError("NPS question needs a stem and ordered scores 0 through 10")
    if any(
        raw.get(key)
        for key in (
            "DynamicChoices",
            "DynamicChoicesData",
            "Randomization",
            "ChoiceDisplayLogic",
            "QuestionJS",
            "ColumnLabelOrder",
        )
    ) or any(
        flagged(choice.get("TextEntry")) or choice.get("DisplayLogic")
        for choice in choice_definitions(raw).values()
    ):
        raise ValueError("Customized NPS choices require review")
    if any(
        (c.id if c.recode is None else c.recode) != str(score)
        for c, score in zip(q.choices, scores)
    ):
        raise ValueError("NPS score recodes differ from the displayed scale")
    captions = raw.get("ColumnLabels") or []
    if not isinstance(captions, list) or not all(isinstance(c, dict) for c in captions):
        raise ValueError("Unrecognized NPS scale captions")
    captions = [display(c.get("Display")) for c in captions]
    if any(
        token in caption for caption in captions for token in ("{{", "{%", "{#", "${")
    ):
        raise ValueError("Dynamic NPS scale captions require review")
    anchors = {}
    if len(captions) == 1 and captions[0]:
        prompt += "\n" + captions[0]
        notes.append("Single source scale caption appears with the prompt")
    elif any(captions):
        positions = {2: (0, 10), 3: (0, 5, 10)}.get(len(captions))
        if not positions or not all(captions) or len(set(captions)) != len(captions):
            raise ValueError("Unrecognized NPS scale caption positions")
        anchors = dict(zip(positions, captions))
    notes.append(
        "Numeric score retained. The Qualtrics NPS group is a derived export field"
    )
    return QuestionLinearScale(
        question_name=name,
        question_text=prompt,
        question_options=scores,
        option_labels=anchors,
    )


def form_metadata(raw):
    """Remove only explicitly disabled free-response search settings."""
    config = raw.get("Configuration", {})
    if not isinstance(config, dict) or raw.get("SearchSource") not in (
        None, {}, {"AllowFreeResponse": "false"}
    ):
        return None
    if config.get("AllowFreeResponse", "false") != "false":
        return None
    clean = dict(raw, Configuration={k: v for k, v in config.items() if k != "AllowFreeResponse"})
    clean.pop("SearchSource", None)
    return clean


def is_static_form_message(raw):
    """An optional FORM can contain a passage after all rows were removed."""
    if (
        raw.get("Selector") != "FORM" or raw.get("SubSelector")
        or raw.get("Choices") not in ([], {}) or raw.get("ChoiceOrder") != []
        or raw.get("SearchSource") != {"AllowFreeResponse": "false"}
    ):
        return False
    clean = form_metadata(raw)
    return bool(
        clean and _static_message_content(clean, allow_styled=True)
        and (clean.get("Validation") or {}).get("Settings", {}).get("ForceResponse") == "OFF"
    )


def unreferenced_question(source, qid):
    # Allow only the declaration and bare block placements. An answer pipe,
    # score, condition or other dependency may require the full choice bank.
    for e in source["SurveyElements"]:
        if e.get("Element") == "SQ" and e.get("PrimaryAttribute") == qid:
            rest = {k: v for k, v in e["Payload"].items() if k != "QuestionID"}
        elif e.get("Element") == "BL":
            blocks = e["Payload"]
            rest = []
            for block in blocks.values() if isinstance(blocks, dict) else blocks:
                rest.append({k: v for k, v in block.items() if k != "BlockElements"})
                rest.extend(entry for entry in block.get("BlockElements", [])
                            if entry != {"Type": "Question", "QuestionID": qid})
        else:
            rest = e
        if qid in json.dumps(rest):
            return False
    return True


def navigation_messages(source, questions, placements, duplicates):
    """Recognize repeated standalone instructions with an optional, identical copy."""
    if not source:
        return {}
    candidates = {}
    occurrences = Counter()
    optional = {}
    for qid, raw in questions.items():
        if (
            raw.get("QuestionType") != "MC" or raw.get("Selector") not in ("SAVR", "SAHR")
            or raw.get("SubSelector") not in ("TX", None)
            or raw.get("Choices") not in ([], {}) or raw.get("ChoiceOrder") != []
            or raw.get("DisplayLogic") or placements[qid] != 1 or qid in duplicates
        ):
            continue
        validation = raw.get("Validation")
        settings = validation.get("Settings") if isinstance(validation, dict) else None
        if (
            not isinstance(settings, dict) or set(validation) != {"Settings"}
            or settings.get("ForceResponse") not in ("ON", "OFF")
            or settings.get("Type") != "None"
        ):
            continue
        text = raw.get("QuestionText")
        if not isinstance(text, str) or raw.get("QuestionText_Safe", text) != text:
            continue
        words = " ".join(display(text).split())
        if not re.search(
            r"\b(?:press|click|tap) (?:next|>>|»|→) to (?:continue|proceed|advance)[.!]?$",
            words, re.I,
        ):
            continue
        # The previous choice IDs can survive in editor metadata. Keep them
        # for inspection, but never use them to create response slots.
        recodes = raw.get("RecodeValues", {})
        names = raw.get("VariableNaming", {})
        if (
            not isinstance(recodes, dict) or not isinstance(names, dict)
            or names.keys() - recodes.keys()
            or any(not isinstance(k, str) or not k.isdecimal() or not isinstance(v, str) for k, v in recodes.items())
        ):
            continue
        clean = {k: v for k, v in raw.items() if k not in ("RecodeValues", "VariableNaming")}
        clean["Validation"] = {"Settings": dict(settings, ForceResponse="OFF")}
        if not _static_message_settings(clean):
            continue
        try:
            styled_prompt(text, "", passage=True)
            if "QuestionText_Unsafe" in raw:
                draft = raw["QuestionText_Unsafe"]
                if not isinstance(draft, str):
                    continue
                styled_prompt(draft, "")
        except ValueError:
            continue
        if not unreferenced_question(source, qid):
            continue
        required = settings["ForceResponse"] == "ON"
        if not required:
            optional.setdefault(words, qid)
        occurrences[words] += 1
        candidates[qid] = words, required, recodes
    return {
        qid: dict(optional_source=optional[words], force_response=required, unused_recodes=recodes)
        for qid, (words, required, recodes) in candidates.items()
        if words in optional and occurrences[words] > 1 and (required or recodes)
    }


def is_static_choice_message(raw):
    """Recognize a text passage authored as an optional MC with zero response slots."""
    if (
        raw.get("Selector") not in ("SAVR", "SAHR", "MAVR", "MAHR", "MACOL", "SACOL")
        or raw.get("SubSelector") not in (None, "TX")
        or raw.get("Choices", {}) not in ([], {})
    ):
        return False
    # A former text box can leave only its dimensions in the editor.
    config = raw.get("Configuration")
    if isinstance(config, dict) and all(
        type(config[key]) is int and config[key] > 0
        for key in ("InputWidth", "InputHeight") if key in config
    ):
        raw = dict(raw, Configuration={
            key: value for key, value in config.items() if key not in ("InputWidth", "InputHeight")
        })
    return _static_message_content(raw, allow_styled=True)


_PASSAGE_PIPE = re.compile(
    r"\$\{(?:e://Field/([a-zA-Z_][a-zA-Z_0-9]*)|q://QID[0-9]+/(?:ChoiceTextEntryValue|ChoiceGroup/SelectedChoicesForAnswer/[0-9]+))\}"
)


def bound_choice_passage(raw, bound, name, *, archived):
    """Keep compiled slots out of the Markdown parser and out of HTML attributes."""
    source = raw.get("QuestionText")
    if (
        not isinstance(source, str) or "${" not in source
        or "QsfPassageSlot" in unescape(source)
        or re.search(r"<[^>]*\$\{", source)
    ):
        return None
    pipes = list(_PASSAGE_PIPE.finditer(source))
    if not pipes:
        return None
    # The archive has no visit history. Its field columns must be supplied
    # by the caller, like the external labels on archived slider rows.
    if archived:
        if any(not match[1] for match in pipes):
            return None
        bound = _PASSAGE_PIPE.sub(
            lambda match: "{{ scenario[" + repr(match[1]) + "] | verbatim }}", source
        )
    slots = [match[0] for match in re.finditer(r"\{\{[^{}]*\}\}", bound)]
    if len(slots) != len(pipes):
        return None
    values = iter(slots)
    if _PASSAGE_PIPE.sub(lambda _: next(values), source) != bound:
        return None
    # Accept only whole field lookups and previously compiled, literal
    # answer pipes. Never turn an unresolved pipe into an empty label.
    for match, slot in zip(pipes, slots):
        if match[1]:
            field = "scenario[" + repr(match[1]) + "]"
            if slot not in ("{{ " + field + " }}", "{{ " + field + " | verbatim }}"):
                return None
        elif not slot.endswith(" | verbatim }}"):
            return None
    numbers = iter(range(len(slots)))
    masked = _PASSAGE_PIPE.sub(lambda _: f"QsfPassageSlot{next(numbers)}Z", source)
    styled = styled_field_passage(masked, name)
    if not is_static_choice_message(dict(raw, QuestionText="passage" if styled else masked)):
        return None
    # A single uniform underline policy for all bold spans can be scoped
    # to this one message. Mixed runs would require richer presentation.
    underline = "<u>" in masked
    if underline:
        runs = r"<u><strong>([^<>]+)</strong></u>|<strong><u>([^<>]+)</u></strong>"
        if re.search(r"</?(?:u|strong|b)>", re.sub(runs, "", masked), re.I):
            return None
        masked = re.sub(runs, lambda m: "<strong>" + (m[1] or m[2]) + "</strong>", masked)
    if re.fullmatch(r"(?:\s*<p>(?:(?!</?p>).)*</p>)+\s*", masked, re.S):
        masked = re.sub(r"</p>\s*<p>", "<br><br>", masked.strip()[3:-4])
    # Plain editor divs start new lines. Keep explicit breaks inside them.
    if "<div>" in masked:
        prefix, *lines = masked.split("<div>")
        if "</div>" in prefix or any(
            line.count("</div>") != 1 or not line.rstrip().endswith("</div>") for line in lines
        ):
            return None
        masked = "<br>".join([prefix.rstrip(), *(line.rstrip()[:-6] for line in lines)])
    markdown, css = styled or (markdown_passage(masked), None)
    if not markdown:
        return None
    for i, slot in enumerate(slots):
        token = f"QsfPassageSlot{i}Z"
        if markdown.count(token) != 1:
            return None
        markdown = markdown.replace(token, slot)
    return markdown, underline, sorted({m[1] for m in pipes if m[1]}), css


def _static_message_settings(raw):
    # Unknown nonempty settings can supply choices or behavior outside the stem.
    metadata = {
        "QuestionID",
        "Choices",
        "QuestionText",
        "QuestionDescription",
        "QuestionType",
        "DataExportTag",
        "Selector",
        "SubSelector",
        "Validation",
        "Configuration",
        "NextChoiceId",
        "NextAnswerId",
        "DataVisibility",
        "DisplayLogic",
        "QuestionText_Safe",
        "QuestionText_Unsafe",
    }
    if any(value for key, value in raw.items() if key not in metadata):
        return False
    validation = raw.get("Validation") or {}
    if not isinstance(validation, dict) or validation.keys() - {"Settings"}:
        return False
    settings = validation.get("Settings", {})
    if (
        not isinstance(settings, dict)
        or settings.keys() - {"Type", "ForceResponse", "ForceResponseType"}
        or settings.get("Type") not in (None, "None")
        or settings.get("ForceResponse") not in (None, "OFF")
        or settings.get("ForceResponseType") not in (None, "OFF", "ON")
    ):
        return False
    visibility = raw.get("DataVisibility") or {}
    config = raw.get("Configuration") or {}
    if (
        not isinstance(visibility, dict)
        or visibility.keys() - {"Private", "Hidden"}
        or any(visibility.values())
        or not isinstance(config, dict)
        or config.keys() - {"QuestionDescriptionOption", "LabelPosition", "NumColumns"}
    ):
        return False
    return True


def _static_message_content(raw, *, allow_styled=False):
    if not _static_message_settings(raw):
        return False
    for key in ("QuestionText", "QuestionText_Unsafe", "QuestionText_Safe"):
        text = raw.get(key, "")
        if not supported_markup(text):
            if not allow_styled or not isinstance(text, str):
                return False
            try:
                styled_prompt(text, "")
            except ValueError:
                return False
        # QuestionText is the authored prompt. Legacy exports can also retain a
        # passive copy of an earlier revision. A spacer still needs every
        # representation to be empty before it can be classified as blank.
        if (
            raw.get("QuestionType") == "DB"
            and text
            and display(text) != display(raw.get("QuestionText"))
        ):
            return False
    return True


def static_message_text(raw, plain, name, css):
    text = raw.get("QuestionText") or ""
    if not plain:
        if "<" not in text and not unescape(text).strip():
            return unescape(text) or "\u00a0"
        if re.fullmatch(r"<hr\s*/?>", text.strip(), re.I):
            return "---"
    elif not re.search(
        r"<[a-zA-Z!/]", re.sub(r"</?(?:p|div|br)\s*/?>", "", text, flags=re.I)
    ):
        return plain
    elif (markdown := markdown_passage(text)) is not None:
        return markdown
    lines = styled_passage(text)
    if lines is None:
        return None
    markdown, rules = render_styled_passage(name, lines)
    if css is not None:
        css[name] = rules
    return markdown


def archived_player(raw):
    """Preserve a standalone archived YouTube reference without executing source HTML."""
    from html.parser import HTMLParser

    text = raw.get("QuestionText")
    if (
        not isinstance(text, str) or raw.get("QuestionType") != "MC"
        or raw.get("Choices") not in ([], {}) or raw.get("ChoiceOrder") != []
        or not re.fullmatch(r"\s*<iframe\s+[^<>]+>\s*</iframe>\s*", text, re.I)
        or not is_static_choice_message(dict(raw, QuestionText="video"))
    ):
        return None

    class Player(HTMLParser):
        source = None

        def handle_starttag(self, tag, attrs):
            options = dict(attrs)
            url = options.pop("src", "")
            if (
                tag == "iframe" and len(attrs) == len(dict(attrs))
                and re.fullmatch(r"https?://(?:www\.)?youtube\.com/embed/[\w-]{11}(?:\?rel=[01])?", url or "", re.ASCII)
                and options.pop("allowfullscreen", None) in (None, "", "true")
                and options.pop("frameborder", "0") == "0"
                and all(k in ("width", "height") and re.fullmatch(r"[1-9][0-9]*", v or "") for k, v in options.items())
            ):
                self.source = url

    player = Player()
    player.feed(text)
    player.close()
    return player.source


def choice_spacer(raw):
    """An explicit blank with zero response slots still occupies a place on its page."""
    text = raw.get("QuestionText")
    config = raw.get("Configuration", {})
    if (
        raw.get("QuestionType") != "MC" or raw.get("Choices") not in ([], {})
        or raw.get("ChoiceOrder") != [] or raw.get("DisplayLogic")
        or raw.get("Randomization") not in (None, "All", "None", {})
        or not isinstance(text, str) or "\u00a0" not in unescape(text) or unescape(text).strip()
        or any(raw.get(key, text) != text for key in ("QuestionText_Safe", "QuestionText_Unsafe"))
        or not isinstance(config, dict) or config.get("TextPosition", "inline") != "inline"
    ):
        return None
    # An empty list has exactly one order. Neither the placement of text
    # beside choices nor the legacy full shuffle can affect this spacer.
    clean = {k: v for k, v in config.items() if k != "TextPosition"}
    if is_static_choice_message(dict(raw, Randomization=None, Configuration=clean)):
        return unescape(text)


def static_spacer(raw, name, css, *, archived):
    """Keep an explicit space as a page member without inventing missing text."""
    if (
        raw.get("QuestionType") != "DB" or raw.get("Selector") not in ("TB", "PTB")
        or raw.get("Choices") or raw.get("DisplayLogic") or raw.get("SubSelector")
    ):
        return None
    text = raw.get("QuestionText")
    if not isinstance(text, str) or display(text) or not _static_message_settings(raw):
        return None
    # A second copy may contain a passage or a graphic even when the
    # primary text is blank. Never silently choose between those versions.
    for key in ("QuestionText_Unsafe", "QuestionText_Safe"):
        copy = raw.get(key, "")
        if copy != text and not empty_formatting(copy):
            return None
    # Only explicit nonbreaking spaces qualify on a live page. An empty
    # string alone is insufficient evidence for a timed wait.
    if not archived:
        decoded = unescape(text)
        return decoded if "\u00a0" in decoded and not decoded.strip() else None
    if supported_markup(text):
        return static_message_text(raw, "", name, css)
    return "\u00a0" if empty_formatting(text) else None


def _numeric_budget_labels(labels, total):
    """Recognize a saved 0..total axis on text boxes without inferring a step."""
    return (
        isinstance(labels, dict) and len(labels) == total + 1
        and all(labels.get(str(i + 1)) == {"Display": str(i)} for i in range(len(labels)))
    )


def text_box_config(raw):
    """A CS text box has no slider handle. Leave active defaults and snaps for review."""
    config = raw.get("Configuration") or {}
    if not isinstance(config, dict) or raw.get("SubSelector") != "TX":
        return config
    positions = config.get("SliderStartPositions")
    if positions is not None and (
        not isinstance(positions, dict) or any(not 0 <= source_number(v) <= 1 for v in positions.values())
    ):
        raise ValueError("Invalid editor thumb positions")
    return {k: v for k, v in config.items() if k != "SliderStartPositions"}


def budget_slider_positions(raw, total):
    """Map authored thumb fractions to displayed whole units without balancing them."""
    from decimal import Decimal, ROUND_HALF_UP

    config = raw.get("Configuration")
    entries = raw.get("Choices")
    if (
        raw.get("QuestionType") != "CS" or raw.get("Selector") != "HSLIDER"
        or raw.get("SubSelector") is not None or not isinstance(config, dict)
        or config.keys() - {"QuestionDescriptionOption", "CSSliderMin", "CSSliderMax",
                            "GridLines", "NumDecimals", "ShowValue", "CustomStart", "SliderStartPositions"}
        or type(config.get("CustomStart")) is not bool or config.get("ShowValue") is not True
        or str(config.get("NumDecimals")) != "0" or config.get("CSSliderMin") != 0
        or config.get("CSSliderMax") != total or not 0 < total <= 2**53 - 1
        or not isinstance(entries, dict) or not entries or not isinstance(raw.get("ChoiceOrder"), list)
        or sorted(map(str, raw["ChoiceOrder"])) != sorted(entries)
        or any(raw.get(k) for k in ("DefaultChoices", "Randomization", "ChoiceDisplayLogic",
                                      "DynamicChoices", "ChoiceRandomization", "Labels"))
    ):
        return None
    starts = config.get("SliderStartPositions")
    if not config["CustomStart"]:
        return dict.fromkeys(entries, 0) if starts is None else None
    if not isinstance(starts, dict) or starts.keys() != entries.keys():
        return None
    positions = {}
    for key, fraction in starts.items():
        if type(fraction) not in (int, float) or not 0 <= fraction <= 1:
            return None
        amount = Decimal(str(fraction)) * total
        positions[key] = int(amount.to_integral_value(rounding=ROUND_HALF_UP))
    return positions


def bounded_budget_prompt(raw, validation, total, prompt, *, row_inputs=False):
    """Check the input mode and units independently of the per-entry range."""
    config = text_box_config(raw)
    visibility = raw.get("DataVisibility") or {}
    slider = row_inputs and raw.get("Selector") == "HSLIDER" and raw.get("SubSelector") is None
    if slider and isinstance(config, dict):
        config = config.copy()
        if (
            config.pop("ShowValue", None) is not True
            or config.pop("CustomStart", None) is not False
            or source_number(config.get("CSSliderMin")) != 0
            or source_number(config.get("CSSliderMax")) < total
        ):
            raise ValueError("Constant-sum slider bounds or defaults require review")
    if (
        not slider and (
            raw.get("Selector") not in {"VR", "HR", "VRTL", "HRTL"}
            or raw.get("SubSelector") != "TX"
        )
        or not isinstance(config, dict)
        or set(config) - {"QuestionDescriptionOption", "CSSliderMin", "CSSliderMax", "TextPosition",
                          "GridLines", "NumDecimals"}
        or str(config.get("NumDecimals", 0)) != "0"
        or not str(config.get("GridLines", 0)).isdigit()
        or config.get("TextPosition") not in (None, "inline")
        or (raw.get("Labels") and not _numeric_budget_labels(raw["Labels"], total))
        or (raw.get("Randomization") and not (
            simple_order(raw["Randomization"], "None") or shuffles_budget(raw)
        ))
        or set(validation)
        - {"EnforceRange", "Type", "ForceResponse", "ForceResponseType", "ChoiceTotal",
           "CustomValidation"}
        or validation.get("ForceResponse", "OFF") not in ("ON", "OFF")
        or validation.get("ForceResponseType", "ON") not in ("ON", "OFF")
        or any(
            raw.get(k)
            for k in (
                "DefaultChoices",
                "QuestionJS",
                "DynamicChoices",
                "DynamicChoicesData",
                "Language",
                "ChoiceDisplayLogic",
                "GradingData",
            )
        )
        or not isinstance(visibility, dict)
        or any(visibility.values())
        or any(
            not isinstance(c, dict)
            or c.get("DisplayLogic")
            or (not row_inputs and flagged(c.get("TextEntry")))
            for c in choice_definitions(raw).values()
        )
    ):
        raise ValueError("Constant-sum inputs or per-entry limits require review")
    symbol = raw.get("ClarifyingSymbol")
    if raw.get("ClarifyingSymbolType") == "Before" and symbol == "$":
        return prompt + "\nEnter each amount in dollars."
    if raw.get("ClarifyingSymbolType") in ("Before", "After") and symbol == "%":
        return prompt + "\nEnter each amount as a percentage."
    if raw.get("ClarifyingSymbolType") not in (None, "None") or symbol:
        raise ValueError("Constant-sum unit requires translation")
    return prompt


def profile_selections(qid, custom, rows, columns):
    """Require a conjunction which fixes every cell in the original axes."""
    logic = custom.get("Logic") if isinstance(custom, dict) else None
    group = logic.get("0") if isinstance(logic, dict) else None
    remaining = {
        f"q://{qid}/SelectableChoice/{row}/{column}": ("row_" + row, "column_" + column)
        for row in rows for column in columns
    }
    if (not isinstance(group, dict) or set(logic) != {"0", "Type"}
            or logic["Type"] != "BooleanExpression" or group.get("Type") != "If"
            or set(group) != {"Type", *(str(i) for i in range(len(remaining)))}
            or custom.keys() - {"Logic", "Message"}
            or not isinstance(custom.get("Message", {}), dict)):
        raise ValueError("Expected a complete Profile answer check")
    answer = {"row_" + row: [] for row in rows}
    for i in range(len(remaining)):
        test = group[str(i)]
        if (not isinstance(test, dict)
                or test.keys() - {"QuestionID", "QuestionIDFromLocator", "QuestionIsInLoop",
                                  "ChoiceLocator", "LeftOperand", "Description", "Conjuction",
                                  "Type", "LogicType", "Operator"}
                or test.get("Conjuction") != ("And" if i else None)
                or test.get("LogicType") != "Question" or test.get("Type") != "Expression"
                or test.get("QuestionIsInLoop", "no") != "no"
                or test.get("QuestionID") != qid or test.get("QuestionIDFromLocator") != qid
                or test.get("Operator") not in ("Selected", "NotSelected")
                or not isinstance(test.get("LeftOperand"), str)
                or test["LeftOperand"] != test.get("ChoiceLocator")
                or test["LeftOperand"] not in remaining):
            raise ValueError("Expected a test of each Profile cell exactly once")
        row, key = remaining.pop(test["LeftOperand"])
        if test["Operator"] == "Selected":
            answer[row].append(key)
    if not any(answer.values()):
        raise ValueError("Expected at least one selected Profile cell")
    return answer


def profile_checkboxes(compiler, q, raw, name):
    """Preserve the two source axes even when many cells share one picture."""
    from .picture_options import _Label, bind_picture

    rows = [r.id for r in q.choices]
    columns = [c.id for c in q.scale]
    answers = raw.get("Answers")
    choices = raw.get("Choices")
    validation = q.validation.raw if q.validation else {}
    policy = raw.get("Randomization") or {}
    if (raw.get("SubSelector") != "MultipleAnswer"
            or not rows or not columns or any(not re.fullmatch(r"[0-9]+", k) for k in rows + columns)
            or not isinstance(answers, dict) or answers.keys() != set(rows)
            or not isinstance(choices, dict) or choices.keys() != set(rows)
            or [str(k) for k in raw["ChoiceOrder"]] != rows
            or [str(k) for k in raw["AnswerOrder"]] != columns
            or str(raw.get("AnswerColumns", len(columns))) != str(len(columns))
            or len(set(rows)) != len(rows) or len(set(columns)) != len(columns)):
        raise ValueError("Expected a rectangular multiple-answer Profile matrix")
    exact = None
    if isinstance(validation, dict) and validation.get("Type") == "CustomValidation":
        exact = profile_selections(q.id, validation.get("CustomValidation"), rows, columns)
        validation = {k: v for k, v in validation.items() if k not in ("Type", "CustomValidation")}
    if (not isinstance(validation, dict)
            or validation.keys() - {"ForceResponse", "ForceResponseType", "Type"}
            or validation.get("Type") not in (None, "None")
            or validation.get("ForceResponse") not in (None, "OFF", "ON")
            or validation.get("ForceResponseType") not in (None, "ON")
            or any(raw.get(k) for k in ("DefaultChoices", "DynamicChoices", "DynamicChoicesData",
                   "DynamicAnswers", "DynamicAnswersData", "ChoiceDisplayLogic", "AnswerDisplayLogic"))
            or (raw.get("AnswerRandomization") and raw["AnswerRandomization"] != {"TotalRandSubset": ""}
                and not any(simple_order(raw["AnswerRandomization"], k) for k in ("All", "None")))
            or (policy not in ({}, {"TotalRandSubset": ""}) and (
                not any(simple_order(policy, k) for k in ("All", "None")) or matrix_row_layout(q, raw) is None
            ))):
        raise ValueError("Unsupported Profile validation, defaults or order")

    fields = compiler.graphic_fields.copy()
    used = compiler.scenario_field_names | compiler.names

    def bind(key, file):
        return bind_picture(key, file, fields, used)

    content = {}
    headings = {}
    for key in rows:
        choice = choices[key]
        cells = answers[key]
        if (not isinstance(choice, dict) or choice.keys() != {"Display"}
                or not isinstance(choice["Display"], str)
                or re.search(r"<|\$\{|\{[{%#]", choice["Display"])
                or not isinstance(cells, dict) or cells.keys() != set(columns)):
            raise ValueError("Expected static Profile rows with every column present")
        row = "row_" + key
        headings[row] = display(choice["Display"])
        content[row] = {}
        for column in columns:
            cell = cells[column]
            if (not isinstance(cell, dict) or cell.keys() != {"Display"}
                    or not isinstance(cell["Display"], str)):
                raise ValueError("Expected a static Profile cell")
            label = _Label(bind, compiler.graphics)
            label.feed(cell["Display"].strip())
            label.close()
            if label.styles or not any(isinstance(p, dict) or p.strip() for p in label.parts):
                raise ValueError("Expected literal text or a picture in each Profile cell")
            content[row]["column_" + column] = label.parts
    items, shuffle, pins = ordered_matrix_items(q, raw, list(headings))
    options = ["column_" + key for key in columns]
    item = QuestionCheckboxMatrix(
        question_name=name, question_text=display(q.raw_text) or "\u00a0",
        question_items=items, question_options=options, item_labels=headings,
        column_labels=dict.fromkeys(options, ""), cell_content=content, exact_selections=exact,
        min_selections=int(validation.get("ForceResponse") == "ON"),
        randomize_items=shuffle, items_to_pin=pins,
    )
    compiler.graphic_fields.update(fields)
    compiler.scenario_field_names.update(used)
    compiler.names.update(field for field, _ in fields.values())
    return item


def piped_bipolar_cells(q, raw, answers):
    """Split before unescaping the colon in a submitted text locator."""
    from .piping import pipe_text

    if (len(q.scale) < 2 or not q.choices or not single_response_matrix(q, raw)
            or any(raw.get(k) for k in ("AnswerRandomization", "DefaultChoices", "DynamicAnswers",
                                        "DynamicChoices", "ColumnLabels", "ChoiceDisplayLogic"))):
        return None
    locator = re.compile(r"\$\{q\\://(QID\w+)/ChoiceTextEntryValue\}")
    cells = {}
    for choice in q.choices:
        source = choice.text
        if not isinstance(source, str) or re.search(r"[<>]|\{\{|\{%|\{#|\$e\{", source):
            return None
        matches = locator.findall(source)
        if not matches or source.count("${") != len(matches) or not all(
            isinstance(answers.get((qid, "ChoiceTextEntryValue", None)), str) for qid in matches
        ):
            return None
        pair = re.split(r"(?<!\\):", source)
        if len(pair) != 2:
            return None
        ends = []
        for part in pair:
            decoded = display(part).replace(r"\:", ":")
            if not locator.search(part) or not locator.sub("", part).strip() or re.search(r"\{\{|\{%|\{#", decoded):
                return None
            label = pipe_text(decoded, answers, prompt=True)
            if "${" in label or "| verbatim }}" not in label:
                return None
            ends.append(label)
        cells["row_" + choice.id] = [ends[0], *([""] * (len(q.scale) - 2)), ends[1]]
    return cells


def bipolar_cells(q, raw, row_names, width):
    """Bind the two row endpoints to their original scale positions."""
    if (width < 2 or raw.get("AnswerRandomization") or raw.get("DynamicAnswers")
            or raw.get("DynamicChoices") or not single_response_matrix(q, raw)):
        return None
    headers = raw.get("ColumnLabels") or []
    if not isinstance(headers, list) or not all(isinstance(h, dict) for h in headers):
        return None
    anchors = [display(h.get("Display")) for h in headers if h.get("IsLabelDefault") is False]
    if any(re.search(r"[{}<>]", label) for label in anchors):
        return None
    cells, titles = {}, {}
    for choice, key in zip(q.choices, row_names, strict=True):
        text = str(choice.text or "")
        if re.search(r"(?i)<(?:img|iframe|script|video|audio)\b|\$\{|\{[{%#]", text):
            return None
        # The editor escapes colons in CSS and in literal text. Strip markup
        # before looking for the unescaped separator between the two captions.
        pair = re.split(r"(?<!\\):", display(text))
        if len(pair) != 2:
            return None
        if (pair[0].strip() and not pair[1].strip()
                and len(anchors) == 2 and all(anchors) and width > 2):
            titles[key] = pair[0].strip()
            pair = anchors
        if not all(part.strip() for part in pair):
            return None
        left, right = (part.strip().replace(r"\:", ":") for part in pair)
        cells[key] = [left, *([""] * (width - 2)), right]
    if not cells or (titles and len(titles) != len(cells)):
        return None
    heading = anchors[0] if len(anchors) == 1 and anchors[0].strip("_ ") else None
    return cells, titles or None, heading


def profile_cells(q, raw, row_names):
    """Profile matrices store a separate option label under each row ID."""
    answers = raw.get("Answers")
    columns = [c.id for c in q.scale]
    if not isinstance(answers, dict) or set(answers) != {c.id for c in q.choices}:
        raise ValueError("Profile answer rows do not match the matrix statements")
    cells = {}
    for row, name in zip(q.choices, row_names, strict=True):
        values = answers[row.id]
        if not isinstance(values, dict) or set(values) != set(columns):
            raise ValueError("Profile row does not match the answer columns")
        texts = []
        for column in columns:
            cell = values[column]
            value = cell.get("Display") if isinstance(cell, dict) else None
            if not isinstance(value, str) or re.search(
                r"(?i)<(?:img|script|iframe|video|audio)\b|\$\{|\{[{%#]", value
            ):
                raise ValueError("Profile cell requires static text")
            texts.append(display(value))
        cells[name] = texts
    return cells


def _blank_slider_text(value):
    # The editor commonly wraps an intentional nonbreaking space in a
    # paragraph or font-size span. Do not infer a label for missing content.
    return isinstance(value, str) and bool(value) and bool(re.fullmatch(
        r'(?:\s|<br\s*/?>|</?p>|</?span>|<span style="font-size: ?[0-9]+px;?">)+',
        unescape(value), re.I,
    ))


def budget_summary_table(text):
    """Preserve blank cells and the text after a rectangular allocation summary."""
    table = re.fullmatch(r"(.*?)<table[^>]*>(.*?)</table>(.*)", text, re.I | re.S)
    if not table or re.search(r"<table|rowspan|colspan|<th\b", table[2], re.I):
        return None
    body = re.sub(r"</?tbody>", "", table[2], flags=re.I)
    parts = re.split(r"<tr>(.*?)</tr>", body, flags=re.I | re.S)
    if len(parts) < 5 or any(t.strip() for t in parts[::2]):
        return None
    rows = []
    for part in parts[1::2]:
        pieces = re.split(r"<td(?:\s[^>]*)?>(.*?)</td>", part, flags=re.I | re.S)
        cells = [display(t) for t in pieces[1::2]]
        if (
            len(cells) < 2 or any(t.strip() for t in pieces[::2])
            or (rows and len(cells) != len(rows[0]))
            or any(re.search(r"[|\n]", re.sub(r"{{.*?}}", "", c)) for c in cells)
        ):
            return None
        rows.append(cells)
    rows.insert(1, ["---"] * len(rows[0]))
    grid = "\n".join("| " + " | ".join(row) + " |" for row in rows)
    return "\n\n".join(filter(None, (display(table[1]), grid, display(table[3]))))


def convert_item(
    q, raw, name, notes, *, option_sample_size=None, archived=False, message_css=None, message_prompts=None,
    stable_matrix_rows=False, choice_labels=None, row_conditions=None, option_content=None, item_content=None,
    column_bank=None, budget_inputs=False, form_bounds=None, option_groups=None, bipolar_labels=None,
):
    prompt = display(q.raw_text)
    opts = labels(q.choices)
    qtype = raw.get("QuestionType")
    if qtype == "MC" and "| budget_amount(" in q.raw_text and "<table" in q.raw_text:
        prompt = budget_summary_table(q.raw_text) or prompt
    validation = (
        q.validation.raw if q.validation and isinstance(q.validation.raw, dict) else {}
    )
    if not opts and not q.scale and (spacer := choice_spacer(raw)):
        return [SurveyMessage(question_name=name, question_text=spacer)]
    if qtype == "MC" and raw.get("Selector") == "NPS":
        return [nps_scale(q, raw, name, prompt, opts, notes)]
    if not opts and prompt and (
        (qtype == "MC" and is_static_choice_message(raw))
        or (qtype == "TE" and not archived and is_static_form_message(raw))
    ):
        stem = "form with no fields" if qtype == "TE" else "multiple-choice stem with no choices"
        notes.append(
            f"Optional {stem} retained as a display step. "
            "Configure carry-forward memory so later model prompts include the passage."
        )
        plain = prompt
        prompt = static_message_text(raw, plain, name, message_css)
        # Markdown paragraphs cannot reproduce inline font metrics or adjacent
        # spans with different styles. Keep native text for model interviews.
        if message_prompts is not None and message_css is not None and (
            prompt is None or name in message_css
        ):
            try:
                content, rules = styled_prompt(raw["QuestionText"], name)
            except ValueError:
                pass  # Lists and headings can still use the Markdown layout.
            else:
                message_prompts[name] = content
                message_css[name] = rules
                if prompt is None:
                    prompt = plain
        if prompt is None:
            return []
        return [SurveyMessage(question_name=name, question_text=prompt)]
    if qtype == "Draw":
        config = raw.get("Configuration", {})
        settings = raw.get("Validation", {})
        rules = settings.get("Settings", {}) if isinstance(settings, dict) else None
        if not (
            prompt and raw.get("Selector") == "Signature"
            and not raw.get("SubSelector")
            and isinstance(config, dict)
            and not config.keys() - {"QuestionDescriptionOption", "BoxSize", "ShowBackgroundText"}
            and config.get("BoxSize", "Medium") in ("Small", "Medium", "Large")
            and type(config.get("ShowBackgroundText", False)) is bool
            and isinstance(rules, dict) and not settings.keys() - {"Settings"}
            and not rules.keys() - {"Type", "ForceResponse", "ForceResponseType"}
            and rules.get("Type") in (None, "None")
            and all(rules.get(k) in (None, "ON", "OFF") for k in ("ForceResponse", "ForceResponseType"))
            and not any(raw.get(k) for k in ("QuestionJS", "DefaultChoices", "Choices", "Answers"))
            and not re.search(r"<(?:script|img|canvas|iframe)\b", q.raw_text, re.I)
        ):
            raise ValueError("Custom drawing settings require review")
        return [QuestionDrawing(question_name=name, question_text=prompt)]
    if qtype == "FileUpload":
        # Only the plain upload has the standard one-file contract. Recording,
        # and custom validation need their own controls.
        config = raw.get("Configuration", {})
        settings = raw.get("Validation", {})
        if not (
            prompt
            and raw.get("Selector") == "FileUpload"
            and isinstance(config, dict)
            and not config.keys()
            - {
                "QuestionDescriptionOption",
                "AudioOnly",
                "VideoUpload",
                "MinSeconds",
                "MaxSeconds",
            }
            and all(config.get(k, False) is False for k in ("AudioOnly", "VideoUpload"))
            and all(str(config.get(k, 0)) == "0" for k in ("MinSeconds", "MaxSeconds"))
            and isinstance(settings, dict)
            and not settings.keys() - {"Settings"}
            and isinstance(settings.get("Settings", {}), dict)
            and not validation.keys() - {"Type", "ForceResponse", "ForceResponseType"}
            and validation.get("Type") in (None, "None")
            and all(
                validation.get(k) in (None, "ON", "OFF", "RequestResponse")
                for k in ("ForceResponse", "ForceResponseType")
            )
            and not raw.get("QuestionJS")
            and not re.search(r"<script\b", q.raw_text, re.I)
        ):
            raise ValueError("Custom file upload configuration requires review")
        return [QuestionFileUpload(question_name=name, question_text=prompt)]
    if qtype == "Captcha":
        return [
            SurveyMessage(
                question_name=name,
                question_text=(
                    prompt
                    if prompt and prompt != "Click to write the question text"
                    else "Please verify to continue."
                ),
            )
        ]
    if qtype == "CS" and validation.get("Type") == "ChoicesTotal" and opts:
        total = str(validation.get("ChoiceTotal", ""))
        enforce_range = validation.get("EnforceRange", "OFF")
        # Legacy horizontal sliders may serialize a disabled range switch as null.
        if (enforce_range is None and total.isdecimal() and len(total) <= 16
                and budget_slider_positions(raw, int(total)) is not None):
            enforce_range = "OFF"
        if total.isdecimal() and int(total) > 0 and enforce_range in ("OFF", "ON"):
            if not prompt:
                if (enforce_range != "ON" or not _blank_slider_text(q.raw_text)
                        or not all(display(c.text) for c in q.choices)):
                    raise ValueError("Constant-sum question needs a prompt or complete row labels")
                prompt = f"Allocate a total of {int(total)} across these items."
                notes.append("Unlabelled total uses its required sum as the allocation instruction")
            if enforce_range == "ON" or (choice_labels and raw.get("ClarifyingSymbol") == "$") or any(
                isinstance(c, dict) and flagged(c.get("TextEntry"))
                for c in choice_definitions(raw).values()
            ):
                prompt = bounded_budget_prompt(
                    raw, validation, int(total), prompt, row_inputs=budget_inputs
                )
            bounds = {}
            if enforce_range == "ON" and raw.get("SubSelector") == "TX":
                config = text_box_config(raw)
                low = source_number(config.get("CSSliderMin"))
                high = source_number(config.get("CSSliderMax"))
                if (type(low) is not int or type(high) is not int
                        or not 0 <= low <= high <= 2**53 - 1
                        or not len(opts) * low <= int(total) <= len(opts) * high):
                    raise ValueError("Invalid or infeasible per-entry budget range")
                if low > 0 or high < int(total):
                    bounds = dict(min_value=low, max_value=high)
            if validation.get("CustomValidation"):
                notes.append(
                    "ChoicesTotal is the active validation. Review the inactive "
                    "CustomValidation saved alongside the required sum."
                )
            notes.append(
                "Fixed total retained as an EDSL budget; review any browser input constraints"
            )
            return [
                QuestionBudget(
                    question_name=name,
                    question_text=prompt,
                    question_options=list(choice_labels) if choice_labels else opts,
                    option_labels=choice_labels,
                    budget_sum=int(total),
                    **bounds,
                )
            ]
    if (
        qtype == "RO" and raw.get("Selector") == "RB"
        and raw.get("SubSelector") == "TX" and validation.get("Type") == "None"
    ):
        # The position is a column value, so an unanswered row must not
        # compress the remaining ranks into a shorter ordered list.
        ids = [c.id for c in q.choices]
        definitions = raw.get("Choices")
        if (
            not prompt or len(opts) < 2
            or not isinstance(definitions, dict)
            or not isinstance(raw.get("ChoiceOrder"), list)
            or ids != list(map(str, raw["ChoiceOrder"]))
            or len(ids) != len(definitions) or set(ids) != set(definitions)
            or any(not re.fullmatch(r"[1-9][0-9]*", key) for key in ids)
            or any(
                not isinstance(row, dict) or row.keys() != {"Display"}
                or not isinstance(row["Display"], str) or not display(row["Display"])
                or re.search(r"<(?:img|audio|video|iframe|script)\b", row["Display"], re.I)
                or any(token in row["Display"] for token in ("${", "$e{", "{{", "{%"))
                for row in definitions.values()
            )
            or set(validation) - {"Type", "ForceResponse", "ForceResponseType"}
            or validation.get("ForceResponse") not in (None, "ON", "OFF")
            or any(raw.get(k) for k in (
                "Answers", "AnswerOrder", "ChoiceDisplayLogic", "ChoiceGroups", "DefaultChoices",
                "DynamicChoices", "DynamicChoicesData", "ChoiceDataExportTags", "CarryForwardChoices",
                "AnswerRandomization", "ChoiceRandomization", "RecodeValues", "QuestionJS",
            ))
            or (raw.get("Randomization") and not shuffles_all_choices(raw))
        ):
            raise ValueError("Customized radio ranking needs review")
        rows = ["row_" + key for key in ids]
        return [QuestionMatrix(
            question_name=name, question_text=prompt, question_items=rows,
            item_labels=dict(zip(rows, opts)), question_options=[str(i + 1) for i in range(len(ids))],
            allow_partial=not q.validation.force_response,
            unique_columns=True, randomize_items=shuffles_all_choices(raw),
        )]
    select_box = (
        qtype == "RO" and raw.get("Selector") == "SB"
        and raw.get("SubSelector") in (None, "") and validation.get("Type") == "None"
        and validation.get("ForceResponse") in (None, "OFF")
        and not any(raw.get(k) for k in (
            "ChoiceRandomization", "AnswerRandomization", "AnswerOrder", "RecodeValues",
            "CarryForwardChoices", "DynamicAnswersData",
        ))
        and isinstance(raw.get("ChoiceOrder"), list) and len(q.choices) >= 2
        and list(map(str, raw["ChoiceOrder"])) == [c.id for c in q.choices]
        and all(
            isinstance(c, dict) and set(c) == {"Display"}
            and isinstance(c["Display"], str) and display(c["Display"])
            and not re.search(r"<(?:img|audio|video|iframe|script)\b|\$\{|\{\{", c["Display"], re.I)
            for c in choice_definitions(raw).values()
        )
    )
    rank_all = (
        qtype == "RO"
        and validation.get("Type") == "Consecutive"
        and raw.get("Selector") in ("VR", "HR", "RB", "SB")
    )
    if (
        qtype == "RO"
        and (rank_all or select_box or raw.get("Selector") in ("DND", "VR"))
        and opts
        and prompt
    ):
        if raw.get("DynamicChoices") or raw.get("DynamicChoicesData"):
            raise ValueError("Dynamic rank choices require source-specific resolution")
        names = {c.id: label for c, label in zip(q.choices, opts)}
        fields = rank_choice_fields(q.id, raw, names, validation)
        drag_order = select_box or (
            raw.get("Selector") == "DND"
            and validation.get("Type") in (None, "None", "Consecutive")
            and not fields
        )
        if rank_all or drag_order:
            if (
                fields
                or set(validation) - {"Type", "ForceResponse", "ForceResponseType"}
                or any(
                    raw.get(key)
                    for key in (
                        "ChoiceDisplayLogic",
                        "DynamicAnswers",
                        "Answers",
                        "DefaultChoices",
                        "QuestionJS",
                        "ChoiceGroups",
                        "ChoiceDataExportTags",
                    )
                )
                or (
                    drag_order
                    and (
                        len(names) != len(opts)
                        or set(names) != set(choice_definitions(raw))
                        or validation.get("ForceResponse")
                        not in (None, "OFF", "ON", "RequestResponse")
                    )
                )
                or (raw.get("Randomization") and not shuffles_all_choices(raw))
                or any(c.get("DisplayLogic") for c in choice_definitions(raw).values())
            ):
                raise ValueError("Customized full-ranking domain requires review")
            count = len(opts)
            if validation.get("ForceResponse") != "ON":
                notes.append(
                    "Rank all choices if answered. An unanswered source ranking exports blank cells."
                )
        elif (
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
        if row_conditions:
            # Resolve the count only after the matrix is submitted. Use the
            # authored row order even when the matrix shuffled its rows.
            parts = [
                f"{label!r} if {row_conditions[c.id]} else none"
                for c, label in zip(q.choices, opts, strict=True)
            ]
            opts = "{{ [" + ", ".join(parts) + "] | reject('none') | list }}"
            count = None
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
            text = static_spacer(raw, name, message_css, archived=archived)
            if text is not None:
                return [SurveyMessage(question_name=name, question_text=text)]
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
                if (
                    not text and len(q.choices) == 1
                    and raw.get("Selector") in ("HSLIDER", "HBAR")
                    and _blank_slider_text(q.raw_text) and _blank_slider_text(c.text)
                ):
                    # A standalone scale can follow a separate stimulus. Give
                    # the model and screen readers a label without adding a
                    # new visible instruction to the human survey.
                    text = f"Select a value from {config['CSSliderMin']} to {config['CSSliderMax']}."
                    notes.append("Unlabelled slider uses its range as an accessible prompt")
                result.append(
                    QuestionNumerical(
                        question_name=key,
                        question_text=text,
                        min_value=float(config["CSSliderMin"]),
                        max_value=float(config["CSSliderMax"]),
                    )
                )
            elif form_bounds and c.id in form_bounds:
                result.append(QuestionNumerical(question_name=key, question_text=text, **form_bounds[c.id]))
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
        opts, shuffle_rows, pinned = ordered_matrix_items(q, raw, opts)
        columns = labels(q.scale)
        answers = raw.get("Answers")
        exclusive = [
            label for choice, label in zip(q.scale, columns)
            if isinstance(answers, dict) and isinstance(answers.get(choice.id), dict)
            and flagged(answers[choice.id].get("ExclusiveAnswer"))
        ]
        return [
            QuestionCheckboxMatrix(
                randomize_items=shuffle_rows,
                items_to_pin=pinned,
                question_name=name,
                question_text=prompt or "Select applicable options.",
                question_items=opts,
                item_labels=choice_labels,
                question_options=column_bank[0] if column_bank else columns,
                column_labels=column_bank[1] if column_bank else None,
                column_limits=None if column_bank else checkbox_column_limits(q, raw),
                min_selections=1 if column_bank and q.validation and q.validation.force_response else 0,
                exclusive_options=exclusive,
            )
        ]
    if q.type == "matrix_single" or (
        raw.get("QuestionType") == "Matrix" and raw.get("Selector") == "Bipolar"
    ):
        choices = labels(q.scale)
        cells = profile_cells(q, raw, opts) if raw.get("Selector") == "Profile" else None
        item_labels = None
        if bipolar_labels:
            opts = list(bipolar_labels)
            cells = bipolar_labels
        elif raw.get("Selector") == "Bipolar":
            if not (item_content or row_conditions or stable_matrix_rows):
                pairs = bipolar_cells(q, raw, opts, len(choices))
                if pairs:
                    cells, item_labels, heading = pairs
                    if heading:
                        prompt = "\n\n".join(filter(None, (prompt, heading)))
            if not cells:
                notes.append("Bipolar endpoints retained in row text; verify scale presentation")
        if not item_content and not row_conditions and not prompt and len(opts) == 1 and cells is None and raw.get("SubSelector") not in ("DND", "SACV"):
            return [
                QuestionMultipleChoice(
                    question_name=name, question_text=opts[0], question_options=choices
                )
            ]
        force = validation.get("ForceResponse")
        force_type = validation.get("ForceResponseType")
        request = force == "RequestResponse" or force_type == "RequestResponse"
        allow_partial = (
            single_response_matrix(q, raw)
            and set(raw.get("Validation") or {}) == {"Settings"}
            and (force == "OFF" or (request and force in ("ON", "RequestResponse")))
            and validation.get("Type") in (None, "None")
            and force_type in (None, "ON", "OFF", "RequestResponse")
            and not (set(validation) - {"ForceResponse", "ForceResponseType", "Type"})
        )
        if raw.get("SubSelector") == "DL":
            notes.append("Dropdown matrix rendered as a single-choice grid")
        if not allow_partial:
            notes.append(
                "Review missing or partially answered matrix rows against source validation"
            )
        if item_content:
            opts = list(item_content)
        elif stable_matrix_rows:
            opts = [f"row_{choice.id}" for choice in q.choices]
            item_labels = {key: display(c.text) for key, c in zip(opts, q.choices)}
        reversal = matrix_reversal(q, raw) if not row_conditions else None
        flip_keys = None
        if reversal and len(reversal.reversible) >= 2:
            by_id = dict(zip((choice.id for choice in q.choices), opts))
            opts = [by_id[cid] for cid in reversal.order]
            pinned = [by_id[cid] for cid in reversal.pinned]
            flip_keys = [by_id[cid] for cid in reversal.reversible]
            shuffle_rows = True
        else:
            opts, shuffle_rows, pinned = ordered_matrix_items(q, raw, opts)
        if row_conditions:
            entries = [
                f"{key!r} if {row_conditions[key]} else none" if key in row_conditions else repr(key)
                for key in opts
            ]
            opts = "{{ [" + ", ".join(entries) + "] | reject('none') | list }}"
        return [
            QuestionMatrix(
                question_name=name,
                question_text=prompt or "Rate each item.",
                question_items=opts,
                question_options=choices,
                item_labels=item_labels,
                item_content=item_content,
                cell_labels={row: dict(zip(choices, cells[row], strict=True)) for row in opts} if cells else None,
                allow_partial=allow_partial,
                randomize_items=shuffle_rows,
                items_to_reverse=flip_keys,
                consistent_item_reversal=bool(flip_keys and reversal.consistent),
                items_to_pin=pinned,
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
        # A single required text box needs the same explicit label and
        # validation as several named boxes. A bare label is not a response.
        single_required = (
            q.type == "single_choice" and len(entry) == 1
            and flagged(values[q.choices[entry[0]].id].get("TextEntryForceResponse"))
        )
        named = bool(entry and (option_content or choice_labels)) or (
            (len(entry) > 1 or single_required)
            and all(label and "{{" not in label and "${" not in label for label in opts)
            and not any(label.startswith(opts[i] + ": ") for label in opts for i in entry)
        )
        for i in entry:
            cid = q.choices[i].id
            choice = values[cid]
            checks = []
            if flagged(choice.get("TextEntryForceResponse")) and not (
                named or (q.type == "multi_choice" and len(entry) == 1)
            ):
                checks.append("TextEntryForceResponse")
            rule = choice.get("TextEntryValidation")
            if rule not in (None, "", "None"):
                checks.append(f"TextEntryValidation={rule!r}")
            if checks:
                notes.append(
                    f"Choice {cid} ({opts[i]}): write-in checks require review "
                    f"({', '.join(checks)})"
                )
        if len(entry) > 1 and not named:
            notes.append("Additional write-in choice fields require review")
        kwargs = (
            {"option_sample_size": option_sample_size} if option_sample_size else {}
        )
        if option_groups:
            kwargs["option_groups"] = option_groups
            # The active mode is ChoiceRange. Qualtrics can retain a
            # separate draft predicate from the inactive custom mode.
            if validation.get("Type") == "ChoiceRange":
                validation = {k: v for k, v in validation.items() if k != "CustomValidation"}
        if choice_labels is not None:
            opts = list(choice_labels)
            kwargs["option_labels"] = choice_labels
        if option_content is not None:
            opts = list(option_content)
            kwargs["option_content"] = option_content
        if q.type == "multi_choice":
            kwargs["exclusive_options"] = [
                label
                for choice, label in zip(q.choices, opts)
                if flagged(values.get(choice.id, {}).get("ExclusiveAnswer"))
            ]
        if (
            q.type == "multi_choice" and not entry
            and not kwargs["exclusive_options"]
            and validation.get("ForceResponse") == "ON"
            and validation.get("Type") == "ChoiceRange"
            and validation.get("ForceResponseType") in (None, "ON")
            and not validation.keys() - {"Type", "ForceResponse", "ForceResponseType", "MinChoices", "MaxChoices"}
        ):
            limits = [str(validation.get(k)) for k in ("MinChoices", "MaxChoices")]
            if all(re.fullmatch(r"[0-9]{1,6}", n) for n in limits):
                low, high = map(int, limits)
                if 1 <= low <= high <= len(opts):
                    kwargs.update(min_selections=low, max_selections=high)
        if entry:
            cls = (
                QuestionMultipleChoiceWithOther
                if q.type == "single_choice"
                else QuestionCheckBoxWithOther
            )
            other = opts[entry[0]]
            kwargs["other_option_text"] = other
            if named:
                kwargs["write_in_options"] = {
                    opts[i]: "required"
                    if flagged(values[q.choices[i].id].get("TextEntryForceResponse"))
                    else "optional"
                    for i in entry
                }
            elif q.type == "multi_choice" and len(entry) == 1:
                text_choice = values[q.choices[entry[0]].id]
                kwargs["inline_other"] = "required" if flagged(text_choice.get("TextEntryForceResponse")) else "optional"
            elif q.type == "multi_choice" and len(opts) > 1:
                if other in kwargs["exclusive_options"]:
                    notes.append(
                        "Exclusive write-in choice requires human-runner review"
                    )
                else:
                    opts = [label for label in opts if label != other]
        return [
            cls(
                question_name=name,
                question_text=prompt,
                question_options=opts,
                **kwargs,
            )
        ]
    if has_numeric_validation(raw, validation):
        config = validation.get("ValidNumber") or {}
        try:
            if not isinstance(config, dict):
                raise ValueError("unexpected number validation settings")
            if config.keys() - {"Min", "Max", "NumDecimals"}:
                notes.append("Additional source number settings require review")
            bounds = {
                key: source_number(config[source])
                for key, source in (("min_value", "Min"), ("max_value", "Max"))
                if config.get(source) not in ("", None)
            }
            if len(bounds) == 2 and bounds["min_value"] > bounds["max_value"]:
                raise ValueError("minimum exceeds maximum")
        except ValueError as exc:
            notes.append(
                f"Numeric validation requires review ({exc}). Source field retained as text"
            )
        else:
            precision = config.get("NumDecimals")
            if precision not in (None, ""):
                if str(precision).isascii() and str(precision).isdecimal():
                    try:
                        bounds["max_decimal_places"] = int(precision)
                    except ValueError:
                        notes.append(
                            "Source decimal-place limit exceeds supported integer parsing"
                        )
                    if bounds.get("max_decimal_places", 0) > 15:
                        notes.append(
                            "Source permits fractional precision beyond native floating-point storage"
                        )
                else:
                    notes.append(
                        f"Unrecognized source decimal-place setting {precision!r}"
                    )
            return [
                QuestionNumerical(
                    question_name=name,
                    question_text=prompt or "Enter a number.",
                    **bounds,
                )
            ]
    if q.type == "text":
        return [
            QuestionFreeText(
                question_name=name, question_text=prompt or "Enter your response."
            )
        ]
    if raw["QuestionType"] in ("Timing", "Meta"):
        notes.append("Qualtrics " + raw["QuestionType"] + " behavior omitted")
        return []
    raise ValueError(f"Unsupported active item {q.id}: {raw['QuestionType']}")
