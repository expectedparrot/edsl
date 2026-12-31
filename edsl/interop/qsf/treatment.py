"""Recognize literal Qualtrics treatment tuples and equality predicates over those fields."""

from collections import Counter
from dataclasses import dataclass, replace
from decimal import Decimal
from itertools import product
from math import prod
import operator
import json
import re
from typing import Literal
from urllib.parse import unquote_plus

from .conditional_math import formula
from .scoring import _SCORE

from .logic import boolean_expression


def known_field_writers(flow, *, protected=None, panels=()):
    """Keep opaque actions out of field analysis unless their outputs are disjoint."""
    if id(flow) in panels:
        return True  # The panel plan accounts for contact reads and protected writes.
    if protected is not None and flow.raw.get("Type") == "WebService":
        # The service remains an external action. We can reason about other
        # fields when the export explicitly enumerates its response targets.
        mapping = flow.raw.get("ResponseMap")
        # Older exports omit the version. Restrict the proof to the
        # simple request form with explicit response targets.
        legacy = (
            flow.raw.keys() <= {
                "Type", "FlowID", "URL", "RequestParams", "ResponseMap", "FireAndForget",
                "Method", "Body", "EditBodyParams", "Headers", "ContentType", "StringifyValues",
            }
            and type(flow.raw.get("StringifyValues", False)) is bool
            and flow.raw.get("Method", "GET") in ("GET", "POST")
            and all(not flow.raw.get(k) for k in ("Body", "EditBodyParams", "Headers"))
            and isinstance(flow.raw.get("URL"), str) and flow.raw["URL"].strip()
            and flow.raw.get("FireAndForget") is False
        )
        return (
            not flow.children and (flow.raw.get("SchemaVersion") == 0 or legacy)
            and isinstance(mapping, list)
            and (bool(mapping) or flow.raw.get("FireAndForget") is True)
            and all(
                isinstance(entry, dict) and entry.keys() == {"key", "value"}
                and isinstance(entry["key"], str) and entry["key"]
                and isinstance(entry["value"], str)
                and (entry["value"].isidentifier() or (
                    legacy and entry["key"] == entry["value"]
                    and re.fullmatch(r"[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)+", entry["value"])
                ))
                and entry["value"].casefold() not in protected
                for entry in mapping
            )
        )
    return flow.type in {
        "root",
        "block",
        "standard",
        "group",
        "branch",
        "randomizer",
        "embedded_data",
        "end_survey",
    } and all(known_field_writers(child, protected=protected, panels=panels) for child in flow.children)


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


# Qualtrics supplies these fields at runtime. A missing declaration alone
# cannot turn a platform value into a contact-list column.
_SYSTEM_FIELDS = {
    name.casefold() for name in (
        "AnonymizeResponse", "ContactID", "ContactSegmentIDs", "DeviceIdentifier",
        "ExternalDataReference", "Finished", "PanelID", "PanelMemberID", "Preview",
        "RecipientEmail", "RecipientFirstName", "RecipientID", "RecipientLanguage",
        "RecipientLastName", "RecipientPhone", "Referer", "ResponseID", "SessionID",
        "SurveyID", "UserAgent", "Password", "IPAddress", "Status", "StartDate",
        "EndDate", "RecordedDate", "Progress", "LocationLatitude", "LocationLongitude",
        "DistributionChannel", "UserLanguage",
    )
}


def confirmed_quota_labels(definitions):
    """A positive quota comparison can identify a literal, spaced contact key.

    Require independent evidence from the editor label. Never parse a pipe,
    normalize spaces, or use display text as executable code.
    """
    labels = set()
    for definition in definitions.values():
        for group in definition["Logic"].values():
            if not isinstance(group, dict):
                continue
            for term in group.values():
                if not isinstance(term, dict) or term.get("LogicType") != "EmbeddedField":
                    continue
                key = term.get("LeftOperand")
                description = term.get("Description")
                if (term.get("Operator") == "EqualTo" and isinstance(term.get("RightOperand"), str)
                        and term["RightOperand"] and isinstance(key, str)
                        and re.fullmatch(r"[A-Za-z0-9]+(?: [A-Za-z0-9]+)+", key)
                        and isinstance(description, str)
                        and re.findall(r'<span class="LeftOpDesc">([^<>]*)</span>', description) == [key]):
                    labels.add(key)
    return labels


def contact_fields(flow, candidates, *, quota_labels=()):
    """Identify external text inputs without guessing aliases or shadowing writers."""
    declared = {key.strip().casefold() for key in writer_counts(flow)}
    spellings = Counter(key.casefold() for key in candidates)
    keys = sorted(
        key for key in candidates
        if (key.isidentifier() or key in quota_labels)
        and not key.casefold().startswith(("_", "q_", "qsf_"))
        and key.casefold() not in _SYSTEM_FIELDS | declared
        and key not in {"scenario", "agent", "model", "shared_state"}
        and spellings[key.casefold()] == 1
    )
    # A mapped service response can shadow one input without writing the
    # others. Opaque actions still fail the proof for every candidate.
    if len(keys) > 1 and known_field_writers(flow, protected={key.casefold() for key in keys}):
        return keys
    return [key for key in keys if known_field_writers(flow, protected={key.casefold()})]


def similar_contact_names(fields, writers):
    """Report near spellings for review. Never use these to resolve a read."""
    def close(a, b):
        if a == b:
            return True
        if min(len(a), len(b)) < 4 or abs(len(a) - len(b)) > 1:
            return False
        if len(b) > len(a):
            a, b = b, a
        index = next((i for i, pair in enumerate(zip(a, b)) if pair[0] != pair[1]), len(b))
        if len(a) != len(b):
            return a[index + 1:] == b[index:]
        return (a[index + 1:] == b[index + 1:]
                or (a[index:index + 2] == b[index:index + 2][::-1] and a[index + 2:] == b[index + 2:]))

    result = {}
    for field in fields:
        candidates = sorted(
            key for key in writers if key != field
            and close(field.strip().casefold(), key.strip().casefold())
        )
        if candidates:
            result[field] = candidates
    return result


def distinct_routing_inputs(flow, candidates, display_tests, branch_tests):
    """Preserve case in display tests and literal spaces in branch operands.

    Require the authored spelling to be assigned explicitly. A second,
    undeclared spelling can only enable a question on a positive match
    with a nonempty incoming value. Never substitute the assigned value.
    """
    # Branch operands are literal field names. Never trim the scenario
    # lookup or infer an input solely from an apparent typing mistake.
    padded = {
        key for key in branch_tests
        if key != key.strip(" ") and key.strip(" ") in branch_tests
    }
    if not display_tests and not padded:
        return {}
    declared = writer_counts(flow)
    nonliteral = set()
    pending = [flow]
    while pending:
        node = pending.pop()
        pending.extend(node.children)
        for item in node.raw.get("EmbeddedData") or []:
            if isinstance(item, dict) and isinstance(item.get("Field"), str):
                value = item.get("Value")
                if (
                    item.get("Type") != "Custom" or not isinstance(value, str)
                    or any(token in value for token in ("${", "$e{", "{{", "{%"))
                ):
                    nonliteral.add(item["Field"].strip().casefold())
    pairs = {}
    for key in (display_tests | padded) - declared.keys():
        name = key.strip(" ") if key in padded else key
        folded = name.casefold()
        if (
            not name.isascii() or not name.isidentifier()
            or folded in nonliteral or folded in _SYSTEM_FIELDS
            or folded.startswith(("_", "q_", "qsf_"))
            or folded in {"scenario", "agent", "model", "shared_state"}
        ):
            continue
        writers = [field for field in declared if field.strip().casefold() == folded]
        if len(writers) != 1:
            continue
        if key in padded:
            if writers[0] != name:
                continue
        elif writers[0] not in display_tests:
            continue
        if {k for k in candidates if k.strip().casefold() == folded} == {key, writers[0]}:
            pairs[key] = writers[0]
    if pairs and known_field_writers(flow, protected={key.strip().casefold() for key in pairs}):
        return pairs
    return {}


def supported_field_metadata(field):
    """Recognize ordinary exported fields, including an explicit disabled FlowOnly flag."""
    return field.get("FlowOnly") in (None, False) and not field.keys() - {
        "Field",
        "Type",
        "Value",
        "VariableType",
        "DataVisibility",
        "AnalyzeText",
        "Description",
        "FlowOnly",
    }


EDITOR_FIELDS = {
    "Create New Field or Choose From Dropdown...": "String",
    "Enter Embedded Data Field Name Here...": "Nominal",
}


def unused_zero_draw_fields(node, source, trash):
    """Require a literal-only top-level draw of zero with no live consumers."""
    if (
        not node.id or not node.children or node.raw.get("Flow") != [c.raw for c in node.children]
        or len({node.id, *(c.id for c in node.children)}) != len(node.children) + 1
    ):
        return None
    names = set()
    for child in node.children:
        if (
            not child.id or child.raw.keys() - {"Type", "FlowID", "EmbeddedData"}
            or not isinstance(child.raw.get("EmbeddedData"), list)
        ):
            return None
        try:
            row = literal_field_row(child, scenario_rows=True)
        except ValueError:
            return None
        if not row or not all(supported_field_metadata(f) for f in child.raw["EmbeddedData"]):
            return None
        names.update(row)

    # Scan all live payloads, including quotas, translations and URL-encoded
    # pipes. Export labels are column names, never embedded-field readers.
    keys = {name.casefold() for name in names}

    def references(value):
        if isinstance(value, str):
            text = unquote_plus(value).casefold()
            return any(key in text for key in keys)
        if isinstance(value, list):
            return any(map(references, value))
        if isinstance(value, dict):
            if value.get("FlowID") == node.id and value == node.raw:
                return False
            if value.get("Element") == "SQ" and isinstance(value.get("Payload"), dict):
                payload = value["Payload"]
                if payload.get("QuestionID", value.get("PrimaryAttribute")) in trash:
                    return False
                return any(references(v) for k, v in payload.items() if k != "DataExportTag")
            return any(references(k) or references(v) for k, v in value.items())
        return False

    return None if references(source) else names


def unused_editor_fields(source):
    """Ignore the QSF editor's untouched recipient rows only if never referenced."""
    def references(value):
        if isinstance(value, str):
            decoded = unquote_plus(value).casefold()
            return any(label.casefold() in decoded for label in EDITOR_FIELDS)
        if isinstance(value, list):
            return any(references(item) for item in value)
        if isinstance(value, dict):
            if is_editor_field(value):
                return False
            return any(references(k) or references(v) for k, v in value.items())
        return False

    return not references(source)


def is_editor_field(field):
    return (
        isinstance(field, dict)
        and isinstance(field.get("Field"), str)
        and field["Field"] == field.get("Description") in EDITOR_FIELDS
        and field.get("Type") == "Recipient"
        and field.get("VariableType") == EDITOR_FIELDS[field["Field"]]
        and "Value" not in field
        and not field.get("DataVisibility")
        and field.get("AnalyzeText") in (None, False)
        and supported_field_metadata(field)
    )


def without_editor_fields(node):
    """Filter execution copies only. Preserve every arm, including empty arms."""
    if node.type == "embedded_data":
        fields = node.raw.get("EmbeddedData")
        if isinstance(fields, list):
            kept = [field for field in fields if not is_editor_field(field)]
            if kept and len(kept) < len(fields):
                return replace(node, raw={**node.raw, "EmbeddedData": kept})
    if not node.children:
        return node
    return replace(node, children=[without_editor_fields(child) for child in node.children])


def numeric_recipient_inputs(node, routing, spellings):
    """Find single-writer numeric contact columns declared in the ordered flow."""
    if (
        node.type != "embedded_data" or node.children
        or node.raw.keys() - {"Type", "FlowID", "EmbeddedData", "Description", "Options"}
        or node.raw.get("Options") not in (None, {}, {"VarTypes": "Yes"})
        or not isinstance(node.raw.get("EmbeddedData"), list)
    ):
        return
    for field in node.raw["EmbeddedData"]:
        if not isinstance(field, dict):
            continue
        key = field.get("Field")
        if (
            isinstance(key, str) and key in routing and recipient_label(key)
            and key not in {"agent", "scenario", "model", "shared_state"}
            and spellings[key.casefold()] == 1
            and field.get("Type") == "Recipient" and field.get("Value") is None
            and field.get("VariableType") == "Scale"
            and not field.get("DataVisibility") and field.get("AnalyzeText") in (None, False)
            and supported_field_metadata(field)
        ):
            yield key


def recipient_inputs(node, *, include_self_pipes=False):
    """Yield declared inputs, optionally including a field that copies itself.

    Only the ordered root routing pass opts in. It checks that the self-copy
    is the sole writer, so the value must come from the incoming scenario.
    """
    if (
        node.type != "embedded_data"
        or node.children
        or node.raw.keys() - {"Type", "FlowID", "EmbeddedData", "Description", "Options"}
        or node.raw.get("Options") not in (None, {}, {"VarTypes": "Yes"})
    ):
        return
    fields = node.raw.get("EmbeddedData")
    if not isinstance(fields, list):
        return
    for field in fields:
        if (
            isinstance(field, dict)
            and isinstance(field.get("Field"), str)
            and (
                (field.get("Type") == "Recipient" and field.get("Value") is None)
                or (
                    include_self_pipes
                    and field.get("Type") == "Custom"
                    and field.get("Value") == "${e://Field/" + field["Field"] + "}"
                )
            )
            and field.get("VariableType") in (None, "String", "Nominal")
            and not field.get("DataVisibility")
            and field.get("AnalyzeText") in (None, False)
            and supported_field_metadata(field)
        ):
            yield field["Field"]


# In a branch, the raw field label never becomes a Scenario key or Jinja name.
BRANCH_PIPE = re.compile(
    r"\$\{(?:q://(QID\d+)/ChoiceTextEntryValue|e://Field/([^{}]+))\}"
)


# Only an ordered branch write can read a submitted option's own text.
BRANCH_COPY_PIPE = re.compile(
    BRANCH_PIPE.pattern + r"|\$\{q://(QID\d+)/ChoiceTextEntryValue/([0-9]+)\}"
)


def _computed_key(key):
    # Computed fields keep the original key in the crosswalk. The name
    # used in expressions has a qsf_ prefix, so years can lead the key.
    return key.isidentifier() or re.fullmatch(r"[0-9]\w*", key) is not None


def initial_literals(
    node, writers=None, *, branch=False, calculations=False, field_pipes=False, panel=False,
    allow_label=None, written_choices=False, entry_labels=False,
):
    """Check declaration syntax. Resolve pipes only at the actual write."""
    allowed_pipe = BRANCH_PIPE if branch else _FIELD_PIPE if field_pipes else None
    if branch and written_choices:
        allowed_pipe = BRANCH_COPY_PIPE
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
            or not (
                field.get("VariableType") in (None, "String", "Nominal")
                or (
                    branch and field.get("VariableType") == "Scale"
                    and isinstance(value, str) and re.fullmatch(r"-?(?:0|[1-9][0-9]{0,11})", value)
                )
            )
            or field.get("DataVisibility")
            or field.get("AnalyzeText") not in (None, False)
            or not isinstance(key, str)
            or not (
                (_computed_key(key) if branch else key.isidentifier())
                or (panel and recipient_label(key))
                # An authored copy may retain the editor's default label.
                # Keep its full key in the crosswalk, including punctuation.
                or (
                    entry_labels and key in EDITOR_FIELDS and field.get("Description") == key
                    and field.get("VariableType") == EDITOR_FIELDS[key]
                    and field.get("Type") == "Custom" and isinstance(value, str)
                    and re.fullmatch(r"\$\{q://QID[0-9]+/ChoiceTextEntryValue\}", value)
                )
                or (branch and all(_computed_key(part) for part in re.split("[ /.]", key)))
            )
            or key.startswith("_")
            or key in {"scenario", "agent", "model", "shared_state"}
            or key in row
            or (writers is not None and writers[key] != 1)
            or not isinstance(value, str)
            or value.strip() != value
            or (
                re.search(r"[{}<]", allowed_pipe.sub("", value) if allowed_pipe else value)
                and not (branch and calculations and formula(value))
                and not (allow_label and "<" in value and allow_label(key, value))
            )
        ):
            return None
        row[key] = value
    return row


@dataclass(frozen=True)
class RecipientCalculation:
    columns: tuple[str, ...]
    factor: int
    divisor: int | None = None


def recipient_calculations(node):
    """Parse two closed integer forms. Never execute embedded expressions."""
    if node.type != "embedded_data":
        return None
    entries = node.raw.get("EmbeddedData")
    if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        return None
    calculations, checked = {}, []
    for entry in entries:
        value = entry.get("Value")
        if entry.get("Type") == "Recipient" and value is None:
            continue
        if not isinstance(value, str) or not isinstance(entry.get("Field"), str):
            return None
        match = re.fullmatch(
            r"\$e\{\s*\(\s*\$\{e://Field/(\w+)\}\s*%\s*([1-9]\d{0,8})\s*\)"
            r"\s*\*\s*([1-9]\d{0,4})\s*\}", value, re.ASCII,
        )
        if match:
            calculations[entry["Field"]] = RecipientCalculation((match[1],), int(match[3]), int(match[2]))
        elif diff := re.fullmatch(
            r"\$e\{\s*\(\s*([1-9]\d{0,4})\s*\*\s*\$\{e://Field/(\w+)\}\s*\)"
            r"\s*-\s*\$\{e://Field/(\w+)\}\s*\}", value, re.ASCII,
        ):
            calculations[entry["Field"]] = RecipientCalculation((diff[2], diff[3]), int(diff[1]))
        if entry["Field"] in calculations:
            # Validate the declaration metadata with the ordinary literal parser.
            entry = dict(entry, Value="0")
        checked.append(entry)
    if not calculations:
        return None
    literals = initial_literals(replace(node, raw=dict(node.raw, EmbeddedData=checked)))
    if not literals or any(set(calc.columns) & literals.keys() for calc in calculations.values()):
        return None
    return {k: v for k, v in literals.items() if k not in calculations}, calculations


def recipient_label(key):
    """A scenario key read by subscript, including labels such as 'Goal 1'."""
    first, *rest = key.split(" ")
    return (
        first.isidentifier() and not first.startswith(("_", "Q_"))
        and all(_computed_key(part) for part in rest)
    )


def _panel_settings(node, *, external_retake=False, external_resume=False):
    if node.type != "authenticator" or not node.id:
        return False
    raw = node.raw
    panel, options = raw.get("PanelData"), raw.get("Options")
    if (
        raw.keys() - {"Type", "FlowID", "PanelData", "FieldData", "AutoAuthenticator",
                      "FilterDataFields", "SSOOptions", "Options", "Flow"}
        or not isinstance(panel, dict) or panel.get("LogicType") != "Panel"
        or not isinstance(options, dict)
        or options.keys() - {"maxAttempts", "questionText", "authenticationError",
                             "failedAuthenticationError", "allowRetake",
                             "loadExistingSession", "reauthenticateSession"}
        or type(options.get("allowRetake", False)) is not bool
        or (not external_retake and options.get("allowRetake", False))
        or type(options.get("loadExistingSession", False)) is not bool
        or (options.get("loadExistingSession", False) and not external_resume)
        or options.get("reauthenticateSession", False) is not False
    ):
        return False
    return True


def _panel_exit_field(following, spellings):
    """Recognize a returned contact column declared just after an empty-field exit."""
    if len(following) < 2:
        return None
    branch, declaration = following[:2]
    keys = list(recipient_inputs(declaration))
    if (
        not branch.id or branch.type != "branch" or len(branch.children) != 1
        or branch.children[0].type != "end_survey" or branch.children[0].children
        or not declaration.id or len(keys) != 1 or len(declaration.raw["EmbeddedData"]) != 1
        or not recipient_label(keys[0]) or spellings[keys[0].casefold()] != 1
        or keys[0].casefold() in _SYSTEM_FIELDS | {"scenario", "agent", "model", "shared_state"}
        or keys[0].casefold().startswith(("q_", "qsf_"))
    ):
        return None
    logic = branch.branch_logic
    if not isinstance(logic, dict) or logic.keys() != {"Type", "0"} or logic["Type"] != "BooleanExpression":
        return None
    group = logic["0"]
    if not isinstance(group, dict) or group.keys() != {"Type", "0"} or group["Type"] != "If":
        return None
    test = group["0"]
    if (
        not isinstance(test, dict) or test.get("Type") != "Expression"
        or test.get("LogicType") != "EmbeddedField" or test.get("Operator") != "Empty"
        or test.get("LeftOperand") != keys[0] or test.get("_HiddenExpression", False) is not False
        or test.keys() - {"Type", "LogicType", "Operator", "LeftOperand", "_HiddenExpression", "Description"}
    ):
        return None
    return dict(field=keys[0], branch_flow_id=branch.id, declaration_flow_id=declaration.id)


def panel_section(root, spellings):
    """Recognize an external verification step with a well-defined continuation.

    A failed check skips only the enclosed pages. When the entire flow is
    enclosed or no pages follow, a stop rule protects all subsequent writes.
    """
    positions = [(i, n) for i, n in enumerate(root.children) if n.type == "authenticator"]
    if len(positions) != 1:
        return None
    index, node = positions[0]
    raw = node.raw
    if (
        # Only a panel around the entire survey can resolve an existing
        # attempt before the first question or field write.
        not _panel_settings(node, external_retake=True,
                            external_resume=len(root.children) == 1 and bool(node.children))
        or not isinstance(raw.get("FieldData"), dict)
        or raw["FieldData"].get("Type") != "BooleanExpression"
        or not isinstance(raw["FieldData"].get("0"), dict)
        or not isinstance(raw["FieldData"]["0"].get("0"), dict)
        or raw["FieldData"]["0"]["0"].get("LogicType") != "EmbeddedField"
        or not isinstance(raw.get("Flow", []), list)
        or not isinstance(raw.get("SSOOptions", {}), dict)
        or raw.get("SSOOptions", {}).get("respondentMap")
    ):
        return None
    following = root.children[index + 1:]
    terminal = not following or (
        len(following) == 1 and following[0].type == "end_survey"
        and not following[0].children and following[0].raw.keys() <= {"Type", "FlowID"}
    )
    counts = writer_counts(root)
    if node.children and terminal and all(
        not writer_counts(c) or (
            random_integer_fields(c, counts) and not any(recipient_inputs(c))
        )
        for c in root.children[:index]
    ):
        # The only continuation is ordinary completion. The lifted children
        # pass the same writer checks as other root actions before compilation.
        gate = replace(node, children=[])
        children = [*root.children[:index], gate, *node.children, *following]
        return replace(root, children=children), gate, (), True, None
    pending = list(node.children)
    while pending:
        step = pending.pop()
        if step.type not in {"branch", "block", "standard", "group", "end_survey"}:
            return None
        pending.extend(step.children)
    # Earlier distribution-list fields can change at verification. Keep the
    # earlier version for all preceding references and unsuccessful attempts.
    prior = []
    for step in root.children[:index]:
        prior.extend(recipient_inputs(step))
    if not prior and not node.children and (late := _panel_exit_field(following, spellings)):
        # A Recipient declaration reads a contact field. It cannot replace
        # the verified version with an unrelated incoming scenario value.
        children = [*root.children[:index + 2], *following[2:]]
        return replace(root, children=children), node, (), False, late
    if not prior or any(spellings[k.casefold()] != 1 for k in prior):
        return None
    return root, node, tuple(prior), False, None


def panel_steps(root, spellings):
    """Pair a root panel check with its declaration on the execution copy.

    An authenticator enclosing the whole survey can be flattened after its
    verification gate. Do not move a partial subtree past a later sibling.
    """
    children = []
    plans = {}
    steps = iter(enumerate(root.children))
    for index, node in steps:
        if node.type != "authenticator":
            children.append(node)
            continue
        candidate = node
        placement = "child"
        if not node.children and node.raw.get("Flow", []) == [] and index + 1 < len(root.children):
            candidate = replace(node, children=[root.children[index + 1]])
            placement = "following"
        elif len(root.children) == 1 and len(node.children) > 1:
            candidate = replace(node, children=node.children[:1])
            placement = "enclosing"
        declaration = panel_declaration(candidate, spellings)
        if not declaration:
            children.append(node)
            continue
        plans[id(candidate)] = (*declaration, placement)
        children.append(candidate)
        if placement == "following":
            next(steps)
        elif placement == "enclosing":
            children.extend(node.children[1:])
    return (replace(root, children=children) if plans else root), plans


def panel_declaration(node, spellings):
    """Recognize a panel lookup whose only child declares returned fields.

    The panel service remains external. A supplied lookup result must come
    from the study operator together with the corresponding recipient row.
    """
    if len(node.children) != 1 or not _panel_settings(node):
        return None
    child, = node.children
    if child.raw.get("Options") == {"VarTypes": ""}:
        child = replace(child, raw={k: v for k, v in child.raw.items() if k != "Options"})
    recipients = list(recipient_inputs(child))
    # A panel column can contain spaces. It is read via scenario[key],
    # while make_name assigns a separate Python identifier to the answer.
    values = initial_literals(child, panel=True)
    if (
        not recipients or values is None or not child.id
        or not all(map(supported_field_metadata, child.raw["EmbeddedData"]))
        or len(recipients) + len(values) != len(child.raw["EmbeddedData"])
        or any(not recipient_label(key)
               or spellings[key.casefold()] != 1 for key in [*recipients, *values])
    ):
        return None
    return recipients, values


def _service_request_binding(raw):
    """Describe a flat JSON lookup or session-IP request without copying request data."""
    if raw.get("SchemaVersion") != 0 or raw["RequestParams"]:
        return None
    body, params = raw.get("Body"), raw.get("EditBodyParams")
    headers = raw.get("Headers", [])

    def pairs(items):
        return (isinstance(items, list) and all(
            isinstance(row, dict) and row.keys() == {"key", "value"}
            and isinstance(row["key"], str) and row["key"]
            and isinstance(row["value"], str) for row in items
        ))

    def static(value):
        text = unquote_plus(value)
        return not any(marker in text for marker in ("${", "$e{", "{{", "{%", "q://", "e://", "loc://"))

    ip = "${loc://IPAddress}"
    if (raw.get("Method") == "GET" and not body and not params
            and raw["URL"].count(ip) == 1 and static(raw["URL"].replace(ip, ""))
            and pairs(headers) and all(static(v) for row in headers for v in row.values())):
        return (), True
    if (raw.get("Method") != "POST" or raw.get("ContentType") != "application/json"
            or headers or not static(raw["URL"]) or not isinstance(body, dict)
            or not pairs(params) or len(params) != len(body)
            or body != {row["key"]: row["value"] for row in params}):
        return None
    keys = set()
    for key, value in body.items():
        if not static(key):
            return None
        match = re.fullmatch(r"\$\{e://Field/([A-Za-z][A-Za-z0-9_]*)\}", value)
        if match:
            keys.add(match[1])
        elif not static(value):
            return None
    return (tuple(sorted(keys)), False) if keys else None


def service_prompt_inputs(node, prompts, spellings, *, local=False):
    """Return only the field names needed by prompts after a synchronous GET.

    Within a selected arm the provider must be independent of prior answers.
    A top-level lookup can instead use exact submitted field values. Never
    expose the endpoint, headers, parameter names or static values.
    """
    raw = node.raw
    if (
        not node.id or node.children or raw.get("Type") != "WebService"
        or raw.get("Method", "GET") != "GET" or raw.get("FireAndForget", not local) is not False
        or raw.get("StringifyValues", True) is not True
        or raw.get("SchemaVersion", 0) != 0
        or raw.keys() - {
            "Type", "FlowID", "URL", "RequestParams", "ResponseMap", "FireAndForget",
            "Method", "Body", "EditBodyParams", "Headers", "ContentType",
            "SchemaVersion", "StringifyValues",
        }
        or any(raw.get(k) for k in ("Body", "EditBodyParams", "Headers"))
        or not isinstance(raw.get("URL"), str) or not raw["URL"].strip()
        or not isinstance(raw.get("RequestParams"), list)
        or not isinstance(raw.get("ResponseMap"), list)
    ):
        return None
    dependencies = []
    static = [raw["URL"]]
    for param in raw["RequestParams"]:
        if (
            not isinstance(param, dict) or param.keys() != {"key", "value"}
            or not isinstance(param["key"], str) or not param["key"]
            or not isinstance(param["value"], str)
        ):
            return None
        static.append(param["key"])
        match = re.fullmatch(r"\$\{e://Field/([A-Za-z][A-Za-z0-9_]*)\}", param["value"])
        if match:
            if local or not spellings[match[1].casefold()]:
                return None
            dependencies.append(match[1])
        else:
            static.append(param["value"])
    if any(token in unquote_plus(value) for value in static
           for token in ("${", "$e{", "{{", "{%", "q://", "e://", "loc://")):
        return None
    if not local and not dependencies:
        return None
    outputs, seen = {}, set()
    for item in raw["ResponseMap"]:
        if local and item == {"key": "", "value": ""}:
            continue  # Empty row left by the legacy response editor.
        if (
            not isinstance(item, dict) or item.keys() != {"key", "value"}
            or not isinstance(item["key"], str) or not item["key"]
            or not isinstance(item["value"], str) or not item["value"].isidentifier()
        ):
            return None
        name = item["value"]
        key = name.casefold()
        if key in seen or spellings[key]:
            return None
        seen.add(key)
        if name in prompts:
            if (
                key in _SYSTEM_FIELDS or key.startswith(("_", "q_", "qsf_"))
                or key in {"scenario", "agent", "model", "shared_state"}
                or not re.fullmatch(r"(?:[0-9]+\.)?[A-Za-z][A-Za-z0-9_]*", item["key"])
            ):
                return None
            outputs[name] = item["key"]
    if outputs:
        return outputs, tuple(dict.fromkeys(dependencies)), False, []


def service_routing_inputs(root, routing, spellings, *, prompt_keys=None):
    """Map flat service outputs that a trusted provider can supply before an interview.

    Bind JSON lookups to the field values at the call. Session-IP checks need
    a provider for this attempt. All writers must be accounted for.
    Never copy a URL, request parameter value or credential into the binding.
    """
    targets = Counter()
    pending = [root]
    while pending:
        node = pending.pop()
        pending.extend(node.children)
        if node.raw.get("Type") == "WebService":
            targets.update(row["value"].casefold() for row in node.raw["ResponseMap"])
    inputs = {}
    recipients = set()
    for index, (node, following) in enumerate(zip(root.children, root.children[1:])):
        recipients.update(
            k for k in recipient_inputs(node)
            if spellings[k.casefold()] == 1 and not targets[k.casefold()]
        )
        raw = node.raw
        if (
            raw.get("Type") != "WebService" or not node.id or node.children
            or following.type != "branch" or not isinstance(following.branch_logic, dict)
            or raw.get("FireAndForget") is not False
            or raw.get("Method", "GET") not in ("GET", "POST")
            or raw.get("StringifyValues", True) is not True
            or raw.keys() - {
                "Type", "FlowID", "URL", "RequestParams", "ResponseMap", "FireAndForget",
                "Method", "Body", "EditBodyParams", "Headers", "ContentType",
                "SchemaVersion", "StringifyValues",
            }
            or not isinstance(raw.get("URL"), str) or not raw["URL"].strip()
            or not isinstance(raw.get("RequestParams"), list)
            or any(
                not isinstance(row, dict) or row.keys() != {"key", "value"}
                or not isinstance(row["key"], str) or not isinstance(row["value"], str)
                for row in raw["RequestParams"]
            )
        ):
            continue
        if prompt_keys and raw.get("Method", "GET") == "GET" and raw["RequestParams"]:
            plan = service_prompt_inputs(node, prompt_keys(root.children[index + 1:]), spellings)
            if (plan and all(targets[key.casefold()] == 1 for key in plan[0])
                    and not any(targets[key.casefold()] for key in plan[1])):
                # A field used for branching as well as presentation must be
                # read once. Do not discard an independent routing output.
                other = ({r["value"] for r in raw["ResponseMap"]} & routing) - plan[0].keys()
                if not other:
                    inputs[id(node)] = plan
                    continue
        binding = _service_request_binding(raw)
        if not binding:
            if any(raw.get(k) for k in ("Body", "EditBodyParams", "Headers")):
                continue
            request = unquote_plus(json.dumps([raw["URL"], raw["RequestParams"]]))
            for key in recipients:
                request = request.replace("${e://Field/" + key + "}", "")
            if any(token in request for token in ("${", "$e{", "{{", "{%", "q://", "e://Field/")):
                continue
        dependencies, session_ip = binding or ((), False)
        if any(targets[key.casefold()] or not spellings[key.casefold()]
               or key.casefold() in _SYSTEM_FIELDS or key.startswith(("_", "Q_"))
               or key in {"agent", "scenario", "shared_state", "model"} for key in dependencies):
            continue
        # Do not gate a service because of a read that precedes it. Empty
        # results can have meaning in their own right for blank tests.
        compared = {
            term["LeftOperand"]
            for group in following.branch_logic.values() if isinstance(group, dict)
            for term in group.values() if isinstance(term, dict)
            and term.get("LogicType") == "EmbeddedField"
            and term.get("Operator") in ("EqualTo", "NotEqualTo")
            and isinstance(term.get("LeftOperand"), str) and term.get("RightOperand")
        }
        nullable = set()
        if session_ip:
            # Adjacent branches can read separate response keys. An explicit
            # empty response is meaningful only if the survey tests for it.
            branches = []
            for step in root.children[index + 1:]:
                if step.type != "branch":
                    break
                branches.append(step)
            while branches:
                step = branches.pop()
                branches.extend(child for child in step.children if child.type == "branch")
                if not isinstance(step.branch_logic, dict):
                    continue
                for group in step.branch_logic.values():
                    if not isinstance(group, dict):
                        continue
                    for term in group.values():
                        if not isinstance(term, dict) or term.get("LogicType") != "EmbeddedField":
                            continue
                        field = term.get("LeftOperand")
                        if not isinstance(field, str):
                            continue
                        if term.get("Operator") in ("EqualTo", "NotEqualTo") and term.get("RightOperand"):
                            compared.add(field)
                        elif term.get("Operator") == "Empty":
                            nullable.add(field)
        outputs = {
            row["value"]: row["key"] for row in raw["ResponseMap"]
            if row["value"] in compared and row["value"] in routing and row["key"].isidentifier()
            and targets[row["value"].casefold()] == 1
            and not spellings[row["value"].casefold()]
            and row["value"].casefold() not in _SYSTEM_FIELDS
            and not row["value"].casefold().startswith(("_", "q_", "qsf_"))
            and row["value"] not in {"scenario", "agent", "model", "shared_state"}
        }
        if outputs:
            inputs[id(node)] = outputs, dependencies, session_ip, sorted(nullable.intersection(outputs))
    return inputs


def random_integer_service(node):
    """Translate the documented Qualtrics randomNumGen GET form without making a request."""
    raw = node.raw
    if (
        raw.get("Type") != "WebService"
        or node.children
        or raw.get("URL")
        not in (
            "http://reporting.qualtrics.com/projects/randomNumGen.php",
            "https://reporting.qualtrics.com/projects/randomNumGen.php",
        )
    ):
        return None
    if (
        raw.keys()
        - {
            "Type",
            "FlowID",
            "URL",
            "Method",
            "RequestParams",
            "ResponseMap",
            "EditBodyParams",
            "Body",
            "ContentType",
            "Headers",
            "FireAndForget",
            "SchemaVersion",
            "StringifyValues",
        }
        or raw.get("Method", "GET") != "GET"
        or any(
            raw.get(k) for k in ("EditBodyParams", "Body", "Headers", "FireAndForget")
        )
        or raw.get("SchemaVersion", 0) != 0
        or raw.get("ContentType", "application/x-www-form-urlencoded")
        != "application/x-www-form-urlencoded"
        or not isinstance(raw.get("StringifyValues", True), bool)
    ):
        return None
    params, mapping = raw.get("RequestParams"), raw.get("ResponseMap")
    if (
        not isinstance(params, list)
        or len(params) != 2
        or not isinstance(mapping, list)
        or len(mapping) != 1
    ):
        return None
    bounds = {}
    for param in params:
        if not isinstance(param, dict) or param.keys() != {"key", "value"}:
            return None
        key, value = param["key"], param["value"]
        if (
            key not in ("min", "max")
            or not isinstance(value, str)
            or not re.fullmatch(r"-?[0-9]{1,16}", value.strip(" "))
        ):
            return None
        bounds[key] = int(value)
    target = mapping[0]
    if (
        bounds.keys() != {"min", "max"}
        or not (-(2**53) < bounds["min"] <= bounds["max"] < 2**53)
        or bounds["max"] - bounds["min"] + 1 > 2**53
        or not isinstance(target, dict)
        or target.keys() != {"key", "value"}
        or target["key"] != "random"
    ):
        return None
    key = target["value"]
    if (
        not isinstance(key, str)
        or not key.isidentifier()
        or key.startswith("_")
        or key in {"scenario", "agent", "model", "shared_state"}
    ):
        return None
    return {
        "Type": "EmbeddedData",
        "FlowID": node.id,
        "EmbeddedData": [
            {
                "Type": "Custom",
                "Field": key,
                "Value": "${rand://int/%d:%d}" % (bounds["min"], bounds["max"]),
            }
        ],
    }


_INTEGER_DRAW = re.compile(r"\$\{rand://int/(-?[0-9]+):(-?[0-9]+)\}")
_INTEGER_MATH = re.compile(r"\$e\{([^{}]*)(\$\{rand://int/-?[0-9]+:-?[0-9]+\})([^{}]*)\}")


def _integer_bounds(match):
    try:
        low, high = map(int, match.groups())
    except ValueError:
        return None
    if -(2**53) < low <= high < 2**53 and high - low + 1 <= 2**53:
        return low, high
    return None


def prompt_integers(text):
    """Recognize standalone or linearly scaled draws in the visible prompt.

    Only accept literal integer ranges and integer arithmetic. Never partially
    replace a draw inside an unsupported Qualtrics expression.
    """
    if "${rand:" not in text or any(tag in text for tag in ("{{", "{%", "{#")):
        return []
    if re.search(r"\$\{[^{}]*\$\{rand:", text):
        return []
    draws = []
    for match in re.finditer(r"\$e\{(?:[^{}]|\$\{[^{}]*\})*\}|" + _INTEGER_DRAW.pattern, text):
        token = match[0]
        offset, scale = 0, 1
        if token.startswith("$e{"):
            math = _INTEGER_MATH.fullmatch(token)
            if not math:
                return []
            left, token, right = (part.strip() for part in math.groups())
            prefix = re.fullmatch(r"(?:(-?[0-9]{1,9})\s*\+\s*)?(-?[0-9]{1,9})\s*\*", left)
            suffix = re.fullmatch(r"\*\s*(-?[0-9]{1,9})", right)
            if prefix and not right:
                offset, scale = int(prefix[1] or 0), int(prefix[2])
            elif suffix and not left:
                scale = int(suffix[1])
            else:
                return []
        bounds = _integer_bounds(_INTEGER_DRAW.fullmatch(token))
        if not bounds or any(abs(offset + scale * value) >= 2**53 for value in bounds):
            return []
        draws.append((match.start(), match.end(), *bounds, scale, offset))
    if len(draws) != text.count("${rand:") or sum(
        text.startswith("$e{", start) for start, *_ in draws
    ) != text.count("$e{"):
        return []
    return draws


def integer_expression(draw, low, high, scale=1, offset=0):
    """Scale the native draw's 53-bit numerator using integer operations."""
    precision = 2**53
    width = high - low + 1
    bucket = f"((({draw}.answer * {precision}) | int) * {width} // {precision})"
    expression = f"{low} + {bucket}"
    if (scale, offset) != (1, 0):
        expression = f"({expression}) * {scale} + {offset}"
    return "{{ " + expression + " }}"


def recipient_integer_fields(node, writers, spellings):
    """Split independent draws only when the remaining contact formula is understood."""
    if node.type != "embedded_data":
        return None
    fields = node.raw.get("EmbeddedData")
    if not isinstance(fields, list) or not all(isinstance(f, dict) for f in fields):
        return None
    draws, others = [], []
    for entry in fields:
        value = entry.get("Value")
        (draws if isinstance(value, str) and _INTEGER_DRAW.fullmatch(value) else others).append(entry)
    if not draws or not others:
        return None
    isolated = replace(node, raw=dict(node.raw, EmbeddedData=draws))
    values = random_integer_fields(isolated, writers)
    if not values or any(spellings[k.casefold()] != 1 for k in values[0]):
        return None
    rest = replace(node, raw=dict(node.raw, EmbeddedData=others))
    parsed = recipient_calculations(rest)
    if parsed and not any(set(calc.columns) & values[0].keys() for calc in parsed[1].values()):
        return parsed, (values, rest)


def independent_integer_fields(node, writers, spellings):
    """Separate a complete group of draws from passive contact declarations.

    A contact column can have a later writer or a provider-specific type.
    Keep those declarations for the normal recipient pass. Never split off a
    dynamic assignment which could read or replace a draw in the same step.
    """
    if node.type != "embedded_data" or node.children:
        return None
    fields = node.raw.get("EmbeddedData")
    if not isinstance(fields, list) or not all(isinstance(f, dict) for f in fields):
        return None
    declarations = [f for f in fields if f.get("Type") == "Recipient"]
    if not declarations or len(declarations) == len(fields):
        return None
    if any(
        not isinstance(f.get("Field"), str) or not f["Field"]
        or f.get("Value") is not None or not supported_field_metadata(f)
        or f.get("DataVisibility") or f.get("AnalyzeText") not in (None, False)
        or f.get("VariableType") not in (None, "String", "Nominal", "Scale")
        for f in declarations
    ):
        return None
    draws = [f for f in fields if f.get("Type") != "Recipient"]
    if any(not isinstance(f.get("Field"), str) or spellings[f["Field"].casefold()] != 1
           for f in draws):
        return None
    isolated = replace(node, raw={**node.raw, "EmbeddedData": draws})
    values = random_integer_fields(isolated, writers)
    if not values or values[1] or values[2]:
        return None
    return values, replace(node, raw={**node.raw, "EmbeddedData": declarations})


_ROUND_BOUND = r"-?(?:[0-9]{1,7}(?:\.[0-9]{1,8})?|\.[0-9]{1,8})"
_ROUNDED_DRAW = re.compile(
    rf"\$e\{{\s*round\(\s*\$\{{rand://float/({_ROUND_BOUND}):({_ROUND_BOUND})\}}\s*,\s*([0-8])\s*\)\s*\}}"
)


def exit_integer_fields(children, writers, spellings):
    """A terminal branch and a later root draw can never share an interview."""
    def single(node):
        fields = node.raw.get("EmbeddedData")
        if (node.type != "embedded_data" or not isinstance(fields, list)
                or len(fields) != 1 or not isinstance(fields[0], dict)):
            return None
        key = fields[0].get("Field")
        if not isinstance(key, str) or writers[key] != 2 or spellings[key.casefold()] != 2:
            return None
        return random_integer_fields(node, {key: 1})

    result, later = {}, {}
    for step in reversed(children):
        if values := single(step):
            later[next(iter(values[0]))] = step, values
        elif (step.type == "branch" and step.branch_logic and len(step.children) >= 3
              and step.children[-1].type == "end_survey"
              and not step.children[-1].raw.keys() - {"Type", "FlowID"}
              and all(n.type in ("standard", "block") for n in step.children[1:-1])):
            draw = step.children[0]
            if values := single(draw):
                key = next(iter(values[0]))
                if key in later:
                    after, final = later[key]
                    result[id(draw)] = values
                    result[id(after)] = final
    return result


def random_integer_fields(node, writers, *, include_rounded=False):
    """Read independent draws. Only the root pass accepts rounded real draws."""
    if node.type != "embedded_data" or node.children:
        return None
    fields = node.raw.get("EmbeddedData")
    if not isinstance(fields, list) or not all(isinstance(f, dict) for f in fields):
        return None
    if node.raw.keys() - {
        "Type",
        "FlowID",
        "EmbeddedData",
        "Description",
        "Options",
    } or ("Options" in node.raw and node.raw["Options"] != {"VarTypes": "Yes"}):
        return None
    draws, literals = {}, {}
    recipients = set(recipient_inputs(node))
    for field in fields:
        key = field.get("Field")
        if (
            not isinstance(key, str)
            # The raw field key is retained in the report. The names of
            # the random and compute questions are sanitized separately.
            or not (all(word.isidentifier() for word in key.split(" ")) or (
                re.fullmatch(r"[A-Za-z]\w*(?: [A-Za-z]\w*)* [0-9]+-[0-9]+", key)
                and isinstance(field.get("Value"), str) and _INTEGER_DRAW.fullmatch(field["Value"])
            ))
            or key.startswith("_")
            or key in {"scenario", "agent", "model", "shared_state"}
            or writers[key] != 1
            or not supported_field_metadata(field)
        ):
            return None
        if key in recipients:
            continue
        value = field.get("Value")
        if (
            field.get("Type") != "Custom"
            or not isinstance(value, str)
            or field.get("DataVisibility")
            or field.get("AnalyzeText") not in (None, False)
            or field.get("VariableType") not in (None, "String", "Nominal", "Scale")
        ):
            return None
        match = _INTEGER_DRAW.fullmatch(value)
        if match:
            bounds = _integer_bounds(match)
            if bounds is None:
                return None
            draws[key] = bounds
        elif include_rounded and (rounded := _ROUNDED_DRAW.fullmatch(value)):
            from decimal import Decimal

            low, high, places = rounded.groups()
            if Decimal(low) >= Decimal(high):
                return None
            draws[key] = (low, high, int(places))
        elif (
            value == value.strip()
            and not any(c in value for c in "{}<")
            and field.get("VariableType") != "Scale"
        ):
            literals[key] = value
        else:
            return None
    return (draws, literals, recipients) if draws else None


_FIELD_PIPE = re.compile(r"\$\{e://Field/([^{}]+)\}")


@dataclass(frozen=True)
class PipedWrite:
    """A field value read at draw time, with a bounded domain for later routing."""

    source: str
    expression: str
    domain: frozenset[str]
    inputs: dict[str, str]


def piped_write(value, sources):
    """Build a Jinja expression from quoted text and earlier native answer names."""
    parts = []
    inputs = {}
    start = 0
    for match in _FIELD_PIPE.finditer(value):
        key = match[1]
        if key not in sources:
            raise ValueError("field pipe needs an earlier resolved assignment")
        name, _ = sources[key]
        inputs[key] = name
        parts.extend(
            (
                json.dumps(value[start : match.start()], ensure_ascii=False),
                name + ".answer",
            )
        )
        start = match.end()
    if not inputs or re.search(r"[{}<]", _FIELD_PIPE.sub("", value)):
        raise ValueError("field value contains markup or dynamic text")
    parts.append(json.dumps(value[start:], ensure_ascii=False))
    domains = [sources[key][1] for key in inputs]
    if prod(map(len, domains)) > 256:
        raise ValueError("field pipe has too many possible input combinations")
    # Repeated references in one string always read the same answer.
    expanded = set()
    for combination in product(*domains):
        row = dict(zip(inputs, combination))
        expanded.add(_FIELD_PIPE.sub(lambda m: row[m[1]], value))
    return PipedWrite(value, "(" + " ~ ".join(parts) + ")", frozenset(expanded), inputs)


def write_domain(values):
    domain = set()
    for value in values:
        if isinstance(value, PipedWrite):
            domain.update(value.domain)
        else:
            domain.add(value if value is not None else "")
    return domain


def source_row(row):
    return {k: v.source if isinstance(v, PipedWrite) else v for k, v in row.items()}


def write_expression(value):
    return (
        value.expression
        if isinstance(value, PipedWrite)
        else json.dumps(value, ensure_ascii=False)
    )


def arm_recipient_label(name):
    """A label is a literal scenario key, even when it looks like a write."""
    label, sep, suffix = name.partition(" = ")
    return (
        recipient_label(label)
        and label not in {"agent", "scenario", "model", "shared_state"}
        and (not sep or _computed_key(suffix))
    )


def literal_field_row(child, scenario_rows, *, sources=None, allow_recipient=False, allow_markup=False):
    if child.type != "embedded_data" or child.children or child.raw.get("BranchLogic"):
        raise ValueError("arm contains additional flow")
    row = {}
    recipients = set(recipient_inputs(child)) if allow_recipient else set()
    for field in child.raw.get("EmbeddedData") or []:
        if not isinstance(field, dict):
            raise ValueError("unrecognized embedded field")
        name, value = field.get("Field"), field.get("Value")
        if not isinstance(name, str) or not name or name in row:
            raise ValueError("missing or repeated field in arm")
        if (
            name in recipients
            and field.get("Type") == "Recipient"
            and arm_recipient_label(name)
        ):
            # A declaration without a value keeps the incoming scenario field.
            row[name] = None
            continue
        if field.get("Type") not in (None, "Custom") or field.get(
            "VariableType"
        ) not in (None, "String", "Nominal"):
            raise ValueError("field type requires translation")
        if not isinstance(value, str) or not value or value.strip() != value:
            raise ValueError("field value is not a nonempty literal string")
        if sources and "${e://Field/" in value:
            if not supported_field_metadata(field):
                raise ValueError("unsupported piped field metadata")
            value = piped_write(value, sources)
        elif ("<" in value and not allow_markup) or any(
            token in value for token in ("${", "{{", "{%", "{#", "}}", "$e{")
        ):
            raise ValueError("field value contains markup or dynamic text")
        if field.get("DataVisibility") or field.get("AnalyzeText") not in (
            None,
            False,
        ):
            raise ValueError("field visibility or analysis settings require review")
        if scenario_rows and (not name.isidentifier() or name.startswith("_")):
            raise ValueError("field name requires manual scenario binding")
        row[name] = value
    return row


def treatment_rows(
    node,
    writers,
    *,
    target: Literal["uniform", "balanced", "scenario"] = "uniform",
    allow_sparse=False,
    sources=None,
    allow_markup=False,
):
    """Scenario columns need identifiers. Allocated fields use generated compute names."""

    if node.randomizer.present != 1 or len(node.children) < 2:
        raise ValueError("selection count is not one of two or more alternatives")
    if target == "balanced" and node.randomizer.evenly is not True:
        raise ValueError("shared allocation requires even presentation")
    if target == "uniform" and node.randomizer.evenly is not False:
        raise ValueError("even presentation requires allocation across interviews")
    rows = []
    for child in node.children:
        row = literal_field_row(
            child,
            scenario_rows=target == "scenario",
            allow_markup=allow_markup,
            sources=sources,
            allow_recipient=allow_sparse
            and target != "scenario"
            and sources is not None,
        )
        if not row or (not allow_sparse and rows and row.keys() != rows[0].keys()):
            raise ValueError("arms write different sets of fields")
        rows.append(row)
    if any(row.keys() != rows[0].keys() for row in rows) and any(
        child.raw.keys() - {"Type", "FlowID", "EmbeddedData", "Description"}
        or any(
            not supported_field_metadata(field) for field in child.raw["EmbeddedData"]
        )
        for child in node.children
    ):
        raise ValueError("custom sparse field writes require review")
    counts = Counter(field for row in rows for field in row)
    if any(all(row.get(key) is None for row in rows) for key in counts):
        raise ValueError("recipient field is never assigned by the draw")
    if any(writers[field] != count for field, count in counts.items()):
        raise ValueError("field is also written elsewhere")
    return rows


def shuffled_field_writes(node, writers, *, sources=None):
    """Read independent field writes in each child of a full flow shuffle."""
    if (
        node.randomizer.present != len(node.children)
        or len(node.children) < 2
        or node.randomizer.evenly is None
        or node.raw.get("BranchLogic")
    ):
        return None
    writes = {}
    counts = Counter()
    for child in node.children:
        if (
            not isinstance(child.id, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]+", child.id)
            or child.id in writes
        ):
            return None
        try:
            row = literal_field_row(child, False, sources=sources)
        except ValueError:
            return None
        if not row or any(
            f.get("FlowOnly") not in (None, False) for f in child.raw["EmbeddedData"]
        ):
            return None
        writes[child.id] = row
        counts.update(row.keys())
    if any(writers[key] != count for key, count in counts.items()):
        return None
    return writes


def write_order_template(flow_ids, draws, last_field=None):
    """Take uniform indices from a shrinking pool and retain the ordered source IDs."""
    pool = json.dumps(list(flow_ids))
    last = "[]"
    if last_field is not None:
        final = "scenario[" + repr(last_field) + "]"
        pool += " | reject('equalto', " + final + ") | list"
        last = "[" + final + "]"
    steps = draw_steps(pool, draws)
    steps.append("{{ (ordered + pool + " + last + ") | join('|') }}")
    return "".join(steps)


def draw_steps(pool, draws, *, allow_short=False):
    """Remove one uniformly selected member for each persisted random number."""
    steps = ["{% set pool = " + pool + " %}", "{% set ordered = [] %}"]
    for name in draws:
        if allow_short:
            steps.append("{% if pool %}")
        steps.extend(
            [
                "{% set i = (" + name + ".answer * (pool | length)) | int %}",
                "{% set ordered = ordered + [pool[i]] %}",
                "{% set pool = pool[:i] + pool[i+1:] %}",
            ]
        )
        if allow_short:
            steps.append("{% endif %}")
    return steps


def eligible_sample_template(pool, draws):
    steps = draw_steps(pool + ".answer", draws, allow_short=True)
    steps.append("{{ '|' ~ (ordered | join('|')) ~ '|' }}")
    return "".join(steps)


def last_write_template(order, values, *, fallback="''"):
    mapping = ", ".join(
        json.dumps(key) + ": " + write_expression(value) for key, value in values.items()
    )
    return (
        "{% set values = {" + mapping + "} %}"
        "{{ values[("
        + order
        + ".answer.split('|') | reverse | select('in', values) | first)] "
        "if "
        + order
        + " is defined and "
        + order
        + ".answer is string and '|' in "
        + order
        + ".answer else " + fallback + " }}"
    )


def field_values_expression(values, fallback):
    """Keep a missing write separate from an authored value during allocation."""
    return (
        "["
        + ", ".join(
            write_expression(value) if value is not None else fallback
            for value in values
        )
        + "]"
    )


def field_template(draw_name, values, *, conditional=False, fallback="''"):
    # Use a single persisted draw to choose an entire tuple, including repeated values.
    literals = field_values_expression(values, fallback)
    answer = draw_name + ".answer"
    expression = f"{literals}[(({answer} * {len(values)}) | int)]"
    if conditional:
        expression += (
            f" if {draw_name} is defined and {answer} is number else {fallback}"
        )
    return "{{ " + expression + " }}"


_NUMERIC_TESTS = {
    "GreaterThan": operator.gt,
    "GreaterThanOrEqual": operator.ge,
    "LessThan": operator.lt,
    "LessThanOrEqual": operator.le,
}
_DECIMAL_LITERAL = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?")


def _matching_codes(pattern, domain):
    """Translate simple regex searches over a finite, authored set of treatment codes.

    Restrict the syntax before compiling: ASCII literals, wildcard dots, optional
    anchors and at most one single-character quantifier. No groups, backreferences,
    nested quantifiers or patterns evaluated against respondent text.
    """
    if (
        len(pattern) > 128
        or not re.fullmatch(r"\^?[a-zA-Z0-9_. -]+(?:[*+?][a-zA-Z0-9_. -]*)?\$?", pattern)
        or any(
            not isinstance(code, str) or not code.isascii() or len(code) > 128
            or not code.isprintable() or "{" in code or "}" in code
            for code in domain
        )
    ):
        return None
    exact = re.compile(pattern)
    folded = re.compile(pattern, re.IGNORECASE | re.ASCII)
    matches = {code for code in domain if exact.search(code)}
    if any(code not in matches and folded.search(code) for code in domain):
        return None
    return matches


def matching_field_values(test, domain):
    """Resolve a comparison over authored field values while keeping their text codes."""
    if (
        not domain
        or test.keys()
        - {
            "Type",
            "LogicType",
            "LeftOperand",
            "RightOperand",
            "Operator",
            "Description",
            "Conjunction",
            "Conjuction",
            "_HiddenExpression",
        }
        or test.get("_HiddenExpression") not in (None, "", False)
    ):
        return None
    value, op = test.get("RightOperand"), test.get("Operator")
    if op in ("Empty", "NotEmpty") and value in (None, ""):
        return {item for item in domain if (item == "") == (op == "Empty")}
    if op in ("EqualTo", "NotEqualTo") and isinstance(value, str):
        return {item for item in domain if (item == value) == (op == "EqualTo")}
    if (
        not isinstance(op, str)
        or not isinstance(value, str)
        or not value
        or any(c in value for c in "{}<>")
    ):
        return None
    if op == "MatchesRegex":
        return _matching_codes(value, domain)
    if op in ("Contains", "DoesNotContain"):
        return {item for item in domain if (value in item) == (op == "Contains")}
    if op in _NUMERIC_TESTS and _DECIMAL_LITERAL.fullmatch(value):
        compare, limit = _NUMERIC_TESTS[op], Decimal(value)
        # An unassigned fallback can be ignored only if both a missing value
        # and a coercion to zero would fail the comparison.
        if "" in domain and compare(Decimal(0), limit):
            return None
        numbers = {item for item in domain if item != ""}
        if numbers and all(_DECIMAL_LITERAL.fullmatch(item) for item in numbers):
            return {item for item in numbers if compare(Decimal(item), limit)}
    return None


def field_values_for_logic(logic, field, domain, *, other_tests_match):
    """Project a translated condition onto one known field.

    For branch reachability, another input could match. To guarantee a visible
    prompt, the condition must hold even if another input does not match.
    """
    unknown = domain if other_tests_match else set()

    def project(test):
        if test.get("LogicType") != "EmbeddedField" or test.get("LeftOperand") != field:
            return unknown
        matches = matching_field_values(test, domain)
        return unknown if matches is None else matches

    def combine(op, parts):
        return set.intersection(*parts) if op == "and" else set.union(*parts)

    values = boolean_expression(logic, project, combine)
    return unknown if values is None else values


_TOTAL = r"q://([^/{}\s]+)/TotalSum"
_SLIDER_VALUE = re.compile(r"\$\{" + _TOTAL + r"\}")
_SLIDER_DIFF = re.compile(r"\$e\{\s+" + _TOTAL + r"\s+-\s+" + _TOTAL + r"\s+\}")


def _slider_operand(name, missing):
    return f"({name}.answer if {name} is defined and {name}.answer is number else {missing})"


def numeric_field_values(node, writers):
    """Read a declaration of single-writer numeric fields at its flow position."""
    if node.type != "embedded_data" or node.children:
        return None
    row = {}
    for field in node.raw.get("EmbeddedData") or []:
        if not isinstance(field, dict) or not supported_field_metadata(field):
            return None
        key, value = field.get("Field"), field.get("Value")
        if (
            not isinstance(key, str)
            # Preserve exported score names as lookup keys. Only make_name's
            # unique identifier is interpolated into an EDSL rule.
            or not (_computed_key(key) or (
                isinstance(value, str) and _SCORE.fullmatch(value)
                and re.fullmatch(r"\w+(?:[ -]\w+)+", key)
            ))
            or key.startswith("_")
            or key in {"scenario", "agent", "model", "shared_state"}
            or writers[key] != 1
            or field.get("Type") != "Custom"
            or field.get("VariableType") not in (None, "Nominal", "String")
            or field.get("DataVisibility")
            or field.get("AnalyzeText") not in (None, False)
            or not isinstance(value, str)
        ):
            return None
        row[key] = value
    return row


def category_defaults(node, writes):
    """Only direct score reads can initialize a versioned category field."""
    if node.raw.get("BranchLogic") or not isinstance(node.raw.get("EmbeddedData"), list):
        return None
    values = numeric_field_values(node, writes)
    if values and all(_SCORE.fullmatch(value) for value in values.values()):
        return values
    return None


def slider_row_score(value, lookup):
    """Compile a sum or difference of whole slider rows, optionally normalized."""
    if not (value.startswith("$e{") and value.endswith("}")):
        return None
    body = value[3:-1].strip()
    normalized = re.fullmatch(r"\(([^()]+)\)\s*/\s*([1-9][0-9]{0,11})", body)
    if normalized:
        body = normalized[1]
    tokens = re.split(r"([+-])", body)
    if len(tokens) > 63:
        return None
    terms, inputs = [], {}
    for sign, token in zip(["+"] + tokens[1::2], tokens[::2]):
        token = token.strip()
        if re.fullmatch(r"0|[1-9][0-9]{0,11}", token):
            term = token
        else:
            ref = re.fullmatch(r"q://(QID[0-9]+)/ChoiceNumericEntryValue/([0-9]+)", token)
            if not ref:
                return None
            item = lookup(ref[1], ref[2])
            if item is None:
                return None
            inputs[token] = item.question_name
            term = _slider_operand(item.question_name, "0")
        terms.append(("-" if sign == "-" else "") + term)
    if not inputs:
        return None
    total = "([" + ", ".join(terms) + "] | sum)"
    if normalized:
        total += " / " + normalized[2]
    return "{{ " + total + " }}", inputs


def slider_field_expressions(values, sources, earlier, placements):
    """Compile direct slider totals and their difference at an embedded-data step."""
    row = {}
    for key, value in values.items():
        match = _SLIDER_VALUE.fullmatch(value) or _SLIDER_DIFF.fullmatch(value)
        if not match:
            return None
        answers, precisions = [], []
        for qid in match.groups():
            source = sources.get(qid, {})
            mapped = earlier.get(qid)
            config = source.get("Configuration") or {}
            if (
                source.get("QuestionType") != "Slider"
                or not mapped
                or placements[qid] != 1
                or len(mapped[1]) != 1
                or mapped[1][0].question_type != "numerical"
                or len(source.get("Choices") or {}) != 1
                or not isinstance(config, dict)
                or config.get("NotApplicable") not in (False, None)
            ):
                return None
            answers.append(mapped[1][0].question_name)
            precisions.append(config.get("NumDecimals"))

        if len(answers) == 1:
            expression = _slider_operand(answers[0], "''")
        else:
            if any(
                p is not None and not re.fullmatch(r"[0-9]", str(p)) for p in precisions
            ):
                return None
            # Bare operands in a Qualtrics math operation take zero for a missing value.
            difference = " - ".join(_slider_operand(name, "0") for name in answers)
            expression = (
                difference
                if None in precisions
                else f"({difference}) | round({max(map(int, precisions))})"
            )
        row[key] = "{{ " + expression + " }}"
    return row


def ordered_operands(left, op, right, *, literal=False):
    """Compare numeric inputs, including saved string codes, without evaluating source text."""
    symbols = {
        "LessThan": "<", "LessThanOrEqual": "<=",
        "GreaterThan": ">", "GreaterThanOrEqual": ">=",
    }
    if not isinstance(op, str) or op not in symbols:
        return None

    def number(name):
        # Rule context represents strings with their surrounding quotes.
        # A missing or blank operand has no order, even relative to zero.
        value = f"{name}.answer"
        return (
            f"({value} if {value} is number else "
            f"({value}[1:-1] | float(none)) if {value} is string else none)"
        )

    a = number(left)
    present = f"{left} is defined and {a} is not none"
    if literal:
        if not isinstance(right, str) or not _DECIMAL_LITERAL.fullmatch(right):
            return None
        b = right
    else:
        b = number(right)
        present += f" and {right} is defined and {b} is not none"
    return "'{{ " + f"{present} and {a} {symbols[op]} {b}" + " }}' == 'True'"


def numeric_code_domain(domain):
    return bool(domain) and all(
        isinstance(value, str) and (not value or _DECIMAL_LITERAL.fullmatch(value)) for value in domain
    ) and any(domain)


def numeric_field_predicate(test, name, *, optional=False):
    if test.keys() - {
        "Type",
        "LogicType",
        "LeftOperand",
        "RightOperand",
        "Operator",
        "Description",
        "Conjunction",
        "Conjuction",
        "_HiddenExpression",
    } or test.get("_HiddenExpression") not in (None, "", False):
        return None
    answer = "{{ " + name + ".answer }}"
    if optional:
        # A skipped text entry may be absent from the answer dictionary.
        answer = (
            f"{{{{ {name}.answer if {name} and "
            f"({name}.answer or {name}.answer == 0) else 'None' }}}}"
        )
    value, op = test.get("RightOperand"), test.get("Operator")
    if value in (None, "") and op in ("Empty", "NotEmpty"):
        return answer + (" in [None, '']" if op == "Empty" else " not in [None, '']")
    if isinstance(value, str) and re.fullmatch(r"-?\.[0-9]+", value):
        value = value.replace(".", "0.")
    symbols = {
        "LessThan": "<",
        "LessThanOrEqual": "<=",
        "GreaterThan": ">",
        "GreaterThanOrEqual": ">=",
        "EqualTo": "==",
        "NotEqualTo": "!=",
    }
    if (
        not isinstance(op, str)
        or op not in symbols
        or not isinstance(value, str)
        or not _DECIMAL_LITERAL.fullmatch(value)
    ):
        return None
    if op in ("EqualTo", "NotEqualTo"):
        return f"{answer} {symbols[op]} {value}"
    return f"({answer} not in [None, ''] and {answer} {symbols[op]} {value})"


def text_contains(test, name, *, calendar=False):
    """Search an open text domain for a literal without interpolating respondent input."""
    value = test.get("RightOperand")
    if (
        not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_./ -]+", value)
        or value.strip() != value or test.get("_HiddenExpression") not in (None, False, "")
        or test.get("Operator") not in ("Contains", "DoesNotContain")
        or test.keys() - {"Type", "LogicType", "LeftOperand", "RightOperand",
                          "Operator", "Description", "Conjunction", "Conjuction", "_HiddenExpression"}
    ):
        return None
    if calendar:
        from ...coop.start_date import MONTHS, WEEKDAYS

        if value not in WEEKDAYS + MONTHS:
            return None
    operation = " in " if test["Operator"] == "Contains" else " not in "
    return repr(value) + operation + "{{ " + name + ".answer }}"


def field_predicate(test, fields, guaranteed_domains, *, recipient_fields=()):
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
    if op not in ("EqualTo", "NotEqualTo"):
        if guaranteed_domains.get(field) != domain:
            return None
        matches = matching_field_values(test, domain)
        if matches is None:
            return None
        answer = "{{ " + name + ".answer }}"
        if op in ("Contains", "DoesNotContain"):
            operation = " in " if op == "Contains" else " not in "
            return repr(value) + operation + answer
        # The saved rule compares the original text codes, including leading zeros.
        return answer + " in " + repr(sorted(matches))
    if not isinstance(value, str):
        return None
    # Match a declared arm label without assuming unspecified Qualtrics coercion.
    if field in recipient_fields:
        if (
            not value
            or value.strip() != value
            or any(c in value for c in "{}")
            or not (
                value == "." or any(c.isalpha() for c in value)
                or re.fullmatch(r"0|[1-9][0-9]*", value)
            )
        ):
            return None
    elif value not in domain:
        # An export may retain a comparison to an arm that is no longer
        # offered. Require a closed domain and no ambiguous case or coercion.
        if not domain or guaranteed_domains.get(field) != domain:
            return None
        codes = (*domain, value)
        numbers = all(_DECIMAL_LITERAL.fullmatch(code) for code in codes) and all(
            Decimal(code) != Decimal(value) for code in domain
        )
        labels = all(
            re.fullmatch(r"[A-Za-z0-9]+(?:[ _/-][A-Za-z0-9]+)*", code)
            and re.search(r"[A-Za-z]", code)
            for code in codes
        )
        # Some exports test both the displayed label and its numeric
        # recode. Positive integer codes and plain words cannot alias.
        distinct = value and all(
            re.fullmatch(r"[1-9][0-9]*|[A-Za-z]+(?: [A-Za-z]+)*", code)
            for code in codes if code
        )
        if not numbers and not (
            (labels or distinct) and matching_field_values(test, domain) is not None
            and all(code.casefold() != value.casefold() for code in domain)
        ):
            return None
    elif any(x.casefold() == value.casefold() and x != value for x in domain):
        return None
    operation = "==" if op == "EqualTo" else "!="
    return "{{ " + name + ".answer }} " + operation + " " + repr(value)


def exclude_when(parent, child):
    return f"({parent}) or ({child})" if parent else child
