"""Resolve a shared follow-up against the submitted choice in its own arm."""

from .logic import boolean_expression, inactive_question_test
from .treatment import writer_counts


def branch_followup(compiler, node, guard, qid, logic):
    """Prove a one-to-one mapping of positive alternatives to disjoint visits."""
    c = compiler
    if not logic or not c.closed_inventory or c.scripted or c.block_placements[node.block_id] < 2:
        return None
    partition = c.field_partition(guard)
    if not partition:
        return None
    name, domain, value, _ = partition
    count = len(domain)
    if c.block_placements[node.block_id] != count or c.question_placements[qid] != count:
        return None

    def selected(test):
        source = inactive_question_test(test)
        if not source or test["Operator"] != "Selected" or source in c.duplicate_qids:
            return None
        raw = c.raw.get(source, {})
        choice = test["ChoiceLocator"].rsplit("/", 1)[1]
        if (c.question_placements[source] == 1 and raw.get("QuestionType") == "MC"
                and isinstance(raw.get("Choices"), dict) and choice in raw["Choices"]):
            return {source: test}

    def alternatives(op, parts):
        if op == "or" and all(parts):
            merged = {k: v for part in parts for k, v in part.items()}
            if len(merged) == sum(map(len, parts)):
                return merged

    tests = boolean_expression(logic, selected, combine=alternatives)
    if not tests or len(tests) != count:
        return None

    # Only a single prior assignment can control the partition. Another
    # write, including one using a different case, can make two arms run.
    plans = [
        (a["flow_id"], key) for a in c.assignments if a.get("kind") == "balanced_allocation"
        for key, field in a.get("fields", {}).items() if field == name
    ]
    if len(plans) != 1:
        return None
    draw, key = plans[0]
    assigned = False
    sources = {}
    for branch in c.execution_flow.children:
        if branch.id == draw:
            assigned = (branch.type == "randomizer"
                        and writer_counts(branch)[key] == c.writer_spellings[key.casefold()] > 0)
        if branch.type != "branch":
            continue
        prior = set()
        for visit in branch.children:
            if visit.type not in ("block", "standard"):
                continue
            if visit.block_id == node.block_id:
                arm = c.literal_partition(branch)
                if (not assigned or not arm or arm[:2] != (name, domain)
                        or arm[2] in sources or len(prior) != 1
                        or (arm[2] == value and visit is not node)):
                    return None
                sources[arm[2]] = next(iter(prior))
                break
            block = c.blocks.get(visit.block_id)
            if block:
                prior.update(e.question_id for e in block.elements if e.question_id in tests)
    if sources.keys() != domain or set(sources.values()) != tests.keys():
        return None

    source = sources[value]
    local = c.branch_answers.get(source)
    if not local or local[0] != c.referenced[source]:
        return None
    answer = local[1]
    if len(answer[1]) != 1 or answer[1][0].question_type != "multiple_choice":
        return None
    expr = c.answer_test(tests[source], answer, allow_missing=True)
    if expr:
        return expr, dict(
            kind="branch_followup", flow_id=node.id, branch_id=c.active_answer_branch.id,
            field=key, field_question=name, value=value, qid=qid, source_qid=source,
            source_question=answer[1][0].question_name,
            choice_id=tests[source]["ChoiceLocator"].rsplit("/", 1)[1],
            sources=sources,
        )
