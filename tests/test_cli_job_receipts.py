import json

import pytest
from click.testing import CliRunner

from edsl.__main__ import app
from edsl.coop import Coop
from edsl.results import Results


ISSUED = "a78afaae-92d4-4c77-a101-a79f39961961"
OTHER = "0f6e8532-64f8-4b36-ba82-f382704c5326"


@pytest.mark.parametrize("command", ["status", "results"])
@pytest.mark.parametrize(
    "issued,code,exit_code",
    [
        (ISSUED, "RESULTS_RECEIPT_MISMATCH", 5),
        (None, "RESULTS_NOT_AVAILABLE", 3),
    ],
)
def test_conflict_or_unpublished_receipt_never_downloads(
    command, issued, code, exit_code, tmp_path, monkeypatch
):
    def lookup(self, job_uuid, results_uuid=None, include_json_string=False):
        assert job_uuid == "job" and results_uuid is None
        return {"status": "completed" if issued else "running", "results_uuid": issued}

    monkeypatch.setattr(Coop, "new_remote_inference_get", lookup)
    monkeypatch.setattr(
        Coop, "pull", lambda *a, **kw: pytest.fail("Unexpected download")
    )
    dest = tmp_path / "delivery.json"
    dest.write_bytes(b"previous delivery")
    args = ["jobs", command, "job", "--results", OTHER]
    if command == "results":
        args.extend(["--output", str(dest)])
    reply = CliRunner().invoke(app, args)
    assert reply.exit_code == exit_code, reply.output
    err = json.loads(reply.output)["error"]
    assert err["code"] == code
    (detail,) = err["details"]
    assert (
        detail["supplied_results_uuid"] == OTHER
        and detail["published_results_uuid"] == issued
    )
    assert dest.read_bytes() == b"previous delivery"


def test_verified_job_fetches_the_published_id_and_saves_results(tmp_path, monkeypatch):
    monkeypatch.setattr(
        Coop,
        "new_remote_inference_get",
        lambda self, job_uuid: {"status": "completed", "results_uuid": ISSUED},
    )
    results = Results.example()

    def fetch(self, uuid, expected_object_type):
        assert uuid == ISSUED and expected_object_type == "results"
        return results

    monkeypatch.setattr(Coop, "pull", fetch)
    dest = tmp_path / "confirmed.ep"
    reply = CliRunner().invoke(
        app, ["jobs", "results", "job", "--results", ISSUED.upper(), "-o", str(dest)]
    )
    assert reply.exit_code == 0, reply.output
    data = json.loads(reply.output)["data"]
    assert data["results_uuid"] == ISSUED and data["job_uuid"] == "job"
    reopened = Results.git.load(dest, sync_coop=False)
    assert [r.answer for r in reopened] == [r.answer for r in results]


def test_verified_status_forwards_include_json_and_returns_job_record(monkeypatch):
    def lookup(self, job_uuid, results_uuid, include_json_string):
        assert (job_uuid, results_uuid, include_json_string) == ("job", None, True)
        return {"job_uuid": job_uuid, "results_uuid": ISSUED, "status": "completed"}

    monkeypatch.setattr(Coop, "new_remote_inference_get", lookup)
    reply = CliRunner().invoke(
        app, ["jobs", "status", "job", "--include_json", "--results", ISSUED]
    )
    assert reply.exit_code == 0, reply.output
    assert json.loads(reply.output)["data"]["results_uuid"] == ISSUED
