"""Identical machine definitions are validated once per process."""

import pytest

from edsl import QuestionNumerical, Survey
from edsl.sharedstate import (
    Command, Machine, SharedState, SharedStateMap, StateType,
    arg, assign, field, state_field,
)
from edsl.sharedstate import dsl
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
