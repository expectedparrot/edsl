"""Recognize an isolated transposition in a declared survey clock screen."""

CLOCK = "Q_TotalDuration"


def clock_transposition(field):
    """Only an adjacent swap within Duration, preserving the reserved prefix."""
    if not isinstance(field, str) or len(field) != len(CLOCK):
        return False
    return any(
        field == CLOCK[:i] + CLOCK[i : i + 2][::-1] + CLOCK[i + 2 :]
        for i in range(len("Q_Total"), len(CLOCK) - 1)
    )


def _strings(value):
    if isinstance(value, dict):
        for key, entry in value.items():
            yield key
            yield from _strings(entry)
    elif isinstance(value, list):
        for entry in value:
            yield from _strings(entry)
    elif isinstance(value, str):
        yield value


def inferred_clock(compiler, node, test):
    """A declaration, the reason written on exit and the screen must agree."""
    operand = test.get("LeftOperand")
    if (
        not clock_transposition(operand)
        or compiler.scripted
        or not compiler.source_data
    ):
        return False
    root = compiler.source.flow
    if (
        root.type != "root"
        or not root.children
        or root.children[0].type != "embedded_data"
        or not any(child is node for child in root.children[1:])
        or len(node.children) != 2
    ):
        return False
    tag, exit_node = node.children
    if tag.type != "embedded_data" or exit_node.type != "end_survey":
        return False
    fields = tag.raw.get("EmbeddedData")
    if (
        not isinstance(fields, list)
        or not fields
        or not all(
            isinstance(f, dict)
            and f.get("Type") == "Custom"
            and isinstance(f.get("Value"), str)
            and f.get("Field") in ("term", "gc")
            for f in fields
        )
    ):
        return False
    reasons = {f["Field"]: f["Value"] for f in fields}
    if (
        len(reasons) != len(fields)
        or reasons.get("term", "").casefold() != "speeder"
        or ("gc" in reasons and not reasons["gc"].isdecimal())
    ):
        return False
    options = exit_node.raw.get("Options")
    if (
        not isinstance(options, dict)
        or options.get("ResponseFlag") != "Screened"
        or options.get("CountQuotas") != "No"
        or options.get("IgnoreResponse") != "Yes"
    ):
        return False

    # No dynamic field writers or competing declarations. A second reference
    # (even in an unused block) may indicate a genuine external input.
    pending = [root]
    while pending:
        step = pending.pop()
        if step.type not in {
            "root",
            "embedded_data",
            "standard",
            "block",
            "branch",
            "randomizer",
            "end_survey",
        }:
            return False
        pending.extend(step.children)
    initial = root.children[0].raw.get("EmbeddedData")
    if not isinstance(initial, list):
        return False
    declarations = [
        field
        for field in initial
        if isinstance(field, dict) and field.get("Field") == CLOCK
    ]
    if len(declarations) != 1:
        return False
    declaration = declarations[0]
    if declaration.get("Type") != "Recipient" or "Value" in declaration:
        return False
    description = test.get("Description", "")
    if not isinstance(description, str) or (description and operand not in description):
        return False
    references = [
        value.casefold()
        for value in _strings(compiler.source_data)
        if isinstance(value, str) and "q_total" in value.casefold()
    ]
    original_uses = sum(v.count(operand.casefold()) for v in references)
    clock_uses = sum(v.count(CLOCK.casefold()) for v in references)
    return original_uses == 1 + bool(description) and clock_uses == 1 + (
        declaration.get("Description") == CLOCK
    )
