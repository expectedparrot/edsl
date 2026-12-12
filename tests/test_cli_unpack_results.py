"""Follow the native Results commands supplied by both package extraction aliases."""
import csv
import json
import shlex
import shutil
from pathlib import Path

import pytest
from click.testing import CliRunner

from edsl import Results
from edsl.__main__ import app


@pytest.mark.parametrize("alias", ["unpack", "unzip"])
def test_unpack_receipt_links_to_public_results_commands(tmp_path, alias):
    source = tmp_path / "pilot's responses.ep"
    second = tmp_path / "next batch.ep"
    query = tmp_path / "analysis.sql"
    report = tmp_path / "report.csv"
    results = Results.example()
    results.git.save(source, sync_coop=False)
    shutil.copyfile(source, second)
    runner = CliRunner()

    def invoke(args):
        reply = runner.invoke(app, args)
        assert reply.exit_code == 0, reply.output
        return json.loads(reply.output)["data"]

    data = invoke([alias, str(source)])
    extracted = Path(data["path"])
    try:
        assert extracted.is_dir() and data["object_type"] == "Results"
        assert data["next_step"] == f"cd {extracted}"
        analysis = data["analysis"]
        columns = invoke(shlex.split(analysis["columns"])[1:])
        assert any(name.startswith("agent.") for name in columns["columns"])
        preview = invoke(shlex.split(analysis["preview_answers"])[1:])["data"]
        assert len(preview) == min(3, len(results))
        assert all(name.startswith("answer.") for name in preview[0])
        query.write_text("SELECT (SELECT count(*) FROM first_batch) AS a, (SELECT count(*) FROM second_batch) AS b")
        inputs = {"OTHER_RESULTS.ep": str(second), "ANALYSIS.sql": str(query), "REPORT.csv": str(report)}
        command = shlex.split(analysis["two_file_sql_template"])
        invoke([inputs.get(arg, arg) for arg in command[1:]])
        with report.open(newline="") as handle:
            assert list(csv.reader(handle)) == [["a", "b"], [str(len(results))] * 2]
    finally:
        shutil.rmtree(extracted)
