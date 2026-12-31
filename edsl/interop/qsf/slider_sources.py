"""Explicitly bind missing slider IDs shared by branch tests and prompt pipes."""

from collections import defaultdict
from copy import deepcopy
from hashlib import sha256
import json
import re


def _walk(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)


def bind_slider_sources(data, supplied):
    """Return the working copy and a version-specific record of every edit."""
    if supplied is not None and (not isinstance(supplied, dict) or not supplied):
        raise ValueError("slider_sources must map missing QIDs to confirmed source records")
    elements = data["SurveyElements"]
    questions = defaultdict(list)
    ids = set()
    for e in elements:
        if e.get("Element") == "SQ":
            raw = e["Payload"]
            qid = raw.get("QuestionID", e.get("PrimaryAttribute"))
            ids.update((qid, e.get("PrimaryAttribute")))
            questions[qid].append(raw)
    branches = defaultdict(list)
    for e in elements:
        if e.get("Element") != "FL":
            continue
        for step in _walk(e["Payload"]):
            if step.get("Type") != "Branch" or not step.get("FlowID"):
                continue
            for term in _walk(step.get("BranchLogic")):
                qid = term.get("QuestionID")
                if (term.get("LogicType") != "Question" or not isinstance(qid, str)
                        or qid in ids or not re.fullmatch(r"QID\w+", qid)):
                    continue
                path = term.get("LeftOperand")
                match = re.fullmatch(rf"q://{qid}/ChoiceNumericEntryValue/(\d+)", str(path))
                if (match and term.get("ChoiceLocator") == path
                        and term.get("QuestionIDFromLocator") == qid
                        and term.get("QuestionIsInLoop", "no") == "no"):
                    branches[qid].append((step["FlowID"], match[1]))
    if not branches and not supplied:
        return data, {}
    serialized = json.dumps(data, separators=(",", ":"))
    digest = sha256(serialized.encode()).hexdigest()
    manifest = {}
    edits = {}
    for qid, tests in branches.items():
        rows = {row for _, row in tests}
        if len(rows) != 1:
            continue
        row, = rows
        path = f"q://{qid}/ChoiceNumericEntryValue/{row}"
        pipe = "${" + path + "}"
        typo = pipe.replace("/ChoiceNumeric", "/ChioceNumeric")
        prompts = []
        occurrences = 4 * len(tests)
        for dest, entries in questions.items():
            if len(entries) != 1 or not isinstance(dest, str):
                continue
            raw, = entries
            if not isinstance(raw.get("QuestionText"), str) or pipe not in raw["QuestionText"]:
                continue
            translations = raw.get("Language")
            if not isinstance(translations, dict):
                translations = {}
            for language, payload in [("", raw), *((k, v) for k, v in translations.items() if k)]:
                text = payload.get("QuestionText") if isinstance(payload, dict) else None
                if not isinstance(text, str):
                    continue
                for token in ([pipe, typo] if language else [pipe]):
                    if count := text.count(token):
                        prompts.append(dict(qid=dest, language=language, token=token, count=count))
                        occurrences += count
        # Refuse to rewrite a subset if there are other references, for
        # example a score, a display predicate or a stale editor copy.
        if not prompts or len(re.findall(rf"\b{qid}\b", serialized)) != occurrences:
            continue
        manifest[qid] = dict(
            survey_id=(data.get("SurveyEntry") or {}).get("SurveyID"),
            source_sha256=digest, row_id=row, branch_ids=[fid for fid, _ in tests],
            prompts=prompts, replacement_qid=None,
        )
        edits[qid] = path
    if supplied is None:
        return data, manifest

    working = deepcopy(data)
    for qid, decision in supplied.items():
        if qid not in manifest or not isinstance(decision, dict):
            raise ValueError("Unknown or incomplete slider source")
        target = decision.get("replacement_qid")
        if (not isinstance(target, str) or not re.fullmatch(r"QID\w+", target)
                or decision != dict(manifest[qid], replacement_qid=target)
                or len(questions.get(target, [])) != 1):
            raise ValueError("Confirm the replacement QID against the current slider source record")
        raw, = questions[target]
        row = manifest[qid]["row_id"]
        if (raw.get("QuestionType") != "Slider" or raw.get("Selector") != "HSLIDER"
                or raw.get("QuestionID") != target or not isinstance(raw.get("Choices"), dict)
                or set(raw["Choices"]) != {row} or not isinstance(raw.get("ChoiceOrder"), list)
                or [str(k) for k in raw["ChoiceOrder"]] != [row]
                or raw.get("DynamicChoices") or raw.get("QuestionJS")
                or sum(e.get("Element") == "SQ" and e.get("PrimaryAttribute") == target
                       for e in elements) != 1):
            raise ValueError("The replacement must be a single horizontal slider with the same row ID")
        path = edits[qid]
        replacement = path.replace(qid, target, 1)
        for e in working["SurveyElements"]:
            if e.get("Element") == "FL":
                for term in _walk(e["Payload"]):
                    if term.get("QuestionID") == qid and term.get("LeftOperand") == path:
                        term.update(QuestionID=target, QuestionIDFromLocator=target,
                                    LeftOperand=replacement, ChoiceLocator=replacement)
            elif e.get("Element") == "SQ":
                dest = e["Payload"]
                for entry in manifest[qid]["prompts"]:
                    if entry["qid"] != dest.get("QuestionID", e.get("PrimaryAttribute")):
                        continue
                    payload = dest["Language"][entry["language"]] if entry["language"] else dest
                    payload["QuestionText"] = payload["QuestionText"].replace(
                        entry["token"], "${" + replacement + "}"
                    )
        if re.search(rf"\b{qid}\b", json.dumps(working)):
            raise ValueError("Some slider references remain unbound")
        manifest[qid]["replacement_qid"] = target
    return working, manifest


def inactive_slider_test(compiler, node):
    """Prove a missing numeric comparison cannot enable any of its prompt visits."""
    from .logic import boolean_expression
    from .scoring import arithmetic_field
    from .treatment import field_values_for_logic, initial_literals

    if (not compiler.unbound_sliders or not compiler.closed_inventory or compiler.duplicate_qids
            or len(node.children) != 1 or node.children[0].type != "embedded_data"
            or not node.branch_logic or not node.id or not node.children[0].id
            or node.raw.keys() - {"Type", "FlowID", "Description", "BranchLogic", "Flow"}
            or len(node.children[0].raw.get("EmbeddedData") or []) != 1):
        return None
    test = boolean_expression(node.branch_logic, lambda term: term, lambda *_: None)
    if not test or test.get("Type") != "Expression" or test.get("LogicType") != "Question":
        return None
    qid = test.get("QuestionID")
    binding = compiler.unbound_sliders.get(qid) if isinstance(qid, str) else None
    if (not binding or binding["branch_ids"] != [node.id]
            or qid in compiler.raw or qid in compiler.questions or compiler.question_placements[qid]
            or test.get("Operator") not in ("GreaterThan", "LessThan", "GreaterThanOrEqual", "LessThanOrEqual")):
        return None
    row = binding["row_id"]
    path = f"q://{qid}/ChoiceNumericEntryValue/{row}"
    rhs = test.get("RightOperand")
    ref = arithmetic_field(rhs.strip()) if isinstance(rhs, str) else None
    if (not re.fullmatch(r"[1-9][0-9]*", row)
            or not compiler.valid_entry_locator(test, qid, path)
            or not ref or not compiler.numeric_field_source(ref[1])):
        return None
    # Like ordered_operands, a missing answer has no numeric order, even
    # against zero. Require an initialized flag and exactly one possible update.
    writes = initial_literals(node.children[0])
    if not writes or len(writes) != 1:
        return None
    flag, value = next(iter(writes.items()))
    if (value != "1" or flag not in compiler.conditional_fields
            or compiler.writers[flag] != 2 or compiler.writer_spellings[flag.casefold()] != 2
            or compiler.guaranteed_field_domains.get(flag) != {"0"}
            or compiler.fields.get(flag, (None, None))[1] != {"0"}):
        return None
    prompts = {entry["qid"] for entry in binding["prompts"] if not entry["language"]}
    blocks = set()
    for dest in prompts:
        raw = compiler.raw.get(dest, {})
        if (raw.get("QuestionType") != "DB" or raw.get("Selector") != "TB"
                or raw.get("Choices") or raw.get("QuestionJS") or raw.get("DisplayLogic")
                or re.search(r"<[^>]*\$\{|\$e\{", raw.get("QuestionText", ""))):
            return None
        owners = [block.id for block in compiler.source.blocks
                  if any(e.question_id == dest for e in block.elements)]
        if len(owners) != 1 or not compiler.question_placements[dest]:
            return None
        blocks.update(owners)

    def visits(step):
        if step.block_id in blocks:
            yield step.id
        for child in step.children:
            yield from visits(child)

    after_comparison, reached = False, []
    for step in compiler.source.flow.children:
        if step is node:
            after_comparison = True
        placements = list(visits(step))
        if not placements:
            continue
        if (not after_comparison or step.type != "branch" or not step.branch_logic
                or field_values_for_logic(step.branch_logic, flag, {"0", "1"}, other_tests_match=True) != {"1"}):
            return None
        reached.extend(placements)
    if not reached or not all(reached) or len(set(reached)) != len(reached):
        return None
    return dict(flow_id=node.id, qid=qid, row_id=row, operator=test["Operator"],
                definition_present=False, reason="missing_slider_threshold", threshold=ref[1],
                flag=flag, write_flow_id=node.children[0].id, prompt_ids=sorted(prompts),
                prompt_visits=reached)
