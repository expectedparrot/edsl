"""Public payoff tables preserve sealed choices and native outcome ordering."""

from copy import deepcopy
import json

import pytest
from click.testing import CliRunner

from edsl.__main__ import app
from edsl.workflows.live import LiveWorkflow
from edsl.workflows.matrix_presentation import matrix_presentation
from edsl.workflows.templates import load_template


def experiment():
    return load_template("battle-of-sexes").expand({"rounds": 2})


def question(run, person):
    return run.snapshot(person)["items"][0]["questions"][0]


def test_readiness_precedes_the_existing_matrix_presentation(tmp_path):
    from edsl.workflows.readiness import add_readiness

    exp, _ = add_readiness(experiment(), name="arrival")
    run = LiveWorkflow(exp, tmp_path, presentation=matrix_presentation(exp))
    try:
        for name in ["group-1-player-1", "group-1-player-2"]:
            item = run.snapshot(name)["items"][0]
            assert item["questions"][0]["question_options"] == ["Ready"]
            assert "payoff_table" not in item["questions"][0]
            run.submit(name, item["id"], {"ready": "Ready"})
        assert question(run, "group-1-player-1")["payoff_table"]["cells"] == [
            [[3, 2], [0, 0]],
            [[0, 0], [2, 3]],
        ]
    finally:
        run.close()


def test_table_is_native_and_own_perspective_survives_resume(tmp_path):
    exp = experiment()
    config = matrix_presentation(exp)
    original = exp.to_dict()
    p1, p2 = "group-1-player-1", "group-1-player-2"
    run = LiveWorkflow(exp, tmp_path, presentation=config)
    try:
        one = question(run, p1)["payoff_table"]
        two = question(run, p2)["payoff_table"]
        assert one["cells"] == [[[3, 2], [0, 0]], [[0, 0], [2, 3]]]
        assert two["cells"] == [[[2, 3], [0, 0]], [[0, 0], [3, 2]]]
        assert one["title"] == "Round 1. You are player 1. Choose privately."
        token = run.tokens[p1]
        item = run.snapshot(p2)["items"][0]
        run.submit(p2, item["id"], {"action": "Football"})
        assert question(run, p1)["payoff_table"] == one
        assert "answers" not in run.snapshot(p1)
    finally:
        run.close()
    run = LiveWorkflow(exp, tmp_path, resume=True, presentation=config)
    try:
        assert run.tokens[p1] == token
        item = run.snapshot(p1)["items"][0]
        run.submit(p1, item["id"], {"action": "Football"})
        assert "Your payoff is 2" in question(run, p1)["question_text"]
        assert "Your payoff is 3" in question(run, p2)["question_text"]
        assert "payoff_table" not in question(run, p1)
        assert exp.to_dict() == original
        assert json.loads((tmp_path / "experiment.json").read_text()) == original
    finally:
        run.close()


def test_matrix_transposition_uses_off_diagonal_native_values(tmp_path):
    exp = experiment()
    # Asymmetry makes both axis transposition and pair-order mistakes visible.
    exp.workflow.derived_values[0].fields["payoffs"].options["matrix"]["AB"] = [4, 7]
    exp.workflow.derived_values[0].fields["payoffs"].options["matrix"]["BA"] = [9, 5]
    run = LiveWorkflow(exp, tmp_path, presentation=matrix_presentation(exp))
    try:
        assert question(run, "group-1-player-2")["payoff_table"]["cells"] == [
            [[2, 3], [5, 9]],
            [[7, 4], [3, 2]],
        ]
    finally:
        run.close()


def test_binding_rejects_wrong_round_and_invalid_title(tmp_path):
    exp = experiment()
    config = matrix_presentation(exp)
    invalid = deepcopy(config)
    invalid["steps"]["g1-r1-choose"]["outcome"] = "g1-r2-outcome"
    with pytest.raises(ValueError, match="this step"):
        LiveWorkflow(exp, tmp_path, presentation=invalid)
    invalid = deepcopy(config)
    invalid["steps"]["g1-r1-choose"]["title"] = "{{ shared_state.private }}"
    with pytest.raises(ValueError, match="participant traits"):
        LiveWorkflow(exp, tmp_path, presentation=invalid)


def test_cli_builds_payoff_matrix_sidecar(tmp_path):
    exp = experiment()
    exp.save(tmp_path / "game.json")
    result = CliRunner().invoke(
        app,
        [
            "orchestration",
            "matrix-presentation",
            "--file",
            str(tmp_path / "game.json"),
            "--output",
            str(tmp_path / "ui.json"),
        ],
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["status"] == "ok"
    assert json.loads((tmp_path / "ui.json").read_text()) == matrix_presentation(exp)


@pytest.mark.parametrize(
    "a,b,payoffs",
    [
        ("Opera", "Opera", [3, 2]),
        ("Opera", "Football", [0, 0]),
        ("Football", "Opera", [0, 0]),
        ("Football", "Football", [2, 3]),
    ],
)
def test_full_feedback_is_sealed_until_settlement_and_survives_resume(
    tmp_path, a, b, payoffs
):
    exp = load_template("battle-of-sexes").expand({"rounds": 2, "full_feedback": True})
    config = matrix_presentation(exp)
    p1, p2 = "group-1-player-1", "group-1-player-2"
    run = LiveWorkflow(exp, tmp_path, presentation=config)
    try:
        first = run.snapshot(p1)["items"][0]
        second = run.snapshot(p2)["items"][0]
        assert "matrix_feedback" not in first
        run.submit(p2, second["id"], {"action": b})
        assert "matrix_feedback" not in run.snapshot(p1)["items"][0]
        run.submit(p1, first["id"], {"action": a})
        cards = []
        for who, own, peer, pay, otherpay in [
            (p1, a, b, payoffs[0], payoffs[1]),
            (p2, b, a, payoffs[1], payoffs[0]),
        ]:
            item = run.snapshot(who)["items"][0]
            card = item["matrix_feedback"]
            assert (card["own_choice"], card["peer_choice"]) == (own, peer)
            assert (card["own_payoff"], card["peer_payoff"]) == (pay, otherpay)
            assert card["cells"][card["selected_row"]][card["selected_column"]] == [
                pay,
                otherpay,
            ]
            text = item["questions"][0]["question_text"]
            assert f"You chose {own}." in text
            assert f"The other player chose {peer}." in text
            assert f"Your payoff is {pay} tokens." in text
            cards.append(card)
    finally:
        run.close()
    run = LiveWorkflow(exp, tmp_path, resume=True, presentation=config)
    try:
        assert [
            run.snapshot(p)["items"][0]["matrix_feedback"] for p in (p1, p2)
        ] == cards
    finally:
        run.close()


def test_sidecar_cannot_enable_feedback_for_private_treatment(tmp_path):
    private = experiment()
    public = load_template("battle-of-sexes").expand(
        {"rounds": 2, "full_feedback": True}
    )
    config = matrix_presentation(public)
    with pytest.raises(ValueError, match="declared in the experiment"):
        LiveWorkflow(private, tmp_path, presentation=config)
    # Adding presentation metadata cannot broaden a private scoring treatment.
    for step in private.workflow.steps:
        step.metadata.update(public.workflow.step(step.name).metadata)
    from edsl.workflows.matrix_presentation import validate_presentation

    with pytest.raises(ValueError, match="visibility"):
        validate_presentation(private, config)
