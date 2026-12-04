import json

from click.testing import CliRunner

from edsl import ScenarioList
from edsl.__main__ import app


def write_factor(path, rows, codebook=None):
    factor = ScenarioList.from_list_of_dicts(rows)
    factor.codebook = codebook or {}
    path.write_text(json.dumps(factor.to_dict()))


def test_three_factors_preserve_records_and_codebooks(tmp_path):
    sites, messages, slots, dest = [
        tmp_path / f"{key}.json" for key in ("sites", "messages", "slots", "design")
    ]
    write_factor(sites, [{"site": "007"}, {"site": "007"}], {"site": "Branch"})
    write_factor(
        messages, [{"copy": "A", "note": None}, {"copy": "B"}], {"copy": "Wording"}
    )
    write_factor(slots, [{"slot": [1, 2], "walk_in": False}])
    cli = CliRunner()
    args = ["scenarios", "cross", str(sites), str(messages), str(slots)]
    plan = cli.invoke(app, args + ["--check-only"])
    assert plan.exit_code == 0, plan.output
    counts = json.loads(plan.stdout)["data"]
    assert counts["scenario_count"] == 4
    assert [f["rows"] for f in counts["inputs"]] == [2, 2, 1]

    built = cli.invoke(app, args + ["-o", str(dest)])
    assert built.exit_code == 0, built.output
    result = ScenarioList.from_dict(json.loads(dest.read_text()))
    assert result.codebook == {"site": "Branch", "copy": "Wording"}
    assert [dict(row) for row in result] == [
        {"site": "007", **message, "slot": [1, 2], "walk_in": False}
        for _ in range(2)
        for message in [{"copy": "A", "note": None}, {"copy": "B"}]
    ]

    write_factor(slots, [], {"slot": "Window"})
    empty = cli.invoke(app, args + ["-o", "-"])
    assert empty.exit_code == 0, empty.output
    restored = ScenarioList.from_dict(json.loads(empty.stdout))
    assert len(restored) == 0 and restored.codebook["slot"] == "Window"


def test_cross_rejects_field_loss_and_leaves_files_untouched(tmp_path):
    left, right, dest = [
        tmp_path / f"{key}.json" for key in ("left", "right", "design")
    ]
    write_factor(left, [{"site": "North"}, {"fee": 5}])
    write_factor(right, [{"copy": "A"}, {"fee": 10}])
    dest.write_text("original")
    args = ["scenarios", "cross", str(left), str(right)]
    cli = CliRunner()
    conflict = cli.invoke(app, args + ["-o", str(dest)])
    assert conflict.exit_code == 5
    assert "fee" in json.loads(conflict.stdout)["error"]["message"]
    assert dest.read_text() == "original"

    original = left.read_bytes()
    alias = tmp_path / "alias.json"
    alias.symlink_to(left)
    assert cli.invoke(app, args + ["-o", str(alias)]).exit_code == 2
    assert left.read_bytes() == original
    assert cli.invoke(app, args + ["--check-only", "-o", str(dest)]).exit_code == 2
    assert (
        cli.invoke(app, ["scenarios", "cross", str(left), "-o", str(dest)]).exit_code
        == 2
    )


def test_cross_reopens_embedded_documents_after_original_is_removed(tmp_path):
    from edsl import FileStore

    proof = tmp_path / "proof.txt"
    proof.write_text("Compare these hours: 08:00–17:00.", encoding="utf-8")
    documents = tmp_path / "documents.ep"
    sites = tmp_path / "sites.json"
    dest = tmp_path / "design.ep"
    cli = CliRunner()
    inputs = cli.invoke(
        app,
        [
            "scenarios",
            "create",
            "--from-file",
            str(proof),
            "--file-key",
            "notice",
            "-o",
            str(documents),
        ],
    )
    assert inputs.exit_code == 0, inputs.output
    proof.unlink()
    write_factor(sites, [{"site": "007"}, {"site": "7"}])
    built = cli.invoke(
        app, ["scenarios", "cross", str(documents), str(sites), "-o", str(dest)]
    )
    assert built.exit_code == 0, built.output
    rows = ScenarioList.git.load(dest, sync_coop=False)
    assert [row["site"] for row in rows] == ["007", "7"]
    for row in rows:
        assert isinstance(row["notice"], FileStore)
        assert row["notice"].open().read() == "Compare these hours: 08:00–17:00."
