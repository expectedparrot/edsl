"""Compile grouped display and branch conditions from a Qualtrics BooleanExpression."""

from collections import Counter
from hashlib import sha256
import json
import re

from .country import empty_country_screen


def empty_branch_inputs(source, reachable, supplied, *, end_settings):
    """Bind a confirmed constant only to an empty condition in a fixed flow.

    Empty actions, incomplete terms and randomizer admission have different
    semantics. Keep those out of the manifest. Flow IDs repeat across QSFs,
    so require the original survey and enclosing path with each decision.
    """
    if supplied is None:
        supplied = {}
    if not isinstance(supplied, dict) or not all(isinstance(k, str) for k in supplied):
        raise ValueError("empty_branch_conditions must map flow IDs to confirmed conditions")

    def walk(node):
        yield node
        for child in node.children:
            yield from walk(child)

    if not supplied and not any(
        node.type == "branch" and node.branch_logic == {"Type": "BooleanExpression"}
        for node in walk(reachable)
    ):
        return {}
    # Qualtrics preserves flow IDs across edits to tests, sibling order and
    # termination options. Bind a decision to the exported flow as well.
    digest = sha256(json.dumps(source.flow.raw, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    counts = Counter(node.id for node in walk(source.flow) if isinstance(node.id, str))
    manifest = {}

    def unique(node):
        return isinstance(node.id, str) and node.id.strip() and counts[node.id] == 1

    def consider(node, parents, parent=None):
        if node.type not in ("root", "branch") or not unique(node):
            return
        if (node.type == "branch" and node.children
                and node.branch_logic == {"Type": "BooleanExpression"}
                and not node.raw.keys() - {"Type", "FlowID", "Description", "BranchLogic", "Flow"}
                and all(step.type in ("branch", "block", "standard", "end_survey")
                        and unique(step)
                        for step in walk(node))):
            manifest[node.id] = {
                "survey_id": source.id,
                "flow_sha256": digest,
                "parent_flow_ids": parents,
                "child_flow_ids": [child.id for child in node.children],
                "take_branch": None,
            }
            if len(parents) == 2 and parent is not None:
                screen = empty_country_screen(parent, node, source, end_settings)
                if screen:
                    manifest[node.id]["country_screen"] = screen
        for child in node.children:
            consider(child, [*parents, node.id], node)

    if isinstance(source.id, str) and source.id.strip():
        consider(reachable, [])
    for key, entry in supplied.items():
        if key not in manifest:
            raise ValueError(f"No unique empty branch condition for {key}")
        if (not isinstance(entry, dict) or type(entry.get("take_branch")) is not bool
                or dict(entry, take_branch=None) != manifest[key]):
            raise ValueError(
                f"{key} needs the current empty_branch_conditions record and a Boolean take_branch. "
                "Reimport the QSF and confirm the decision against the current flow."
            )
        manifest[key]["take_branch"] = entry["take_branch"]
    return manifest


def _numbered(node, metadata):
    if not isinstance(node, dict):
        return []
    count = len(node.keys() - metadata)
    keys = [str(i) for i in range(count)]
    if node.keys() - metadata != set(keys):
        return []
    values = [node[k] for k in keys]
    return values if all(isinstance(value, dict) for value in values) else []


def _format_rule(op, parts):
    return f" {op} ".join(f"({part})" for part in parts)


def _join(parts, operators, combine):
    if not parts or any(part is None or part == "" for part in parts):
        return None
    if any(op not in ("and", "or") for op in operators):
        return None

    # Qualtrics evaluates AND before OR, both within and between logic sets.
    # Preserve each set as a single operand, including for live form predicates.
    def conjunction(terms):
        return terms[0] if len(terms) == 1 else combine("and", terms)

    alternatives = []
    terms = [parts[0]]
    for op, part in zip(operators, parts[1:], strict=True):
        if op == "or":
            alternatives.append(conjunction(terms))
            terms = []
        terms.append(part)
    alternatives.append(conjunction(terms))
    return alternatives[0] if len(alternatives) == 1 else combine("or", alternatives)


def boolean_expression(logic, compile_test, combine=_format_rule):
    """Combine translated tests using the authored groups and conjunctions."""
    if (
        not isinstance(logic, dict)
        or logic.get("Type") != "BooleanExpression"
        or logic.get("inPage") not in (None, False, "false", "False")
    ):
        return None
    groups = _numbered(logic, {"Type", "inPage"})
    if not groups or groups[0].get("Type") != "If":
        return None
    parts = []
    outer = []
    for index, group in enumerate(groups):
        if index:
            kind = group.get("Type")
            if kind not in ("AndIf", "ElseIf"):
                return None
            outer.append("and" if kind == "AndIf" else "or")
        tests = _numbered(group, {"Type"})
        if not tests:
            return None
        inside = []
        for position, test in enumerate(tests):
            # Legacy exports use the spelling Conjuction.
            join = test.get("Conjuction", test.get("Conjunction"))
            if "Conjunction" in test and test["Conjunction"] != join:
                return None
            if position:
                inside.append(
                    {"And": "and", "Or": "or"}.get(join)
                    if isinstance(join, str)
                    else None
                )
            elif join is not None:
                return None
        parts.append(_join([compile_test(test) for test in tests], inside, combine))
    return _join(parts, outer, combine)


def device_category(test):
    """An attempt-opening observation can control both branches and question displays."""
    device = test.get("LeftOperand")
    if (
        test.get("Type") != "Expression" or test.get("LogicType") != "DeviceType"
        or not isinstance(device, str)
        or device.lower() not in {
            "mobile", "android", "blackberry", "ipad", "iphone", "ipod",
            "opera", "palm", "windows", "generic",
        }
        or test.get("Operator") not in ("Is", "IsNot")
        or test.keys() - {"Type", "LogicType", "LeftOperand", "Operator", "Description", "Conjunction", "Conjuction"}
    ):
        return None
    return device.lower()


def question_exposure(test, questions):
    qid = test.get("QuestionID")
    operator = test.get("Operator")
    locator = f"q://{qid}/DisplayableQuestion/1"
    if (
        test.keys() - {
            "Type", "LogicType", "QuestionID", "QuestionIDFromLocator",
            "QuestionIsInLoop", "ChoiceLocator", "LeftOperand", "Operator",
            "Description", "Conjuction", "Conjunction",
        }
        or test.get("Type") != "Expression"
        or test.get("LogicType") != "Question"
        or not isinstance(qid, str)
        or qid not in questions
        or test.get("QuestionIsInLoop") not in (None, "no")
        or test.get("QuestionIDFromLocator", qid) != qid
        or test.get("ChoiceLocator") != locator
        or test.get("LeftOperand", locator) not in (locator, f"q://{qid}/QuestionDisplayed")
        or operator not in ("Displayed", "NotDisplayed")
    ):
        return None
    return qid, operator


def constant_display_condition(logic, questions):
    """Resolve a question's complementary exposure tests even before its first use."""
    def complement(op, parts):
        if len(parts) == 2 and all(isinstance(p, tuple) for p in parts):
            (left, a), (right, b) = parts
            if left == right and a != b:
                return "True" if op == "or" else "False"
        return None

    result = boolean_expression(logic, lambda test: question_exposure(test, questions), complement)
    return result if isinstance(result, str) else None


def inactive_question_test(test):
    """Return the referenced ID only for an unambiguous positive question test."""
    qid = test.get("QuestionID")
    if (
        test.get("Type") != "Expression"
        or test.get("LogicType") != "Question"
        or not isinstance(qid, str)
        or not re.fullmatch(r"QID[0-9]+", qid)
        or test.get("QuestionIDFromLocator") != qid
        or test.get("QuestionIsInLoop") not in (None, "no")
        or test.get("_HiddenExpression", False) is not False
        or test.keys() - {
            "Type", "LogicType", "QuestionID", "QuestionIDFromLocator", "QuestionIsInLoop",
            "Operator", "ChoiceLocator", "LeftOperand", "Description", "Conjunction",
            "Conjuction", "_HiddenExpression",
        }
    ):
        return None
    locator = test.get("ChoiceLocator")
    if test.get("Operator") == "Selected":
        if (
            isinstance(locator, str) and test.get("LeftOperand") == locator
            and re.fullmatch(rf"q://{qid}/SelectableChoice/[0-9]+", locator)
        ):
            return qid
    if test.get("Operator") == "Displayed" and isinstance(locator, str):
        choice = re.fullmatch(rf"q://{qid}/SelectableChoice/([0-9]+)", locator)
        if choice and test.get("LeftOperand") == f"q://{qid}/ChoiceDisplayed/{choice[1]}":
            return qid
    if (
        test.get("Operator") == "Displayed"
        and locator == f"q://{qid}/DisplayableQuestion/1"
        and test.get("LeftOperand") in (locator, f"q://{qid}/QuestionDisplayed")
    ):
        return qid
    return None


def absent_selection(test, questions):
    """Identify a positive test against an ID outside a complete static menu."""
    if test.get("Operator") != "Selected":
        return None
    qid = inactive_question_test(test)
    if not qid:
        return None
    raw = questions.get(qid, {})
    choices = raw.get("Choices")
    order = raw.get("ChoiceOrder")
    if (
        raw.get("QuestionType") != "MC"
        or raw.get("QuestionID", qid) != qid
        or raw.get("Selector") not in ("SAVR", "SAHR", "MAVR", "MAHR")
        or not isinstance(choices, dict) or not choices
        or raw.get("DefaultChoices")
        or not isinstance(order, list) or len(order) != len(choices)
        or set(map(str, order)) != set(choices)
        or any(not isinstance(c, dict) or not isinstance(c.get("Display"), str)
               for c in choices.values())
        # Carry-forward, dynamic sources and unknown extensions can add
        # choices at runtime. Only accept plain authored menus.
        or raw.keys() - {
            "QuestionID", "DataExportTag", "QuestionType", "Selector", "SubSelector",
            "Configuration", "QuestionText", "QuestionText_Unsafe", "QuestionDescription",
            "Language", "Validation", "GradingData", "Choices", "ChoiceOrder",
            "NextChoiceId", "NextAnswerId", "DefaultChoices", "DataVisibility",
        }
    ):
        return None
    cid = test["ChoiceLocator"].rsplit("/", 1)[1]
    if cid in choices or not re.fullmatch(r"[1-9][0-9]*", cid):
        return None
    if any(not re.fullmatch(r"[1-9][0-9]*", str(key)) for key in choices):
        return None
    return qid, cid


def contradictory_selection(logic, questions, placements):
    """Can no answer to one single-choice item satisfy these positive tests?"""
    def choice(test):
        if test.get("Operator") != "Selected":
            return None
        qid = inactive_question_test(test)
        if not qid or placements.get(qid) != 1:
            return None
        raw = questions.get(qid, {})
        choices = raw.get("Choices")
        cid = test["ChoiceLocator"].rsplit("/", 1)[1]
        if (
            raw.get("QuestionType") != "MC" or raw.get("Selector") not in ("SAVR", "SAHR")
            or raw.get("QuestionID", qid) != qid or not isinstance(choices, dict)
            or cid not in choices or not re.fullmatch(r"[1-9][0-9]*", cid)
            or raw.get("DynamicChoices") or raw.get("DynamicChoicesData")
            or raw.get("CarryForwardChoices")
        ):
            return None
        return qid, {cid}

    def combine(op, parts):
        if any(part is None for part in parts):
            return None
        qid, possible = parts[0]
        for other, values in parts[1:]:
            if qid != other:
                return None
            possible = possible & values if op == "and" else possible | values
        return qid, possible

    result = boolean_expression(logic, choice, combine)
    return result is not None and not result[1]


def legacy_page_selection(test, questions):
    """Read a missing live choice operator only from matching editor spans."""
    from .questions import display

    if set(test) != {
        "Type", "LogicType", "QuestionID", "QuestionIDFromLocator",
        "LeftOperand", "Description",
    } or test["Type"] != "Expression" or test["LogicType"] != "Question":
        return None
    qid = test["QuestionID"]
    locator = test["LeftOperand"]
    if (
        not isinstance(qid, str) or test["QuestionIDFromLocator"] != qid
        or not isinstance(locator, str) or not isinstance(test["Description"], str)
    ):
        return None
    match = re.fullmatch(re.escape(f"q://{qid}/SelectableChoice/") + r"([0-9]+)", locator)
    source = questions.get(qid)
    if not match or not source or source.get("QuestionType") != "MC":
        return None
    choices = source.get("Choices")
    if not isinstance(choices, dict) or match[1] not in choices:
        return None
    fields = re.fullmatch(
        r'\s*<span class="ConjDesc">If</span>\s*'
        r'<span class="QuestionDesc">([^<>]+)</span>\s*'
        r'<span class="LeftOpDesc">([^<>]+)</span>\s*'
        r'<span class="OpDesc">Is (Not )?Selected</span>\s*',
        test["Description"],
    )
    if not fields or not isinstance(source.get("QuestionText"), str):
        return None
    labels = {
        key: display(value["Display"]) for key, value in choices.items()
        if isinstance(value, dict) and isinstance(value.get("Display"), str)
    }
    label = display(fields[2])
    if (
        not label or not display(fields[1]) or len(labels) != len(choices)
        or display(fields[1]) != display(source["QuestionText"])
        or labels[match[1]] != label or list(labels.values()).count(label) != 1
    ):
        return None
    return dict(test, ChoiceLocator=locator, Operator="NotSelected" if fields[3] else "Selected")
