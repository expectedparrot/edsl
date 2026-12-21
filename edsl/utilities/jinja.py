"""Shared sandboxed rendering for templates supplied in EDSL objects."""

from jinja2 import Environment
from jinja2.nativetypes import NativeCodeGenerator, NativeEnvironment, NativeTemplate
from jinja2.runtime import Macro
from jinja2.sandbox import SandboxedEnvironment, safe_range
from jinja2.utils import Namespace
from types import BuiltinMethodType, MethodType

from .verbatim import verbatim


def write_in_text(answer, label):
    """Extract one inline write-in from a single or multiple selection."""
    if not isinstance(label, str) or not label:
        return ""
    values = answer if isinstance(answer, list) else [answer]
    prefix = label + ":"
    for value in values:
        if isinstance(value, str) and value.startswith(prefix):
            # Remove only the delimiter space. The rest is respondent text.
            return value[len(prefix):].removeprefix(" ")
    return ""


def selected_choice(answer, write_ins, use_text=False):
    """Render a single selection, optionally substituting its entered detail."""
    if not isinstance(answer, str) or not isinstance(write_ins, (tuple, list)):
        return ""
    for label in write_ins:
        if isinstance(label, str) and label and answer.startswith(label + ":"):
            detail = write_in_text(answer, label)
            return detail if use_text and detail else label
    return answer


def selected_choices(answer, options, write_ins=(), use_text=False):
    """Recall checkbox values in a fixed displayed order, independent of click order."""
    if not isinstance(answer, list) or not isinstance(options, (list, tuple)):
        return ""
    if not isinstance(write_ins, (list, tuple)) or not all(isinstance(x, str) for x in options):
        return ""
    selected = {}
    for value in answer:
        if not isinstance(value, str):
            return ""
        label = value if value in options else selected_choice(value, write_ins)
        if label not in options or label in selected:
            return ""
        selected[label] = selected_choice(value, write_ins, True) if use_text and label != value else label
    return ", ".join(selected[key] for key in options if key in selected)


def ranked_card_labels(values, write_ins, use_text=False):
    """Keep rank order while routing on card identities or piping entered details."""
    if not isinstance(values, list) or not isinstance(write_ins, (list, tuple)):
        return []
    labels = []
    for value in values:
        if not isinstance(value, str):
            return []
        for label in write_ins:
            if isinstance(label, str) and value.startswith(label + ": "):
                value = value[len(label) + 2:] if use_text else label
                break
        labels.append(value)
    return labels


def single_ranked_choice(answer):
    """Return the sole assigned label. Empty or ambiguous responses have no label."""
    if not isinstance(answer, dict) or not all(isinstance(v, list) for v in answer.values()):
        return ""
    labels = [item for group in answer.values() for item in group]
    return labels[0] if len(labels) == 1 and isinstance(labels[0], str) else ""


def ranked_selection(answer, write_ins, one_group, use_text=False):
    """A single group has an unambiguous order. Across groups require one card."""
    if one_group:
        if not isinstance(answer, dict) or len(answer) != 1:
            return ""
        items = next(iter(answer.values()))
    else:
        items = [single_ranked_choice(answer)]
    return ", ".join(ranked_card_labels(items, write_ins, use_text))


def first_ranked_choice(answer, options):
    """Read a full EDSL ranking or Coopr's one-based positions by label."""
    if not isinstance(options, (list, tuple)) or not options or not all(
        isinstance(label, str) for label in options
    ):
        return ""
    if isinstance(answer, dict):
        if any(type(position) is not int for position in answer.values()):
            return ""
        if sorted(answer.values()) != list(range(1, len(options) + 1)):
            return ""
        order = sorted(answer, key=answer.get)
    elif isinstance(answer, list) and all(isinstance(label, str) for label in answer):
        order = answer
    else:
        return ""
    if len(order) != len(options) or len(set(order)) != len(order) or set(order) != set(options):
        return ""
    return order[0]


def preferred_row(rows, ranking=None, excluded=None, ranked=False):
    """Take the sole eligible row or the first of several, unless explicitly excluded."""
    if not isinstance(rows, (list, tuple)) or not rows:
        return ""
    if ranked:
        chosen = first_ranked_choice(ranking, rows) if len(rows) > 1 else ""
    else:
        chosen = rows[0] if len(rows) == 1 else ""
    return "" if chosen == excluded else chosen


def table_entry(answer, row, column, field):
    """Read one submitted side-by-side text field. Skipped cells yield blank text."""
    for key in (row, column, field):
        if not isinstance(answer, dict) or not isinstance(key, str):
            return ""
        answer = answer.get(key)
    return answer if isinstance(answer, str) else ""


def matrix_answer(answer, row, values):
    """Look up a submitted single-answer cell by row key and scale label."""
    if not isinstance(answer, dict) or not isinstance(row, str) or not isinstance(values, dict):
        return ""
    label = answer.get(row)
    value = values.get(label) if isinstance(label, str) else None
    return value if isinstance(value, str) else ""


def matrix_rows_for(answer, column, rows):
    """Format matching rows for use in a prompt."""
    return ", ".join(matrix_row_options(answer, column, rows))


def matrix_row_options(answer, column, rows):
    """Keep each matching row intact, including commas and partial checkbox answers."""
    if not isinstance(answer, dict) or not isinstance(column, str) or not isinstance(rows, (tuple, list)):
        return []
    matched = []
    for row in rows:
        if not isinstance(row, str):
            continue
        cell = answer.get(row)
        if cell == column or (isinstance(cell, list) and column in cell):
            matched.append(row)
    return matched


def _answer_decimal(value):
    from decimal import Decimal
    import re

    if type(value) not in (str, int, float) or (type(value) is int and value.bit_length() > 214):
        return None
    text = str(value).strip()
    if len(text) <= 64 and re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", text):
        return Decimal(text)
    return None


def _decimal_label(value):
    if not value:
        return "0"
    result = format(value, "f")
    return result.rstrip("0").rstrip(".") if "." in result else result


def budget_amount(answer, option, index):
    """Read a typed budget entry by key or its position in a fixed model vector.

    A missing entry is distinct from an explicit zero. Never identify a
    keyed entry by its submission order.
    """
    if isinstance(answer, dict):
        value = answer.get(option)
    elif isinstance(answer, (list, tuple)) and answer:
        if all(isinstance(row, dict) and len(row) == 1 for row in answer):
            values = [row[option] for row in answer if option in row]
            if len(values) != 1:
                return ""
            value = values[0]
        elif (
            type(index) is int and 0 <= index < len(answer)
            and not any(isinstance(row, dict) for row in answer)
        ):
            value = answer[index]
        else:
            return ""
    else:
        return ""
    number = _answer_decimal(value)
    return "" if number is None or number < 0 else _decimal_label(number)


def rounded_draw(value, low, high, places):
    """Scale a saved unit draw, then round once in decimal arithmetic."""
    from decimal import Decimal, ROUND_HALF_UP, localcontext

    # Small unit draws can have scientific notation in Python. Accept the
    # native number here without extending the grammar of text answers.
    if type(value) not in (int, float) or not 0 <= value < 1:
        return ""
    lo, hi = _answer_decimal(low), _answer_decimal(high)
    if lo is None or hi is None or lo >= hi or type(places) is not int or not 0 <= places <= 8:
        return ""
    with localcontext() as context:
        context.prec = 192
        y = lo + Decimal(str(value)) * (hi - lo)
        return _decimal_label(y.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))


def answer_scale(value, factor, subtract_from=None, divisor=1, places=None):
    """Display a scaled response. Division requires explicit rounding."""
    from decimal import Decimal, ROUND_HALF_UP, localcontext

    value, factor, divisor = map(_answer_decimal, (value, factor, divisor))
    if value is None or factor is None or not divisor or divisor < 0:
        return ""
    if places is None:
        if divisor != 1:
            return ""
    elif type(places) is not int or not 0 <= places <= 8:
        return ""
    with localcontext() as context:
        # Four bounded decimal operands, with space for the rounding digit.
        context.prec = 320
        result = value * factor
        if subtract_from is not None:
            base = _answer_decimal(subtract_from)
            if base is None:
                return ""
            result = base - result
        if places is not None:
            result = (result / divisor).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
        return _decimal_label(result)


def answer_sum(values):
    """Display a decimal sum only if every submitted operand is numeric."""
    from decimal import Decimal, localcontext

    if not isinstance(values, (list, tuple)) or not 1 <= len(values) <= 128:
        return ""
    with localcontext() as context:
        # Up to 64 digits on either side and three carry digits for 128 terms.
        context.prec = 132
        total = Decimal(0)
        for value in values:
            number = _answer_decimal(value)
            if number is None:
                return ""
            total += number
        return _decimal_label(total)


def image_region_hit(answer, polygons):
    from ..questions.question_image_click import image_region_hit as hit

    return hit(answer, polygons)


_TEXT_FILTERS = {
    "image_region_hit": image_region_hit,
    "verbatim": verbatim,
    "write_in_text": write_in_text,
    "selected_choice": selected_choice,
    "selected_choices": selected_choices,
    "single_ranked_choice": single_ranked_choice,
    "ranked_card_labels": ranked_card_labels,
    "ranked_selection": ranked_selection,
    "first_ranked_choice": first_ranked_choice,
    "matrix_answer": matrix_answer,
    "table_entry": table_entry,
    "matrix_rows_for": matrix_rows_for,
    "matrix_row_options": matrix_row_options,
    "preferred_row": preferred_row,
    "budget_amount": budget_amount,
    "answer_sum": answer_sum,
    "answer_scale": answer_scale,
    "rounded_draw": rounded_draw,
}
_MISSING_TRAIT = object()


_READ_ONLY_METHODS = {
    dict: frozenset({"get", "items", "keys", "values", "copy"}),
    list: frozenset({"count", "index", "copy"}),
    tuple: frozenset({"count", "index"}),
    str: frozenset(
        {
            "capitalize",
            "casefold",
            "count",
            "endswith",
            "find",
            "index",
            "isalnum",
            "isalpha",
            "isascii",
            "isdecimal",
            "isdigit",
            "isidentifier",
            "islower",
            "isnumeric",
            "isprintable",
            "isspace",
            "istitle",
            "isupper",
            "join",
            "lower",
            "lstrip",
            "partition",
            "removeprefix",
            "removesuffix",
            "replace",
            "rfind",
            "rindex",
            "rpartition",
            "rsplit",
            "rstrip",
            "split",
            "splitlines",
            "startswith",
            "strip",
            "swapcase",
            "title",
            "upper",
        }
    ),
}


def _allowed_callable(obj, allowed_methods=()) -> bool:
    # Compare identities, not names or user-controlled attributes. In particular,
    # a live object's method named "get" is not equivalent to dict.get.
    if any(obj is helper for helper in (safe_range, dict, Namespace)):
        return True
    if type(obj) is Macro:
        return True
    if type(obj) is BuiltinMethodType:
        return obj.__name__ in _READ_ONLY_METHODS.get(type(obj.__self__), ())
    if type(obj) is MethodType:
        return any(
            type(obj.__self__) is owner
            and any(obj.__func__ is getattr(owner, name) for name in names)
            for owner, names in allowed_methods
        )
    return False


class EDSLSandboxedEnvironment(SandboxedEnvironment):
    """Deny calls except reviewed template helpers and read-only builtin methods.

    Filters, tests, and explicitly allowed methods are trusted application code.
    This policy does not make arbitrary Python objects safe to expose: properties
    and implicit operations can also execute code.
    """

    def __init__(self, *args, allowed_methods=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.allowed_methods = tuple(allowed_methods)
        self.filters.update(_TEXT_FILTERS)

    def _get_agent_trait(self, obj, attribute):
        # Import lazily: Agent itself uses the shared template environment.
        from ..agents import Agent

        if isinstance(obj, Agent) and isinstance(attribute, str):
            # Agent reserves "name" for metadata, so it cannot be a trait.
            # Reading it must not invoke a potentially stateful traits function.
            if attribute == "name":
                return _MISSING_TRAIT
            traits = obj.traits
            if attribute in traits:
                value = traits[attribute]
            elif attribute == "traits":
                # Reuse this lookup's mapping instead of evaluating the property
                # again through the normal attribute/item fallback.
                value = traits
            else:
                return _MISSING_TRAIT
            if self.is_safe_attribute(obj, attribute, value):
                return value
            return self.unsafe_undefined(obj, attribute)
        return _MISSING_TRAIT

    def getattr(self, obj, attribute):
        """Prefer agent traits over colliding Python attributes in templates."""
        value = self._get_agent_trait(obj, attribute)
        if value is not _MISSING_TRAIT:
            return value
        return super().getattr(obj, attribute)

    def getitem(self, obj, argument):
        """Give bracket notation the same agent-trait precedence as dot notation."""
        value = self._get_agent_trait(obj, argument)
        if value is not _MISSING_TRAIT:
            return value
        return super().getitem(obj, argument)

    def is_safe_callable(self, obj):
        return _allowed_callable(
            obj, self.allowed_methods
        ) and super().is_safe_callable(obj)


class SandboxedNativeEnvironment(EDSLSandboxedEnvironment, NativeEnvironment):
    """Preserve native values while enforcing Jinja's sandbox checks."""


def make_environment(**kwargs) -> SandboxedEnvironment:
    return EDSLSandboxedEnvironment(**kwargs)


def require_sandbox(environment: Environment) -> SandboxedEnvironment:
    if not isinstance(environment, SandboxedEnvironment) or not environment.sandboxed:
        raise ValueError("EDSL template rendering requires a SandboxedEnvironment")
    # An ordinary or custom sandbox override must not restore Jinja's permissive
    # callable default. Intersect policies on an overlay, without mutating the
    # caller's environment or discarding its stricter attribute/call checks.
    restricted = environment.overlay()
    if not _TEXT_FILTERS.keys() <= restricted.filters.keys():
        restricted.filters = {**_TEXT_FILTERS, **restricted.filters}
    original_policy = environment.is_safe_callable
    allowed_methods = getattr(environment, "allowed_methods", ())
    restricted.is_safe_callable = lambda obj: (
        _allowed_callable(obj, allowed_methods) and original_policy(obj)
    )
    return restricted


def make_native_environment(environment=None) -> SandboxedEnvironment:
    if environment is None:
        return SandboxedNativeEnvironment()
    # Retain a caller's filters, undefined behavior, and custom security policy.
    # Constructing a fresh default native environment would discard that policy.
    native = require_sandbox(environment).overlay()
    native.code_generator_class = NativeCodeGenerator
    native.template_class = NativeTemplate
    native.concat = NativeEnvironment.concat
    return native


def safe_template(source: str, **kwargs):
    """Compile a string using a sandbox, including StrictUndefined overrides."""
    return make_environment(**kwargs).from_string(source)
