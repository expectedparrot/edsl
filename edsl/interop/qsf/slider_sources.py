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
