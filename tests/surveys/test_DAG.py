from edsl.surveys.dag import DAG


def test_dag_initialization():
    data = {"a": ["b", "c"], "b": ["d"], "c": [], "d": []}
    dag = DAG(data)
    assert dag.data == data


def test_reverse_mapping():
    data = {"a": ["b", "c"], "b": ["d"], "c": [], "d": []}
    dag = DAG(data)
    reverse_mapping = dag._create_reverse_mapping()
    expected_reverse_mapping = {"b": {"a"}, "c": {"a"}, "d": {"b"}}
    assert reverse_mapping == expected_reverse_mapping


def test_get_all_children_no_children():
    data = {"a": [], "b": [], "c": []}
    dag = DAG(data)
    children = dag.get_all_children("a")
    assert children == set()


def test_get_all_children_direct_children():
    data = {"a": ["b", "c"], "b": [], "c": []}
    dag = DAG(data)
    children = dag.get_all_children("b")
    assert children == {"a"}


def test_get_all_children_nested_children():
    data = {"a": ["b"], "b": ["c"], "c": ["d"], "d": []}
    dag = DAG(data)
    children = dag.get_all_children("a")
    assert children == set({})


def test_restore_validates_without_expanding_all_skip_dependencies(monkeypatch):
    from edsl import Survey
    from edsl.surveys.rules.rule_collection import RuleCollection

    survey = Survey.example().add_skip_rule("q2", "q0 == 'yes'")
    expected = survey.dag()

    def unexpected_expansion(self):
        raise AssertionError("loading should not expand every edge")

    with monkeypatch.context() as patch:
        patch.setattr(RuleCollection, "dag", property(unexpected_expansion))
        loaded = Survey.from_dict(survey.to_dict())
    assert loaded.dag() == expected
    assert loaded.dag()[2] == {0, 1}


def test_restore_rejects_cycle_between_memory_and_skip_rule():
    import pytest
    from edsl import Survey
    from edsl.surveys.memory.memory import Memory

    survey = Survey.example().add_skip_rule("q2", "q0 == 'yes'")
    survey.memory_plan["q0"] = Memory(["q2"])
    with pytest.raises(ValueError, match="Cycles detected"):
        Survey(survey.questions, memory_plan=survey.memory_plan,
               rule_collection=survey.rule_collection)


def test_contiguous_page_dependencies_agree_with_rendering_dag():
    from edsl import QuestionFreeText, Survey
    from edsl.surveys.dag import ConstructDAG

    survey = Survey([
        QuestionFreeText(question_name=f"q{i}", question_text=f"Q{i}") for i in range(12)
    ])
    survey.add_stop_rule("q1", "q1 == 'stop'")
    survey.add_rule("q3", "q3 == 'jump'", "q8")
    survey.add_skip_rule("q9", "q6 == 'skip'")
    survey.add_targeted_memory("q11", "q7")
    dag = ConstructDAG(survey)
    full, compact = dag.rendering_dag(), dag.page_dependencies()

    def conflict(graph, start, end):
        return any(start <= p < end for i in range(start, end) for p in graph.get(i, ()))

    assert 1 in full[10] and 1 not in compact.get(10, ())
    for start in range(len(survey)):
        for end in range(start + 1, len(survey) + 1):
            assert conflict(full, start, end) == conflict(compact, start, end)
