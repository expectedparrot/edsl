"""Resolve public persona spellings at input boundaries."""


def stored_column_name(column: str) -> str:
    if column.startswith("persona."):
        return "agent." + column.removeprefix("persona.")
    return column


def add_persona_alias(context: dict) -> None:
    """Expose the respondent under either name, preserving explicit bindings."""
    if "agent" in context:
        context.setdefault("persona", context["agent"])
