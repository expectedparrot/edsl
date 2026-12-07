import json

import pytest
from click.testing import CliRunner

from edsl import QuestionCompute, Survey
from edsl.__main__ import app


def invoke(*args):
    result = CliRunner().invoke(app, [str(arg) for arg in args])
    assert result.exit_code == 0, result.output
    response = json.loads(result.stdout)
    assert response["status"] == "ok", response
    return response["data"]


@pytest.mark.parametrize(
    "group,flag,namespace",
    [("agents", "--agent_list", "agent"), ("personas", "--persona-list", "persona")],
)
def test_cli_panel_to_results(tmp_path, group, flag, namespace):
    csv = tmp_path / "people.csv"
    csv.write_text("name,age\nAda,41\nBob,23\n")
    panel, survey, job, results = (
        tmp_path / f"{name}.ep" for name in ("panel", "survey", "job", "results")
    )
    assert (
        invoke(group, "create", "--from-csv", csv, "--name-field", "name", "-o", panel)[
            "agent_count"
        ]
        == 2
    )
    other_group = "agents" if group == "personas" else "personas"
    assert (
        invoke(other_group, "show", panel, "--name", "Ada")["agent"]["traits"]["age"]
        == "41"
    )
    question = QuestionCompute(
        question_name="reported_age", question_text="{{ " + namespace + ".age }}"
    )
    Survey([question]).git.save(survey, sync_coop=False)
    invoke(
        "jobs",
        "build",
        "--survey",
        survey,
        f"--{group}",
        panel,
        "--expect-interviews",
        "2",
        "-o",
        job,
    )
    assert (
        invoke("jobs", "extract", job, group, "-o", tmp_path / "copy.ep")["saved"][
            "object_type"
        ]
        == "AgentList"
    )
    invoke("run", job, flag, panel, "--local", "--model", "test", "--output", results)
    field = f"{namespace}.age"
    rows = invoke(
        "results",
        "select",
        "--file",
        results,
        "--column",
        field,
        "--column",
        "answer.reported_age",
        "--order_by",
        field,
        "--filter",
        f"{namespace}.name in ['Ada', 'Bob']",
    )["data"]
    assert [(int(row[field]), row["answer.reported_age"]) for row in rows] == [
        (23, 23),
        (41, 41),
    ]


def test_cli_discovers_both_spellings():
    assert {"agents", "personas"}.issubset(invoke()["commands"])
    assert invoke("agents")["commands"] == invoke("personas")["commands"]
    assert (
        invoke("humanize", "agent-list")["commands"]
        == invoke("humanize", "persona-list")["commands"]
    )
    for canonical, alias in [("Agent", "Persona"), ("AgentList", "PersonaList")]:
        example = invoke("schema", "show", "--class", alias)["example"]
        assert example == invoke("schema", "show", "--class", canonical)["example"]
        assert invoke(
            "validate", "--type", alias, "--json", json.dumps(example)
        ) == invoke("validate", "--type", canonical, "--json", json.dumps(example))
