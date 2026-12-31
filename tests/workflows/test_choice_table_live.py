"""Choice tables must mean the same thing in a browser and an EDSL interview."""

import pytest

from edsl import QuestionMatrix
from edsl.workflows.live import validate_answers, validate_browser_survey
from edsl.workflows.structured import ChoiceTable


def matrix():
    return QuestionMatrix(
        question_name="choices",
        question_text="Choose for each row",
        question_items=["first", "second"],
        question_options=[1, 2],
        include_comment=False,
    )


def test_matrix_supported_without_answer_repair():
    q = matrix()
    validate_browser_survey(q.to_survey())
    assert validate_answers(q.to_survey(), {"choices": {"first": 2, "second": 1}}) == {
        "choices": {"first": 2, "second": 1}
    }


@pytest.mark.parametrize(
    "answer",
    [
        {"first": 1, "second": 2, "extra": 1},
        {"first": True, "second": 2},
        {"first": "1", "second": 2},
        {"first": 1},
        {"first": 0, "second": 2},
    ],
)
def test_matrix_does_not_drop_rows_or_coerce_invalid_choices(answer):
    q = matrix()
    with pytest.raises(ValueError):
        validate_answers(q.to_survey(), {"choices": answer})
    with pytest.raises(ValueError):
        ChoiceTable("choices", "Choose", q.question_items, q.question_options).validate(
            {"choices": answer}
        )


@pytest.mark.parametrize("kind", ["choice_table", "strategy_table"])
def test_monotonicity_flag_must_be_boolean(kind):
    from edsl.workflows.structured import StrategyTable

    cls = ChoiceTable if kind == "choice_table" else StrategyTable
    with pytest.raises(ValueError, match="boolean"):
        cls.from_dict(
            {
                "type": kind,
                "question_name": "choices",
                "question_text": "Choose",
                "rows": ["one", "two"],
                "options": ["A", "B"],
                "require_monotone": "false",
            }
        )


@pytest.mark.parametrize("option", ["permissive", "randomize_items"])
def test_unsupported_matrix_semantics_fail_explicitly(option):
    q = QuestionMatrix(
        question_name="choices",
        question_text="Choose",
        question_items=["one", "two"],
        question_options=["A", "B"],
        **{option: True}
    )
    with pytest.raises(ValueError, match="fixed rows"):
        validate_browser_survey(q.to_survey())


@pytest.mark.parametrize(
    "name,params",
    [
        ("risk-mpl", {"a_low": 201}),
        ("risk-mpl", {"b_high": 9}),
        ("risk-mpl", {"require_monotone": "false"}),
        ("time-mpl", {"sooner_days": 30, "later_days": 30}),
        ("time-mpl", {"later_start": 99}),
        ("time-mpl", {"later_increment": 0}),
    ],
)
def test_price_list_parameters_reject_incoherent_treatments(name, params):
    from edsl.workflows.templates import load_template

    with pytest.raises(ValueError):
        load_template(name).expand(params)


@pytest.mark.parametrize("name", ["risk-mpl", "time-mpl"])
def test_price_list_uses_native_edsl_model_answer_and_prompt(name, tmp_path):
    import json
    from edsl.workflows.live import LiveWorkflow
    from edsl.workflows.templates import load_template, route_ai_players

    template = load_template(name)
    experiment, case = template.rehearsal(
        "all-later" if name == "time-mpl" else "all-risky"
    )
    answers = case["responses"][0]["answers"]["choices"]
    experiment = route_ai_players(
        experiment,
        count=1,
        model="test",
        service="test",
        parameters={
            "canned_response": {
                "choices": json.dumps(answers),
                "acknowledge": "Continue",
            }
        },
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        task = run.store.items(run.instance_id, step_name="g1-r1-choose")[0]
        assert run.coordinator._evaluate_derived(run.instance_id) == {}
        assert run.advance_automatic()
        assert run.store.item_answers(task["id"]) == {"choices": answers}
        assert (
            run.coordinator._evaluate_derived(run.instance_id)
            == case["expected_derived"]
        )
        results = next((tmp_path / "run/results").glob(task["id"] + "-*.json"))
        prompt = json.dumps(json.loads(results.read_text())["data"][0]["prompt"])
        for row in answers:
            assert row in prompt
        assert "Selected row:" not in prompt
        assert run.advance_automatic()
        assert run.snapshot("group-1-player")["status"] == "completed"
    finally:
        run.close()


def test_randomized_payment_is_private_until_choice_and_pinned_on_resume(tmp_path):
    from copy import deepcopy
    from edsl.workflows.live import LiveWorkflow
    from edsl.workflows.templates import load_template

    experiment = load_template("risk-mpl").expand(
        {"groups": 2, "seed": "private-restart-seed"}
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        first = run.snapshot("group-1-player")["items"][0]
        second = deepcopy(run.snapshot("group-2-player")["items"][0])
        assert run.coordinator._evaluate_derived(run.instance_id) == {}
        answer = {
            "choices": dict.fromkeys(first["questions"][0]["question_items"], "B")
        }
        run.submit("group-1-player", first["id"], answer)
        outcome = deepcopy(run.coordinator._evaluate_derived(run.instance_id))
        assert set(outcome) == {"g1-r1-outcome"}
        feedback = deepcopy(run.snapshot("group-1-player")["items"][0])
        assert run.snapshot("group-2-player")["items"][0] == second
    finally:
        run.close()
    run = LiveWorkflow(experiment, tmp_path / "run", resume=True)
    try:
        assert run.snapshot("group-1-player")["items"][0] == feedback
        run.submit("group-1-player", first["id"], answer)
        assert run.coordinator._evaluate_derived(run.instance_id) == outcome
        with pytest.raises(ValueError, match="different content"):
            run.submit(
                "group-1-player",
                first["id"],
                {"choices": dict.fromkeys(answer["choices"], "A")},
            )
        assert run.coordinator._evaluate_derived(run.instance_id) == outcome
        assert run.snapshot("group-2-player")["items"][0] == second
    finally:
        run.close()
