"""Identical machine definitions are validated once per process."""

from dataclasses import replace

import pytest

from edsl import QuestionNumerical, Survey
from edsl.sharedstate import (
    Command, Machine, SharedState, SharedStateMap, StateType,
    arg, assign, constant, field, state_field,
)
from edsl.sharedstate import dsl, model
from edsl.sharedstate.exceptions import MachineValidationError


def counter(name="Counter", start=0):
    return Machine(
        name=name,
        constants={},
        fields={"total": state_field(StateType.integer(), start)},
        commands={"add": Command(
            inputs={"amount": StateType.integer()},
            effects=(assign("total", field("total") + arg("amount")),),
        )},
        view={"total": field("total")},
    )


@pytest.fixture(autouse=True)
def fresh_cache():
    dsl._validated_definitions.clear()
    yield
    dsl._validated_definitions.clear()


@pytest.fixture
def count_full_checks(monkeypatch):
    calls = []
    original = Machine._validate

    def spy(self):
        calls.append(self.name)
        return original(self)

    monkeypatch.setattr(Machine, "_validate", spy)
    return calls


def test_identical_definitions_are_checked_once(count_full_checks):
    counter().validate()
    counter().validate()
    Machine.from_dict(counter().to_dict()).validate()
    assert count_full_checks == ["Counter"]


def test_different_definitions_are_each_checked(count_full_checks):
    counter(start=0).validate()
    counter(start=1).validate()
    counter(name="Other").validate()
    assert len(count_full_checks) == 3


def test_list_and_tuple_constants_are_checked_separately(count_full_checks):
    machine = counter()
    machine.constants["xs"] = [1]
    machine.fields["items"] = state_field(StateType.sequence(), constant("xs") + [2])
    machine.validate()

    # Both forms concatenate successfully, but their runtime types differ.
    decoded = Machine.from_dict(machine.to_dict())
    assert decoded.constants["xs"] == [1]
    decoded.validate()
    count_full_checks.clear()
    decoded.constants["xs"] = (1,)
    decoded.validate()
    assert count_full_checks == ["Counter"]


def test_invalid_checks_cannot_reuse_a_valid_definition():
    counter().validate()
    machine = replace(
        counter(), checks=[{"cases": [], "invariant": "missing_view"}]
    )
    with pytest.raises(MachineValidationError, match="named machine view"):
        machine.validate()


def test_literal_dict_does_not_validate_expression():
    machine = counter()
    # Keep even the args tuple identical so only the node type differs.
    literal = vars(field("missing")).copy()
    machine.fields["payload"] = state_field(StateType.any(), literal)
    machine.validate()

    decoded = Machine.from_dict(machine.to_dict())
    assert decoded.to_dict() == machine.to_dict()
    with pytest.raises(MachineValidationError, match="unbound state reference"):
        decoded.validate()


def test_integer_key_cannot_reuse_string_key_validation():
    machine = counter()
    machine.constants["labels"] = {"1": "one"}
    machine.validate()
    machine.constants["labels"] = {1: "one"}
    with pytest.raises(MachineValidationError, match="string map keys"):
        machine.validate()


def test_invalid_definition_fails_every_time():
    bad = Machine(
        name="Bad",
        constants={},
        fields={"total": state_field(StateType.integer(), 0)},
        commands={},
        view={"total": field("missing")},
    )
    for _ in range(2):
        with pytest.raises(MachineValidationError):
            bad.validate()


def test_survey_load_checks_shared_machine_once(count_full_checks):
    states = SharedStateMap(SharedState(c=counter()), state_id="cache-test")
    handle = states.by("group").c
    items = []
    for i in range(5):
        q = QuestionNumerical(question_name=f"n{i}", question_text="How many?")
        items += [handle.read(), q, handle.add(amount=q.answer)]
    data = Survey(items).to_dict()
    dsl._validated_definitions.clear()
    count_full_checks.clear()

    Survey.from_dict(data)
    Survey.from_dict(data)
    assert count_full_checks == ["Counter"]


def test_cache_is_bounded():
    cache = dsl._ValidatedDefinitions(limit=2)
    for key in "abc":
        cache.add(key)
    assert not cache.seen("a")
    assert cache.seen("b") and cache.seen("c")


def test_each_decode_is_an_independent_object():
    data = SharedState(counter=counter()).to_dict()
    first, second = SharedState.from_dict(data), SharedState.from_dict(data)
    assert first is not second
    assert first.machines["counter"] is not second.machines["counter"]
    assert first.to_dict() == second.to_dict() == data


def test_changing_a_decoded_definition_never_reaches_a_later_decode():
    """A SharedState is frozen but holds ordinary dicts; decodes must not share them."""
    data = SharedState(counter=counter()).to_dict()
    first = SharedState.from_dict(data)
    first.machines["counter"].constants["injected"] = 999
    first.machines["extra"] = counter(name="Extra")
    later = SharedState.from_dict(data)
    assert later.to_dict() == data
    assert set(later.machines) == {"counter"}


def test_state_maps_decoded_from_one_map_are_independent():
    """What a state backend relies on when it takes a private copy of its map."""
    original = SharedStateMap(SharedState(counter=counter()), state_id="s")
    a = SharedStateMap.from_dict(original.to_dict())
    b = SharedStateMap.from_dict(original.to_dict())
    assert a.definition is not b.definition
    assert a.definition is not original.definition


def test_data_json_would_change_gets_no_key():
    assert model._serialized_key({1: "a"}) is None
    assert model._serialized_key({"a": (1, 2)}) is None
    assert model._serialized_key({"a": float("nan")}) is None
    assert model._serialized_key({"a": [1, 2]}) is not None


def test_loaded_survey_steps_share_one_definition():
    state = SharedStateMap(SharedState(counter=counter()), state_id="s")
    handle = state.by("all").counter
    q = QuestionNumerical(question_name="n", question_text="How many?")
    survey = Survey([handle.read(), q, handle.add(amount=q.answer)])
    loaded = Survey.from_dict(survey.to_dict())
    steps = [
        step
        for table in (loaded._state_reads, loaded._state_before_writes, loaded._state_writes)
        for group in table.values()
        for step in group
    ]
    assert len(steps) == 2
    assert steps[0].definition is steps[1].definition


def test_conflicting_definitions_for_one_state_id_still_fail():
    q = QuestionNumerical(question_name="n", question_text="How many?")
    a = SharedStateMap(SharedState(counter=counter(start=0)), state_id="s")
    b = SharedStateMap(SharedState(counter=counter(start=1)), state_id="s")
    with pytest.raises(Exception, match="conflicting definitions"):
        Survey([a.by("all").counter.read(), q, b.by("all").counter.add(amount=q.answer)])


def test_two_loads_of_a_survey_share_no_definition():
    state = SharedStateMap(SharedState(counter=counter()), state_id="s")
    handle = state.by("all").counter
    q = QuestionNumerical(question_name="n", question_text="How many?")
    data = Survey([handle.read(), q, handle.add(amount=q.answer)]).to_dict()

    def definitions(survey):
        return {
            id(step.definition)
            for table in (survey._state_reads, survey._state_before_writes, survey._state_writes)
            for group in table.values()
            for step in group
        }

    first, second = Survey.from_dict(data), Survey.from_dict(data)
    assert len(definitions(first)) == len(definitions(second)) == 1
    assert not definitions(first) & definitions(second)


def test_steps_decoded_without_a_shared_dict_are_independent():
    state = SharedStateMap(SharedState(counter=counter()), state_id="s")
    data = model.step_to_dict(state.by("all").counter.read())
    assert model.step_from_dict(data).definition is not model.step_from_dict(data).definition
    shared = {}
    assert (
        model.step_from_dict(data, shared).definition
        is model.step_from_dict(data, shared).definition
    )


def test_cache_respects_initializer_order(count_full_checks):
    first = counter()
    first.fields["copy"] = state_field(StateType.integer(), field("total"))
    first.validate()
    second = counter()
    second.fields["copy"] = first.fields["copy"]
    second.fields["total"] = second.fields.pop("total")
    assert model._serialized_key(first.to_dict()) != model._serialized_key(second.to_dict())
    # Forward references are valid, so verify the cache miss directly.
    second.validate()
    assert count_full_checks == ["Counter", "Counter"]


def test_limits_checked_before_copying(monkeypatch):
    machine = counter()
    machine.constants["oversized"] = [0] * 10001
    monkeypatch.setattr(dsl, "_definition_key", lambda _: pytest.fail("copied too early"))
    with pytest.raises(ValueError, match="max_collection_items"):
        machine.validate()


def test_escaped_surrogate_in_definition():
    machine = counter()
    machine.constants["text"] = "\ud800"
    machine.validate()
