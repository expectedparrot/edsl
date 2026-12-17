"""Question prerequisites used to schedule an interview and validate its order."""


def content_dependencies(survey) -> dict[int, set[int]]:
    """What each question's text needs: memory and piping, by question index.

    Rules are left out. A condition that reads a question nobody was asked sees
    no answer, so rules never need a prerequisite to exist.
    """
    from .construct_dag import ConstructDAG

    combined = survey.memory_plan.dag + ConstructDAG(survey).piping_dag
    return {child: set(parents) for child, parents in combined.items()}


def execution_dependencies(survey, written_order: bool = True) -> dict[str, set[str]]:
    """Return the prerequisite question names for each dependent question.

    A skip rule makes its question wait only for the questions its condition
    reads. A stop or jump rule decides whether questions after it are asked, so
    with ``written_order`` those later questions wait for it.

    Pass ``written_order=False`` when each respondent's own order is fixed
    separately, as for a survey with question-order blocks. Its runner asks
    questions one at a time in that order, so stop and jump rules need no edges
    to questions written after them, and edges in written order could contradict
    the respondent's order.
    """
    from ..block_order import skips_only_itself

    if not hasattr(survey, "dag"):
        return {}

    names = [q.question_name for q in survey.questions]
    by_index = dict(enumerate(names))
    if not written_order:
        rule_dag = content_dependencies(survey)
        for rule in survey.rule_collection.non_default_rules:
            if rule.before_rule:
                reads = set(rule.named_questions_by_index) - {rule.current_q}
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

    # Each read starts a snapshot phase. Its members wait for the read, and
    # the next read waits for every question in the preceding phase.
    anchors = [i for i, name in enumerate(names) if reads.get(name)]
    for start, end in zip(anchors, anchors[1:] + [len(names)]):
        for later in names[start + 1 : end]:
            dag.setdefault(later, set()).add(names[start])
        if end < len(names):
            dag.setdefault(names[end], set()).update(names[start:end])
    return dag
