"""One serialized text requirement across delivery and native submission paths."""

from datetime import datetime, timedelta, timezone
import pytest
from edsl import Agent, QuestionFreeText
from edsl.workflows import ExecutionPlan, Workflow, WorkflowExperiment, human, llm, role
from edsl.workflows.live import LiveWorkflow, create_live_app


def experiment(*, optional=False, ai=False, deadline=None):
    metadata = {"optional_text_questions": ["message"] if optional else []}
    if deadline is not None:
        metadata["deadline"] = deadline
    workflow = Workflow("Text requirements")
    workflow.step(
        "message",
        QuestionFreeText(
            question_name="message", question_text="Send a message."
        ).to_survey(),
        metadata=metadata,
    )
    return WorkflowExperiment(
        workflow.compile(),
        [],
        [Agent(name="a", traits={"role": "player"})],
        ExecutionPlan().bind(
            role("player"),
            (
                llm(model="test", service="test", parameters={"canned_response": ""})
                if ai
                else human()
            ),
        ),
    )


@pytest.mark.parametrize("optional", [False, True])
def test_api_and_direct_submission_apply_same_requirement(tmp_path, optional):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    run = LiveWorkflow(experiment(optional=optional), tmp_path / "run")
    try:
        client = TestClient(create_live_app(run))
        client.get("/join/" + run.tokens["a"])
        item = client.get("/api/state").json()["items"][0]
        response = client.post(
            f"/api/items/{item['id']}/submit",
            json={"answers": {"message": ""}},
            headers={"X-EDSL-Submit": "1"},
        )
        assert response.status_code == (200 if optional else 409)
        if not optional:
            assert run.store.submission_intent(item["id"]) is None
            with pytest.raises(ValueError, match="message: enter text"):
                run.coordinator.submit(
                    item["id"], {"message": ""}, idempotency_key="direct-invalid"
                )
            assert run.store.submission_intent(item["id"]) is None
            literal = " {{ 7*7 }} <script>example</script> "
            run.submit("a", item["id"], {"message": literal})
            assert run.store.item_answers(item["id"]) == {"message": literal}
        else:
            assert run.store.item_answers(item["id"]) == {"message": ""}
            # Accepted-response retries retain their original identity and value.
            run.submit("a", item["id"], {"message": ""})
        assert run.store.instance_status(run.instance_id) == "completed"
    finally:
        run.close()


@pytest.mark.parametrize("optional", [False, True])
def test_actual_test_model_reply_obeys_text_requirement(tmp_path, optional):
    run = LiveWorkflow(experiment(optional=optional, ai=True), tmp_path / "run")
    try:
        item = run.store.items(run.instance_id)[0]
        if optional:
            assert run.advance_automatic()
            assert run.store.item_answers(item["id"]) == {"message": ""}
            assert run.store.instance_status(run.instance_id) == "completed"
        else:
            with pytest.raises(ValueError, match="message: enter text"):
                run.advance_automatic()
            assert run.store.submission_intent(item["id"]) is None
            assert run.store.item(item["id"])["status"] == "failed"
    finally:
        run.close()


def test_timeout_policy_validates_required_text_and_optional_default(
    tmp_path, monkeypatch
):
    now = [datetime(2026, 12, 8, tzinfo=timezone.utc)]
    monkeypatch.setattr("edsl.workflows.store._now", lambda: now[0].isoformat())
    config = {
        "version": 1,
        "seconds": 5,
        "on_expiry": "answer",
        "answers": {"message": ""},
    }
    with pytest.raises(ValueError, match="message: enter text"):
        experiment(deadline=config)
    run = LiveWorkflow(
        experiment(optional=True, deadline=config), tmp_path / "optional"
    )
    try:
        item = run.snapshot("a")["items"][0]
        now[0] += timedelta(seconds=6)
        assert run.snapshot("a")["status"] == "completed"
        assert run.store.item_answers(item["id"]) == {"message": ""}
    finally:
        run.close()
    config["answers"] = {"message": "Timed out"}
    run = LiveWorkflow(experiment(ai=True, deadline=config), tmp_path / "required")
    try:
        item = run.store.items(run.instance_id)[0]
        for _ in range(3):
            with pytest.raises(ValueError, match="message: enter text"):
                run.advance_automatic()
            assert run.store.submission_intent(item["id"]) is None
            assert run.store.item(item["id"])["status"] == "ready"
        assert not run.advance_automatic()
        now[0] += timedelta(seconds=6)
        assert run.snapshot("a")["status"] == "completed"
        assert run.store.item_answers(item["id"]) == {"message": "Timed out"}
    finally:
        run.close()
