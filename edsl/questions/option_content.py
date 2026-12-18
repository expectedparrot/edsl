"""Stable answer keys with text, scenario pictures and earlier numbers."""

import math
import re
from collections.abc import Mapping


def _numeric_text(source, answers, entered_texts):
    """Use a verified decimal spelling when available. Never interpret answer text."""
    prior = answers.get(source)
    text = entered_texts.get(source)
    if isinstance(prior, Mapping):
        value = prior.get("answer")
        if text is None:
            text = prior.get("entered_text")
    elif type(prior) in (int, float):
        value = prior
    else:
        from .question_base import QuestionBase

        if not isinstance(prior, QuestionBase):
            return ""
        value = prior.answer
        if text is None:
            text = vars(prior).get("entered_text")
    if type(value) not in (int, float) or (type(value) is float and not math.isfinite(value)):
        return ""
    if (isinstance(text, str)
            and re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", text.strip())
            and float(text) == value):
        return text
    return str(value)


def resolve_numeric_parts(content, answers, entered_texts=None):
    """Resolve only typed references, preserving all keys and image metadata."""
    return {
        key: [
            _numeric_text(part["numeric_answer"], answers, entered_texts or {})
            if isinstance(part, dict) and "numeric_answer" in part else part
            for part in parts
        ]
        for key, parts in content.items()
    }


def checked_option_labels(options, labels, *, incompatible):
    """Fixed keys need exact coverage. A template selects from a named bank."""
    from .exceptions import QuestionValueError

    if (
        incompatible or not isinstance(labels, dict) or not labels
        or not all(isinstance(k, str) and k.strip() and "{" not in k and "}" not in k for k in labels)
        or not all(isinstance(v, str) for v in labels.values())
        or not (isinstance(options, str) or (
            isinstance(options, list) and all(isinstance(k, str) for k in options)
            and set(options) == set(labels)
        ))
    ):
        raise QuestionValueError(
            "option_labels requires one string label per key without enumeration, pictures or sampling."
        )
    return dict(labels)


def _checked_option_content(options, content, *, allow_numbers=True, allow_template=False):
    """Each static answer key owns a sequence of literal text and scenario pictures."""
    from copy import deepcopy
    from .exceptions import QuestionValueError

    dynamic = allow_template and isinstance(options, str) and "{{" in options and "}}" in options
    if dynamic and isinstance(content, dict) and content:
        # Validate the whole bank now. Rendering checks the selected subset.
        options = list(content)
    if (not isinstance(options, list) or not isinstance(content, dict)
            or not all(isinstance(k, str) and k.isascii() and k.isidentifier() for k in content)
            or not all(isinstance(k, str) for k in options)
            or len(set(options)) != len(options) or len(options) > len(content)):
        raise QuestionValueError("option_content requires a unique identifier for every choice.")
    # A prior allocation can supply the option keys. The original question
    # owns the bank and each resolved copy retains only the selected parts.
    if not all(k.startswith("{{") and k.endswith("}}") for k in options):
        if not set(options) <= content.keys():
            raise QuestionValueError("Missing option_content for a displayed choice.")
        content = {k: content[k] for k in options}
    for parts in content.values():
        if not isinstance(parts, list) or not parts:
            raise QuestionValueError("Each option_content entry needs a list of text or picture parts.")
        visible = False
        for part in parts:
            if isinstance(part, str):
                if any(mark in part for mark in ("{{", "{%", "{#")):
                    raise QuestionValueError("option_content text must be literal.")
                visible |= bool(part.strip())
                continue
            if allow_numbers and isinstance(part, dict) and part.keys() == {"numeric_answer"}:
                source = part["numeric_answer"]
                if not isinstance(source, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", source):
                    raise QuestionValueError("Expected an earlier numerical question name.")
                # Keep a visible label or picture even when an answer is absent.
                continue
            field = part.get("field") if isinstance(part, dict) else None
            if (not isinstance(field, str) or not field.isascii() or not field.isidentifier()
                    or field.startswith("_") or field == "all"
                    or part.keys() - {"field", "width", "height", "alt"}
                    or not isinstance(part.get("alt", ""), str)
                    or any(type(part[k]) is not int or part[k] <= 0
                           for k in ("width", "height") if k in part)):
                raise QuestionValueError("Expected a public scenario picture field and optional alt, width and height.")
            visible = True
        if not visible:
            raise QuestionValueError("An option needs visible text or a picture.")
    return deepcopy(content)


class OptionContentMixin:
    """Discover the files belonging to the current, possibly sampled, options."""

    @property
    def option_content(self):
        """Static display parts by answer key."""
        return getattr(self, "_option_content", None)

    def option_image_fields(self, options=None):
        if self.option_content:
            for option in self.option_content if options is None else options:
                for part in self.option_content[option]:
                    if isinstance(part, dict) and "field" in part:
                        yield part["field"]

    def _all_text(self):
        dependencies = "".join(
            "{{ " + part["numeric_answer"] + ".answer }}"
            for parts in (self.option_content or {}).values() for part in parts
            if isinstance(part, dict) and "numeric_answer" in part
        )
        return super()._all_text() + dependencies + "".join(
            "{{ scenario." + field + " }}" for field in self.option_image_fields()
        )
