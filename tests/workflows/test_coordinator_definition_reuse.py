"""Definition reuse must preserve mutation detection and detached ownership."""

from dataclasses import replace

import pytest

from edsl import QuestionFreeText, Survey
from edsl.sharedstate import SQLiteStateBackend
from edsl.workflows import (
    Collection,
    SQLiteWorkflowStore,
    Workflow,
    WorkflowCoordinator,
)
from edsl.workflows import coordinator as module


def setup_workflow(tmp_path):
    state = Collection("reused-ledger")
    state.definition.machines["collection"].constants["variant"] = True
    ledger = state.by("study").collection
    question = QuestionFreeText(question_name="reply", question_text="Original")
    builder = Workflow("reused definition")
    first = builder.step(
        "first",
        Survey([question]),
        writes=(ledger.add(actor="person", value=question.answer),),
    )
    builder.step(
        "second",
        Survey([question]),
        after=first,
        writes=(ledger.add(actor="person", value=question.answer),),
    )
    workflow = builder.compile()
    store = SQLiteWorkflowStore(tmp_path / "workflow.sqlite")
    backend = SQLiteStateBackend(state, tmp_path / "state.sqlite")
    return workflow, store, backend


def construct(workflow, store, backend):
    return WorkflowCoordinator(
        workflow, store, state_backends={backend.state_map.state_id: backend}
    )


def test_reused_definition_is_detached_and_observes_caller_edits(tmp_path):
    workflow, store, backend = setup_workflow(tmp_path)
    first = construct(workflow, store, backend)
    first.workflow.steps[0].survey.questions[0].question_text = "Private edit"
    second = construct(workflow, store, backend)
    assert second.workflow.steps[0].survey.questions[0].question_text == "Original"
    assert first.workflow is not second.workflow
    workflow.steps[0].survey.questions[0].question_text = "New protocol"
    third = construct(workflow, store, backend)
    assert third.workflow.steps[0].survey.questions[0].question_text == "New protocol"
    assert second.workflow.steps[0].survey.questions[0].question_text == "Original"
    workflow.steps[0].metadata["deadline"] = {"seconds": -1}
    with pytest.raises(ValueError):
        construct(workflow, store, backend)


@pytest.mark.parametrize("target", ["backend", "later_operation"])
def test_reuse_cannot_hide_changed_state_definition_or_collapse_json_types(
    tmp_path, target
):
    workflow, store, backend = setup_workflow(tmp_path)
    construct(workflow, store, backend)
    definition = (
        backend.state_map.definition
        if target == "backend"
        else workflow.steps[1].writes[0].definition
    )
    # Python True == 1, but these are distinct serialized protocol values.
    definition.machines["collection"].constants["variant"] = 1
    with pytest.raises(ValueError, match="different definitions"):
        construct(workflow, store, backend)


def test_backend_is_serialized_once_per_construction_and_rechecked_after_edit(
    tmp_path, monkeypatch
):
    workflow, store, backend = setup_workflow(tmp_path)
    definition = backend.state_map.definition
    original = type(definition).to_dict
    reads = []

    def serialized(self):
        if self is definition:
            reads.append(True)
        return original(self)

    monkeypatch.setattr(type(definition), "to_dict", serialized)
    construct(workflow, store, backend)
    assert len(reads) == 1
    definition.machines["collection"].constants["variant"] = 1
    with pytest.raises(ValueError, match="different definitions"):
        construct(workflow, store, backend)
    assert len(reads) == 2


def test_distinct_changed_definition_in_a_later_operation_is_checked(tmp_path):
    workflow, store, backend = setup_workflow(tmp_path)
    original = workflow.steps[0].writes[0].definition
    changed = type(original).from_dict(original.to_dict())
    changed.machines["collection"].constants["variant"] = 1
    late = replace(workflow.steps[1].writes[0], definition=changed)
    revised = replace(
        workflow,
        steps=(workflow.steps[0], replace(workflow.steps[1], writes=(late,))),
    )
    with pytest.raises(ValueError, match="different definitions"):
        construct(revised, store, backend)


def test_oversized_definitions_are_not_retained(tmp_path, monkeypatch):
    workflow, store, backend = setup_workflow(tmp_path)
    monkeypatch.setattr(module, "_MAX_CACHED_WORKFLOW_BYTES", 1)

    def forbidden(_):
        raise AssertionError("Large definition entered the process cache")

    monkeypatch.setattr(module, "_compiled_workflow", forbidden)
    first = construct(workflow, store, backend)
    first.workflow.steps[0].survey.questions[0].question_text = "Private edit"
    second = construct(workflow, store, backend)
    assert second.workflow.steps[0].survey.questions[0].question_text == "Original"


def test_python_metadata_container_types_survive_cloning(tmp_path):
    workflow, store, backend = setup_workflow(tmp_path)
    workflow.metadata["pairs"] = [(1, 2), (3, 4)]
    result = construct(workflow, store, backend)
    assert result.workflow.to_dict() == workflow.to_dict()
    assert isinstance(result.workflow.metadata["pairs"][0], tuple)
    result.workflow.metadata["pairs"].append((5, 6))
    assert len(workflow.metadata["pairs"]) == 2


def test_mapping_insertion_order_survives_cached_cloning(tmp_path):
    workflow, store, backend = setup_workflow(tmp_path)
    workflow.metadata["labels"] = {"z": "first", "a": "second"}
    for _ in range(2):
        result = construct(workflow, store, backend)
        assert list(result.workflow.metadata["labels"]) == ["z", "a"]


def test_nonportable_functional_questions_keep_distinct_callables(tmp_path):
    from edsl.questions import QuestionFunctional

    question = QuestionFunctional(
        question_name="computed",
        function_name="compute",
        function_source_code="def compute(scenario, agent_traits):\n    return 1\n",
    )
    builder = Workflow("legacy functional workflow")
    builder.step("first", Survey([question]))
    workflow = builder.compile()
    store = SQLiteWorkflowStore(tmp_path / "functional.sqlite")
    first = WorkflowCoordinator(workflow, store)
    second = WorkflowCoordinator(workflow, store)
    first_function = first.workflow.steps[0].survey.questions[0].func
    second_function = second.workflow.steps[0].survey.questions[0].func
    assert first_function is not second_function
    first_function.private_note = "first coordinator"
    assert not hasattr(second_function, "private_note")
