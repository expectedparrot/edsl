"""Static answer labels containing literal text and scenario pictures."""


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


def _checked_option_content(options, content):
    """Each static answer key owns a sequence of literal text and scenario pictures."""
    from copy import deepcopy
    from .exceptions import QuestionValueError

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
                    if isinstance(part, dict):
                        yield part["field"]

    def _all_text(self):
        return super()._all_text() + "".join(
            "{{ scenario." + field + " }}" for field in self.option_image_fields()
        )
