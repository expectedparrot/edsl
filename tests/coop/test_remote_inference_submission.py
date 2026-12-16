"""Submission failures distinguish unfinished uploads from uncertain starts."""

from unittest.mock import Mock

import pytest
import requests

from edsl.coop import Coop
from edsl.coop.exceptions import CoopJobSubmissionError, CoopServerResponseError


@pytest.fixture
def submission(monkeypatch):
    coop = Coop(api_key="test-key", url="https://example.invalid", interactive=False)
    created = Mock(status_code=200, headers={})
    created.json.return_value = {
        "job_uuid": "job-id",
        "upload_signed_url": "https://upload.invalid/job",
    }
    started = Mock(status_code=200, headers={})
    started.json.return_value = {"job_uuid": "job-id", "status": "queued"}
    send = Mock(side_effect=[created, started])
    upload = Mock(return_value=Mock(status_code=200))
    monkeypatch.setattr(coop, "_send_server_request", send)
    monkeypatch.setattr(requests, "put", upload)
    monkeypatch.setattr(
        coop, "_process_filestores_for_push", lambda value, **kwargs: value
    )
    job = Mock(nr_questions=1)
    job.to_dict.return_value = {"survey": {}}
    return coop, job, send, upload, created


def test_upload_has_finite_timeout_and_starts_same_job(submission):
    coop, job, send, upload, _ = submission
    assert coop.remote_inference_create(job=job)["uuid"] == "job-id"
    assert upload.call_args.kwargs["timeout"] == 60
    assert [call.kwargs["uri"] for call in send.call_args_list] == [
        "api/v0/new-remote-inference",
        "api/v0/new-remote-inference/uploaded",
    ]
    assert send.call_args.kwargs["payload"]["job_uuid"] == "job-id"


@pytest.mark.parametrize(
    "failure", ["creation", "missing_url", "serialization", "upload", "rejected_upload"]
)
def test_failure_before_start_is_explicit_and_never_starts_job(submission, failure):
    coop, job, send, upload, created = submission
    if failure == "creation":
        send.side_effect = requests.Timeout("lost creation response")
    elif failure == "missing_url":
        created.json.return_value.pop("upload_signed_url")
    elif failure == "serialization":
        job.to_dict.side_effect = ValueError("invalid job")
    elif failure == "upload":
        upload.side_effect = requests.Timeout("stalled upload")
    else:
        upload.return_value.status_code = 503
        upload.return_value.text = "Storage temporarily unavailable"
    with pytest.raises(CoopJobSubmissionError) as error:
        coop.remote_inference_create(job=job, raise_submission_error=True)
    assert error.value.job_uuid == (None if failure == "creation" else "job-id")
    assert send.call_count == 1


def test_lost_start_acknowledgement_is_not_reported_as_unsubmitted(submission):
    coop, job, send, upload, created = submission
    timeout = requests.Timeout("lost start response")
    send.side_effect = [created, timeout]
    with pytest.raises(requests.Timeout) as error:
        coop.remote_inference_create(job=job, raise_submission_error=True)
    assert error.value is timeout
    upload.assert_called_once()
    assert send.call_count == 2


@pytest.mark.parametrize(
    "failure",
    [
        CoopServerResponseError("Forbidden", status_code=403),
        requests.Timeout("timeout"),
        ValueError("serialization failed"),
    ],
)
def test_submission_preserves_original_errors_by_default(submission, failure):
    coop, job, send, _, _ = submission
    send.side_effect = failure
    with pytest.raises(type(failure)) as error:
        coop.remote_inference_create(job=job)
    assert error.value is failure
    if isinstance(failure, CoopServerResponseError):
        assert error.value.status_code == 403
