"""Identify an extra empty wrapper around the last test of a repeated follow-up."""

from collections import defaultdict

from .logic import inactive_question_test


def _gate(node):
    """A single affirmative selection, without additional operands."""
    if node.type != "branch" or node.raw.keys() - {
        "Type",
        "FlowID",
        "Description",
        "BranchLogic",
        "Flow",
    }:
        return None
    logic = node.branch_logic
    if (
        not isinstance(logic, dict)
        or set(logic) != {"Type", "0"}
        or logic["Type"] != "BooleanExpression"
    ):
        return None
    group = logic["0"]
    if (
        not isinstance(group, dict)
        or set(group) != {"Type", "0"}
        or group["Type"] != "If"
    ):
        return None
    term = group["0"]
    if not isinstance(term, dict) or term.get("Operator") != "Selected":
        return None
    qid = inactive_question_test(term)
    if qid:
        return qid, term["ChoiceLocator"].rsplit("/", 1)[1]


def _page(c, step):
    if (
        step.type not in ("standard", "block")
        or step.children
        or c.block_placements[step.block_id] != 1
    ):
        return None
    block = c.blocks.get(step.block_id)
    if not block or not block.elements:
        return None
    opts = block.raw.get("Options") or {}
    if (
        not isinstance(opts, dict)
        or opts.keys() - {"BlockLocking", "BlockVisibility", "RandomizeQuestions"}
        or opts.get("RandomizeQuestions") not in (None, False, "false")
    ):
        return None
    questions = []
    for element in block.elements:
        qid = element.question_id
        if (
            element.kind != "question"
            or qid in c.duplicate_qids
            or c.question_placements[qid] != 1
            or qid not in c.raw
        ):
            return None
        raw = c.raw[qid]
        if (
            raw.get("QuestionType") not in ("TE", "Slider", "MC")
            or raw.get("SkipLogic")
            or raw.get("Randomization")
            or raw.get("QuestionJS")
        ):
            return None
        # Compare the actual prompts, answer choices, display conditions,
        # validation and other settings. The source object remains intact.
        questions.append(
            {
                k: v
                for k, v in raw.items()
                if k not in ("QuestionID", "DataExportTag", "Language")
            }
        )
    return questions, block.elements[-1].question_id


def _series(c, head):
    """Match repeated copies of [answers..., continue?] followed by [answers...]."""
    current = head
    template = previous = wrapper = labels = None
    rounds = 0
    while True:
        gate = _gate(current)
        if (
            not gate
            or (previous and gate != previous)
            or len(current.children) not in (1, 2)
        ):
            return None
        page = _page(c, current.children[0])
        if not page:
            return None
        questions, last_id = page
        rounds += 1
        if len(current.children) == 1:
            if rounds < 3 or questions != template[:-1]:
                return None
            shape = tuple((q.get("QuestionType"), q.get("Selector")) for q in template)
            lead = template[0].get("QuestionText")
            if not isinstance(lead, str) or not lead.strip():
                return None
            return (rounds, shape, gate[1], lead, labels), wrapper, current.id, gate[0]
        if wrapper or len(questions) < 2 or (template and questions != template):
            return None
        template = questions
        control = template[-1]
        choices = control.get("Choices")
        if (
            control.get("QuestionType") != "MC"
            or control.get("Selector") != "SAVR"
            or not isinstance(choices, dict)
            or len(choices) != 2
            or gate[1] not in choices
        ):
            return None
        if not all(
            isinstance(v, dict) and isinstance(v.get("Display"), str)
            for v in choices.values()
        ):
            return None
        labels = tuple(
            sorted((key, value["Display"]) for key, value in choices.items())
        )
        if len(set(label for _, label in labels)) != 2:
            return None
        previous = last_id, gate[1]
        current = current.children[1]
        if current.type == "branch" and current.branch_logic == {
            "Type": "BooleanExpression"
        }:
            if not current.id or len(current.children) != 1:
                return None
            wrapper = current.id
            current = current.children[0]


def repeated_followups(compiler, conditions):
    """Require at least two intact series and exactly one extra wrapper.

    Only the redundant container is inferred. The final question's own
    selection test and every ancestor and item display test still apply.
    """
    pending = {key for key, entry in conditions.items() if entry["take_branch"] is None}
    if not pending or compiler.scripted:
        return {}
    peers = defaultdict(list)
    candidates = defaultdict(list)
    for node in compiler.source.flow.children:
        series = _series(compiler, node)
        if not series:
            continue
        signature, wrapper, final, qid = series
        if not final:
            continue
        if wrapper is None:
            peers[signature].append(final)
        else:
            candidates[signature].append((wrapper, final, qid))
    result = {}
    for signature, group in candidates.items():
        if len(group) != 1 or len(set(peers[signature])) < 2:
            continue
        wrapper, final, qid = group[0]
        if wrapper in pending:
            result[wrapper] = dict(
                kind="repeated_followup",
                flow_id=wrapper,
                final_flow_id=final,
                source_qid=qid,
                rounds=signature[0],
                peer_flow_ids=peers[signature],
            )
    return result
