"""Repeated-game memory is authored as data and reaches actual model prompts."""

import json
import pytest
from edsl.workflows import WorkflowExperiment
from edsl.workflows.live import LiveWorkflow
from edsl.workflows.templates import load_template, route_ai_players


@pytest.mark.parametrize(
    "window,rounds", [(0, [1, 2, 3, 4]), (1, [4]), (2, [3, 4]), (20, [1, 2, 3, 4])]
)
def test_memory_window_expands_to_own_group_ancestors(window, rounds):
    exp = load_template("battle-of-sexes").expand(
        {"rounds": 5, "groups": 2, "memory_rounds": window}
    )
    assert exp.workflow.step("g1-r1-choose").participant_history == ()
    for group in [1, 2]:
        selection = exp.workflow.step(f"g{group}-r5-choose").participant_history
        assert [s.source_step for s in selection] == [
            f"g{group}-r{r}-{phase}" for r in rounds for phase in ["choose", "feedback"]
        ]
    assert WorkflowExperiment.from_dict(exp.to_dict()).to_dict() == exp.to_dict()


def test_default_full_history_reaches_round_five_model_call_and_survives_resume(
    tmp_path,
):
    exp = load_template("battle-of-sexes").expand({"rounds": 5, "full_feedback": True})
    exp = route_ai_players(
        exp,
        count=1,
        model="test",
        service="test",
        parameters={
            "canned_response": {"action": "Football", "acknowledge": "Continue"}
        },
    )
    human, ai = "group-1-player-1", "group-1-player-2"
    run = LiveWorkflow(exp, tmp_path, debug=True)
    human_choices = ["Opera", "Football", "Opera", "Football"]
    try:
        for r, choice in enumerate(human_choices, 1):
            assert run.advance_automatic()  # AI's sealed choice.
            item = run.snapshot(human)["items"][0]
            assert item["step"] == f"g1-r{r}-choose"
            run.submit(human, item["id"], {"action": choice})
            assert run.advance_automatic()  # AI acknowledges feedback.
            item = run.snapshot(human)["items"][0]
            run.submit(human, item["id"], {"acknowledge": "Continue"})
        frozen = run.snapshot(ai)["items"][0]["questions"][0]["question_text"]
        assert frozen.count("Your previous experience:") == 1
        assert frozen.count("Earlier question:") == 8
        for r, choice in enumerate(human_choices, 1):
            assert frozen.count(f"Round {r} results.") == 1
            assert (
                f"Round {r} results. You chose Football. The other player chose {choice}."
                in frozen
            )
        assert "Round 5 results." not in frozen
        tokens = run.tokens.copy()
    finally:
        run.close()
    run = LiveWorkflow(exp, tmp_path, resume=True, debug=True)
    try:
        assert run.tokens == tokens
        assert run.snapshot(ai)["items"][0]["questions"][0]["question_text"] == frozen
        assert run.advance_automatic()
        calls = [c for c in run.debug.listing()["calls"] if c["step"] == "g1-r5-choose"]
        assert len(calls) == 1
        request = run.debug.detail(calls[0]["id"])["request"]
        assert (
            "You are Player 2 in a 5-round Battle of the Sexes game."
            in request["system_prompt"]
        )
        assert (
            "Maximize your own total token payoff across all 5 rounds."
            in request["system_prompt"]
        )
        prompt = request["user_prompt"]
        assert frozen in prompt
        for r in range(1, 5):
            assert prompt.count(f"Round {r} results.") == 1
        assert prompt.count("Earlier question:") == 8
    finally:
        run.close()
