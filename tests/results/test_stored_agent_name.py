import json

from click.testing import CliRunner

from edsl import Agent, Model, QuestionFreeText, Results, Scenario, Survey
from edsl.__main__ import app
from edsl.results.result import Result


def make_results(names, scenario_field="topic"):
    survey = Survey([QuestionFreeText(question_name="choice", question_text="Which pass?")])
    return Results(
        survey=survey,
        data=[
            Result(
                survey=survey,
                agent=Agent(name=name),
                model=Model("test"),
                iteration=0,
                scenario=Scenario({scenario_field: "study value"}),
                answer={"choice": i},
            )
            for i, name in enumerate(names)
        ],
    )


def cli(*args):
    reply = CliRunner().invoke(app, list(map(str, args)))
    assert reply.exit_code == 0, reply.output
    return json.loads(reply.stdout)


def test_saved_name_is_qualified_and_retains_study_fields():
    results = make_results([None, "Agent_23", "007"], "name")
    assert results.select("agent.name").to_list() == [None, "Agent_23", "007"]
    assert results.select("name").keys() == ["scenario.name"]
    assert results.filter("name == 'study value'").select("agent.name").to_list() == [
        None,
        "Agent_23",
        "007",
    ]
    assert results.filter("agent.name is not None").select("agent.name").to_list() == [
        "Agent_23",
        "007",
    ]
    assert "name" not in make_results([None])[0].combined_dict
    assert make_results([None], "namesake").select("nam").keys() == ["scenario.namesake"]


def test_cli_identifies_generated_and_stored_names_across_archives(tmp_path):
    march, june = (tmp_path / filename for filename in ("march.ep", "june.ep"))
    for path, names in ((march, [None, "Agent_23", "007"]), (june, ["007", None, "Agent_23"])):
        make_results(names).git.save(path, sync_coop=False)

    inspected = cli("inspect", march)["data"]["agent_names"]
    assert inspected["stored_rows"] == 2 and inspected["unnamed_rows"] == 1
    assert inspected["stored_column"] == "agent.name"
    display = cli("results", "select", march, "--column", "agent.agent_name")
    assert display["warnings"] and display["data"]["data"][0]["agent.agent_name"].startswith(
        "Agent_"
    )
    shown = cli("results", "select", march, "--column", "agent.name")
    assert not shown["warnings"]
    assert [r["agent.name"] for r in shown["data"]["data"]] == [None, "Agent_23", "007"]
    query = """SELECT a.[agent.name] AS member, a.[answer.choice] AS march, b.[answer.choice] AS june
               FROM self AS a JOIN summer AS b ON a.[agent.name] = b.[agent.name] ORDER BY member"""
    joined = cli("results", "sql", march, "--table", "summer", june, "--query", query)["data"]
    assert joined["rows"] == [
        {"member": "007", "march": 2, "june": 0},
        {"member": "Agent_23", "march": 1, "june": 2},
    ]


def test_identical_display_labels_can_have_different_stored_names(monkeypatch):
    from edsl.results import result_builder

    monkeypatch.setattr(result_builder, "agent_namer", lambda agent: "Agent_0")
    results = make_results([None, "Agent_0"])
    assert results.select("agent.agent_name", "agent.name").to_list() == [
        ("Agent_0", None),
        ("Agent_0", "Agent_0"),
    ]
