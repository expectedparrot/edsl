"""Recognize a synchronous generation, moderation and fallback group.

Never import arbitrary network requests or copy the source credentials.
"""

import re

from .questions import make_name

_LEGACY = "text-davinci-003"
_PIPE = re.compile(r"\$\{q://(QID\d+)/ChoiceTextEntryValue\}")


def _output(node, endpoint, path):
    raw = node.raw
    mapping = raw.get("ResponseMap")
    headers = raw.get("Headers", [])
    if (
        node.children
        or raw.get("URL") != "https://api.openai.com/v1/" + endpoint
        or raw.get("Method") != "POST"
        or raw.get("ContentType") != "application/json"
        or raw.get("FireAndForget") is not False
        or raw.get("SchemaVersion") != 0
        or raw.get("StringifyValues") is not True
        or raw.get("RequestParams") not in ([], [{"key": "?format", "value": "json"}])
        or not isinstance(headers, list)
        or any(
            not isinstance(h, dict) or h.get("key") != "Authorization" for h in headers
        )
        or not isinstance(mapping, list)
        or len(mapping) != 1
        or not isinstance(mapping[0], dict)
        or mapping[0].get("key") != path
        or set(mapping[0]) != {"key", "value"}
    ):
        return None
    name = mapping[0]["value"]
    if isinstance(name, str) and re.fullmatch(r"[A-Za-z_][\w.]*", name):
        return name


def _fallback(branch, field, flag):
    logic = branch.raw.get("BranchLogic")
    if (
        not isinstance(logic, dict)
        or set(logic) != {"Type", "0"}
        or logic["Type"] != "BooleanExpression"
        or len(branch.children) != 1
    ):
        return None
    clause = logic["0"]
    if (
        not isinstance(clause, dict)
        or set(clause) != {"Type", "0", "1"}
        or clause["Type"] != "If"
    ):
        return None
    test, empty = clause["0"], clause["1"]
    for expr in (test, empty):
        if (
            not isinstance(expr, dict)
            or expr.get("LogicType") != "EmbeddedField"
            or expr.get("Type") != "Expression"
            or expr.get("_HiddenExpression")
            or set(expr)
            - {
                "Type",
                "LogicType",
                "LeftOperand",
                "Operator",
                "RightOperand",
                "_HiddenExpression",
                "Description",
                "Conjuction",
            }
        ):
            return None
    if (
        test.get("LeftOperand") != flag
        or test.get("Operator") != "Contains"
        or test.get("RightOperand") != "true"
        or test.get("Conjuction")
        or empty.get("Operator") != "Empty"
        or empty.get("Conjuction") != "Or"
        or empty.get("RightOperand")
        or not isinstance(empty.get("LeftOperand"), str)
    ):
        return None
    write = branch.children[0]
    entries = write.raw.get("EmbeddedData")
    if (
        write.type != "embedded_data"
        or write.children
        or not isinstance(entries, list)
        or len(entries) != 1
        or not isinstance(entries[0], dict)
    ):
        return None
    entry = entries[0]
    value = entry.get("Value")
    if (
        entry.get("Field") == field
        and entry.get("Type") == "Custom"
        and entry.get("VariableType") == "String"
        and isinstance(value, str)
        and value
        and not any(t in value for t in ("${", "{{", "{%", "{#", "<"))
    ):
        return value, empty["LeftOperand"]


def _private_flag(value, flag):
    """Only consume a flag local to a moderation group, never a downstream input."""
    if isinstance(value, list):
        return all(_private_flag(item, flag) for item in value)
    if not isinstance(value, dict):
        return not isinstance(value, str) or flag.casefold() not in value.casefold()
    if value.get("Type") == "Group":
        children = value.get("Flow")
        if (
            isinstance(children, list)
            and len(children) == 3
            and all(isinstance(c, dict) for c in children)
        ):
            generate, moderate, branch = children
            if (
                generate.get("URL") == "https://api.openai.com/v1/completions"
                and moderate.get("URL") == "https://api.openai.com/v1/moderations"
                and moderate.get("ResponseMap")
                == [{"key": "results.0.flagged", "value": flag}]
                and branch.get("Type") == "Branch"
            ):
                # Exempt only this group's read, never the write or another condition.
                logic = branch.get("BranchLogic")
                clause = logic.get("0") if isinstance(logic, dict) else None
                test = clause.get("0") if isinstance(clause, dict) else None
                if isinstance(test, dict) and test.get("LeftOperand") == flag:
                    return all(
                        _private_flag(part, flag)
                        for part in (
                            generate,
                            moderate.get("Body"),
                            branch.get("Flow"),
                            {k: v for k, v in clause.items() if k != "0"},
                            {k: v for k, v in logic.items() if k != "0"},
                        )
                    )
    return all(_private_flag(item, flag) for item in value.values())


def bind_moderated_text(compiler, group):
    if group.type != "group" or [c.type for c in group.children] != [
        "webservice",
        "webservice",
        "branch",
    ]:
        return False
    generate, moderate, branch = group.children
    field = _output(generate, "completions", "choices.0.text")
    flag = _output(moderate, "moderations", "results.0.flagged")
    if (
        not field
        or not flag
        or field == flag
        or field in compiler.fields
        or compiler.writers[field] != 1
        or compiler.writers[flag]
        or not _private_flag(compiler.source_data, flag)
        or moderate.raw.get("Body") != {"input": "${e://Field/" + field + "}"}
    ):
        return False
    body = generate.raw.get("Body")
    if (
        not isinstance(body, dict)
        or set(body) - {"model", "prompt", "user", "max_tokens", "temperature"}
        or body.get("user") not in (None, "${l://SurveySessionID}")
        or body.get("model") != _LEGACY
        or not isinstance(body.get("prompt"), str)
        or type(body.get("temperature")) not in (int, float)
        or not 0 <= body["temperature"] <= 2
        or type(body.get("max_tokens")) is not int
        or not 0 < body["max_tokens"] <= 4096
    ):
        return False
    prompt = body["prompt"]
    ids = _PIPE.findall(prompt)
    if (
        len(ids) != 1
        or any(t in _PIPE.sub("", prompt) for t in ("${", "{{", "{%", "{#"))
        or compiler.question_placements[ids[0]] != 1
        or ids[0] not in compiler.earlier_answers
    ):
        return False
    _, items = compiler.earlier_answers[ids[0]]
    if len(items) != 1 or items[0].question_type != "free_text":
        return False
    rule = _fallback(branch, field, flag)
    if not rule:
        return False
    fallback, empty = rule
    previous = {
        a["field"]: a["question"]
        for a in compiler.assignments
        if a.get("kind") == "moderated_text"
    }
    if empty != field and empty not in previous:
        return False

    from ...language_models import Model
    from ...questions import QuestionFreeText
    from ...questions.question_thinking import thinking_question

    source = items[0].question_name
    model = compiler.completion_model or _LEGACY
    name = make_name("qsf_" + field, group.id, compiler.names)
    question = thinking_question(
        QuestionFreeText(
            question_name=name,
            question_text=_PIPE.sub("{{ " + source + ".answer | verbatim }}", prompt),
        ),
        model=Model(
            model,
            service_name="openai",
            max_tokens=body["max_tokens"],
            temperature=body["temperature"],
        ),
        moderation=dict(
            source=source, fallback=fallback, empty_source=previous.get(empty)
        ),
    )
    compiler.field_windows.append((len(compiler.items), len(compiler.items)))
    compiler.items.append(question)
    compiler.fields[field] = name, set()
    compiler.positioned_fields[field] = name
    compiler.piped_text_fields.add(field)
    compiler.assignments.append(
        dict(
            kind="moderated_text",
            flow_id=generate.id,
            moderation_flow_id=moderate.id,
            branch_flow_id=branch.id,
            fallback_flow_id=branch.children[0].id,
            field=field,
            question=name,
            source=source,
            empty_field=empty,
            source_model=_LEGACY,
            model=model,
            max_tokens=body["max_tokens"],
            temperature=body["temperature"],
        )
    )
    compiler.report(
        generate.id,
        "WebService",
        (
            "Retired model. Set completion_model before running. "
            if model == _LEGACY
            else ""
        )
        + "Review sending prior text to OpenAI and moderating replies. "
        "Source credentials and session IDs are discarded.",
    )
    return True
