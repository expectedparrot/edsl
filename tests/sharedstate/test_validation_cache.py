"""Identical machine definitions are validated once per process."""

import pytest

from edsl import QuestionNumerical, Survey
from edsl.sharedstate import (
    Command, Machine, SharedState, SharedStateMap, StateType,
    arg, assign, field, state_field,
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
    model._decoded_definitions.clear()
    yield
    dsl._validated_definitions.clear()
    model._decoded_definitions.clear()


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
    count_full_checks.clear()

    Survey.from_dict(data)
    assert len(count_full_checks) <= 1


def test_cache_is_bounded():
    cache = dsl._ValidatedDefinitions(limit=2)
    for key in "abc":
        cache.add(key)
    assert not cache.seen("a")
    assert cache.seen("b") and cache.seen("c")


def test_identical_serialized_definitions_decode_to_one_object():
    data = SharedState(counter=counter()).to_dict()
    first = SharedState.from_dict(data)
    assert SharedState.from_dict(dict(data)) is first
    assert first.to_dict() == data


def test_different_serialized_definitions_decode_separately():
    a = SharedState.from_dict(SharedState(counter=counter(start=0)).to_dict())
    b = SharedState.from_dict(SharedState(counter=counter(start=1)).to_dict())
    assert a is not b
    assert a.to_dict() != b.to_dict()


def test_data_json_would_change_is_not_cached():
    assert model._serialized_key({1: "a"}) is None
    assert model._serialized_key({"a": (1, 2)}) is None
    assert model._serialized_key({"a": float("nan")}) is None
    assert model._serialized_key({"a": [1, 2]}) is not None


def test_invalid_definition_is_not_cached():
    data = SharedState(counter=counter()).to_dict()
    data["version"] = 2
    for _ in range(2):
        with pytest.raises(Exception):
            SharedState.from_dict(data)
    assert model._serialized_key(data) is not None
    assert model._decoded_definitions.get(model._serialized_key(data)) is None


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
