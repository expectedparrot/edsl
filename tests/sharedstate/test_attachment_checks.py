import json
from dataclasses import replace
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from edsl import InterviewSchedule, QuestionFreeText, Survey
from edsl.__main__ import app
from edsl.base import BaseException as EDSLException
from edsl.examples.shared_state.exploration_faults import single_seat, review
from edsl.jobs.exceptions import JobsValueError
from edsl.sharedstate import (
    Machine,
    MachineValidationError,
    SharedState,
    SharedStateMap,
    StateRead,
    SharedStateAuthoringError,
    StateCheckError,
    current,
)
from edsl.sharedstate.exploration import explore_machine


def bound(machine):
    return SharedStateMap(SharedState(target=machine), state_id="study").by("a").target


def question():
    return QuestionFreeText(question_name="selection", question_text="Which seat?")


def seat(repaired=True, **options):
    machine, cases, check = single_seat(repaired=repaired)
    return replace(machine, checks=[{"cases": cases, **check, **options}])


def test_failed_definition_can_be_saved_but_cannot_be_attached():
    machine = Machine.from_json(seat(False).to_json())
    handle = bound(machine)
    with pytest.raises(StateCheckError) as caught:
        Survey([handle.read(), question()])
    assert isinstance(caught.value, SharedStateAuthoringError)
    assert isinstance(caught.value, EDSLException)
    assert caught.value.status == "failed"
    assert "selection" in str(caught.value) and "within_capacity" in str(caught.value)
    assert [step["inputs"]["who"] for step in caught.value.trace] == ["A", "B"]


def test_success_checked_once_per_target_and_checked_again_on_package_load(tmp_path):
    handle = bound(seat())
    q = question()
    with patch(
        "edsl.sharedstate.exploration.explore_machine", wraps=explore_machine
    ) as run:
        survey = Survey([handle.read(), q, handle.claim(who=q.answer)])
        assert run.call_count == 1
    path = str(tmp_path / "s.ep")
    survey.git.save(path, sync_coop=False)
    with patch(
        "edsl.sharedstate.exploration.explore_machine", wraps=explore_machine
    ) as run:
        restored = Survey.git.load(path, sync_coop=False)
        assert run.call_count >= 1
    assert restored.to_dict() == survey.to_dict()


def test_inconclusive_is_typed_and_distinct_from_failure():
    with pytest.raises(StateCheckError) as caught:
        Survey([bound(seat(max_states=1)).read(), question()])
    assert caught.value.status == "inconclusive" and caught.value.trace is None
    assert "max_states" in str(caught.value)


def test_survey_cli_validation_reloads_and_enforces_property(tmp_path):
    payload = Survey([bound(seat()).read(), question()]).to_dict()
    step = payload["state_steps"]["reads"]["selection"][0]
    step["definition"]["machines"]["target"] = seat(False).to_dict()
    with pytest.raises(StateCheckError, match="invariant_violation"):
        Survey.from_dict(payload)
    path = tmp_path / "survey.json"
    path.write_text(json.dumps(payload))
    receipt = CliRunner().invoke(
        app, ["validate", "--file", str(path), "--type", "survey"]
    )
    assert receipt.exit_code == 5, receipt.output
    error = json.loads(receipt.stdout)["error"]
    assert error["code"] == "VALIDATION_ERROR" and "within_capacity" in error["message"]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"target": "gone"}, "unknown machine target"),
        ({"command": "typo"}, "unknown command"),
        ({"inputs": {}}, "missing inputs"),
        ({"inputs": {"who": "C"}}, "invalid input"),
        ({"command": "$close"}, "takes no inputs"),
    ],
)
def test_invalid_write_reports_question_and_operation(change, message):
    handle = bound(seat())
    with pytest.raises(SharedStateAuthoringError, match=message) as caught:
        Survey([question(), replace(handle.claim(who="A"), **change)])
    assert isinstance(caught.value, EDSLException)
    assert "selection" in str(caught.value)


@pytest.mark.parametrize("step_kind", ["read", "before", "after"])
def test_scope_answer_references_checked_at_anchor(step_kind):
    machine, _, _ = single_seat(repaired=True)
    first = question()
    later = QuestionFreeText(question_name="later", question_text="Later?")
    if step_kind == "before":
        machine = replace(
            machine,
            commands={
                "claim": replace(machine.commands["claim"], timing="before_question")
            },
        )
    handle = SharedStateMap(SharedState(target=machine)).by(later.answer).target
    if step_kind == "read":
        sequence = [handle.read(), first, later]
    elif step_kind == "before":
        sequence = [handle.claim(who="A"), first, later]
    else:
        sequence = [first, handle.claim(who="A"), later]
    with pytest.raises(SharedStateAuthoringError, match="unavailable answers") as exc:
        Survey(sequence)
    assert "selection" in str(exc.value) and "later" in str(exc.value)


@pytest.mark.parametrize("tamper", ["anchor", "phase"])
def test_reopen_rejects_orphan_and_wrong_phase(tamper):
    h = bound(seat())
    payload = Survey([h.read(), question(), h.claim(who="A")]).to_dict()
    writes = payload["state_steps"]["writes"].pop("selection")
    if tamper == "phase":
        payload["state_steps"]["before_writes"] = {"selection": writes}
    else:
        payload["state_steps"]["writes"]["ghost"] = writes
    with pytest.raises(SharedStateAuthoringError):
        Survey.from_dict(payload)


@pytest.mark.parametrize("condition_field", ["stop_when", "finalize_when"])
def test_scheduling_enforces_completion_only_for_requested_machine(condition_field):
    machine, cases, _ = review(repaired=False)
    machine = replace(machine, checks=[{"cases": cases}])
    h = bound(machine)
    Survey([h.read(), question()])
    with pytest.raises(StateCheckError, match="no_completion_path") as exc:
        InterviewSchedule.rounds(1, **{condition_field: h.is_complete()})
    assert exc.value.trace == [{"command": "return"}]
    open_handle = bound(replace(machine, complete_when=False, checks=[]))
    Survey([open_handle.read(), question()])
    with pytest.raises(JobsValueError, match=condition_field):
        InterviewSchedule.rounds(1, **{condition_field: open_handle.is_complete()})
    repaired, _, _ = review(repaired=True)
    schedule = InterviewSchedule.rounds(
        1,
        **{
            condition_field: bound(
                replace(repaired, checks=machine.checks)
            ).is_complete()
        },
    )
    data = schedule.to_dict()
    assert InterviewSchedule.from_dict(data) == schedule
    data[condition_field]["definition"]["machines"]["target"] = machine.to_dict()
    with pytest.raises(StateCheckError, match=condition_field):
        InterviewSchedule.from_dict(data)


def test_unused_machine_does_not_gate_an_unrelated_read():
    # A SharedStateMap holds one machine, but a step's definition may hold more.
    read = StateRead(
        state_id="seats",
        definition=SharedState(good=seat(), unused=seat(False)),
        scope="a",
        target="good",
        step_id="read-good",
    )
    Survey([read, question()])


def test_malformed_declaration_uses_edsl_error():
    with pytest.raises(MachineValidationError, match="checks") as exc:
        bound(replace(seat(), checks=[{"cases": [], "inveriant": "true"}]))
    assert isinstance(exc.value, EDSLException)


def test_unknown_context_root_is_a_binding_error():
    with pytest.raises(SharedStateAuthoringError, match="context reference"):
        Survey([question(), bound(seat()).claim(who=current.unknown.who)])


def test_ordinary_waiting_state_does_not_fail_a_safety_property():
    machine, cases, _ = single_seat(repaired=True)
    machine = replace(
        machine,
        complete_when=False,
        checks=[{"cases": cases, "invariant": "within_capacity"}],
    )
    Survey([bound(machine).read(), question()])


def test_bad_check_case_and_bad_command_timing_throw_typed_exceptions():
    with pytest.raises(StateCheckError) as error:
        Survey([bound(seat(cases=[{"command": "bad"}])).read(), question()])
    assert error.value.status == "invalid"
    machine, _, _ = single_seat(repaired=True)
    handle = bound(
        replace(
            machine,
            commands={"claim": replace(machine.commands["claim"], timing="typo")},
        )
    )
    with pytest.raises(SharedStateAuthoringError, match="timing"):
        Survey([question(), handle.claim(who="A")])


def test_scheduled_completion_can_use_calls_from_separate_safety_checks():
    machine, cases, _ = review(repaired=True)
    checks = [{"cases": [case]} for case in cases]
    h = bound(replace(machine, checks=checks))
    Survey([h.read(), question()])
    schedule = InterviewSchedule.rounds(1, finalize_when=h.is_complete())
    assert InterviewSchedule.from_dict(schedule.to_dict()) == schedule

    broken, _, _ = review(repaired=False)
    with pytest.raises(StateCheckError) as exc:
        InterviewSchedule.rounds(
            1, finalize_when=bound(replace(broken, checks=checks)).is_complete()
        )
    assert exc.value.trace == [{"command": "return"}]


def test_saved_limits_cannot_remove_automatic_work_bound(monkeypatch):
    monkeypatch.setattr("edsl.sharedstate.exploration._AUTOMATIC_TRANSITION_BUDGET", 2)
    with pytest.raises(StateCheckError, match="automatic budget") as exc:
        Survey([bound(seat(max_transitions=1_000_000)).read(), question()])
    assert exc.value.status == "inconclusive"
