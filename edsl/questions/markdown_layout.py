"""Formatting primitives for the read-only Markdown questionnaire."""

import re
from dataclasses import dataclass
from html import escape

from ..utilities.simple_table import simple_table


@dataclass(frozen=True)
class AnswerView:
    """Display settings shared by question-specific Markdown renderers."""

    option_notes: dict[int, str] | None
    expand_options: bool


def text(value):
    """Keep authored text literal, including unresolved survey piping."""
    value = escape(str(value), quote=False)
    # Underscores inside identifiers are literal in Markdown (and in EDSL piping).
    value = re.sub(r"([\\`*\[\]~|])", r"\\\1", value)
    return re.sub(r"(?<!\w)_|_(?!\w)", r"\\_", value)


def question_text(source: str) -> str:
    """Highlight authored Jinja tags without substituting or executing them."""
    if "{{" not in source and "{%" not in source:
        return text(source)

    from jinja2 import TemplateSyntaxError
    from ..utilities.jinja import make_environment

    # The lexer normalizes line endings and can discard whitespace for trim tags.
    # Locate tokens in the original prose so that whitespace outside tags survives.
    source = source.replace("\r\n", "\n").replace("\r", "\n")
    cursor = 0
    start = 0
    spans = []
    try:
        for _, kind, value in make_environment(keep_trailing_newline=True).lex(source):
            offset = source.index(value, cursor)
            cursor = offset + len(value)
            if kind in ("variable_begin", "block_begin", "raw_begin", "raw_end"):
                start = offset
            if kind in ("variable_end", "block_end", "raw_begin", "raw_end"):
                end = offset + len(value.rstrip())
                # Touching Markdown delimiters would otherwise become one backtick run.
                if spans and spans[-1][1] == start:
                    start = spans.pop()[0]
                spans.append((start, end))
    except TemplateSyntaxError:
        return text(source)

    output = []
    cursor = 0
    for start, end in spans:
        output.append(text(source[cursor:start]))
        tag = source[start:end].replace("\n", " ")
        longest = max((len(run) for run in re.findall(r"`+", tag)), default=0)
        fence = "`" * (longest + 1)
        output.append(f"{fence}{tag}{fence}")
        cursor = end
    output.append(text(source[cursor:]))
    return "".join(output)


def lines(values):
    """Use hard breaks so terminal and browser Markdown keep one item per line."""
    return "  \n".join(values)


def bounds(lower, upper):
    if lower is not None and upper is not None:
        return f" ({text(lower)} to {text(upper)})"
    if lower is not None:
        return f" (at least {text(lower)})"
    if upper is not None:
        return f" (at most {text(upper)})"
    return ""


def select_count(lower, upper):
    if lower == upper and lower is not None:
        return f"Select exactly {lower}."
    if lower and upper is not None:
        return f"Select {lower} to {upper}."
    if lower:
        return f"Select at least {lower}."
    if upper is not None:
        return f"Select up to {upper}."
    return "Select all that apply."


def option_text(value, labels):
    result = text(value)
    # A template names the whole mapping, so no option can be matched to a label yet.
    if labels and not isinstance(labels, str):
        label = labels.get(value, labels.get(str(value)))
        if label is not None:
            result += f" — {text(label)}"
    return result


def with_piped_labels(rendered, question):
    """Show a whole-mapping label template, which belongs to no single option."""
    labels = getattr(question, "option_labels", None)
    if isinstance(labels, str) and labels:
        return f"{rendered}\n\n**Labels** — {text(labels)}"
    return rendered


def options(question, marker, notes=None):
    values = question.question_options
    if isinstance(values, (str, dict)):
        result = f"Options from {option_list(values)}"
        other = getattr(question, "other_option_text", None)
        if other is not None:
            result += f"  \n{marker} {text(other)} ______"
        return with_piped_labels(result, question)
    values = list(values)
    other = getattr(question, "other_option_text", None)
    if other is not None and other not in values:
        values.append(other)
    labels = getattr(question, "option_labels", None) or {}
    rows = []
    groups = getattr(question, "option_groups", None)
    for index, value in enumerate(values):
        if groups and (index == 0 or groups[value] != groups[values[index - 1]]):
            rows.append(f"**{text(groups[value])}**")
        row = f"{marker} {option_text(value, labels)}"
        if other is not None and value == other:
            row += " ______"
        if notes and index in notes:
            row += f" → {notes[index]}"
        rows.append(row)
    return with_piped_labels(lines(rows), question)


def single_choice(question, view):
    if getattr(question, "probabilistic_response", None) is not None:
        return "Allocate probabilities totaling 1.\n\n" + options(question, "·")
    return options(question, "○", view.option_notes)


def option_list(values, labels=None):
    if isinstance(values, str):
        return text(values)
    if isinstance(values, dict):
        return ", ".join(text(v) for v in [values["from"], *values.get("add", [])])
    return ", ".join(option_text(v, labels) for v in values)


def fill_in_table(headers, values):
    """Leave one empty answer cell beside each authored item or price."""
    if not isinstance(values, list):
        return f"**{headers[0]}** — {option_list(values)}"
    rows = [(" ".join(text(value).splitlines()), "") for value in values]
    return simple_table(headers, rows, fmt="pipe")


def ordinal(number):
    if 11 <= number % 100 <= 13:
        return f"{number}th"
    suffix = {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    return f"{number}{suffix}"


def matrix(question, instruction, marker="○"):
    """Render the response grid, leaving piped axes unresolved."""
    rows = question.question_items
    choices = question.question_options
    labels = question.option_labels
    with_text = getattr(question, "items_with_text", ())
    row_labels = getattr(question, "item_labels", None) or {}
    column_labels = getattr(question, "column_labels", None) or {}
    cell_labels = getattr(question, "cell_labels", None) or {}
    if not isinstance(rows, list) or not isinstance(choices, list):
        parts = [
            instruction,
            f"**Rows** — {option_list(rows)}",
            f"**Options** — {option_list(choices, labels)}",
        ]
        for name, shown in (("Row labels", row_labels), ("Option labels", column_labels)):
            if shown:
                pairs = "; ".join(f"{text(k)}: {text(v)}" for k, v in shown.items())
                parts.append(f"**{name}** — {pairs}")
        if with_text:
            parts.append(f"**Text response** — {option_list(with_text)}")
        return with_piped_labels("\n\n".join(parts), question)

    # Keep a cell on one line and give even one-character headings a Markdown delimiter.
    headers = [
        "Item",
        *(
            " ".join(
                option_text(column_labels.get(v, v), labels).splitlines()
            ).ljust(3)
            for v in choices
        ),
    ]
    if with_text:
        headers.append("Additional text")
    cells = []
    for row in rows:
        response_cells = [marker] * len(choices)
        if cell_labels:
            response_cells = [
                " ".join([marker, *text(cell_labels[row][choice]).splitlines()])
                for choice in choices
            ]
        if getattr(question, "cell_content", None):
            response_cells = [
                marker + " " + "".join(
                    text(" ".join(part.splitlines())) if isinstance(part, str)
                    else text(part.get("alt") or part["field"])
                    for part in question.cell_content[row][choice]
                )
                for choice in choices
            ]
        label = row_labels.get(row, row)
        if getattr(question, "item_content", None):
            label = "".join(
                part if isinstance(part, str) else part.get("alt") or part["field"]
                for part in question.item_content[row]
            )
        cells_for_row = [" ".join(text(label).splitlines())] + response_cells
        if with_text:
            cells_for_row.append("Free text" if row in with_text else "")
        cells.append(cells_for_row)
    return with_piped_labels(
        instruction + "\n\n" + simple_table(headers, cells, fmt="pipe"), question
    )
