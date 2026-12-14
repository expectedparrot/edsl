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
