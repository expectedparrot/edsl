"""Offline exercises for the bundled survey pretesting workflow."""

import hashlib
import itertools
import json
import re
import shlex
from pathlib import Path

import pytest
from click.testing import CliRunner

from edsl import Agent, Model, Question, Results, Scenario, Survey
from edsl.__main__ import app
from edsl.results import Result


def invoke(*args, code=0):
    run = CliRunner().invoke(app, list(map(str, args)))
    assert run.exit_code == code, (run.output, run.exception)
    envelope = json.loads(run.stdout)
    if code:
        assert envelope["status"] == "error"
        return envelope["error"]
    assert envelope["status"] == "ok"
    return envelope["data"], envelope["warnings"]


def test_documented_cognitive_pilot(tmp_path, monkeypatch):
    guide = Path("edsl/skills/edsl-survey-pretesting/references/pilots.md").read_text()
    monkeypatch.chdir(tmp_path)
    survey = Survey(
        [
            Question(
                "multiple_choice",
                question_name="consent",
                question_text="Participate?",
                question_options=["Yes", "No"],
            ),
            Question(
                "free_text",
                question_name="commute",
                question_text="How often do you walk and cycle?",
            ),
        ]
    )
    survey.add_stop_rule("consent", "{{ consent.answer }} == 'No'")
    survey.git.save("survey.ep", sync_coop=False)
    routes = '{"stop":{"consent":"No"},"full":{"consent":"Yes"}}'
    data, _ = invoke("surveys", "pretest", "survey.ep", "--routes", routes)
    assert data["routes"]["stop"]["questions"] == ["consent"]
    assert data["routes"]["full"]["estimated_seconds"] == data["all_items_seconds"]
    assert data["untested_questions"] == []
    assert set(data["items"][1]["flags"]) == {
        "possible_double_barrel",
        "vague_reference",
    }
    assert (
        data["source_digest"]
        == invoke("surveys", "audit", "survey.ep")[0]["source_digest"]
    )
    invoke(
        "surveys",
        "pretest",
        "survey.ep",
        "--routes",
        '{"bad":{}}',
        "--probe-items",
        "items.ep",
        code=5,
    )
    assert not Path("items.ep").exists()
    Path("profiles.csv").write_text(guide.split("```csv\n")[1].split("```")[0])
    invoke(
        "agents",
        "create",
        "--from-csv",
        "profiles.csv",
        "--name-field",
        "profile",
        "--output",
        "agents.ep",
    )
    invoke("models", "create", "--model", "test", "--output", "models.ep")
    commands = re.findall(r"^```bash\n(.*?)^```", guide, re.S | re.M)
    for block in commands[:2]:
        for line in block.replace(chr(92) + "\n", " ").splitlines():
            args = shlex.split(line)
            assert args[0] == "ep"
            result, _ = invoke(*args[1:])
    assert "Participate?" in json.dumps(result)
    invoke("surveys", "pretest", "survey.ep", "--probe-items", "items.ep", code=2)
    response = {
        key: "none"
        for key in (
            "paraphrase",
            "answer_process",
            "assumptions",
            "ambiguity",
            "missing_options",
            "sensitivity",
            "difficulty",
            "construct_distinction",
        )
    }
    invoke(
        "jobs",
        "test-case",
        "cognitive.ep",
        "--all",
        "--responses",
        json.dumps({"probe": response}),
        "-o",
        "probes.ep",
    )
    invoke(
        "results",
        "check-assignments",
        "probes.ep",
        "--against",
        "cognitive.ep",
        "--allow-test-model",
    )
    invoke("results", "check-survey", "probes.ep", "--against", "cognitive.ep")
    probes = Results.git.load("probes.ep", sync_coop=False)
    assert len(probes) == 6
    assert {r.scenario["instrument_digest"] for r in probes} == {data["source_digest"]}
    assert {r.scenario["item_id"] for r in probes} == {"consent", "commute"}
    assert all(r.answer["probe"] == response for r in probes)


def test_results_revision_timing_and_bounds(tmp_path):
    survey = Survey(
        [
            Question(
                "linear_scale",
                question_name=name,
                question_text=name + "?",
                question_options=[1, 2, 3],
            )
            for name in ("a", "b")
        ]
    )
    original = tmp_path / "survey.ep"
    survey.git.save(original, sync_coop=False)
    rows = [
        Result(
            agent=Agent(),
            model=Model("test"),
            scenario=Scenario(),
            iteration=0,
            answer={"a": a, "b": b},
            raw_model_response={
                "a_question_presented": a is not None,
                "a_started_at": "2026-10-01T00:00:00.500Z",
                "a_answered_at": "2026-10-01T00:00:02Z",
            },
        )
        for a, b in [(1, 3), (2, 2), (3, 1), (None, 2)]
    ]
    path = tmp_path / "answers.ep"
    Results(survey=survey, data=rows).git.save(path, sync_coop=False)
    data, _ = invoke(
        "results",
        "diagnostics",
        path,
        "--against",
        original,
        "--question",
        "a",
        "--source-type",
        "benchmark",
    )
    assert data["source"]["declared_type"] == "benchmark"
    assert data["source"]["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    (item,) = data["items"]
    assert item["missing_rate"] == 0.25
    assert item["outcomes"] == {"answered": 3, "skipped": 1}
    assert item["floor_rate"] == item["ceiling_rate"] == 1 / 3
    assert item["timing"] == {"n": 3, "median_seconds": 1.5}
    assert item["entropy_bits"] == pytest.approx(1.5849625)
    assert len(item["option_counts"]) == 3
    definition = '{"items":["a","b"],"reverse_scored":["b"],"range":[1,3]}'
    data, warnings = invoke(
        "results",
        "scale",
        path,
        "--definition",
        definition,
        "--against",
        original,
        "--min-alpha",
        "0.8",
    )
    assert data["n"] == 3 and data["excluded"] == 1 and data["cronbach_alpha"] == 1
    assert warnings[0]["code"] == "SMALL_SAMPLE"
    assert data["items"][0]["alpha_if_deleted"] is None
    other = tmp_path / "other.ep"
    survey.update_questions({"a": {"question_text": "Changed?"}}).git.save(
        other, sync_coop=False
    )
    invoke(
        "results", "scale", path, "--definition", definition, "--against", other, code=5
    )
    failure = invoke(
        "results",
        "scale",
        path,
        "--definition",
        '{"items":["a","b"]}',
        "--min-alpha",
        "0.8",
        code=5,
    )
    assert failure["code"] == "SCALE_CRITERIA_UNMET"
    assert failure["details"][0]["cronbach_alpha"] is None


def test_known_one_factor_scale(tmp_path):
    pytest.importorskip("numpy")
    path = tmp_path / "pilot.csv"
    # Independent unit-variance signal and three independent errors give r=.5.
    path.write_text(
        "a,b,c\n"
        + "".join(
            f"{s+x},{s+y},{s+z}\n"
            for s, x, y, z in itertools.product([-1, 1], repeat=4)
        )
    )
    definition = tmp_path / "scale.json"
    definition.write_text('{"items":["a","b","c"]}')
    data, _ = invoke("results", "scale", path, "--definition", definition)
    assert data["cronbach_alpha"] == pytest.approx(0.75)
    assert data["mcdonald_omega"] == pytest.approx(0.75)
    assert data["dimensionality"]["eigenvalues"] == pytest.approx([2, 0.5, 0.5])
    assert data["items"][0]["alpha_if_deleted"] == pytest.approx(2 / 3)
    assert data["items"][1]["corrected_item_total_correlation"] == pytest.approx(
        1 / (3**0.5)
    )
    invoke(
        "results", "scale", path, "--definition", definition, "--min-n", "17", code=5
    )


@pytest.mark.parametrize(
    "definition",
    [
        {"items": ["a", "a"]},
        {"items": ["a", "z"]},
        {"items": ["a", "b"], "reverse_scored": ["b"]},
        {"items": ["a", "b"], "range": [1, 2]},
        {"items": ["a", "b"], "reverse_scored": ["c"], "range": [1, 5]},
        {"items": ["a", "b"], "reverse_score": ["a"]},
    ],
)
def test_reject_bad_scale(tmp_path, definition):
    path = tmp_path / "data.csv"
    path.write_text("a,b\n1,3\n")
    invoke("results", "scale", path, "--definition", json.dumps(definition), code=5)


def test_incomplete_and_malformed_csv(tmp_path):
    path = tmp_path / "data.csv"
    path.write_text("a,b\n1,\n,2\n")
    data, _ = invoke("results", "scale", path, "--definition", '{"items":["a","b"]}')
    assert data["n"] == 0 and data["cronbach_alpha"] is None
    for text in ("a,a\n1,2\n", "a,b\n1\n", "a,b\n1,NaN\n", "a,b\n,invalid\n"):
        path.write_text(text)
        invoke("results", "scale", path, "--definition", '{"items":["a","b"]}', code=5)


def test_discovery():
    for query in (
        "survey pretesting",
        "instrument validation",
        "psychometrics",
        "cognitive interviewing",
    ):
        result, _ = invoke("search", query, "--kind", "skill")
        assert "edsl-survey-pretesting" in {r["name"] for r in result["results"]}
    result, _ = invoke("search", "messick", "--kind", "package")
    assert result["results"] == []


def test_legacy_scale_metadata_and_optional_dependency(tmp_path, monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "numpy", None)
    path = tmp_path / "pilot.csv"
    path.write_text("trust_1,trust_2\n1,4\n2,3\n3,1\n")
    definition = {
        "scale_id": "workplace_trust",
        "instrument_revision": "v001",
        "items": ["trust_1", "trust_2"],
        "reverse_scored": ["trust_2"],
        "range": [1, 5],
        "missing": "require_complete",
        "expected_dimensions": 1,
    }
    data, warnings = invoke(
        "results", "scale", path, "--definition", json.dumps(definition)
    )
    assert data["definition"] == definition
    assert data["cronbach_alpha"] == pytest.approx(36 / 38)
    assert data["dimensionality"]["status"] == "numpy_unavailable"
    assert "DECLARED_REVISION" in {w["code"] for w in warnings}
    definition["missing"] = "impute"
    invoke("results", "scale", path, "--definition", json.dumps(definition), code=5)


def test_option_counts_for_dropdown_and_numeric_string_scales():
    from types import SimpleNamespace
    from edsl.cli_commands.results_pretest import _item

    dropdown = SimpleNamespace(
        question_type="dropdown", question_options=["A", "B", "C"]
    )
    rows = [{"q": ["A", "B"]}, {"q": ["A"]}]
    item = _item("q", rows, None, dropdown)
    assert [entry["count"] for entry in item["option_counts"]] == [2, 1, 0]
    assert item["distinct"] == 2

    scale = SimpleNamespace(
        question_type="linear_scale", question_options=["8", "9", "10"]
    )
    item = _item("q", [{"q": 8}, {"q": "10"}, {"q": 10}], None, scale)
    assert [entry["count"] for entry in item["option_counts"]] == [1, 0, 2]
    assert item["floor_rate"] == 1 / 3
    assert item["ceiling_rate"] == 2 / 3
    assert item["outside_bounds"] == 0
