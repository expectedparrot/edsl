"""Recognize a redundant empty branch inside a series of entry screens."""

from .logic import device_category, inactive_question_test


def _message(source, end, end_settings):
    """Only ordinary screened exits with a specific library message."""
    if end.type != "end_survey":
        return None
    parsed = end_settings(source, end)
    if not parsed or parsed[1] != "Screened" or not parsed[-1]:
        return None
    raw = end.raw["Options"]
    if raw.keys() - {
        "Advanced", "SurveyTermination", "ResponseFlag", "EOSMessageLibrary",
        "EOSMessage", "EOSRedirectURL", "AnonymizeResponse",
    } or raw.get("AnonymizeResponse"):
        return None
    library, message = raw.get("EOSMessageLibrary"), raw.get("EOSMessage")
    if all(isinstance(v, str) and v.strip() for v in (library, message)):
        return library, message


def _term(node):
    if (node.type != "branch" or len(node.children) != 1
            or node.children[0].type != "end_survey"
            or node.raw.keys() - {"Type", "FlowID", "Description", "BranchLogic", "Flow"}):
        return {}
    logic = node.branch_logic
    if not isinstance(logic, dict) or logic.get("Type") != "BooleanExpression" or len(logic) != 2:
        return {}
    group = logic.get("0")
    if not isinstance(group, dict) or group.get("Type") != "If" or len(group) != 2:
        return {}
    term = group.get("0")
    return term if isinstance(term, dict) else {}


def _single_choice(compiler, page):
    if (page.type not in ("block", "standard") or page.children
            or compiler.block_placements[page.block_id] != 1):
        return None
    block = compiler.blocks.get(page.block_id)
    if not block or len(block.elements) != 1:
        return None
    options = block.raw.get("Options") or {}
    if (not isinstance(options, dict)
            or options.keys() - {"BlockLocking", "BlockVisibility", "RandomizeQuestions"}
            or options.get("RandomizeQuestions") not in (None, False, "false")):
        return None
    item = block.elements[0]
    qid = item.question_id
    if (item.kind != "question" or item.raw.get("SkipLogic") or qid in compiler.duplicate_qids
            or compiler.question_placements[qid] != 1):
        return None
    raw = compiler.raw.get(qid, {})
    if (raw.get("QuestionType") == "MC" and raw.get("Selector") == "SAVR"
            and not raw.get("DisplayLogic") and not raw.get("SkipLogic")
            and not raw.get("DynamicChoices") and not raw.get("QuestionJS")
            and isinstance(raw.get("Choices"), dict) and len(raw["Choices"]) >= 2):
        return qid


def entry_country_screens(compiler, conditions, end_settings):
    """Keep the parent comparison when the empty child only wraps its exit.

    Require two independent question screens in the same entry sequence.
    Each must test the preceding single-choice page and use a different
    screened message from the same library. A device gate may precede them.
    """
    if compiler.scripted or len(conditions) != 1:
        return {}
    key, entry = next(iter(conditions.items()))
    screen = entry.get("country_screen")
    if not screen or entry["take_branch"] is not None or screen["operator"] != "NotEqualTo":
        return {}
    pending = [compiler.source.flow]
    country_tests = 0
    while pending:
        node = pending.pop()
        pending.extend(node.children)
        if node.type == "branch" and "loc://CountryCode" in str(node.branch_logic):
            country_tests += 1
    if country_tests != 1:
        return {}
    steps = compiler.source.flow.children
    if not all(isinstance(step.id, str) and step.id for step in steps):
        return {}
    if len({step.id for step in steps}) != len(steps):
        return {}
    country = None
    peers = {}
    previous = None
    for step in steps:
        if step.type == "embedded_data" and not (previous or peers or country):
            continue
        if step.id == screen["parent_flow_id"]:
            wrapper, = step.children
            if (wrapper.id != key or wrapper.raw.get("Description") not in (None, "", "New Branch")
                    or step.raw.get("Description") not in (None, "", "New Branch")):
                return {}
            country = _message(compiler.source, wrapper.children[0], end_settings)
            if not country:
                return {}
            continue
        test = _term(step)
        if device_category(test) and not country and not peers:
            continue
        if not previous:
            previous = _single_choice(compiler, step)
            if not previous or previous in peers:
                return {}
            continue
        if test.get("Operator") not in ("Selected", "NotSelected"):
            return {}
        qid = inactive_question_test(dict(test, Operator="Selected"))
        if qid != previous or test["ChoiceLocator"].rsplit("/", 1)[1] not in compiler.raw[qid]["Choices"]:
            return {}
        message = _message(compiler.source, step.children[0], end_settings)
        if not message:
            return {}
        peers[qid] = (step.id, message)
        previous = None
        if len(peers) == 2:
            break
    if not country or len(peers) != 2:
        return {}
    messages = [country, *(value for _, value in peers.values())]
    if len({library for library, _ in messages}) != 1 or len(set(messages)) != 3:
        return {}
    return {key: dict(
        kind="inferred_country_screen", flow_id=key,
        parent_flow_id=screen["parent_flow_id"], exit_flow_id=screen["exit_flow_id"],
        country_code=screen["country_code"], operator=screen["operator"],
        peer_flow_ids=[flow_id for flow_id, _ in peers.values()],
    )}
