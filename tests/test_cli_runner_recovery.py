import json
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from edsl import Model, QuestionNumerical, Results, Survey
from edsl.__main__ import app
from edsl.coop import Coop
from edsl.jobs import RemoteJobQueue
from edsl.jobs.remote_job_queue import RemoteJobError


@pytest.fixture
def service(monkeypatch):
    q = QuestionNumerical(question_name="count", question_text="How many?", min_value=0)
    s = Survey([q])
    job = s.by(Model("test")).to_dict()
    state = {
        "status": "completed",
        "results_uuid": None,
        "job_uuid": "job",
        "latest_job_run_details": {"results_available": True},
    }
    record = dict(job_json_string=json.dumps(job))
    requested = []

    def status(self, job_uuid=None, results_uuid=None, include_json_string=False):
        requested.append("survey" if include_json_string else "status")
        return dict(state, **record) if include_json_string else dict(state)

    def manifest(self, job_uuid):
        requested.append("manifest")
        return {
            "job_id": job_uuid,
            "page_count": 2,
            "page_size": 1,
            "total_interviews": 2,
            "interview_ids": ["a", "b"],
            "shared_state": {"total_votes": 2},
        }

    pages = [
        [
            {
                "interview_id": k,
                "model": Model("test").to_dict(),
                "answers": [{"question_name": "count", "answer": i, "validated": True}],
            }
        ]
        for i, k in enumerate(["a", "b"])
    ]

    def page(self, job_uuid, page, page_size):
        requested.append(page)
        return {
            "job_id": job_uuid,
            "page": page,
            "total_on_page": len(pages[page]),
            "interviews": pages[page],
        }

    monkeypatch.setattr(Coop, "new_remote_inference_get", status)
    monkeypatch.setattr(Coop, "remote_inference_results_manifest", manifest)
    monkeypatch.setattr(Coop, "remote_inference_results_page", page)
    monkeypatch.setattr(
        Coop, "pull", lambda *a, **kw: pytest.fail("Unexpected object download")
    )
    return s, state, record, requested, pages


def invoke(*args, expect=0):
    result = CliRunner().invoke(app, ["jobs", *map(str, args)])
    assert result.exit_code == expect, result.output
    return json.loads(result.output)


@pytest.mark.parametrize("command", ["results", "wait"])
def test_recovery_from_last_page_includes_survey_and_zero(tmp_path, service, command):
    survey, _, _, calls, _ = service
    dest = tmp_path / "night.ep"
    response = invoke(command, "job", "-o", dest)["data"]
    assert response["result_source"] == "runner" and response["results_uuid"] is None
    assert calls == ["status", "survey", "manifest", 0, 1]
    file = Results.git.load(dest, sync_coop=False)
    assert [r.answer["count"] for r in file] == [
        0,
        1,
    ] and file.survey.to_dict() == survey.to_dict()


@pytest.mark.parametrize("fault", ["missing", "duplicate", "lost_survey"])
def test_incomplete_runner_read_preserves_existing_file(tmp_path, service, fault):
    _, _, record, calls, pages = service
    if fault == "missing":
        pages[1] = []
    if fault == "duplicate":
        pages[1] = pages[0]
    if fault == "lost_survey":
        record["job_json_string"] = "offloaded"
    dest = tmp_path / "saved.json"
    dest.write_bytes(b"previous delivery")
    failure = invoke("results", "job", "-o", dest, expect=6)
    assert failure["status"] == "error" and dest.read_bytes() == b"previous delivery"
    if fault == "lost_survey":
        assert calls == ["status", "survey"]


def test_internally_consistent_manifest_shorter_than_completed_count(tmp_path, service):
    _, state, _, _, _ = service
    state["latest_job_run_details"]["interview_details"] = {"completed_interviews": 3}
    dest = tmp_path / "saved.json"
    dest.write_bytes(b"previous delivery")
    failure = invoke("results", "job", "-o", dest, expect=6)
    assert "3 completed" in failure["error"]["message"]
    assert dest.read_bytes() == b"previous delivery"


def test_partial_wait_offers_recovery_without_filing_or_submitting(tmp_path, service):
    _, state, _, calls, _ = service
    state["status"] = "partial_failed"
    dest = tmp_path / "partial.ep"
    response = invoke("wait", "job", "-o", dest)["data"]
    assert {"errors", "results"} == response["commands"].keys() and not dest.exists()
    assert calls == ["status"]
    reply = invoke("results", "job", "-o", dest)
    assert reply["data"]["result_count"] == 2
    assert any(
        w.get("code") == "REMOTE_PARTIAL_RESULTS"
        for w in reply["warnings"]
        if isinstance(w, dict)
    )


def test_claimed_receipt_cannot_be_verified_by_runner_data(tmp_path, service):
    _, _, _, calls, _ = service
    result = invoke(
        "results", "job", "--results", "claimed", "-o", tmp_path / "out.ep", expect=3
    )
    assert result["error"]["code"] == "RESULTS_NOT_AVAILABLE" and calls == ["status"]


def test_publication_during_lookup_uses_new_receipt(tmp_path, service, monkeypatch):
    _, _, record, calls, _ = service
    record["results_uuid"] = "published"
    result = Results.example()

    def pull(self, uuid, expected_object_type):
        calls.append(uuid)
        return result

    monkeypatch.setattr(Coop, "pull", pull)
    dest = tmp_path / "published.ep"
    data = invoke("results", "job", "-o", dest)["data"]
    assert (
        calls == ["status", "survey", "published"]
        and data["result_source"] == "published"
        and data["results_uuid"] == "published"
    )


@pytest.mark.parametrize("status", ["completed", "partial_failed", "partially_failed"])
def test_queue_recovers_runner_answers_before_publication(service, status):
    survey, state, _, calls, _ = service
    state["status"] = status
    pending = Results.from_job_info(SimpleNamespace(job_uuid="job"))
    job = SimpleNamespace(run=lambda **kwargs: pending)

    with RemoteJobQueue(max_workers=1) as queue:
        queue.submit(job, job_id="pilot")
        (completion,) = queue.results()

    assert calls == ["status", "survey", "manifest", 0, 1]
    assert completion.job_id == "pilot"
    assert completion.results is pending
    assert pending.completed and pending.job_uuid == "job"
    assert pending.survey == survey
    assert pending.shared_state == {"total_votes": 2}
    assert [row.answer["count"] for row in pending] == [0, 1]
    if status == "completed":
        assert completion.error is None
    else:
        assert isinstance(completion.error, RemoteJobError)
        assert status in str(completion.error)
