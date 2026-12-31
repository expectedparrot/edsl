"""Question prerequisites used to schedule an interview and validate its order."""


def content_dependencies(survey) -> dict[int, set[int]]:
    """What each question's text needs: memory and piping, by question index.

    Rules are left out. A condition that reads a question nobody was asked sees
    no answer, so rules never need a prerequisite to exist.
    """
    from .construct_dag import ConstructDAG

    combined = survey.memory_plan.dag + ConstructDAG(survey).piping_dag
    return {child: set(parents) for child, parents in combined.items()}


def _round_allocation(read, write, question, rounds):
    """Only the native atomic round allocator can share a shuffled binding."""
    from ...sharedstate import balanced_allocator, current

    rid = write.inputs.get("round_id")
    machine = read.definition.machines.get(read.target)
    if (
        machine is None
        or not isinstance(rid, str)
        or not isinstance(machine.constants.get("rounds"), (list, tuple))
        or rid not in machine.constants["rounds"]
        or write.inputs
        != {"round_id": rid, "respondent_id": current.agent.respondent_id}
        or write.scope != read.scope
        or question.question_text
        != "{{ shared_state." + read.target + ".alternatives[" + repr(rid) + "] }}"
    ):
        return False
    if read.state_id not in rounds:
        try:
            expected = balanced_allocator(**machine.constants)
        except (ValueError, TypeError):
            return False
        if expected.to_dict() != machine.to_dict():
            return False
        rounds[read.state_id] = (read.target, read.scope, set())
    target, scope, seen = rounds[read.state_id]
    if read.target != target or read.scope != scope or rid in seen:
        return False
    seen.add(rid)
    return True


def _independent_allocations(survey, reads):
    """Can each allocation travel with its own compute question?

    Only a private allocate/read pair whose view is consumed immediately
    qualifies. Distinct rounds share a binding only when each reads its
    own reservation. Other consumers still require snapshot barriers.
    """
    from ...sharedstate.balanced_allocation import allocation_answer_template

    before = survey._state_before_writes
    if (
        survey._state_writes
        or reads.keys() != before.keys()
        or getattr(survey, "_instruction_names_to_instructions", None)
    ):
        return False
    bindings, targets, rounds = set(), set(), {}
    for question in survey.questions:
        name = question.question_name
        if name not in reads:
            if "shared_state" in str(question.to_dict()):
                return False
            continue
        if len(reads[name]) != 1 or len(before[name]) != 1:
            return False
        read, write = reads[name][0], before[name][0]
        if (
            question.question_type != "compute"
            or write.command != "allocate"
            or write.state_id != read.state_id
            or write.target != read.target
        ):
            return False
        if "round_id" in write.inputs:
            if read.state_id in bindings and read.state_id not in rounds:
                return False
            if read.target in targets and read.state_id not in rounds:
                return False
            if not _round_allocation(read, write, question, rounds):
                return False
        else:
            machine = read.definition.machines.get(read.target)
            if machine is None or write.scope != read.scope:
                return False
            count = machine.constants.get("sample_size", 1)
            if (
                type(count) is not int or count < 1
                or question.question_text != allocation_answer_template(read.target, count)
                or read.state_id in bindings
                or read.target in targets
            ):
                return False
        bindings.add(read.state_id)
        targets.add(read.target)
    return True


def _local_quota_reads(survey, reads):
    """Check that every state snapshot is consumed at its own anchor.

    Quiz and screening sections may move around ordinary questions. Keep
    the relative order of all reads and writes, including allocations.
    """
    from ...sharedstate import completion_quota, current
    from ...sharedstate.balanced_allocation import allocation_answer_template
    from ...sharedstate.completion_quota import quota_answer_template

    before = survey._state_before_writes
    if (
        survey._state_writes or not before.keys() <= reads.keys()
        or getattr(survey, "_instruction_names_to_instructions", None)
        or any("shared_state" in str(rule.expression) for rule in survey.rule_collection.non_default_rules)
    ):
        return False
    found = False
    for question in survey.questions:
        name = question.question_name
        if name not in reads:
            if "shared_state" in str(question.to_dict()):
                return False
            continue
        writes = before.get(name, ())
        if len(reads[name]) != 1 or len(writes) > 1 or question.question_type != "compute":
            return False
        read, = reads[name]
        machine = read.definition.machines.get(read.target)
        if machine is None:
            return False
        if writes:
            write, = writes
            if (write.state_id, write.target, write.scope) != (read.state_id, read.target, read.scope):
                return False
            if write.command == "allocate":
                count = machine.constants.get("sample_size", 1)
                if type(count) is not int or count < 1 or (
                    question.question_text != allocation_answer_template(read.target, count)
                ):
                    return False
                continue
            if write.command != "record" or write.inputs != {"respondent_id": current.agent.respondent_id}:
                return False
        limit = machine.constants.get("limit")
        if (
            type(limit) is not int or limit < 0
            or machine.to_dict() != completion_quota(limit).to_dict()
            or question.question_text != quota_answer_template(read.target, record=bool(writes))
        ):
            return False
        found = True
    return found


def execution_dependencies(
    survey, written_order: bool = True, *, include_skip_rules: bool = True,
) -> dict[str, set[str]]:
    """Return the prerequisite question names for each dependent question.

    A skip rule makes its question wait only for the questions its condition
    reads. In written order, a stop or jump waits for any earlier answers it
    reads, and later questions wait for its decision.

    Pass ``written_order=False`` when each respondent's own order is fixed
    separately, as for a survey with question-order blocks. Its runner asks
    questions one at a time in that order, so stop and jump rules need no edges
    to questions written after them, and edges in written order could contradict
    the respondent's order. For order validation only, skip rules can be
    checked separately so an optional read does not weaken a required
    content or state dependency on the very same question.
    """
    from ..block_order import skips_only_itself

    if not hasattr(survey, "dag"):
        return {}

    names = [q.question_name for q in survey.questions]
    by_index = dict(enumerate(names))
    if not written_order:
        rule_dag = content_dependencies(survey)
        for rule in survey.rule_collection.non_default_rules:
            if include_skip_rules and rule.before_rule:
                reads = set(rule.named_questions_by_index) - {rule.current_q}
                # Ordered interviews already serialize each respondent's tasks.
                # An optional read must not force a future block to run first.
                reads.difference_update(rule.question_name_to_index[n] for n in rule.prior_answers)
                if reads:
                    rule_dag.setdefault(rule.current_q, set()).update(reads)
    elif hasattr(survey, "rendering_dag"):
        rule_dag = survey.rendering_dag()
    else:
        rule_dag = survey.dag()
    dag = {}
    for child, parents in rule_dag.items():
        # End-of-survey targets have no corresponding question task.
        prerequisites = {by_index[p] for p in parents if p in by_index}
        if child in by_index and prerequisites:
            dag[by_index[child]] = prerequisites

    # A stop or jump decision must finish before any question it could affect.
    rules = getattr(survey, "rule_collection", None)
    if written_order:
        for rule in getattr(rules, "non_default_rules", ()) or ():
            if rule.current_q in by_index and not skips_only_itself(rule):
                # A fast compute can finish before a concurrent screener.
                # Its post-answer rule runs immediately, even when both
                # questions could be rendered together on a browser page.
                for parent in rule.named_questions_by_index:
                    if parent in by_index and parent < rule.current_q:
                        dag.setdefault(names[rule.current_q], set()).add(names[parent])
                for later in names[rule.current_q + 1 :]:
                    dag.setdefault(later, set()).add(names[rule.current_q])

    writes = getattr(survey, "_state_writes", {})
    if writes:
        preceding_writes = []
        for name in names:
            if preceding_writes:
                dag.setdefault(name, set()).update(preceding_writes)
            if writes.get(name):
                preceding_writes.append(name)

    # State scopes and command inputs can refer to answers outside the prompt.
    reads = getattr(survey, "_state_reads", {})
    for steps_by_question in (
        writes,
        getattr(survey, "_state_before_writes", {}),
        reads,
    ):
        for name, steps in steps_by_question.items():
            for step in steps:
                for ref in getattr(step, "answer_refs", ()):
                    if ref.question_name != name:
                        dag.setdefault(name, set()).add(ref.question_name)

    # Shuffled interviews already run serially in their drawn order. An
    # independent allocation needs its inputs above, not the preceding page.
    if not written_order and reads and _independent_allocations(survey, reads):
        return dag

    # A shuffled run is serial. No unrelated question needs to wait for
    # a quota snapshot that its own compute step has already consumed.
    if not written_order and reads and _local_quota_reads(survey, reads):
        anchors = [name for name in names if reads.get(name)]
        for first, second in zip(anchors, anchors[1:]):
            dag.setdefault(second, set()).add(first)
        return dag

    # Each read starts a snapshot phase. Its members wait for the read, and
    # the next read waits for every question in the preceding phase.
    anchors = [i for i, name in enumerate(names) if reads.get(name)]
    for start, end in zip(anchors, anchors[1:] + [len(names)]):
        for later in names[start + 1 : end]:
            dag.setdefault(later, set()).add(names[start])
        if end < len(names):
            dag.setdefault(names[end], set()).update(names[start:end])
    return dag
