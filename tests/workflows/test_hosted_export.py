"""Native export packages preserve accepted, rejected and unfinished evidence."""

import copy
import json
import re
from uuid import uuid4

import pytest
from click.testing import CliRunner

from edsl import FileTree
from edsl.__main__ import app
from edsl._data_contracts import definition_fingerprint
from edsl.cli_commands import orchestration_hosted as cli
from edsl.workflows.hosted_export import run_file_tree, save_run_file_tree
from edsl.workflows.templates import load_template


@pytest.fixture
def record():
    definition = load_template("battle-of-sexes").expand({"rounds": 1}).to_dict()
    return {
        "type": "hosted_experiment_run",
        "version": 1,
        "id": str(uuid4()),
        "status": "running",
        "definition": definition,
        "definition_hash": definition_fingerprint(definition),
        "presentation": None,
        "counts": {"completed": 1, "blocked": 1},
        "items": [
            {
                "status": "completed",
                "answers": {"action": "Football"},
                "response_source": "timeout",
            },
            {"status": "blocked", "answers": None},
        ],
        "events": [{"kind": "work_item.completed", "payload": {"source": "timeout"}}],
        "executions": [
            {"response": {"answer": "Opera"}, "receipt": {"accepted": False}}
        ],
        "future_field": {"preserve": [1, "<script>literal</script>", None]},
    }


@pytest.mark.parametrize("suffix", [".ep", ".json"])
def test_export_infers_format_and_retains_complete_evidence(
    tmp_path, monkeypatch, record, suffix
):
    calls = []

    class Client:
        def __init__(self, url):
            pass

        def status(self, run_id, *, export):
            calls.append((str(run_id), export))
            return copy.deepcopy(record)

    monkeypatch.setattr(cli, "HostedClient", Client)
    output = tmp_path / ("run" + suffix)
    result = CliRunner().invoke(
        app,
        ["orchestration", "hosted", "export", record["id"], "--output", str(output)],
    )
    assert result.exit_code == 0, (result.output, result.exception)
    receipt = json.loads(result.output)
    assert receipt["status"] == "ok" and receipt["warnings"] == []
    assert calls == [(record["id"], True)]
    assert "Football" not in result.output and "Opera" not in result.output
    assert output.stat().st_mode & 0o777 == 0o600
    if suffix == ".json":
        assert json.loads(output.read_text()) == record
        return
    tree = FileTree.git.load(output, sync_coop=False)
    assert receipt["data"]["object_type"] == "FileTree"
    assert receipt["data"]["files"] == list(tree)
    assert json.loads(tree["run.json"]) == record
    assert json.loads(tree["definition.json"]) == record["definition"]
    assert json.loads(tree["presentation.json"]) is None
    assert "flow" in tree["protocol.html"].lower()
    assert "unfinished run" in tree["README.md"]
    assert "rejected attempts" in tree["README.md"]
    tree.materialize(tmp_path / "restored")
    assert json.loads((tmp_path / "restored" / "run.json").read_text()) == record
    original = output.read_bytes()
    with pytest.raises(ValueError, match="new FileTree output"):
        save_run_file_tree(record, record["id"], output)
    assert output.read_bytes() == original


@pytest.mark.parametrize("change", ["run", "version", "counts", "definition"])
def test_inconsistent_or_mismatched_export_is_rejected(record, change):
    run_id = record["id"]
    if change == "run":
        record["id"] = str(uuid4())
    elif change == "version":
        record["version"] = True
    elif change == "counts":
        record["counts"]["completed"] = 2
    else:
        record["definition"]["metadata"]["changed"] = True
    with pytest.raises(ValueError):
        run_file_tree(record, run_id)


def test_failed_package_write_leaves_no_partial_output(tmp_path, monkeypatch, record):
    import shutil

    original = shutil.copyfile
    attempted = []

    def fail(source, destination, **kwargs):
        if destination.parent == tmp_path:
            attempted.append(destination)
            destination.write_bytes(b"partial")
            raise OSError("synthetic copy failure")
        return original(source, destination, **kwargs)

    monkeypatch.setattr("edsl.workflows.hosted_export.shutil.copyfile", fail)
    output = tmp_path / "failed.ep"
    with pytest.raises(OSError, match="synthetic copy failure"):
        save_run_file_tree(record, record["id"], output)
    assert len(attempted) == 1
    assert not output.exists()
    assert not list(tmp_path.glob("*.tmp*"))


@pytest.mark.parametrize("suffix,format_name", [(".ep", "json"), (".json", "filetree")])
def test_mislabeled_format_is_rejected_before_contacting_server(
    tmp_path, monkeypatch, suffix, format_name
):
    def unexpected(*args):
        pytest.fail("format error must not contact the server")

    monkeypatch.setattr(cli, "HostedClient", unexpected)
    output = tmp_path / ("bad" + suffix)
    result = CliRunner().invoke(
        app,
        [
            "orchestration",
            "hosted",
            "export",
            str(uuid4()),
            "--format",
            format_name,
            "--output",
            str(output),
        ],
    )
    assert result.exit_code == 5
    assert json.loads(result.output)["status"] == "error"
    assert not output.exists()


def test_practice_transcripts_have_separate_offline_views_and_exact_json(
    record, tmp_path
):
    child = copy.deepcopy(record)
    child["id"] = str(uuid4())
    record["admission"] = {
        "participants": [
            {
                "participant_id": "Learner <A>|",
                "practice_run_id": child["id"],
                "completed_at": None,
            }
        ]
    }
    record["practice_runs"] = [child]
    tree = run_file_tree(record, record["id"])
    path = f"practice/{child['id']}"
    assert json.loads(tree[f"{path}/run.json"]) == child
    embedded = re.search(
        r'<script type="application/json" id="run-data">(.*?)</script>',
        tree[f"{path}/run.html"],
        re.DOTALL,
    )[1]
    assert json.loads(embedded)["record"] == child
    assert f"({path}/run.html)" in tree["README.md"]
    assert "Learner &lt;A&gt;&#124;" in tree["README.md"]
    tree.materialize(tmp_path / "practice")
    assert json.loads((tmp_path / "practice" / path / "run.json").read_text()) == child
    record["practice_runs"] = []
    with pytest.raises(ValueError, match="admission assignments"):
        run_file_tree(record, record["id"])
