"""Operator traces preserve exact prompts without broadening participant access."""

import asyncio
import json

import pytest
from edsl import Agent, QuestionNumerical, Survey
from edsl.workflows import ExecutionPlan, Workflow, WorkflowExperiment, human, llm, role
from edsl.workflows.live import LiveWorkflow, create_live_app
from edsl.workflows.live_debug import clean


def experiment():
    w = Workflow("Debug demo")
    w.step(
        "round-1-choose",
        Survey(
            [
                QuestionNumerical(
                    question_name="amount",
                    question_text="Choose 0 to 10. Private prompt marker.",
                    min_value=0,
                    max_value=10,
                )
            ]
        ),
    )
    return WorkflowExperiment(
        w.compile(),
        [],
        [
            Agent(name="Human", traits={"role": "human"}),
            Agent(name="AI", traits={"role": "ai"}),
        ],
        ExecutionPlan()
        .bind(role("human"), human())
        .bind(role("ai"), llm(model="test", parameters={"canned_response": "4"})),
    )


def test_actual_model_call_capture_auth_and_resume(tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    exp = experiment()
    run = LiveWorkflow(exp, tmp_path, debug=True)
    try:
        assert run.advance_automatic()
        listing = run.debug.listing()
        assert listing["total"] == 1
        record = run.debug.detail(listing["calls"][0]["id"])
        assert record["source"] == "captured"
        assert record["status"] == "response"
        assert record["execution_status"] == "succeeded"
        assert record["duration_ms"] is not None
        assert "Private prompt marker." in record["request"]["user_prompt"]
        assert record["response"]
        assert record["decoded_answers"] == {"amount": 4}
        token = run.debug.token
        ids = [c["id"] for c in listing["calls"]]
        client = TestClient(create_live_app(run))
        client.get("/join/" + run.tokens["Human"])
        assert client.get("/api/debug/calls").status_code == 401
        assert "llm-debug" not in client.get("/").text
        assert "Private prompt marker" not in client.get("/api/debug/calls").text
        assert client.get("/debug/" + run.tokens["Human"]).status_code == 401
        assert "matrix_feedback" not in client.get("/api/state").json()["items"][0]
        assert client.get("/debug/" + token).status_code == 200
        assert "llm-debug" in client.get("/").text
        assert client.get("/api/debug/calls").json()["total"] == 1
        assert "request" not in client.get("/api/debug/calls").json()["calls"][0]
        assert (
            client.get("/api/debug/calls/" + record["id"]).json()["request"]
            == record["request"]
        )
        assert client.get("/api/debug/calls?limit=999").status_code == 400
        assert client.get("/api/debug/calls/missing").status_code == 404
        assert client.post("/api/debug/logout").status_code == 403
        assert (
            client.post("/api/debug/logout", headers={"X-EDSL-Submit": "1"}).status_code
            == 200
        )
        assert client.get("/api/debug/calls").status_code == 401
        assert client.get("/api/state").status_code == 200
    finally:
        run.close()
    run = LiveWorkflow(exp, tmp_path, resume=True, debug=True)
    try:
        assert run.debug.token == token
        assert [c["id"] for c in run.debug.listing()["calls"]] == ids
    finally:
        run.close()
    run = LiveWorkflow(exp, tmp_path, resume=True)
    try:
        assert run.debug is None
        assert (
            TestClient(create_live_app(run)).get("/api/debug/calls").status_code == 404
        )
    finally:
        run.close()


def test_import_previous_saved_results_without_inventing_timing(tmp_path):
    exp = experiment()
    run = LiveWorkflow(exp, tmp_path)
    try:
        assert run.advance_automatic()
        assert not (tmp_path / "debug.sqlite").exists()
        token = run.tokens["Human"]
    finally:
        run.close()
    run = LiveWorkflow(exp, tmp_path, resume=True, debug=True)
    try:
        assert run.tokens["Human"] == token
        entry = run.debug.listing()["calls"][0]
        assert entry["source"] == "saved_results"
        assert entry["duration_ms"] is None
        detail = run.debug.detail(entry["id"])
        assert "Private prompt marker" in detail["request"]["user_prompt"]
        assert detail["decoded_answers"] == {"amount": 4}
        run.debug.import_results()
        assert run.debug.listing()["total"] == 1
    finally:
        run.close()


def test_failed_and_repeated_provider_calls_are_recorded_and_redacted(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("DEBUG_TEST_API_KEY", "private-key-for-test")
    run = LiveWorkflow(experiment(), tmp_path, debug=True)

    class Model:
        model = "fake"
        _inference_service_ = "fake"

        def to_dict(self):
            return {"parameters": {"api_key": "private-key-for-test", "max_tokens": 10}}

        async def async_execute_model_call(self, user_prompt, system_prompt, **kwargs):
            assert run.debug.listing()["calls"][0]["status"] == "running"
            if user_prompt == "fail":
                raise RuntimeError("Bearer private-key-for-test")
            return {"answer": "<img src=x onerror=alert(1)>", "authorization": "secret"}

    try:
        item = next(
            i for i in run.store.items(run.instance_id) if i["participant_id"] == "AI"
        )
        attempt = run.store.start_attempt(item["id"], lease_seconds=30)
        from edsl.language_models.call_observer import execute_with_observer

        model = Model()
        with run.debug.capture(item, attempt, run.coordinator.open(item["id"]).survey):
            with pytest.raises(RuntimeError):
                asyncio.run(
                    execute_with_observer(
                        model,
                        model.async_execute_model_call,
                        {
                            "user_prompt": "fail",
                            "system_prompt": "private-key-for-test",
                        },
                    )
                )
            asyncio.run(
                execute_with_observer(
                    model,
                    model.async_execute_model_call,
                    {"user_prompt": "retry", "system_prompt": "system"},
                )
            )
        records = [run.debug.detail(c["id"]) for c in run.debug.listing()["calls"]]
        assert len(records) == 2
        assert {r["status"] for r in records} == {"error", "response"}
        assert "private-key-for-test" not in json.dumps(records)
        assert all(r["model_parameters"]["api_key"] == "[redacted]" for r in records)
        assert run.debug.listing(limit=1)["total"] == 2
        assert len(run.debug.listing(offset=1, limit=1)["calls"]) == 1
    finally:
        run.close()


def test_redaction_preserves_usage_counts():
    assert clean({"input_tokens": 12, "api_key": "abc", "authorization": "xyz"}) == {
        "input_tokens": 12,
        "api_key": "[redacted]",
        "authorization": "[redacted]",
    }


def test_call_observer_is_task_local_and_restored_after_error():
    from edsl.language_models.call_observer import (
        observe_model_calls,
        execute_with_observer,
    )

    seen = []

    async def call(value):
        await asyncio.sleep(0)
        return value

    async def observer(model, fn, params, question):
        seen.append((model, question))
        return await fn(**params)

    async def observed():
        with observe_model_calls(observer):
            return await execute_with_observer("observed", call, {"value": 1}, "q")

    async def ordinary():
        return await execute_with_observer("ordinary", call, {"value": 2}, "q")

    async def main():
        assert await asyncio.gather(observed(), ordinary()) == [1, 2]
        try:
            with observe_model_calls(observer):
                raise ValueError("test")
        except ValueError:
            pass
        assert await ordinary() == 2

    asyncio.run(main())
    assert seen == [("observed", "q")]


def test_decoded_answer_belongs_only_to_the_matching_successful_call(tmp_path):
    from copy import deepcopy
    from types import SimpleNamespace

    run = LiveWorkflow(experiment(), tmp_path, debug=True)
    try:
        run.advance_automatic()
        record = run.debug.detail(run.debug.listing()["calls"][0]["id"])
        failed = deepcopy(record)
        failed.update(
            id="failed-retry",
            status="error",
            response=None,
            error={"type": "RuntimeError", "message": "earlier failure"},
        )
        failed.pop("decoded_answers", None)
        run.debug.save(failed)
        invalid = deepcopy(record)
        invalid.update(id="invalid-reply", response={"bad": "earlier malformed answer"})
        invalid.pop("decoded_answers", None)
        run.debug.save(invalid)
        data = json.loads(next((tmp_path / "results").glob("*.json")).read_text())
        run.debug.annotate(record["attempt_id"], SimpleNamespace(to_dict=lambda: data))
        assert "decoded_answers" not in run.debug.detail("failed-retry")
        assert "decoded_answers" not in run.debug.detail("invalid-reply")
        assert run.debug.detail(record["id"])["decoded_answers"] == {"amount": 4}
    finally:
        run.close()
