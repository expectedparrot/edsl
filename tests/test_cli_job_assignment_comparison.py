import csv
import json

from click.testing import CliRunner

from edsl import Agent, Jobs, Model, QuestionFreeText, Scenario, Survey
from edsl.__main__ import app


def write_job(path, scenarios, order):
    job = Jobs(
        survey=Survey(
            [
                QuestionFreeText(
                    question_name="note", question_text="What happened in {{ id }}?"
                )
            ]
        ),
        agents=[Agent(name="Jae")],
        scenarios=[Scenario({"id": i}) for i in scenarios],
        models=[Model("test")],
    )
    job.assign([(0, i, 0) for i in order])
    job.git.save(path, sync_coop=False)
    return path


def compare(*args, code=0):
    result = CliRunner().invoke(app, ["jobs", "compare-assignments", *map(str, args)])
    assert result.exit_code == code, result.output
    envelope = json.loads(result.output)
    return envelope["data" if code == 0 else "error"]


def test_compare_joint_counts_export_complete_even_when_json_is_limited(tmp_path):
    approved = write_job(
        tmp_path / "approved.ep", ["007", "07", "absent"], [0, 0, 1, 2]
    )
    same = write_job(tmp_path / "same.ep", ["absent", "07", "007"], [1, 2, 0, 2])
    changed = write_job(tmp_path / "changed.ep", ["07", "007", "extra"], [0, 0, 1, 2])
    dest = tmp_path / "report.csv"
    data = compare(
        approved,
        same,
        changed,
        "--by",
        "agent.name",
        "--by",
        "scenario.id",
        "--csv",
        dest,
        "--limit",
        1,
    )
    assert not data["all_match"] and data["reference_interviews"] == 4
    ok, other = data["comparisons"]
    assert ok["matches"] and ok["different_groups"] == 0
    assert not other["matches"] and other["different_groups"] == 4
    assert other["truncated"] and len(other["differences"]) == 1
    assert data["saved"]["rows"] == 4
    with dest.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert [
        (r["scenario.id"], r["reference_count"], r["candidate_count"]) for r in rows
    ] == [
        ("007", "2", "1"),
        ("07", "1", "2"),
        ("absent", "1", "0"),
        ("extra", "0", "1"),
    ]
    assert {r["candidate"] for r in rows} == {str(changed)}
    assert compare(approved, changed, "--by", "agent.name")["all_match"]


def test_compare_preserves_existing_files_after_invalid_candidate(tmp_path):
    approved = write_job(tmp_path / "approved.ep", ["A"], [0])
    out = tmp_path / "report.csv"
    out.write_text("existing")
    invalid = tmp_path / "invalid.ep"
    Survey.example().git.save(invalid, sync_coop=False)
    problem = compare(
        approved, approved, invalid, "--by", "agent.name", "--csv", out, code=5
    )
    assert str(invalid) in problem["message"] and out.read_text() == "existing"
    before = approved.read_bytes()
    link = tmp_path / "alias.csv"
    link.symlink_to(approved)
    compare(approved, approved, "--by", "agent.name", "--csv", link, code=2)
    assert approved.read_bytes() == before


def test_compare_empty_and_structured_schedules(tmp_path):
    empty = write_job(tmp_path / "empty.ep", [0], [])
    assert compare(empty, empty, "--by", "scenario.id")["all_match"]
    ref = write_job(tmp_path / "ref.ep", [[1, "A"], {"ticket": "007"}], [0, 1])
    data = compare(empty, ref, "--by", "scenario.id")["comparisons"][0]
    assert [d["values"]["scenario.id"] for d in data["differences"]] == [
        [1, "A"],
        {"ticket": "007"},
    ]
    assert all(
        d["reference_count"] == 0 and d["candidate_count"] == 1
        for d in data["differences"]
    )
    error = compare(ref, empty, "--by", "scenario.missing", code=5)
    assert "Interview 0" in error["message"] and str(ref) in error["message"]
    compare(ref, empty, "--by", "scenario.id", "--by", "scenario.id", code=2)


def test_crossover_rounds_matter_only_when_selected(tmp_path):
    job = (
        Survey(
            [QuestionFreeText(question_name="taste", question_text="Taste {{ cup }}.")]
        )
        .by(Agent(name="Ari"))
        .by(Scenario(cup="07"), Scenario(cup="007"))
        .by(Model("test"))
    )
    paths = []
    for name, order in [("approved", ["blue", "red"]), ("reversed", ["red", "blue"])]:
        job.set_treatment_assignment(
            {
                "version": 1,
                "conditions": {"red": 0, "blue": 1},
                "unit": "agent_iteration",
                "planned_iterations": 2,
                "schedule": {
                    f"agent:0|iteration:{i}": arm for i, arm in enumerate(order)
                },
            }
        )
        path = tmp_path / f"{name}.ep"
        job.git.save(path, sync_coop=False)
        paths.append(path)
    assert compare(*paths, "--by", "agent.name", "--by", "treatment.condition")[
        "all_match"
    ]
    result = compare(
        *paths, "--by", "iteration", "--by", "treatment.condition", "--limit", 0
    )
    changed = result["comparisons"][0]
    assert (
        changed["different_groups"] == 4
        and changed["differences"] == []
        and changed["truncated"]
    )
    md = CliRunner().invoke(app, ["inspect", str(paths[0]), "--markdown"])
    assert md.exit_code == 0 and "ep jobs compare-assignments --help" in md.output


def test_numeric_keys_match_without_collapsing_booleans_or_text_ids(tmp_path):
    mixed = write_job(
        tmp_path / "mixed.ep", [1, 1.0, True, "1", {"v": [1.0]}], range(5)
    )
    whole = write_job(tmp_path / "whole.ep", [1, 1, True, "1", {"v": [1]}], range(5))
    assert compare(mixed, whole, "--by", "scenario.id")["all_match"]
    result = CliRunner().invoke(
        app,
        [
            "jobs",
            "variants",
            str(mixed),
            "--group-by",
            "scenario.id",
            "--unique-by",
            "scenario.id",
        ],
    )
    assert result.exit_code == 5
    details = json.loads(result.output)["error"]["details"][0]
    assert details["unique_keys"] == 4
    assert details["duplicate_examples"] == [
        {"values": {"scenario.id": 1}, "interviews": 2}
    ]


def test_handoff_headings_preserve_raw_ids_and_report_all_default_columns(tmp_path):
    a = write_job(tmp_path / "a.ep", ["07", "007"], [0])
    b = write_job(tmp_path / "b.ep", ["07", "007"], [1])
    csv_path = tmp_path / "out.csv"
    args = [a, b, "--by", "scenario.id", "--csv", csv_path]
    data = compare(
        *args,
        "--heading",
        "scenario.id",
        "incident",
        "--heading",
        "reference_count",
        "approved",
    )
    with csv_path.open(newline="") as stream:
        heading, *rows = csv.reader(stream)
    assert (
        heading
        == data["saved"]["columns"]
        == ["candidate", "incident", "approved", "candidate_count"]
    )
    assert rows == [[str(b), "07", "1", "0"], [str(b), "007", "0", "1"]]
    original = csv_path.read_bytes()
    for extra in [
        ["nope", "unknown"],
        ["scenario.id", "candidate"],
        ["scenario.id", " "],
    ]:
        compare(*args, "--heading", *extra, code=2)
        assert csv_path.read_bytes() == original
