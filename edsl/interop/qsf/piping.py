"""Translate Qualtrics answer references in respondent-facing text."""

import json
import re
from dataclasses import dataclass, replace
from html import unescape
from itertools import combinations

from .choices import sampled_matrix_keys, shuffles_budget
from .questions import display, labels


# Leave HTML attributes, media URLs and comments to their respective renderers.
_TEXT = re.compile(
    r"""<!--.*?-->|<(?:[^>"']|"[^"]*"|'[^']*')*>|\$\{q://([^/{}]+)/(ChoiceTextEntryValue|ChoiceGroup/(?:SelectedChoices(?:TextEntry|ForAnswer)?|DisplayedChoices|UnselectedChoices|ChoiceWithLowestValue|SelectedAnswers)|SelectedAnswerRecode|ChoiceNumericEntryValue|SelectedChoicesRecode|TotalSum)(?:/([^/{}]+(?:/[0-9]+)?))?\}""",
    re.S,
)
_SPLIT_ENTRY = re.compile(
    r"""<!--.*?-->|<(?:[^>"']|"[^"]*"|'[^']*')*>|\$\{q://(QID[0-9]+)/([^{}]+)\}""",
    re.S,
)
_SUBSTITUTION = re.compile(r"({{.*?}})", re.S)


_PROMPT = re.compile(
    r"""<!--.*?-->|<(?:[^>"']|"[^"]*"|'[^']*')*>|\$\{q://([^/{}]+)/(?:QuestionText|ChoiceDescription/([0-9]+))\}""", re.S,
)
_ACTIVE = re.compile(
    r"<(?:script|style|iframe|video|audio|object|embed|form|input|svg|a)\b"
    r"|\son[a-z]+\s*=|\burl\s*\(", re.I,
)


PROMPT_FIELD = re.compile(
    r"""<!--.*?-->|<(?:[^>"']|"[^"]*"|'[^']*')*>|\$\{e://Field/([^{}]+)\}""", re.S,
)
_SPAN = re.compile(r'</span\s*>|<span(?:\s+style="[^"<>]*")?\s*>', re.I)


def prompt_field_key(token):
    """A rich-text editor may split a field identifier across formatting spans."""
    if "<" not in token:
        return token
    if _ACTIVE.search(unescape(token)):
        return None
    key = _SPAN.sub("", token)
    if not key.isidentifier() or token.lower().count("</span") != token.lower().count("<span"):
        return None
    return key


def _prompt_key(match):
    return (match[1], match[2]) if match[2] else match[1]


def static_choice(raw, choice_id):
    """A description references the authored ID, independent of the served order."""
    if (
        raw.get("QuestionType") not in ("MC", "Matrix")
        or not isinstance(raw.get("Choices"), dict)
        or raw.get("DynamicChoices") or raw.get("DynamicChoicesData")
    ):
        return None
    choice = raw["Choices"].get(choice_id)
    if not isinstance(choice, dict) or choice.get("TextEntry") or choice.get("Language"):
        return None
    text = static_prompt({**raw, "QuestionText": choice.get("Display")})
    if text and not re.search(r"<(?:img|source)\b", text, re.I):
        return text
    return None


def prompt_sources(text):
    """Static question text is a definition reference, independent of visit order."""
    if isinstance(text, str) and "${q://" in text:
        return {_prompt_key(m) for m in _PROMPT.finditer(text) if m[1]}
    return set()


def expand_prompt(text, sources):
    """Only substitute whole tokens in text nodes. Never evaluate the result again."""
    if _ACTIVE.search(text):
        return text
    expanded = _PROMPT.sub(lambda m: sources.get(_prompt_key(m), m[0]) if m[1] else m[0], text)
    # Substitution can join two otherwise harmless braces.
    if any(tag in display(expanded) for tag in ("{{", "{%", "{#")):
        return text
    return expanded


def static_prompt(raw):
    """Return passive source markup, leaving images for the file resolver."""
    text = raw.get("QuestionText")
    if isinstance(text, str) and raw.get("QuestionType") == "DB" and raw.get("Selector") == "TB":
        from .static_messages import visible_message_html
        text = visible_message_html(text)
    if (
        not isinstance(text, str) or not text.strip()
        or raw.get("QuestionJS") or raw.get("Language")
        or _ACTIVE.search(unescape(text))
        or any(tag in value for value in (unescape(text), display(text))
               for tag in ("${", "$e{", "{{", "{%", "{#"))
        or not display(text)
    ):
        return None
    return text


@dataclass(frozen=True)
class TableEntry:
    name: str
    row: str
    column: str
    field: str


def table_entry_sources(item, mapping, question_ids):
    """Address text cells using the original column QID and row/field IDs."""
    sources = {}
    for column in item.question_columns:
        if column["kind"] != "text":
            continue
        key = column["key"]
        bound = mapping["columns"][key]
        qid = bound["qid"]
        aliases = (qid, qid.replace("#", "%23"))
        if any(alias in question_ids for alias in aliases):
            continue
        for alias in aliases:
            for row, label in bound["rows"].items():
                if re.search(r"[{}<>]", label):
                    continue
                for field in column["fields"]:
                    field_id = field["key"]
                    sources[alias, "ChoiceTextEntryValue", f"{row}/{field_id}"] = TableEntry(
                        item.question_name, label, key, field_id
                    )
    return sources


def recover_form_reference(question, compiler, block, answers):
    """Repair a malformed form ID only when independent live prompts and choices agree."""
    text = question.raw_text
    if (
        question.type != "single_choice" or not isinstance(text, str)
        or "/ChoiceTextEntryValue/" not in text or compiler.question_placements[question.id] != 1
    ):
        return None
    tokens = [m for m in _TEXT.finditer(text) if m[1]]
    missing = [m for m in tokens if m.groups() not in answers]
    if len(missing) != 1 or len(tokens) < 2 or len(tokens) != text.count("${q://"):
        return None
    bad, = missing
    if (
        bad[1] in compiler.raw or bad[1].lower().startswith("qid")
        or not re.fullmatch(r"[a-zA-Z]+", bad[1])
        or any(m[2] != "ChoiceTextEntryValue" or not (m[3] or "").isdigit() for m in tokens)
    ):
        return None
    parents = {m[1] for m in tokens if m is not bad}
    if len(parents) != 1:
        return None
    parent, = parents
    definition = compiler.raw.get(parent, {})
    key = parent, bad[2], bad[3]
    if (
        definition.get("QuestionType") != "TE" or definition.get("Selector") != "FORM"
        or compiler.question_placements[parent] != 1 or parent in compiler.duplicate_qids
        or question.id in compiler.duplicate_qids or not isinstance(answers.get(key), str)
        or not re.fullmatch(r"QID[0-9]+", parent)
        or any(m.groups() == key for m in tokens)
    ):
        return None

    def references(item):
        return [
            [m.groups() for m in _TEXT.finditer(choice.text or "") if m[1]]
            for choice in item.choices if isinstance(choice.text, str)
        ]

    options = references(question)
    expected = {key if m is bad else m.groups() for m in tokens}
    if (
        len(options) != len(question.choices)
        or sum(key in option for option in options) < 2
        or {entry for option in options for entry in option} != expected
    ):
        return None
    replacement = "${q://" + "/".join(key) + "}"
    repaired = text[:bad.start()] + replacement + text[bad.end():]
    prompt = display(repaired)
    evidence = set()
    for element in block.elements:
        peer = compiler.questions.get(element.question_id)
        if (
            peer and peer.id != question.id and peer.type == question.type
            and peer.id not in compiler.duplicate_qids and compiler.question_placements[peer.id] == 1
            and display(peer.raw_text) == prompt and references(peer) == options
        ):
            evidence.add(peer.id)
    if len(evidence) < 2:
        return None
    return replace(question, raw_text=repaired), dict(
        original=bad[0], replacement=replacement, source_id=parent,
        field_id=bad[3], source_name=answers[key], matching_questions=sorted(evidence),
    )


@dataclass(frozen=True)
class NumericalEntry:
    name: str

    def expression(self):
        """Use the respondent's original spelling when the runtime provides it."""
        name = self.name
        return (
            f"({name}.entered_text | default({name}.answer, true) if "
            f"{name} is defined and ({name}.answer is string or ("
            f"{name}.answer is number and {name}.answer is not boolean)) else '')"
        )


@dataclass(frozen=True)
class BudgetEntry:
    """A fixed-total row, addressed by answer key or original vector index."""

    name: str
    option: str
    index: int

    def expression(self):
        return "(" + _answer_filter(self.name, "budget_amount", self.option, self.index) + ")"


def budget_entries(q, item, raw):
    from .questions import labels

    ids = [c.id for c in q.choices]
    options = item.question_options
    if (
        not isinstance(raw.get("ChoiceOrder"), list)
        or raw.get("Randomization") or raw.get("ChoiceRandomization") or raw.get("AnswerRandomization")
        or not isinstance(raw.get("Choices"), dict)
        or ids != list(map(str, raw.get("ChoiceOrder") or []))
        or set(ids) != set(raw["Choices"]) or len(ids) != len(set(ids))
        or not isinstance(options, list) or len(options) != len(ids)
        or (options != labels(q.choices) and options != ["choice_" + cid for cid in ids])
        or any(not isinstance(k, str) or re.search(r"[<>{}]", k) for k in options)
    ):
        return {}
    return {
        (q.id, "ChoiceNumericEntryValue", cid): BudgetEntry(item.question_name, options[i], i)
        for i, cid in enumerate(ids)
    }


@dataclass(frozen=True)
class SliderValues:
    names: tuple[str, ...]
    decimals: int

    def expression(self):
        values = [name + ".answer" for name in self.names]
        ready = " and ".join(
            f"{name} is defined and {value} is number and {value} is not boolean"
            for name, value in zip(self.names, values)
        )
        total = " + ".join(values)
        if len(values) > 1:
            total = f"({total}) | round({self.decimals})"
        if self.decimals == 0:
            total += " | int"
        return "{{ (" + total + " if " + ready + " else '') }}"


@dataclass(frozen=True)
class RoutedSlider:
    visits: tuple[tuple[str, str, str], ...]
    decimals: int

    def expression(self):
        # A saved answer can survive a route change. Render the active copy
        # only, even when both alternatives have previously been submitted.
        terms = []
        for reader, value, name in self.visits:
            amount = f"{name}.answer" + (" | int" if self.decimals == 0 else "")
            terms.append(
                f"({amount} if {reader} is defined and {reader}.answer == {value!r} "
                f"and {name} is defined and {name}.answer is number and {name}.answer is not boolean else '')"
            )
        return "{{ " + " ~ ".join(terms) + " }}"


@dataclass(frozen=True)
class RoutedText:
    visits: tuple[tuple[str, str], ...]

    def expression(self):
        # At most one route can match. An empty active answer stays empty.
        terms = [f"({text_answer_expression(name)} if {condition} else '')"
                 for condition, name in self.visits]
        return "(" + " ~ ".join(terms) + ")"


def text_answer_expression(name):
    return f"({name}.answer if {name} is defined and {name}.answer is string else '')"


def choice_field_values(question, item, raw, *, recode, decimal_codes=False, prompt=False):
    """Resolve a saved choice label to its source value regardless of presentation order."""
    # An ID suffix disambiguates repeated or blank captions for lookup.
    # A pipe requesting the original wording must never show that suffix.
    texts = [display(c.text) for c in question.choices]
    # Keep the existing uniqueness requirement for flow fields and arithmetic.
    nonempty = [text for text in texts if text]
    if not prompt and len(set(nonempty)) != len(nonempty):
        return None
    options = labels(question.choices) if recode else texts
    if (
        item.question_type != "multiple_choice"
        or item.question_options != options or not options
        or any(not label or re.search(r"[{}<>]", label) for label in options)
        or len(set(options)) != len(options)
        or raw.get("DynamicChoices") or raw.get("DynamicChoicesData")
    ):
        return None
    if not recode:
        return dict(zip(options, options))
    codes = raw.get("RecodeValues")
    if not isinstance(codes, dict) or set(codes) != {str(c.id) for c in question.choices}:
        return None
    number = r"-?[0-9]+(?:\.[0-9]+)?" if decimal_codes else r"-?[0-9]+"
    if any(not re.fullmatch(number, str(code)) for code in codes.values()):
        return None
    return {label: str(codes[str(c.id)]) for label, c in zip(options, question.choices)}


@dataclass(frozen=True)
class ChoiceRecode:
    name: str
    codes: dict[str, str]

    def expression(self):
        # Keep literal entities intact when the prompt passes through HTML
        # decoding. A skipped source or an unknown label has no supplied code.
        bank = json.dumps(self.codes, ensure_ascii=False).replace("&", r"\u0026").replace("'", r"\u0027")
        return "(" + bank + ").get(" + text_answer_expression(self.name) + ", '')"


@dataclass(frozen=True)
class SelectedPictures:
    """Pipe image-only radio choices using the original scenario files."""

    name: str
    options: dict

    def prompt(self):
        # Keep repeated pictures in order. Only generated field names and
        # choice keys go into the template, never raw HTML or filenames.
        parts = []
        for key, content in self.options.items():
            if not re.fullmatch(r"choice_[A-Za-z0-9_]+", key):
                return None
            images = []
            for part in content:
                if isinstance(part, str) and not part.strip():
                    continue
                if not isinstance(part, dict) or not re.fullmatch(r"\w+", part.get("field", "")):
                    return None
                images.append("![]({{ scenario." + part["field"] + " }})")
            if not images:
                return None
            parts.append(
                "{% if " + self.name + " is defined and " + self.name + ".answer == "
                + json.dumps(key) + " %}" + " ".join(images) + "{% endif %}"
            )
        return "".join(parts)


@dataclass(frozen=True)
class SelectedLabel:
    """Recover a submitted key's displayed text without evaluating participant input."""

    name: str
    labels: dict[str, str]

    def expression(self, selection=None):
        # Only splice compiler-generated answer variables into the expression.
        # Quote literal segments even if they resemble Jinja syntax.
        pairs = []
        for key, label in self.labels.items():
            pieces = re.split(r"\{\{ (\w+)\.answer \| verbatim \}\}", label)
            if any("{{" in part for part in pieces[::2]):
                return None
            values = [
                text_answer_expression(part) if i % 2 else json.dumps(part).replace("&", r"\u0026").replace("'", r"\u0027")
                for i, part in enumerate(pieces)
            ]
            pairs.append(json.dumps(key) + ": (" + " ~ ".join(values) + ")")
        return "({" + ", ".join(pairs) + "}).get(" + (selection or text_answer_expression(self.name)) + ", '')"


@dataclass(frozen=True)
class WriteInText:
    name: str
    label: str

    def expression(self):
        label = json.dumps(self.label).replace("&", r"\u0026").replace("'", r"\u0027")
        return f"(({self.name}.answer if {self.name} is defined else none) | write_in_text({label}))"


@dataclass(frozen=True)
class RankedChoices:
    name: str
    write_ins: tuple[str, ...]
    one_group: bool

    def expression(self, use_text):
        from ...surveys.in_page_conditions import literal

        labels = "[" + ", ".join(map(literal, self.write_ins)) + "]"
        return (
            "{{ (" + self.name + ".answer if " + self.name + " is defined else none)"
            + f" | ranked_selection({labels}, {self.one_group}, {use_text}) | verbatim" + " }}"
        )


@dataclass(frozen=True)
class SelectedWriteIn:
    name: str
    labels: tuple[str, ...]
    option_labels: dict[str, str] | None = None

    def expression(self, use_text):
        labels = json.dumps(self.labels, ensure_ascii=False).replace("&", r"\u0026").replace("'", r"\u0027")
        selection = text_answer_expression(self.name) + " | selected_choice(" + labels + ", False)"
        if not self.option_labels:
            return text_answer_expression(self.name) + " | selected_choice(" + labels + ", " + str(use_text) + ")"
        rendered = SelectedLabel(self.name, self.option_labels).expression(selection)
        if not use_text or not rendered:
            return rendered
        detail = text_answer_expression(self.name) + " | write_in_text(" + selection + ")"
        return "((" + detail + ") or " + rendered + ")"


@dataclass(frozen=True)
class CheckboxSelection:
    name: str
    options: tuple[str, ...]
    labels: tuple[str, ...]

    def expression(self, use_text):
        return _answer_filter(self.name, "selected_choices", self.options, self.labels, use_text)


def checkbox_sources(question, item, raw, entries):
    """Only publish a fixed list of literal labels in the respondent's display order."""
    options = item.question_options
    order = raw.get("Randomization") or {}
    if (
        not isinstance(options, list) or len(options) != len(question.choices)
        or any(not isinstance(opt, str) or re.search(r"[{}<>]", opt) for opt in options)
        or any(getattr(item, key, None) for key in ("use_code", "option_content", "option_labels", "option_sample_size"))
        or any(raw.get(k) for k in ("DynamicChoices", "ChoiceRandomization", "ChoiceDisplayLogic"))
        or not isinstance(order, dict) or order.get("Type") not in (None, "None")
    ):
        return {}
    labels = tuple(source.label for source in entries.values() if isinstance(source, WriteInText))
    if item.question_type == "checkbox_with_other":
        modes = getattr(item, "write_in_options", None) or {item.other_option_text}
        if set(labels) != set(modes):
            return {}
    selected = CheckboxSelection(item.question_name, tuple(options), labels)
    return {
        (question.id, "ChoiceGroup/" + locator, None): selected
        for locator in ("SelectedChoices", "SelectedChoicesTextEntry")
    }


def write_in_sources(question, item, raw):
    """Bind source IDs only when each written answer identifies one label."""
    from .choices import flagged
    from .skips import _write_in

    try:
        _write_in(question, item, raw)
    except ValueError:
        return {}
    sources = {
        (question.id, "ChoiceTextEntryValue", choice.id): WriteInText(item.question_name, label)
        for choice, label in zip(question.choices, item.question_options, strict=True)
        if flagged(raw["Choices"].get(choice.id, {}).get("TextEntry"))
        and not re.search(r"[{}<>]", label)
        and not any(
            opt != label and opt.startswith(label + ":") for opt in item.question_options
        )
    }
    # Group-level pipes need an unambiguous mapping for every write-in.
    # Checkbox lists use checkbox_sources to enforce fixed display order.
    if item.question_type == "multiple_choice_with_other" and sources:
        entries = getattr(item, "write_in_options", None) or {item.other_option_text}
        labels = tuple(source.label for source in sources.values())
        if set(labels) == set(entries):
            selected = SelectedWriteIn(item.question_name, labels, getattr(item, "option_labels", None))
            for locator in ("SelectedChoices", "SelectedChoicesTextEntry"):
                sources[question.id, "ChoiceGroup/" + locator, None] = selected
    return sources


def _answer_filter(name, function, *args):
    literals = json.dumps(args, ensure_ascii=False).replace("&", r"\u0026").replace("'", r"\u0027")
    return (
        "(" + name + ".answer if " + name + " is defined else none)"
        + " | " + function + "(" + literals[1:-1] + ")"
    )


@dataclass(frozen=True)
class FirstRankedChoice:
    name: str
    options: tuple[str, ...]

    def expression(self):
        return _answer_filter(self.name, "first_ranked_choice", self.options)


@dataclass(frozen=True)
class FirstRankedEntry:
    """Look up the first stable key in the current visit's eligible field bank."""
    name: str
    fields: dict
    keys: str

    def expression(self):
        labels = ", ".join(
            f"'field_{cid}': {text_answer_expression(field)}" for cid, field in self.fields.items()
        )
        answer = f"({self.name}.answer if {self.name} is defined else none)"
        return "({" + labels + "}).get(" + answer + " | first_ranked_choice(" + self.keys + "), '')"


def rank_sources(question, item, raw):
    """A full static ranking assigns the lowest position (1) to its first label."""
    if any(not isinstance(c.text, str) for c in question.choices):
        return {}
    options = tuple(display(c.text) for c in question.choices)
    if (
        item.question_type != "rank" or item.choice_fields
        or item.num_selections != len(options) or list(options) != item.question_options
        or len(set(options)) != len(options) or any(not v or re.search(r"[{}<>]", v) for v in options)
        or any(raw.get(k) for k in (
            "RecodeValues", "ChoiceDisplayLogic", "DynamicChoices", "DynamicChoicesData",
            "CarryForwardChoices", "Randomization",
        ))
    ):
        return {}
    return {
        (question.id, "ChoiceGroup/ChoiceWithLowestValue", None):
            FirstRankedChoice(item.question_name, options)
    }


@dataclass(frozen=True)
class MatrixAnswer:
    name: str
    row: str
    values: dict[str, str]

    def expression(self):
        return _answer_filter(self.name, "matrix_answer", self.row, self.values)


@dataclass(frozen=True)
class MatrixSelection:
    name: str
    rows: tuple[str, ...]
    column: str

    def expression(self, *, as_list=False):
        function = "matrix_row_options" if as_list else "matrix_rows_for"
        return _answer_filter(self.name, function, self.column, self.rows)


def matrix_sources(question, items, raw, *, row_entries=None):
    """Bind stable cell IDs or a submitted column's rows to later prompts."""
    if any(raw.get(k) for k in (
        "ChoiceDisplayLogic", "AnswerDisplayLogic", "DynamicChoices", "DynamicAnswers",
        "DynamicChoicesData", "DynamicAnswersData", "CarryForwardChoices",
    )):
        return {}
    if raw.get("Selector") == "TE":
        cells = [(row.id, col.id) for row in question.choices for col in question.scale]
        if len(cells) != len(items) or any(
            item.question_type != "free_text" or not item.question_name.endswith(f"_{row}_{col}")
            for (row, col), item in zip(cells, items)
        ):
            return {}
        return {
            (question.id, "ChoiceTextEntryValue", f"{row}/{col}"): item.question_name
            for (row, col), item in zip(cells, items)
        }
    if raw.get("Selector") != "Likert" or len(items) != 1:
        return {}
    item = items[0]
    if item.question_type not in ("matrix", "checkbox_matrix"):
        return {}
    if any(not isinstance(c.text, str) for c in (*question.choices, *question.scale)):
        return {}
    sampled = sampled_matrix_keys(question, raw, item)
    rows = tuple(display(c.text) for c in question.choices)
    cols = [display(c.text) for c in question.scale]
    if (
        (not sampled and sorted(rows) != sorted(item.question_items)) or cols != item.question_options
        or len(set(rows)) != len(rows) or len(set(cols)) != len(cols)
        or any(not v or re.search(r"[{}]|[<>](?!\s*[0-9])", v) for v in (*rows, *cols))
        or any(
            not isinstance(raw.get(key), dict) or any(
                not isinstance(v, dict) or v.get("DisplayLogic")
                or (v.get("TextEntry") and not (
                    key == "Choices" and item.question_type == "checkbox_matrix"
                    and row_entries and cid in row_entries
                ))
                for cid, v in raw[key].items()
            )
            for key in ("Choices", "Answers")
        )
    ):
        return {}
    # Column lists require display labels. A sampled matrix submits stable
    # row keys, so only bind the per-row answers and recodes below.
    sources = {} if sampled else {
        (question.id, "ChoiceGroup/SelectedChoicesForAnswer", col.id):
            MatrixSelection(item.question_name, rows, label)
        for col, label in zip(question.scale, cols)
    }
    if item.question_type == "matrix":
        # RecodeValues is keyed by the original scale ID, not by row ID
        # or display position. Never infer missing codes from the order.
        values = {"ChoiceGroup/SelectedAnswers": dict(zip(cols, cols))}
        codes = raw.get("RecodeValues")
        if (
            isinstance(codes, dict) and set(codes) == {c.id for c in question.scale}
            and not raw.get("AnswerRecodeValues")
            and all(re.fullmatch(r"-?[0-9]+", str(code)) for code in codes.values())
        ):
            values["SelectedAnswerRecode"] = {
                label: str(codes[c.id]) for label, c in zip(cols, question.scale)
            }
        for row, key in zip(question.choices, sampled.values() if sampled else rows):
            for locator, mapping in values.items():
                sources[question.id, locator, row.id] = MatrixAnswer(item.question_name, key, mapping)
    return sources


_SUM = re.compile(r"""<!--.*?-->|<(?:[^>"']|"[^"]*"|'[^']*')*>|\$e\{([^{}]+)\}""", re.S)
_SUM_OPERAND = re.compile(r"q://([^/{}\s]+)/(ChoiceTextEntryValue|SelectedChoicesRecode)(?:/([0-9]+))?")


_DECIMAL = r"[0-9]{1,12}(?:\.[0-9]{1,8})?"


_BUDGET_OPERAND = r"q://QID[0-9]+/ChoiceNumericEntryValue/[0-9]+"


def _slider_offset(body, answers):
    """Apply one signed decimal offset to a submitted slider row."""
    term = re.fullmatch(rf"\s*({_BUDGET_OPERAND})\s*([+-])\s*({_DECIMAL})\s*", body)
    if not term:
        return None
    source = answers.get(tuple(term[1].removeprefix("q://").split("/")))
    if not isinstance(source, SliderValues) or len(source.names) != 1:
        return None
    name, = source.names
    offset = term[2] + term[3]
    ready = f"{name} is defined and {name}.answer is number and {name}.answer is not boolean"
    return "{{ ([" + name + ".answer, " + repr(offset) + "] | answer_sum if " + ready + " else '') }}"


def _budget_product(body, answers):
    """Multiply submitted amounts and constants, dividing only by powers of ten."""
    if len(body) > 512:
        return None
    # Keep slashes inside q:// locators separate from division operators.
    tokens = re.split(rf"({_BUDGET_OPERAND}|{_DECIMAL}|[*/])", body)
    if any(t.strip() for t in tokens[::2]):
        return None
    parts = tokens[1::2]
    if not 3 <= len(parts) <= 11 or not all(op in ("*", "/") for op in parts[1::2]):
        return None

    def amount(term):
        if not re.fullmatch(_BUDGET_OPERAND, term):
            return None
        source = answers.get(tuple(term.removeprefix("q://").split("/")))
        return source.expression() if isinstance(source, BudgetEntry) else None

    value = amount(parts[0])
    if not value:
        return None
    for op, term in zip(parts[1::2], parts[2::2]):
        if op == "/":
            if not re.fullmatch("10{1,8}", term):
                return None
            # Exact decimal multiplication keeps fractional percentages.
            factor = repr("0." + "0" * (len(term) - 2) + "1")
        else:
            factor = repr(term) if re.fullmatch(_DECIMAL, term) else amount(term)
            if not factor:
                return None
        value = f"({value} | answer_scale({factor}))"
    return "{{ " + value + " }}"


def _scaled_answer(body, answers):
    """Parse a single submitted value times a constant, with optional units and baseline."""
    if len(body) > 512:
        return None
    body = body.strip()
    places = None
    divisor = "1"
    baseline = None
    rounded = re.fullmatch(r"round\s*\(([^,]+)(?:,\s*([0-8])\s*)?\)", body, re.S)
    if rounded:
        places = int(rounded[2] or 0)
        body = rounded[1].strip()
        ratio = re.fullmatch(rf"\((.+)\)\s*/\s*({_DECIMAL})", body, re.S)
        if ratio:
            body, divisor = ratio[1].strip(), ratio[2]
            if not divisor.strip("0."):
                return None
    if body.startswith("(") and body.endswith(")"):
        body = body[1:-1].strip()
    difference = re.fullmatch(rf"({_DECIMAL})\s*-\s*\((.+)\)", body, re.S)
    if difference:
        baseline, body = difference[1], difference[2].strip()
    product = re.fullmatch(rf"(q://QID[0-9]+/(?:ChoiceTextEntryValue|SelectedChoicesRecode))\s*\*\s*({_DECIMAL})", body)
    if not product:
        return None
    source = answers.get(_SUM_OPERAND.fullmatch(product[1]).groups())
    if isinstance(source, ChoiceRecode):
        value = source.expression()
    elif isinstance(source, NumericalEntry):
        value = f"({source.name}.answer if {source.name} is defined else none)"
    else:
        return None
    return "{{ " + value + f" | answer_scale({product[2]!r}, {baseline!r}, {divisor!r}, {places!r})" + " }}"


def pipe_answer_math(text, answers):
    """Translate only complete operations on known submitted values."""
    def substitute(match):
        if not match[1]:
            return match[0]
        if "*" in match[1]:
            return _scaled_answer(match[1], answers) or _budget_product(match[1], answers) or match[0]
        if "ChoiceNumericEntryValue/" in match[1]:
            return _slider_offset(match[1], answers) or match[0]
        terms = match[1].split("+")
        if len(terms) > 128:
            return match[0]
        values = []
        for term in terms:
            operand = _SUM_OPERAND.fullmatch(term.strip())
            if not operand:
                return match[0]
            source = answers.get(operand.groups())
            if isinstance(source, ChoiceRecode):
                values.append(source.expression())
            elif isinstance(source, NumericalEntry):
                name = source.name
                values.append(f"({name}.answer if {name} is defined else none)")
            elif isinstance(source, str):
                values.append(text_answer_expression(source))
            else:
                return match[0]
        return "{{ [" + ", ".join(values) + "] | answer_sum }}"

    return _SUM.sub(substitute, text)


def pipe_text(text, answers, *, prompt=False, expanded=False, keyed_label=False):
    if not isinstance(text, str) or "${q://" not in text:
        return text

    def substitute(match):
        name = answers.get(match.groups())
        if name is None:
            return match[0]
        # An arbitrary write-in cannot safely become another option's key.
        if isinstance(name, BudgetEntry):
            return "{{ " + name.expression() + " }}" if prompt else match[0]
        if isinstance(name, TableEntry):
            if not (prompt or expanded):
                return match[0]
            expression = _answer_filter(name.name, "table_entry", name.row, name.column, name.field)
            return "{{ " + expression + " | verbatim }}"
        if isinstance(name, RankedChoices):
            if not prompt:
                return match[0]
            return name.expression(match[2] == "ChoiceGroup/SelectedChoicesTextEntry")
        if isinstance(name, FirstRankedEntry):
            return "{{ " + name.expression() + " | verbatim }}" if prompt or keyed_label else match[0]
        if isinstance(name, (MatrixSelection, MatrixAnswer, FirstRankedChoice)):
            if not prompt and not isinstance(name, MatrixAnswer):
                return match[0]
            return "{{ " + name.expression() + " | verbatim }}"
        if isinstance(name, (SelectedWriteIn, CheckboxSelection)):
            if not prompt and not (keyed_label and isinstance(name, SelectedWriteIn)):
                return match[0]
            expression = name.expression(match[2] == "ChoiceGroup/SelectedChoicesTextEntry")
            return "{{ " + expression + " | verbatim }}" if expression else match[0]
        if isinstance(name, (WriteInText, RoutedText)):
            if not prompt:
                return match[0]
            return "{{ " + name.expression() + " | verbatim }}"
        # The importer only binds a complement for a mandatory binary
        # source. The same fixed lookup can be used in a choice label.
        if match[2] == "ChoiceGroup/UnselectedChoices" and not isinstance(name, ChoiceRecode):
            return match[0]
        if isinstance(name, SelectedPictures):
            if not prompt or re.search(r"<[^>]*$", text[:match.start()]):
                return match[0]
            return name.prompt() or match[0]
        if isinstance(name, SelectedLabel):
            expression = name.expression()
            return "{{ " + expression + " | verbatim }}" if expression else match[0]
        if isinstance(name, ChoiceRecode):
            return "{{ " + name.expression() + " | verbatim }}"
        if isinstance(name, RoutedSlider) and not prompt:
            return match[0]
        if isinstance(name, (SliderValues, RoutedSlider)):
            if re.search(r"<(?:img|iframe|audio|video|object|embed)\b", text, re.I):
                return match[0]
            return name.expression()
        if isinstance(name, NumericalEntry):
            return "{{ " + name.expression() + " | verbatim }}"
        return "{{ " + text_answer_expression(name) + " | verbatim }}"

    if prompt and "<span" in text.lower():
        def join_entry(match):
            # Only join inert editor spans in a known text-answer token.
            # Comments, attributes and unresolved references stay intact.
            if match[1] and "<" in match[2] and prompt_field_key(match[2]) == "ChoiceTextEntryValue":
                key = (match[1], "ChoiceTextEntryValue", None)
                if key in answers:
                    return "${q://" + match[1] + "/ChoiceTextEntryValue}"
            return match[0]

        text = _SPLIT_ENTRY.sub(join_entry, text)
    return _TEXT.sub(substitute, text)


def redundant_choice_pipe(compiler, raw, rows, submitted, eligibility):
    """Recognize one dangling reference inside an exhaustive set of conditional answers."""
    from .logic import boolean_expression

    text = raw.get("QuestionText")
    field = "ChoiceGroup/SelectedChoicesTextEntry"
    if not isinstance(text, str) or field not in text or _ACTIVE.search(unescape(text)):
        return None
    # Work only on consecutive visible tokens. Never edit an attribute,
    # a stand-alone missing source or wording between two substitutions.
    def groups(value):
        runs = []
        for match in _TEXT.finditer(value):
            if match[2] != field or match[3] is not None:
                continue
            gap = value[runs[-1][-1].end():match.start()] if runs else ""
            if not runs or not re.fullmatch(r"(?:</?(?:span|b|strong|i|em)\b[^>]*>)*", gap, re.I):
                runs.append([])
            runs[-1].append(match)
        return runs

    runs = groups(text)
    absent = [m for run in runs for m in run if m[1] not in compiler.raw]
    if len(absent) != 1:
        return None
    missing, = absent
    if not re.fullmatch(r"QID[0-9]+", missing[1]) or compiler.referenced[missing[1]]:
        return None
    run = next(r for r in runs if missing in r)
    if any(text.rfind("<", 0, m.start()) > text.rfind(">", 0, m.start()) for m in run):
        return None
    if missing in (run[0], run[-1]):
        return None
    for version in ("QuestionText_Safe", "QuestionText_Unsafe"):
        draft = raw.get(version, text)
        if draft != text and (
            not isinstance(draft, str)
            or not any([m[1] for m in group] == [m[1] for m in run] for group in groups(draft))
        ):
            return None

    gate = None
    alternatives = {}
    for match in run:
        if match is missing:
            continue
        qid = match[1]
        source = compiler.raw[qid]
        if (
            qid not in rows or qid in eligibility or compiler.question_placements[qid] != 1
            or not isinstance(submitted.get(match.groups()), SelectedWriteIn)
            or source.get("InPageDisplayLogic")
        ):
            return None
        test = boolean_expression(source.get("DisplayLogic"), lambda t: t, combine=lambda *_: None)
        if not isinstance(test, dict) or test.get("Operator") != "Selected" or test.get("LogicType") != "Question":
            return None
        locator = test.get("ChoiceLocator")
        link = re.fullmatch(r"q://(QID[0-9]+)/SelectableChoice/([0-9]+)", str(locator))
        if (
            not link or test.get("QuestionID") != link[1] or test.get("LeftOperand", locator) != locator
            or test.get("QuestionIDFromLocator", link[1]) != link[1]
            or gate not in (None, link[1]) or link[2] in alternatives
        ):
            return None
        gate = link[1]
        alternatives[link[2]] = qid
    if gate not in rows or gate in eligibility or compiler.question_placements[gate] != 1:
        return None
    question, items = rows[gate]
    if (
        len(items) != 1 or items[0].question_type != "multiple_choice"
        or not question.validation or question.validation.force_response is not True
        or {str(c.id) for c in question.choices} != set(alternatives)
        or len(items[0].question_options) != len(alternatives)
        or any(compiler.raw[gate].get(key) for key in (
            "DisplayLogic", "InPageDisplayLogic", "DynamicChoices", "ChoiceDisplayLogic",
        ))
    ):
        return None
    return text[:missing.start()] + text[missing.end():], dict(
        missing_qid=missing[1], gate_qid=gate, sources=alternatives
    )


def unsubmitted_entry_text(text, pending, submitted, raw_questions):
    """Preserve empty same-page substitutions in visible message text."""
    if (
        not isinstance(text, str) or "${q://" not in text or _ACTIVE.search(text)
        or any(token in text for token in ("$e{", "{{", "{%", "{#"))
    ):
        return text, []
    sources = []

    def blank(match):
        key = match.groups()
        if (
            match[2] == "ChoiceTextEntryValue"
            and isinstance(pending.get(key), str) and key not in submitted
        ):
            source = raw_questions.get(match[1], {})
            if match[3] is not None and (
                source.get("QuestionType") != "TE" or source.get("Selector") != "FORM"
            ):
                return match[0]
            sources.append(match[1] if match[3] is None else f"{match[1]}/{match[3]}")
            return ""
        return match[0]

    result = _TEXT.sub(blank, text)
    if "${" in result or not re.sub(r"<[^>]*>", "", result).strip():
        return text, []
    return result, sources


def _single_entry(text):
    """One literal text-entry reference in visible text, never an HTML attribute."""
    if not isinstance(text, str) or text.count("${") != 1:
        return
    matches = [m for m in _TEXT.finditer(text) if m[1]]
    if len(matches) == 1:
        m, = matches
        if m[2] == "ChoiceTextEntryValue" and not m[3] and re.fullmatch(r"QID[0-9]+", m[1]):
            return m


def deleted_entry_labels(compiler, q, raw):
    """Render an absent text value only when the source is exclusively in trash."""
    if (q.type != "single_choice" or not compiler.closed_inventory or compiler.duplicate_qids
            or q.id in compiler.loop_positions or compiler.question_placements[q.id] != 1
            or raw.get("Language") or raw.get("QuestionJS")):
        return
    choices = []
    missing = {}
    for choice in q.choices:
        text = choice.text
        if not isinstance(text, str):
            return
        if "${" in text:
            match = _single_entry(text)
            if (not match or match[1] not in compiler.deleted_question_ids
                    or compiler.question_placements[match[1]] or match[1] in compiler.loop_positions):
                return
            source = compiler.raw.get(match[1], {})
            if (source.get("QuestionType") != "TE" or source.get("Selector") not in ("SL", "ML", "ESTB")
                    or any(source.get(k) for k in ("DefaultChoices", "DefaultChoicesData", "DefaultValue",
                                                   "QuestionJS", "Choices", "DynamicChoices"))):
                return
            # Only replace the absent value. A field used by the prompt may
            # describe a different person and cannot supply this answer.
            text = text[:match.start()] + text[match.end():]
            if not display(text) or re.search(r"[<>]|://", unescape(text)):
                return
            missing[choice.id] = match[1]
        choices.append(replace(choice, text=text))
    if missing:
        labels = stable_choice_labels(replace(q, choices=choices), raw, {}, {}, set())
        if labels and len(set(labels.values())) == len(labels):
            return labels, missing


def excluded_entry_pipe(compiler, qid, text, answers):
    """A respondent cannot submit a text box in a different pick-one arm."""
    match = _single_entry(text)
    if (not match or not compiler.closed_inventory or compiler.duplicate_qids or compiler.scripted
            or match.groups() in answers or _ACTIVE.search(unescape(text))
            or any(t in text for t in ("$e{", "{{", "{%", "{#"))
            or qid in compiler.loop_positions or match[1] in compiler.loop_positions):
        return
    source = compiler.raw.get(match[1], {})
    if (source.get("QuestionType") != "TE" or source.get("Selector") not in ("SL", "ML", "ESTB")
            or source.get("DefaultChoices") or source.get("DefaultChoicesData")
            or source.get("DefaultValue") or source.get("QuestionJS")):
        return
    for draw, (allowed, _) in compiler.choice_path.items():
        positions = compiler.pick_one_sources.get(draw, {})
        arm, other = positions.get(qid), positions.get(match[1])
        if arm in allowed and other is not None and other not in allowed:
            result = text[:match.start()] + text[match.end():]
            if display(result):
                return result, dict(source_id=match[1], draw=draw, source_arm=other, target_arm=arm)


def transcript_entry_pipe(compiler, qid, text, answers):
    """Recover one missing turn from the same transcript on later source pages."""
    from .randomization import uses_source_order

    def plain(value):
        return " ".join(display(value).split()) if isinstance(value, str) else ""

    def entry(key):
        return key, "ChoiceTextEntryValue", None

    if (not compiler.closed_inventory or compiler.duplicate_qids
            or compiler.question_placements[qid] != 1 or text != compiler.raw[qid].get("QuestionText")):
        return
    tokens = [m for m in _TEXT.finditer(text) if m[1]]
    absent = [m for m in tokens if m[1] not in compiler.raw]
    if len(absent) != 1 or not re.fullmatch(r"QID[0-9]+", absent[0][1]):
        return
    token, = absent
    missing = token[1]
    if (token.groups() != entry(missing) or compiler.question_placements[missing]
            or text.count(token[0]) != 1 or token[0] not in plain(text)):
        return
    prefix = plain(text).split(token[0])[0]
    previous = [m for m in tokens if m.start() < token.start()]
    if (len({m[1] for m in previous}) < 2
            or any(m.groups() != entry(m[1]) or not isinstance(answers.get(m.groups()), str)
                   for m in previous)):
        return

    # The same history must identify one slot everywhere it occurs. Require
    # the original input prompt as well as independent submitted recaps.
    sources, refs, targets = [], {}, []
    for key, raw in compiler.raw.items():
        prompt = plain(raw.get("QuestionText"))
        if token[0] in prompt and not prompt.startswith(prefix + token[0]):
            return
        if not prompt.startswith(prefix) or not compiler.question_placements[key]:
            continue
        if (raw.get("DisplayLogic") or raw.get("DataVisibility") not in (None, {"Hidden": False, "Private": False})
                or compiler.question_placements[key] != 1):
            return
        tail = prompt[len(prefix):]
        match = _TEXT.match(tail)
        if match and match.groups() == entry(match[1]):
            if match[1] == missing:
                targets.append(key)
            else:
                refs[key] = match[1]
        elif (raw.get("QuestionType") == "TE" and raw.get("Selector") in ("SL", "ML", "ESTB")
              and tail and "$" not in tail):
            sources.append(key)
        else:
            return
    if len(sources) != 1 or len(targets) < 2 or set(refs.values()) != set(sources):
        return
    local, = sources
    if not isinstance(answers.get(entry(local)), str):
        return
    for block in compiler.source.blocks:
        if block.type == "trash" or not any(e.question_id == local for e in block.elements):
            continue
        if (compiler.block_placements[block.id] != 1 or not uses_source_order(block)
                or (block.raw.get("Options") or {}).get("Looping")):
            return
        pages, page = {}, 0
        for element in block.elements:
            if element.kind == "page_break":
                page += 1
            elif element.kind == "question":
                pages[element.question_id] = page
        witnesses = [k for k in pages if k in refs and pages[k] > pages[local]]
        if len({pages[k] for k in witnesses}) < 2:
            return
        replacement = "$" + "{q://" + local + "/ChoiceTextEntryValue}"
        return text.replace(token[0], replacement), dict(
            kind="transcript", referenced_id=missing, local_id=local,
            block_id=block.id, witness_ids=witnesses,
        )


def copied_entry_pipe(compiler, qid, text, answers):
    """Infer a local text answer only when a parallel alternative confirms both drafts."""
    from .randomization import uses_source_order

    def plain(value):
        return " ".join(display(value).split()) if isinstance(value, str) else ""

    raw = compiler.raw.get(qid, {})
    live = _single_entry(text)
    draft = _single_entry(raw.get("QuestionText_Unsafe"))
    if (not live or not draft or live[1] == draft[1] or text != raw.get("QuestionText")
            or not compiler.closed_inventory or compiler.duplicate_qids
            or (live[1], live[2], None) in answers
            or not isinstance(answers.get((draft[1], draft[2], None)), str)):
        return

    def slots(block):
        if (not block or compiler.block_placements[block.id] != 1 or not uses_source_order(block)
                or (block.raw.get("Options") or {}).get("Looping")):
            return []
        if any(e.kind == "question" and e.question_id not in compiler.raw for e in block.elements):
            return []
        return [e.question_id for e in block.elements]

    pending = [compiler.source.flow]
    while pending:
        node = pending.pop()
        pending.extend(node.children)
        if (node.type != "randomizer" or not node.id or node.randomizer.present != 1
                or node.randomizer.evenly is None or not compiler.plain_draw(node)
                or any(not c.id for c in node.children) or len({c.id for c in node.children}) != 2
                or len(node.children) != 2
                or any(c.type not in ("block", "standard") or c.children for c in node.children)):
            continue
        left, right = [slots(compiler.blocks.get(c.block_id)) for c in node.children]
        if qid in right:
            left, right = right, left
        if qid not in left or draft[1] not in left or len(left) != len(right):
            continue
        start, end = left.index(draft[1]), left.index(qid)
        other, witness = right[start], right[end]
        if (start >= end or None not in left[start:end]
                or any(compiler.question_placements[k] != 1 or k not in compiler.raw
                       for k in (draft[1], qid, other, witness))
                or live[1] != other and (live[1] in compiler.raw or compiler.question_placements[live[1]])):
            return

        def shape(keys):
            return [(compiler.raw[k].get("QuestionType"), compiler.raw[k].get("Selector"))
                    if k is not None else None for k in keys]

        if shape(left) != shape(right):
            return
        entry, twin, example = (compiler.raw[k] for k in (draft[1], other, witness))
        if (entry.get("QuestionType") != "TE" or entry.get("Selector") not in ("SL", "ML", "ESTB")
                or any(r.get("DisplayLogic") or r.get("QuestionText_Safe")
                       or r.get("DataVisibility") not in (None, {"Hidden": False, "Private": False})
                       for r in (entry, twin, raw, example))):
            return
        # The translated introductions can differ after the editor's
        # abbreviated description. Require the same original question.
        original = entry.get("QuestionText_Unsafe")
        if (not isinstance(original, str) or not plain(original)
                or plain(original) != plain(twin.get("QuestionText_Unsafe") or "")):
            return
        a, b = (plain(r.get("QuestionText") or "") for r in (entry, twin))
        if not a or not b:
            return
        if a != b:
            prefix = plain(entry.get("QuestionDescription") or "").removesuffix("...")
            # Also require a matching final instruction after the shared prefix.
            _, sep, ending = a.rpartition(". ")
            if (not prefix or not entry["QuestionDescription"].endswith("...")
                    or not sep or not ending or not b.endswith(sep + ending)
                    or not a.startswith(prefix) or not b.startswith(prefix)
                    or entry.get("QuestionDescription") != twin.get("QuestionDescription")):
                return

        def parts(match):
            return (plain(match.string[:match.start()]).rstrip("."), plain(match.string[match.end():]))

        for field, match in (("QuestionText", live), ("QuestionText_Unsafe", draft)):
            proof = _single_entry(example.get(field))
            if not proof or proof[1] != other or not any(parts(match)) or parts(match) != parts(proof):
                return
        token = "${q://" + draft[1] + "/ChoiceTextEntryValue}"
        return (text[:live.start()] + token + text[live.end():], dict(
            referenced_id=live[1], local_id=draft[1], witness_id=witness,
            witness_entry=other, draw_id=node.id,
        ))


def distinct_labels(left, right):
    """Prove the labels stay distinct for all values of the referenced answers."""
    # Different fixed lengths remain different if the same substitutions occur.
    if sorted(left[1::2]) == sorted(right[1::2]):
        if sum(map(len, left[::2])) != sum(map(len, right[::2])):
            return True
    # Remove equal leading or trailing substitutions with their adjacent text.
    while len(left) > 2 and len(right) > 2 and left[:2] == right[:2]:
        left, right = left[2:], right[2:]
    while len(left) > 2 and len(right) > 2 and left[-2:] == right[-2:]:
        left, right = left[:-2], right[:-2]
    if len(left) == len(right) == 1:
        return left != right
    return (
        not (left[0].startswith(right[0]) or right[0].startswith(left[0]))
        or not (left[-1].endswith(right[-1]) or right[-1].endswith(left[-1]))
    )


def pipe_choices(choices, answers, *, used_as_keys, expanded=False):
    if not any(isinstance(c.text, str) and "${q://" in c.text for c in choices):
        return choices
    # An option can combine pictures with piped prices. Its text representation
    # carries only the URLs. Keep the reference for review until the option can
    # display the original media alongside the entered amount.
    if any(re.search(r"<(?:img|iframe|audio|video|object|embed)\b", str(c.text), re.I) for c in choices):
        return choices
    bound = [replace(choice, text=pipe_text(choice.text, answers, expanded=expanded)) for choice in choices]
    if used_as_keys:
        # EDSL records these answers by displayed label. A skipped or repeated
        # answer must not collapse two distinct source rows into a single key.
        parts = [_SUBSTITUTION.split(display(choice.text)) for choice in bound]
        if any("${q://" in str(choice.text) for choice in bound) or any(
            not "".join(label[::2]).strip() for label in parts
        ) or any(not distinct_labels(a, b) for a, b in combinations(parts, 2)):
            return choices
    return bound


_FIELD = re.compile(r"\$\{e://Field/([^{}]+)\}")


def ranked_entry_matrix(q, raw, answers):
    """Keep the row and column IDs fixed when either caption names a ranked entry."""
    if (raw.get("Selector") != "Likert" or raw.get("SubSelector") != "MultipleAnswer"
            or not q.choices or not q.scale or (q.validation and q.validation.force_response)
            or any(raw.get(k) for k in (
                "DefaultChoices", "ChoiceDisplayLogic", "AnswerDisplayLogic", "AnswerRandomization",
                "DynamicChoices", "DynamicAnswers", "ChoiceRandomization", "GradingData", "SkipLogic",
            ))):
        return None
    pipes = {key: value for key, value in answers.items() if isinstance(value, FirstRankedEntry)}
    if not pipes:
        return None
    rows, columns = {}, {}
    changed = False
    for key, choices, labels, prefix in (("Choices", q.choices, rows, "row_"), ("Answers", q.scale, columns, "column_")):
        definitions = raw.get(key)
        if not isinstance(definitions, dict) or set(definitions) != {c.id for c in choices}:
            return None
        for choice in choices:
            text = choice.text
            if (not re.fullmatch(r"[0-9]+", choice.id)
                    or definitions[choice.id] != {"Display": text} or not isinstance(text, str)
                    or _ACTIVE.search(unescape(text)) or re.search(r"<img\b|{{|{%|{#|\$e{", unescape(text), re.I)):
                return None
            label = pipe_text(display(text), pipes, keyed_label=True)
            if not label or "${" in label or label.count("{{") != text.count("${"):
                return None
            labels[prefix + choice.id] = label
            changed |= "${" in text
    return (rows, (list(columns), columns)) if changed else None


def stable_choice_labels(q, raw, answers, fields, eligible_fields, *, budget_inputs=False):
    """Translate text-only labels while keeping a fixed inventory of answer keys."""
    definitions = raw.get("Choices")
    single_choice = (
        q.type == "single_choice" and raw.get("QuestionType") == "MC"
        and raw.get("Selector") in ("SAVR", "SAHR", "SACOL", "DL")
    )
    matrix = (
        q.type == "matrix_single" and raw.get("QuestionType") == "Matrix"
        and raw.get("Selector") == "Likert" and raw.get("SubSelector") == "SingleAnswer"
    )
    budget = (
        raw.get("QuestionType") == "CS" and raw.get("Selector") in ("VR", "HR", "VRTL", "HRTL")
        and raw.get("SubSelector") == "TX" and (not raw.get("Randomization") or shuffles_budget(raw))
        and q.validation and isinstance(q.validation.raw, dict)
        and q.validation.raw.get("Type") == "ChoicesTotal"
    )
    if (
        not (single_choice or budget or matrix)
        or not isinstance(definitions, dict) or len(definitions) != len(q.choices)
        or set(definitions) != {c.id for c in q.choices}
        or any(not re.fullmatch(r"[0-9]+", c.id) for c in q.choices)
        or any(not isinstance(v, dict)
               or (v.get("TextEntry") and not (
                   (single_choice and v.get("TextEntryValidation") in (None, "", "None"))
                   or (budget and budget_inputs)
               ))
               or v.get("DisplayLogic") or v.get("Image") for v in definitions.values())
        or any(raw.get(k) for k in (
            "DefaultChoices", "ChoiceDisplayLogic", "DynamicChoices", "DynamicChoicesData",
            "ChoiceRandomization", "DynamicAnswers", "DynamicAnswersData",
        ))
        # A radio label changes only its presentation. Keep the original
        # choice IDs for grading and leave score translation to the score compiler.
        or (raw.get("GradingData") and not single_choice)
        or f"q://{q.id}/" in str(raw.get("DisplayLogic"))
    ):
        return None

    def substitute(match):
        key = match[1]
        if key not in eligible_fields or key not in fields:
            return match[0]
        return "{{ " + fields[key][0] + ".answer | verbatim }}"

    labels = {}
    for choice in q.choices:
        text = choice.text
        if not isinstance(text, str):
            return None
        plain = display(text)
        tokens = re.findall(r"\$\{[^{}]*\}", text)
        if (
            _ACTIVE.search(unescape(text)) or re.search(r"<img\b", unescape(text), re.I)
            or any(t in v for v in (unescape(text), plain) for t in ("{{", "{%", "{#", "$e{"))
            or tokens != re.findall(r"\$\{[^{}]*\}", plain)
            or len(tokens) != text.count("${")
        ):
            return None
        resolved = pipe_text(text, answers or {}, keyed_label=single_choice)
        value = display(_FIELD.sub(substitute, resolved))
        # On horizontal radio scales only the anchors may carry captions.
        # Preserve every intermediate response by ID, including a literal
        # nonbreaking space. Never interpret a failed substitution as blank.
        blank_tick = (
            single_choice and raw["Selector"] == "SAHR"
            and choice.id not in (q.choices[0].id, q.choices[-1].id)
            and not unescape(text).strip() and not tokens
            and not any(c.get("TextEntry") for c in definitions.values())
        )
        if "${" in value or (not value and not blank_tick) or value.count("{{") != len(tokens):
            return None
        labels["choice_" + choice.id] = value
    return labels


def _label_domains(keys, fields, guaranteed, assigned_rows):
    """Project each draw onto the referenced columns that are still current."""
    remaining = set(keys)
    for names, rows in assigned_rows:
        columns = sorted(
            key for key in remaining.intersection(names)
            if fields[key][0] == names[key]
        )
        if len(columns) < 2:
            continue
        remaining.difference_update(columns)
        yield columns, {tuple(row[key] for key in columns) for row in rows}
    for key in sorted(remaining):
        yield (key,), [(value,) for value in guaranteed[key]]


def emphasized_label(value):
    """Only passive inline bold text that Jinja can display as a plain answer key."""
    from jinja2.filters import do_striptags

    if not isinstance(value, str) or "<" not in value or not re.fullmatch(
        r"(?:[^<>]|<strong>[^<>]+</strong>|<b>[^<>]+</b>)+", value, re.I
    ):
        return False
    plain = do_striptags(value)
    return bool(plain) and not re.search(r"[{}<>]", plain) and plain == display(value)


def pipe_field_labels(choices, fields, guaranteed, assigned_rows=()):
    """Bind earlier literal fields only when the displayed answer keys stay unique."""
    from itertools import product
    from math import prod

    texts = [display(c.text) for c in choices]
    if any(
        re.search(r"<(?:img|iframe|audio|video|object|embed)\b", str(c.text), re.I)
        or _FIELD.findall(str(c.text)) != _FIELD.findall(text)
        or "${" in _FIELD.sub("", text)
        or "{{" in text
        for c, text in zip(choices, texts)
    ):
        return choices
    keys = sorted({key for text in texts for key in _FIELD.findall(text)})
    if not keys:
        return choices
    formatted = set()
    for key in keys:
        domain = guaranteed.get(key)
        if not domain or key not in fields or fields[key][1] != domain:
            return choices
        for value in domain:
            if emphasized_label(value):
                formatted.add(key)
            elif not isinstance(value, str) or re.search(r"[{}<>]", value):
                return choices
        if key in formatted and any(
            "<" not in v and (unescape(v) != v or " ".join(v.split()) != v) for v in domain
        ):
            return choices

    # Combine independent draws, keeping fields assigned together on one row.
    groups, domains = zip(*_label_domains(keys, fields, guaranteed, assigned_rows))
    if prod(map(len, domains)) * len(texts) > 4096:
        return choices
    for values in product(*domains):
        row = {
            key: display(value) if key in formatted else value
            for columns, selected in zip(groups, values)
            for key, value in zip(columns, selected)
        }
        labels = {
            " ".join(_FIELD.sub(lambda m: row[m[1]], text).split())
            for text in texts
        }
        if "" in labels or len(labels) != len(texts):
            return choices

    def substitute(match):
        strip = " | striptags" if match[1] in formatted else ""
        return "{{ " + fields[match[1]][0] + ".answer" + strip + " | verbatim }}"

    return [replace(c, text=_FIELD.sub(substitute, c.text)) for c in choices]
