"""Question prerequisites used to schedule an interview and validate its order."""


def execution_dependencies(survey) -> dict[str, set[str]]:
    """Return the prerequisite question names for each dependent question."""
    if not hasattr(survey, "dag"):
        return {}

    names = [q.question_name for q in survey.questions]
    by_index = dict(enumerate(names))
    dag = {}
    for child, parents in survey.dag().items():
        # End-of-survey targets have no corresponding question task.
        prerequisites = {by_index[p] for p in parents if p in by_index}
        if child in by_index and prerequisites:
            dag[by_index[child]] = prerequisites

    # A skip or stop decision must finish before any question it could affect.
    rules = getattr(survey, "rule_collection", None)
    for rule in getattr(rules, "non_default_rules", ()) or ():
        if rule.current_q in by_index:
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
