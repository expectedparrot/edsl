import json
import random

import pytest
from click.testing import CliRunner

from edsl import Agent, Model, QuestionFreeText, Results, Scenario, Survey
from edsl.__main__ import app
from edsl.results.result import Result


def sample(path, *args, code=0):
    response = CliRunner().invoke(app, ["results", "sample", str(path), *map(str, args)])
    assert response.exit_code == code, response.output
    return json.loads(response.stdout)


@pytest.fixture
def visits(tmp_path):
    survey = Survey([QuestionFreeText(question_name="remark", question_text="How was it?")])
    rows = []
    for i in range(7):
        for group in ("007", "7", 7, None):
            ticket = len(rows)
            rows.append(
                Result(
                    survey=survey,
                    agent=Agent(),
                    model=Model("test"),
                    iteration=i % 2,
                    scenario=Scenario(
                        {
                            "counter": group,
                            "ticket": ticket,
                            "ok": group is not None and (group != 7 or i == 0),
                        }
                    ),
                    answer={"remark": f"Receipt {ticket}"},
                    raw_model_response={"remark_raw_model_response": {"ref": ticket}},
                    comments_dict={"remark_comment": str(ticket)},
                    cache_used_dict={"remark": bool(ticket % 2)},
                )
            )
    source = tmp_path / "visits.ep"
    Results(survey=survey, data=rows, created_columns=["audit"]).git.save(source, sync_coop=False)
    return source


def test_sample_by_group_keeps_full_rows_and_replays_inline(visits, tmp_path):
    src = Results.git.load(visits, sync_coop=False)
    initial = visits.read_bytes()
    dst = tmp_path / "nested" / "review.ep"
    args = [
        "--filter",
        "scenario.ok == True",
        "--group-by",
        "scenario.counter",
        "--rows",
        3,
        "--seed",
        0,
    ]
    report = sample(visits, *args, "-o", dst)["data"]
    assert report["row_count"] == 15 and report["sample_count"] == 7 and "data" not in report
    assert [
        (r["group"]["scenario.counter"], r["eligible_count"], r["sample_count"])
        for r in report["groups"]
    ] == [("007", 7, 3), ("7", 7, 3), (7, 1, 1), (None, 0, 0)]
    saved = Results.git.load(dst, sync_coop=False)
    assert saved.survey == src.survey and saved.created_columns == src.created_columns
    tickets = [row.scenario["ticket"] for row in saved]
    assert len(set(tickets)) == 7
    assert [row.to_dict() for row in saved] == [src[i].to_dict() for i in tickets]
    assert [r["cache_used_dict"] for r in saved] == [src[i]["cache_used_dict"] for i in tickets]
    preview = sample(visits, *args, "--column", "scenario.ticket")["data"]
    assert preview["data"] == [{"scenario.ticket": i} for i in tickets]
    assert sample(visits, *args, "-o", dst)["data"]["saved"]["commit"] == report["saved"]["commit"]
    assert visits.read_bytes() == initial


def test_group_intersections_and_ordinary_sample_compatibility(visits):
    src = Results.git.load(visits, sync_coop=False)
    sample_rows = sample(visits, "--column", "scenario.ticket", "--seed", 5, "--rows", 8)["data"]
    expect = random.Random(5).sample(list(range(len(src))), 8)
    assert sample_rows == {
        "seed": 5,
        "row_count": len(src),
        "sample_count": 8,
        "data": [{"scenario.ticket": i} for i in expect],
    }
    by_two = sample(
        visits,
        "--group-by",
        "scenario.counter",
        "--group-by",
        "iteration.iteration",
        "--rows",
        1,
        "--column",
        "scenario.ticket",
    )["data"]
    assert len(by_two["groups"]) == by_two["sample_count"] == 8
    for entry, record in zip(by_two["groups"], by_two["data"]):
        row = src[record["scenario.ticket"]]
        assert entry["group"] == {
            "scenario.counter": row.scenario["counter"],
            "iteration.iteration": row["iteration"],
        }


def test_empty_eligible_set_and_bad_sample_destinations(visits, tmp_path):
    out = tmp_path / "empty.ep"
    args = ["--filter", "scenario.ticket < 0", "--group-by", "scenario.counter"]
    data = sample(visits, *args, "-o", out)["data"]
    assert data["row_count"] == data["sample_count"] == 0
    assert len(data["groups"]) == 4 and all(r["sample_count"] == 0 for r in data["groups"])
    empty = Results.git.load(out, sync_coop=False)
    assert len(empty) == 0 and empty.survey == Results.git.load(visits, sync_coop=False).survey
    before = visits.read_bytes()
    previous = out.read_bytes()
    for extra in (
        ["-o", visits],
        ["-o", out, "--column", "answer.remark"],
        ["-o", out, "--group-by", "scenario.typo"],
        ["-o", tmp_path / "pretend.csv"],
    ):
        assert sample(visits, *extra, code=2)["error"]["code"] == "USAGE_ERROR"
    assert visits.read_bytes() == before and out.read_bytes() == previous


def test_optional_group_field_can_be_absent_from_every_eligible_row(visits, tmp_path):
    source = Results.git.load(visits, sync_coop=False)
    source[0].scenario["desk"] = "main"
    study = tmp_path / "mixed.ep"
    source.git.save(study, sync_coop=False)
    result = sample(
        study,
        "--group-by",
        "scenario.desk",
        "--filter",
        "scenario.ticket > 0",
        "--rows",
        2,
        "--column",
        "scenario.ticket",
    )["data"]
    assert result["groups"] == [
        {"group": {"scenario.desk": "main"}, "eligible_count": 0, "sample_count": 0},
        {"group": {"scenario.desk": None}, "eligible_count": len(source) - 1, "sample_count": 2},
    ]
