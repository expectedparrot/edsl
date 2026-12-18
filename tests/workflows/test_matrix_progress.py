"""Released outcomes drive totals; display compaction leaves model memory intact."""

from edsl.workflows.live import LiveWorkflow
from edsl.workflows.matrix_presentation import matrix_presentation
from edsl.workflows.templates import load_template


def test_totals_wait_for_results_survive_refresh_and_finish(tmp_path):
    exp = load_template("battle-of-sexes-message").expand({"rounds": 2, "groups": 2})
    ui = matrix_presentation(exp)
    run = LiveWorkflow(exp, tmp_path, presentation=ui)
    p1, p2 = "group-1-player-1", "group-1-player-2"

    def send(person, answers):
        item = run.snapshot(person)["items"][0]
        return run.submit(person, item["id"], answers)

    try:
        assert run.snapshot(p1)["game_progress"]["own_total"] == 0
        send(p1, {"action": "Opera", "message": "First message."})
        assert run.snapshot(p1)["game_progress"]["rounds"] == []
        send(p2, {"action": "Opera"})
        for _ in range(3):
            progress = run.snapshot(p1)["game_progress"]
            assert (progress["own_total"], progress["peer_total"]) == (3, 2)
            assert len(progress["rounds"]) == 1
        assert run.snapshot("group-2-player-1")["game_progress"]["rounds"] == []
        send(p1, {"acknowledge": "Continue"})
        send(p2, {"acknowledge": "Continue"})
        item = run.snapshot(p1)["items"][0]
        message_question = next(
            q for q in item["questions"] if q["question_name"] == "message"
        )
        assert "Your previous experience:" in message_question["question_text"]
        assert "First message." in message_question["question_text"]
        assert "Your previous experience:" not in message_question["display_text"]
        assert "First message." not in message_question["display_text"]
        assert "First message." in progress["rounds"][0]["feedback"]
        send(p1, {"action": "Football", "message": "Second message."})
        assert len(run.snapshot(p1)["game_progress"]["rounds"]) == 1
        send(p2, {"action": "Football"})
        progress = run.snapshot(p1)["game_progress"]
        assert (progress["own_total"], progress["peer_total"]) == (5, 5)
        assert len(progress["rounds"]) == 2
        send(p1, {"acknowledge": "Continue"})
        send(p2, {"acknowledge": "Continue"})
        assert run.snapshot(p1)["status"] == "completed"
        assert run.snapshot(p1)["game_progress"] == progress
    finally:
        run.close()
    run = LiveWorkflow(exp, tmp_path, resume=True, presentation=ui)
    try:
        assert run.snapshot(p1)["game_progress"] == progress
    finally:
        run.close()


def test_private_feedback_does_not_gain_peer_totals(tmp_path):
    exp = load_template("battle-of-sexes").expand({"rounds": 2})
    run = LiveWorkflow(exp, tmp_path, presentation=matrix_presentation(exp))
    try:
        for person in ["group-1-player-1", "group-1-player-2"]:
            item = run.snapshot(person)["items"][0]
            run.submit(person, item["id"], {"action": "Opera"})
        assert "game_progress" not in run.snapshot("group-1-player-1")
    finally:
        run.close()
