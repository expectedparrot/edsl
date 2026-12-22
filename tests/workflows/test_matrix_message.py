"""Committed choices and literal messages precede the receiver's model call."""

from copy import deepcopy
import pytest
from edsl.workflows.live import LiveWorkflow
from edsl.workflows.matrix_presentation import matrix_presentation
from edsl.workflows.templates import load_template, route_ai_players


def experiment():
    return load_template("battle-of-sexes-message").expand({"rounds": 2})


@pytest.mark.parametrize(
    "message", ["", "Please join me. Literal {{ 7 * 7 }} and <b>hello</b>."]
)
def test_message_is_in_actual_model_prompt_and_survives_resume(tmp_path, message):
    exp = route_ai_players(
        experiment(),
        count=1,
        model="test",
        service="test",
        parameters={"canned_response": {"action": "Opera", "acknowledge": "Continue"}},
    )
    ui = matrix_presentation(exp)
    human, ai = "group-1-player-1", "group-1-player-2"
    run = LiveWorkflow(exp, tmp_path, presentation=ui, debug=True)
    try:
        assert run.snapshot(ai)["items"] == []
        assert not run.advance_automatic()
        assert run.debug.listing()["total"] == 0
        item = run.snapshot(human)["items"][0]
        assert item["step"] == "g1-r1-commit"
        assert item["questions"][0]["payoff_table"]["cells"] == [
            [[3, 2], [0, 0]],
            [[0, 0], [2, 3]],
        ]
        run.submit(human, item["id"], {"action": "Football", "message": message})
        with pytest.raises(ValueError, match="different"):
            run.submit(human, item["id"], {"action": "Opera", "message": message})
        frozen = run.snapshot(ai)["items"][0]["questions"][0]["question_text"]
        assert "Player 1 has already committed to Football" in frozen
        assert (message or "No message sent") in frozen
        token = run.tokens[human]
    finally:
        run.close()
    run = LiveWorkflow(exp, tmp_path, resume=True, presentation=ui, debug=True)
    try:
        assert run.tokens[human] == token
        assert run.snapshot(ai)["items"][0]["questions"][0]["question_text"] == frozen
        assert run.advance_automatic()
        call = run.debug.listing()["calls"][0]
        prompt = run.debug.detail(call["id"])["request"]["user_prompt"]
        assert frozen in prompt
        assert message in prompt
        feedback = run.snapshot(human)["items"][0]
        card = feedback["matrix_feedback"]
        assert (
            card["own_choice"],
            card["peer_choice"],
            card["own_payoff"],
            card["peer_payoff"],
        ) == ("Football", "Opera", 0, 0)
        assert (card["selected_row"], card["selected_column"]) == (1, 0)
        run.advance_automatic()  # receiver acknowledges
        run.submit(human, feedback["id"], {"acknowledge": "Continue"})
        assert run.snapshot(ai)["items"] == []
        assert not run.advance_automatic()
        item = run.snapshot(human)["items"][0]
        run.submit(
            human,
            item["id"],
            {"action": "Opera", "message": "A new message for round two."},
        )
        assert run.advance_automatic()
        call = next(
            c for c in run.debug.listing()["calls"] if c["step"] == "g1-r2-reply"
        )
        prompt = run.debug.detail(call["id"])["request"]["user_prompt"]
        assert message in prompt and "A new message for round two." in prompt
        assert "Player 1 has already committed to Opera" in prompt
        assert run.snapshot(human)["items"][0]["matrix_feedback"]["own_payoff"] == 3
    finally:
        run.close()


def test_feedback_binding_requires_visibility_of_both_sources(tmp_path):
    exp = experiment()
    config = matrix_presentation(exp)
    invalid = deepcopy(config)
    invalid["feedback"]["g1-r1-feedback"]["decision_step"] = "g1-r2-reply"
    with pytest.raises(ValueError, match="declared"):
        LiveWorkflow(exp, tmp_path, presentation=invalid)
