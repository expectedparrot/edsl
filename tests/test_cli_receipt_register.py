import csv
import json

import pytest
from click.testing import CliRunner

from edsl.__main__ import app
from edsl.coop import Coop
from edsl.coop.exceptions import CoopServerResponseError


def audit(source, dest, *flags):
    result = CliRunner().invoke(
        app, ["jobs", "audit-receipts", str(source), "-o", str(dest), *flags]
    )
    return result.exit_code, json.loads(result.output)


@pytest.mark.parametrize("only", [False, True])
def test_joins_the_original_rows_using_distinct_job_lookups(
    tmp_path, monkeypatch, only
):
    source, dest = tmp_path / "input.csv", tmp_path / "output.csv"
    source.write_text(
        'ticket,job,ref\n"01, original",A,X\n002,B,X\n003,A,\n004,C,X\n005,D,\n006,E,X\n',
        encoding="utf-8-sig",
    )
    before = source.read_bytes()
    lookups = []

    def get(self, job_uuid):
        lookups.append(job_uuid)
        if job_uuid in ("D", "E"):
            raise CoopServerResponseError(
                "no record", status_code=403 if job_uuid == "D" else 404
            )
        return {
            "job_uuid": job_uuid,
            "results_uuid": {"A": "X", "B": "Y", "C": None}[job_uuid],
            "status": "partial_failed",
        }

    monkeypatch.setattr(Coop, "new_remote_inference_get", get)
    monkeypatch.setattr(
        Coop, "pull", lambda *a, **kw: pytest.fail("Downloaded participant answers")
    )
    flags = ["--exceptions-only"] if only else []
    code, body = audit(
        source, dest, "--job-column", "job", "--receipt-column", "ref", *flags
    )
    assert code == 0 and body["data"]["jobs_checked"] == 5
    assert lookups == list("ABCDE") and source.read_bytes() == before
    with dest.open(newline="") as f:
        reader = csv.DictReader(f)
        assert reader.fieldnames == [
            "ticket",
            "job",
            "ref",
            "published_receipt",
            "finding",
        ]
        rows = [(r["ticket"], r["published_receipt"], r["finding"]) for r in reader]
    expected = [
        ("01, original", "X", "matched"),
        ("002", "Y", "mismatch"),
        ("003", "X", "missing on sheet"),
        ("004", "", "unpublished"),
        ("005", "", "unverified"),
        ("006", "", "unverified"),
    ]
    assert rows == (expected[1:] if only else expected)
    assert body["data"]["saved"]["rows"] == len(rows)


@pytest.mark.parametrize("status_code", [401, 429, 503])
def test_incomplete_lookup_preserves_existing_output(
    tmp_path, monkeypatch, status_code
):
    source, dest = tmp_path / "register.csv", tmp_path / "review.csv"
    source.write_text("job_uuid,results_uuid\none,a\ntwo,b\n")
    dest.write_text("last verified report")

    def get(self, job_uuid):
        if job_uuid == "two":
            raise CoopServerResponseError(
                "network service error", status_code=status_code
            )
        return {"job_uuid": "one", "results_uuid": "a", "status": "completed"}

    monkeypatch.setattr(Coop, "new_remote_inference_get", get)
    code, body = audit(source, dest)
    assert code == 6 and body["error"]["code"] == "REMOTE_ERROR"
    assert dest.read_text() == "last verified report"


@pytest.mark.parametrize(
    "text",
    [
        "job_uuid,results_uuid,finding\nA,B,x\n",
        "job_uuid,job_uuid,results_uuid\nA,A,B\n",
        "job_uuid,results_uuid\n,B\n",
        "job_uuid,results_uuid\nA,B\nC\n",
    ],
)
def test_validate_entire_input_before_a_lookup_or_write(tmp_path, monkeypatch, text):
    source, dest = tmp_path / "register.csv", tmp_path / "review.csv"
    source.write_text(text)
    monkeypatch.setattr(
        Coop,
        "new_remote_inference_get",
        lambda *a, **kw: pytest.fail("Invalid register made a request"),
    )
    assert audit(source, dest)[0] == 5
    assert not dest.exists()
    assert audit(source, source)[0] == 2
    assert source.read_text() == text


def test_alternate_spellings_of_one_job_share_a_lookup(tmp_path, monkeypatch):
    job = "a78afaae-92d4-4c77-a101-a79f39961961"
    source, dest = tmp_path / "register.csv", tmp_path / "review.csv"
    source.write_text(f"job_uuid,results_uuid\n{job},x\n{job.upper()},x\n")
    calls = []

    def get(self, job_uuid):
        calls.append(job_uuid)
        return {"job_uuid": job_uuid, "results_uuid": "x", "status": "completed"}

    monkeypatch.setattr(Coop, "new_remote_inference_get", get)
    code, body = audit(source, dest)
    assert code == 0 and calls == [job]
    assert body["data"]["findings"] == {"matched": 2}
