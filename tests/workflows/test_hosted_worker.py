"""Remote job recovery, using synthetic interviews and an injected clock."""

import copy
import json
from uuid import uuid4

import pytest
from click.testing import CliRunner
from filelock import FileLock, Timeout

from edsl import Agent, Model, QuestionMultipleChoice
from edsl.__main__ import app
from edsl.workflows.hosted import HostedError
from edsl.workflows.hosted_worker import HostedWorker, RemoteJobs


class Clock:
    value = 100.0

    def now(self):
        return self.value

    def sleep(self, seconds):
        self.value += seconds


class Host:
    url = "http://host.example"

    def __init__(self):
        self.run_id = str(uuid4())
        self.claim_id = None
        self.receipt = None
        self.renewals = 0
        self.lose_settlement = False
        survey = QuestionMultipleChoice(
            question_name="action",
            question_text="Choose.",
            question_options=["Opera", "Football"],
        ).to_survey()
        self.request = {
            "survey": survey.to_dict(),
            "agent": Agent(name="one", traits={"position": 1}).to_dict(),
            "executor": {
                "kind": "llm",
                "options": {"model": "test", "service": "test"},
            },
        }

    def claim(self, run_id, claim_id):
        assert run_id == self.run_id
        if self.receipt and claim_id != self.claim_id:
            return {
                "state": "stopped",
                "run_status": self.receipt["run_status"],
                "execution": None,
            }
        self.claim_id = claim_id
        return {
            "state": "settled" if self.receipt else "claimed",
            "execution": {
                "id": claim_id,
                "request": copy.deepcopy(self.request),
                "receipt": self.receipt,
            },
        }

    def heartbeat(self, run_id, claim_id):
        assert run_id == self.run_id and claim_id == self.claim_id
        self.renewals += 1

    def settle(self, run_id, claim_id, payload):
        if self.receipt:
            assert payload == self.payload
            return self.receipt
        self.payload = payload
        self.receipt = {
            "id": claim_id,
            "accepted": payload["outcome"] == "succeeded",
            "run_status": (
                "completed" if payload["outcome"] == "succeeded" else "failed"
            ),
        }
        if self.lose_settlement:
            raise HostedError("Lost settlement acknowledgement")
        return self.receipt

    def status(self, run_id):
        return {"status": self.receipt["run_status"] if self.receipt else "running"}


class Provider:
    url = "https://inference.example"

    def __init__(self):
        self.submits = 0
        self.fetches = 0
        self.waits = 0
        self.lose_submission = False
        self.interrupt_poll = False
        self.terminal = "completed"

    def submit(self, job, claim_id):
        self.submits += 1
        self.job_id, self.result_id = str(uuid4()), str(uuid4())
        self.result = (
            job.survey.by(job.agents)
            .by(Model("test", canned_response="Opera"))
            .run(
                disable_remote_inference=True,
                disable_remote_cache=True,
                cache=False,
                progress_bar=False,
                print_exceptions=False,
            )
        )
        if self.lose_submission:
            raise HostedError("Job created, acknowledgement lost")
        return self.job_id

    def status(self, job_uuid):
        assert job_uuid == self.job_id
        if self.interrupt_poll:
            self.interrupt_poll = False
            raise HostedError("Polling interrupted")
        if self.waits:
            self.waits -= 1
            return {"status": "running"}
        return {
            "status": self.terminal,
            "results_uuid": self.result_id if self.terminal == "completed" else None,
        }

    def results(self, results_uuid):
        assert results_uuid == self.result_id
        self.fetches += 1
        return self.result


@pytest.fixture
def environment():
    return Host(), Provider(), Clock()


def run(environment, path, **kwargs):
    host, provider, clock = environment
    return HostedWorker(host, provider, clock=clock.now, sleep=clock.sleep).run(
        host.run_id, path, **kwargs
    )


def test_complete_worker_preserves_packages_and_remote_provenance(
    environment, tmp_path
):
    result = run(environment, tmp_path)
    host, provider, _ = environment
    assert result["state"] == "completed" and result["accepted"] == 1
    assert result["pending_claim"] is None
    assert provider.submits == provider.fetches == 1
    assert host.payload["evidence"]["job_uuid"] == provider.job_id
    assert host.payload["evidence"]["source"] == "scripted_test"
    directory = tmp_path / host.claim_id
    assert all(
        (directory / name).is_file()
        for name in (
            "job.ep",
            "results.ep",
            "submission.json",
            "receipt.json",
            "remote-job.json",
        )
    )
    assert (directory / "results.ep").stat().st_mode & 0o077 == 0


def test_restart_uses_remote_job_receipt(environment, tmp_path):
    _, provider, _ = environment
    provider.interrupt_poll = True
    with pytest.raises(HostedError, match="Polling interrupted"):
        run(environment, tmp_path)
    assert provider.submits == 1
    assert run(environment, tmp_path)["state"] == "completed"
    assert provider.submits == provider.fetches == 1


def test_lost_settlement_reply_resubmits_saved_results_without_inference(
    environment, tmp_path
):
    host, provider, _ = environment
    host.lose_settlement = True
    with pytest.raises(HostedError, match="Lost settlement"):
        run(environment, tmp_path)
    assert run(environment, tmp_path)["state"] == "completed"
    assert provider.submits == provider.fetches == 1


def test_ambiguous_job_creation_does_not_spend_again(environment, tmp_path):
    _, provider, _ = environment
    provider.lose_submission = True
    with pytest.raises(HostedError, match="acknowledgement lost"):
        run(environment, tmp_path)
    with pytest.raises(HostedError, match="may already exist"):
        run(environment, tmp_path)
    assert provider.submits == 1


def test_worker_renews_during_wait_and_resumes_after_timeout(environment, tmp_path):
    host, provider, _ = environment
    provider.waits = 10
    assert (
        run(environment, tmp_path, timeout=70, poll_interval=30)["state"] == "running"
    )
    assert host.renewals >= 3
    assert provider.submits == 1
    provider.waits = 0
    assert run(environment, tmp_path)["state"] == "completed"
    assert provider.submits == 1


def test_failed_remote_job_records_failure_without_blind_retry(environment, tmp_path):
    host, provider, _ = environment
    provider.terminal = "failed"
    result = run(environment, tmp_path)
    assert result["state"] == "failed" and result["accepted"] == 0
    assert host.payload["error_kind"] == "executor_error"
    assert provider.submits == 1 and provider.fetches == 0


def test_worker_lock_and_environment_guard(environment, tmp_path):
    _, provider, _ = environment
    with FileLock(str(tmp_path / ".worker.lock")), pytest.raises(Timeout):
        run(environment, tmp_path)
    assert provider.submits == 0
    run(environment, tmp_path)
    provider.url = "https://another.example"
    with pytest.raises(ValueError, match="another run or environment"):
        run(environment, tmp_path)
    assert provider.submits == 1


def test_work_requires_execute_before_authentication(tmp_path, monkeypatch):
    from edsl.cli_commands import orchestration_hosted

    def forbidden(*args, **kwargs):
        raise AssertionError("Must not authenticate or make a request")

    monkeypatch.setattr(orchestration_hosted, "HostedClient", forbidden)
    result = CliRunner().invoke(
        app,
        ["orchestration", "hosted", "work", str(uuid4()), "--output", str(tmp_path)],
    )
    assert result.exit_code == 2
    assert json.loads(result.output)["error"]["code"] == "USAGE_ERROR"


def test_attach_verification_requires_matching_claim_and_job(environment):
    from edsl.workflows.hosted import job_for

    host, _, _ = environment
    job = job_for({"request": host.request})
    claim_id = str(uuid4())
    record = {
        "job_json_string": json.dumps(job.to_dict()),
        "description": f"Hosted experiment claim {claim_id}",
    }

    class Coop:
        def new_remote_inference_get(self, **kwargs):
            return record

    provider = RemoteJobs.__new__(RemoteJobs)
    provider.coop = Coop()
    provider.verify(str(uuid4()), job, claim_id)
    record["description"] = "An unrelated job"
    with pytest.raises(ValueError, match="does not match"):
        provider.verify(str(uuid4()), job, claim_id)


def test_remote_jobs_are_private_fresh_and_bounded():
    captured = {}
    job_uuid = str(uuid4())

    class Coop:
        def remote_inference_create(self, job, **kwargs):
            captured.update(kwargs)
            return {"uuid": job_uuid}

    provider = RemoteJobs.__new__(RemoteJobs)
    provider.coop = Coop()
    claim_id = str(uuid4())
    assert provider.submit(object(), claim_id) == job_uuid
    assert captured["fresh"] is True
    assert captured["task_timeout"] == 240
    assert captured["visibility"] == captured["initial_results_visibility"] == "private"
    assert claim_id in captured["description"]


def test_attach_job_cli_recovers_unknown_submission_without_new_inference(
    environment, tmp_path, monkeypatch
):
    from edsl.cli_commands import orchestration_hosted
    from edsl.workflows import hosted_worker

    host, provider, _ = environment
    provider.lose_submission = True
    with pytest.raises(HostedError):
        run(environment, tmp_path)
    checked = []

    def verify(job_uuid, job, claim_id):
        assert job_uuid == provider.job_id and claim_id == host.claim_id
        assert job.survey.to_dict() == host.request["survey"]
        checked.append(claim_id)

    provider.verify = verify
    monkeypatch.setattr(orchestration_hosted, "HostedClient", lambda url: host)
    monkeypatch.setattr(hosted_worker, "RemoteJobs", lambda: provider)
    claim_path = tmp_path / host.claim_id / "claim.json"
    result = CliRunner().invoke(
        app,
        [
            "orchestration",
            "hosted",
            "attach-job",
            "--claim",
            str(claim_path),
            "--job",
            provider.job_id,
        ],
    )
    assert result.exit_code == 0, (result.output, result.exception)
    assert json.loads(result.output)["status"] == "ok"
    assert checked == [host.claim_id]
    assert run(environment, tmp_path)["state"] == "completed"
    assert provider.submits == 1


@pytest.mark.parametrize("method", ["submit", "status", "results"])
def test_remote_provider_errors_are_redacted(method):
    from requests import RequestException

    class Coop:
        def __getattr__(self, name):
            def fail(*args, **kwargs):
                raise RequestException("Authorization: Bearer do-not-expose")

            return fail

    provider = RemoteJobs.__new__(RemoteJobs)
    provider.coop = Coop()
    with pytest.raises(HostedError) as caught:
        if method == "submit":
            provider.submit(object(), str(uuid4()))
        else:
            getattr(provider, method)(str(uuid4()))
    assert "do-not-expose" not in str(caught.value)
