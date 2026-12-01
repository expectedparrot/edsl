import json

from click.testing import CliRunner

from edsl import Agent, AgentList, Jobs, Model, ModelList, QuestionFreeText, ScenarioList, Survey
from edsl.__main__ import app


def save_inputs(tmp_path, agents, cases, models=None):
    survey = Survey([QuestionFreeText(question_name="q", question_text="Review {{ owner }}.")])
    objects = {"survey": survey, "agents": AgentList(agents), "scenarios": ScenarioList(cases)}
    if models is not None:
        objects["models"] = ModelList(models)
    args = ["jobs", "build"]
    for name, obj in objects.items():
        path = tmp_path / f"{name}.ep"
        obj.git.save(path, sync_coop=False)
        args.extend([f"--{name}", str(path)])
    return args + ["--output", str(tmp_path / "study.ep")]


def test_keyed_matches_keep_roster_and_schedule_scenario_then_model(tmp_path):
    roster = [Agent(name=n, traits={"desk": k}) for n,k in [("One", "07"), ("Two", "007"), ("Idle", "W")]]
    rows = [{"case_id": i, "owner": key} for i,key in enumerate(["007", "07", "007"])]
    args = save_inputs(tmp_path, roster, rows, [Model("test"), Model("test", temperature=0.8)])
    runner = CliRunner()
    result = runner.invoke(app, args + ["--match-agents-scenarios", "desk", "owner", "--expect-interviews", "6"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    assert data["matching"] == {"agent_field": "desk", "scenario_field": "owner", "matched_scenarios": 3, "assigned_agents": 2, "unused_agents": 1}
    assert (data["assignment_mode"], data["interviews_per_iteration"]) == ("explicit", 6)
    path = tmp_path / "study.ep"
    job = Jobs.git.load(path, sync_coop=False)
    assert [a.name for a in job.agents] == ["One", "Two", "Idle"]
    assert list(job.assignment_plan.iter_indices()) == [(1,0,0), (1,0,1), (0,1,0), (0,1,1), (1,2,0), (1,2,1)]
    assert [iv.agent.name for iv in job.generate_interviews()] == ["Two", "Two", "One", "One", "Two", "Two"]
    original = path.read_bytes()
    for extra, code in [(["--expect-interviews", "3"], 5), (["--pair-agents-scenarios"], 2)]:
        failure = runner.invoke(app, args + ["--match-agents-scenarios", "desk", "owner", *extra])
        assert failure.exit_code == code
        if code == 5:
            detail, = json.loads(failure.output)["error"]["details"]
            assert detail["matching"] == data["matching"]
        assert path.read_bytes() == original


def test_unmatched_and_ambiguous_keys_report_all_affected_rows_before_write(tmp_path):
    roster = [Agent(name=n, traits={"desk": v}) for n, v in [("R", "007"), ("M", "007"), ("Q", 42)]]
    cases = [{"id": f"X{i}", "owner": v} for i,v in enumerate(["007", "42", "007", True, [], None])]
    args = save_inputs(tmp_path, roster, cases)
    out = tmp_path / "study.ep"
    out.write_bytes(b"previous")
    result = CliRunner().invoke(app, args + ["--match-agents-scenarios", "desk", "owner"])
    assert result.exit_code == 5, result.output
    error = json.loads(result.output)["error"]
    assert error["code"] == "ASSIGNMENT_MATCH_ERROR"
    dup, missing, invalid = error["details"]
    assert dup["scenarios"] == [{"index": 0, "ids": {"id": "X0"}}, {"index": 2, "ids": {"id": "X2"}}]
    assert dup["candidate_agents"] == [{"index": 0, "name": "R"}, {"index": 1, "name": "M"}]
    assert missing["key_value"] == "42" and missing["reason"] == "unmatched_owner"
    assert invalid["reason"] == "invalid_scenario_key"
    assert [r["index"] for r in invalid["scenarios"]] == [3,4,5]
    assert out.read_bytes() == b"previous"


def test_matches_agent_name_and_uses_default_model(tmp_path):
    args = save_inputs(tmp_path, [Agent(name="A"), Agent(name="B")], [{"owner": "B"}])
    result = CliRunner().invoke(app, args + ["--match-agents-scenarios", "agent.name", "owner"])
    assert result.exit_code == 0, result.output
    job = Jobs.git.load(tmp_path / "study.ep", sync_coop=False)
    assert [i.agent.name for i in job.generate_interviews()] == ["B"]
