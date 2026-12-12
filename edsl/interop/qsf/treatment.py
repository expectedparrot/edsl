"""Recognize literal Qualtrics treatment tuples and equality predicates over those fields."""

from collections import Counter
import json


def writer_counts(flow):
    counts = Counter()
    pending = [flow]
    while pending:
        node = pending.pop()
        pending.extend(node.children)
        for field in node.raw.get("EmbeddedData") or []:
            if isinstance(field, dict) and isinstance(field.get("Field"), str):
                counts[field["Field"]] += 1
    return counts


def initial_literals(node, writers):
    """Read a root declaration whose only actions are static writes or recipient inputs."""
    if node.type != "embedded_data" or node.children or node.raw.get("BranchLogic"):
        return None
    fields = node.raw.get("EmbeddedData")
    if not isinstance(fields, list):
        return None
    row = {}
    for field in fields:
        if not isinstance(field, dict):
            return None
        key, value = field.get("Field"), field.get("Value")
        if field.get("Type") == "Recipient" and value is None:
            continue
        if (
            field.get("Type") not in (None, "Custom")
            or field.get("VariableType") not in (None, "String", "Nominal")
            or field.get("DataVisibility")
            or field.get("AnalyzeText") not in (None, False)
            or not isinstance(key, str)
            or not key.isidentifier()
            or key.startswith("_")
            or key in {"scenario", "agent", "model", "shared_state"}
            or writers[key] != 1
            or not isinstance(value, str)
            or value.strip() != value
            or any(token in value for token in ("{", "}", "<"))
        ):
            return None
        row[key] = value
    return row


def treatment_rows(node, writers, *, scenario_rows=False):
    if node.randomizer.present != 1 or len(node.children) < 2:
        raise ValueError("selection count is not one of two or more alternatives")
    if not scenario_rows and node.randomizer.evenly is not False:
        raise ValueError("even presentation requires allocation across interviews")
    rows = []
    literal_types = (None, "String", "Nominal") if scenario_rows else (None, "String")
    for child in node.children:
        if (
            child.type != "embedded_data"
            or child.children
            or child.raw.get("BranchLogic")
        ):
            raise ValueError("arm contains additional flow")
        row = {}
        for field in child.raw.get("EmbeddedData") or []:
            if not isinstance(field, dict):
                raise ValueError("unrecognized embedded field")
            name, value = field.get("Field"), field.get("Value")
            if not isinstance(name, str) or not name or name in row:
                raise ValueError("missing or repeated field in arm")
            if (
                field.get("Type") not in (None, "Custom")
                or field.get("VariableType") not in literal_types
            ):
                raise ValueError("field type requires translation")
            if not isinstance(value, str) or not value or value.strip() != value:
                raise ValueError("field value is not a nonempty literal string")
            if any(token in value for token in ("${", "{{", "{%", "{#", "<", "}}")):
                raise ValueError("field value contains markup or dynamic text")
            if scenario_rows:
                if field.get("DataVisibility") or field.get("AnalyzeText") not in (
                    None,
                    False,
                ):
                    raise ValueError(
                        "field visibility or analysis settings require review"
                    )
                if not name.isidentifier() or name.startswith("_"):
                    raise ValueError("field name requires manual scenario binding")
                row[name] = value
                continue
            try:
                float(value)
            except ValueError:
                pass
            else:
                raise ValueError("native compute would coerce a numeric-looking string")
            row[name] = value
        if not row or (rows and row.keys() != rows[0].keys()):
            raise ValueError("arms write different sets of fields")
        rows.append(row)
    if any(writers[field] != len(rows) for field in rows[0]):
        raise ValueError("field is also written elsewhere")
    return rows


def field_template(draw_name, values):
    # Use a single persisted draw to choose an entire tuple, including repeated values.
    literals = json.dumps(values, ensure_ascii=False)
    return (
        "{{ "
        + literals
        + "[("
        + draw_name
        + ".answer * "
        + str(len(values))
        + ") | int] }}"
    )


def field_predicate(test, fields):
    field, value, op = (
        test.get("LeftOperand"),
        test.get("RightOperand"),
        test.get("Operator"),
    )
    if not isinstance(field, str) or field not in fields:
        return None
    name, domain = fields[field]
    if op in ("Empty", "NotEmpty") and value in (None, ""):
        operation = "==" if op == "Empty" else "!="
        return "{{ " + name + ".answer }} " + operation + " ''"
    if op not in ("EqualTo", "NotEqualTo") or not isinstance(value, str):
        return None
    # Match a declared arm label without assuming unspecified Qualtrics coercion.
    if value not in domain or any(
        x.casefold() == value.casefold() and x != value for x in domain
    ):
        return None
    operation = "==" if op == "EqualTo" else "!="
    return "{{ " + name + ".answer }} " + operation + " " + repr(value)


def exclude_when(parent, child):
    return f"({parent}) or ({child})" if parent else child
