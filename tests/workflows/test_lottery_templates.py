"""Private draws, complete decisions, and actual model prompts for choice tasks."""

from copy import deepcopy
import json

import pytest

from edsl.workflows.live import LiveWorkflow
from edsl.workflows.templates import load_template, route_ai_players


@pytest.mark.parametrize(
    "name,case_name",
    [("allais", "b-zero"), ("ellsberg", "black-boundary"), ("bdm", "equal-price")],
)
def test_draw_is_private_until_complete_submission_and_pinned_on_resume(
    name, case_name, tmp_path
):
    template = load_template(name)
    _, case = template.rehearsal(case_name)
    experiment = template.expand({**case["parameters"], "groups": 2})
    answers = case["responses"][0]["answers"]
    root = tmp_path / "run"
    run = LiveWorkflow(experiment, root)
    try:
        first = run.snapshot("group-1-player")["items"][0]
        other = deepcopy(run.snapshot("group-2-player")["items"][0])
        public = (
            {"item": {"description": "one experimental item"}} if name == "bdm" else {}
        )
        assert run.coordinator._evaluate_derived(run.instance_id) == public
        with pytest.raises(ValueError):
            run.submit("group-1-player", first["id"], {})
        assert run.coordinator._evaluate_derived(run.instance_id) == public
        assert run.store.item_answers(first["id"]) is None
        run.submit("group-1-player", first["id"], answers)
        outcome = run.coordinator._evaluate_derived(run.instance_id)
        assert outcome == case["expected_derived"]
        feedback = deepcopy(run.snapshot("group-1-player")["items"][0])
        assert run.snapshot("group-2-player")["items"][0] == other
    finally:
        run.close()
    run = LiveWorkflow(experiment, root, resume=True)
    try:
        assert run.snapshot("group-1-player")["items"][0] == feedback
        run.submit("group-1-player", first["id"], answers)
        assert run.coordinator._evaluate_derived(run.instance_id) == outcome
        changed = dict(answers)
        key = next(iter(changed))
        changed[key] = 0 if name == "bdm" else "A" if name == "allais" else "Red"
        with pytest.raises(ValueError, match="different content"):
            run.submit("group-1-player", first["id"], changed)
        assert run.snapshot("group-2-player")["items"][0] == other
    finally:
        run.close()


@pytest.mark.parametrize(
    "name,case_name",
    [("allais", "b-zero"), ("ellsberg", "black-boundary"), ("bdm", "literal-item")],
)
def test_native_model_gets_choice_rules_without_private_draws(
    name, case_name, tmp_path
):
    experiment, case = load_template(name).rehearsal(case_name)
    answers = case["responses"][0]["answers"]
    experiment = route_ai_players(
        experiment,
        count=1,
        model="test",
        service="test",
        parameters={"canned_response": {**answers, "acknowledge": "Continue"}},
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        task = run.store.items(run.instance_id, step_name="g1-r1-choose")[0]
        assert run.advance_automatic()
        assert run.store.item_answers(task["id"]) == answers
        assert (
            run.coordinator._evaluate_derived(run.instance_id)
            == case["expected_derived"]
        )
        result = next((tmp_path / "run/results").glob(task["id"] + "-*.json"))
        prompts = json.dumps(json.loads(result.read_text())["data"][0]["prompt"])
        for hidden in [
            "Selected question:",
            "Drawn color:",
            "Random price:",
            "black_count",
        ]:
            assert hidden not in prompts
        if name == "allais":
            assert "probability 89%" in prompts
            assert "probability 90%" in prompts
        elif name == "ellsberg":
            assert "undisclosed mixture" in prompts
            assert "Black or Yellow" in prompts
        else:
            assert "{{ 7 * 7 }} <b>literal item</b>" in prompts
            assert "49 <b>literal item</b>" not in prompts
        assert run.advance_automatic()
        assert run.snapshot("group-1-player")["status"] == "completed"
    finally:
        run.close()


def test_ellsberg_composition_never_enters_participant_views(tmp_path):
    # Distinct hidden urns produce identical initial decision views. Do not label
    # a repeated
    # known urn an ambiguity task by revealing its composition in first feedback.
    views = []
    for count in [0, 60]:
        experiment = load_template("ellsberg").expand(
            {"black_count": count, "seed": "red-boundary-case-7", "rounds": 2}
        )
        run = LiveWorkflow(experiment, tmp_path / str(count))
        try:
            first = run.snapshot("group-1-player")["items"][0]
            views.append(first["questions"])
            run.submit(
                "group-1-player",
                first["id"],
                {"first": "Red", "second": "Black or Yellow"},
            )
            feedback = run.snapshot("group-1-player")["items"][0]
            text = json.dumps(feedback)
            assert "black_count" not in text
            assert "outcome-draw" not in text
            assert "Drawn color:" in text
            run.submit("group-1-player", feedback["id"], {"acknowledge": "Continue"})
            second = run.snapshot("group-1-player")["items"][0]
            assert "black_count" not in json.dumps(second)
            assert "fixed across rounds" in json.dumps(second)
        finally:
            run.close()
    assert views[0] == views[1]


@pytest.mark.parametrize(
    "name,parameters",
    [
        ("allais", {"low": 501}),
        ("ellsberg", {"black_count": 61}),
        ("ellsberg", {"black_count": -1}),
        ("bdm", {"cash": 1.5}),
        ("bdm", {"mode": "sell"}),
    ],
)
def test_lottery_parameters_reject_incoherent_treatments(name, parameters):
    with pytest.raises(ValueError):
        load_template(name).expand(parameters)
