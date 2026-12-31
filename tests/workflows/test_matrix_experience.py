"""Presentation releases only declared, committed, participant-visible data."""

from copy import deepcopy

import pytest

from edsl.workflows.live import LiveWorkflow
from edsl.workflows.matrix_presentation import (
    matrix_presentation,
    validate_presentation,
)
from edsl.workflows.templates import load_template


def test_receipts_scope_release_and_resume(tmp_path):
    exp = load_template("battle-of-sexes-message").expand({"rounds": 2, "groups": 2})
    config = matrix_presentation(exp)
    one, two, stranger = "group-1-player-1", "group-1-player-2", "group-2-player-2"
    message = 'Literal {{ 7 * 7 }} <img src=x onerror="alert(1)">'
    run = LiveWorkflow(exp, tmp_path, presentation=config)
    try:
        assert (
            run.snapshot(two)["game_experience"]["status"]
            == "Waiting for Player 1 to commit"
        )
        assert "commitment" not in run.snapshot(two)["game_experience"]
        key = run.snapshot(one)["game_guide"]["key"]
        assert key != run.snapshot(stranger)["game_guide"]["key"]
        item = run.snapshot(one)["items"][0]
        run.submit(one, item["id"], {"action": "Opera", "message": message})
        own = run.snapshot(one)["game_experience"]
        other = run.snapshot(two)["game_experience"]
        assert own["status"] == "Choice and message saved"
        assert own["commitment"] == {"own": True, "choice": "Opera", "message": message}
        assert other["status"] == "Your turn"
        assert other["commitment"] == {
            "own": False,
            "choice": "Opera",
            "message": message,
        }
        assert "commitment" not in run.snapshot(stranger)["game_experience"]
    finally:
        run.close()
    run = LiveWorkflow(exp, tmp_path, presentation=config, resume=True)
    try:
        assert run.snapshot(one)["game_guide"]["key"] == key
        assert run.snapshot(one)["game_experience"] == own
        assert run.snapshot(two)["game_experience"] == other
    finally:
        run.close()


def test_reject_sidecar_invented_message_bindings():
    exp = load_template("battle-of-sexes-message").expand({"groups": 2})
    config = matrix_presentation(exp)
    forged = deepcopy(config)
    forged["experience"]["rounds"][0]["commit"] = "g2-r1-commit"
    with pytest.raises(ValueError, match="declared"):
        validate_presentation(exp, forged)
    # Even a declaration in the experiment must bind to the same scoring round.
    exp.metadata["matrix_experience"] = forged["experience"]
    with pytest.raises(ValueError, match="dependencies"):
        validate_presentation(exp, forged)


def test_reject_message_field_that_is_not_free_text():
    exp = load_template("battle-of-sexes-message").expand()
    exp.metadata["matrix_experience"]["rounds"][0]["message"] = "action"
    with pytest.raises(ValueError, match="free-text"):
        matrix_presentation(exp)

@pytest.mark.parametrize('names', [['action'], ['missing'], ['message', 'message'], 'message'])
def test_optional_text_declaration_rejects_invalid_names(names):
    from edsl.workflows.definition import HumanWorkflow
    exp = load_template('battle-of-sexes-message').expand()
    data = exp.workflow.to_dict()
    data['steps'][0]['metadata']['optional_text_questions'] = names
    with pytest.raises(ValueError, match='optional_text_questions'):
        HumanWorkflow.from_dict(data)
