import gzip
import json

import pytest
from click.testing import CliRunner

from edsl import Agent, AgentList, Jobs, Model, ModelList, QuestionFreeText, ScenarioList, Survey
from edsl.__main__ import app


def extract(source, component, dest, *args, code=0):
    result = CliRunner().invoke(app, ["jobs", "extract", str(source), component, "-o", str(dest), *args])
    assert result.exit_code == code, result.output
    return json.loads(result.stdout)


@pytest.fixture
def job():
    survey = Survey([QuestionFreeText(question_name="plan", question_text="What can {{ site }} improve?")])
    agents = AgentList([Agent(name=name, traits={"role": "dispatcher"}, instruction=f"Speak as {name}.")
                        for name in ("D07", "D7", "Relief")])
    models = ModelList([Model("test", temperature=value) for value in (0.2, 0.7)])
    job = Jobs(survey=survey, agents=agents, scenarios=ScenarioList.from_list("site", ["East", "West"]), models=models)
    job.assign([(1, 0, 0), (0, 1, 1)])
    return job


@pytest.mark.parametrize("component", ["survey", "agents", "scenarios", "models"])
def test_extract_complete_component(tmp_path, job, component):
    source = tmp_path / "pilot.ep"
    job.git.save(source, sync_coop=False)
    original = source.read_bytes()
    dest = tmp_path / "handoff" / f"{component}.ep"
    data = extract(source, component, dest)["data"]
    expected = getattr(job, component)
    actual = type(expected).git.load(dest, sync_coop=False)
    assert actual.to_dict() == expected.to_dict()
    assert data["saved"]["object_type"] == type(expected).__name__
    assert data["saved"]["commit"] == actual.git.commit
    assert len(actual.git.history()) == 1
    assert source.read_bytes() == original


def test_json_job_and_historical_component(tmp_path, job):
    snapshot = tmp_path / "pilot.json"
    snapshot.write_text(json.dumps(job.to_dict()))
    assert extract(snapshot, "agents", "-") == job.agents.to_dict()
    dest = tmp_path / "agents.json.gz"
    extract(snapshot, "agents", dest)
    with gzip.open(dest, "rt") as stream:
        assert json.load(stream) == job.agents.to_dict()

    path = tmp_path / "pilot.ep"
    job.git.save(path, sync_coop=False)
    previous = job.survey.to_dict()
    job.survey = Survey([QuestionFreeText(question_name="new", question_text="What changed at {{ site }}?")])
    job.git.save(path, sync_coop=False)
    assert extract(path, "survey", "-", "--ref", "HEAD~1") == previous
    assert extract(path, "survey", "-") == job.survey.to_dict()


def test_existing_destination_and_wrong_input(tmp_path, job):
    path = tmp_path / "pilot.ep"
    job.git.save(path, sync_coop=False)
    original = path.read_bytes()
    assert extract(path, "agents", path, code=2)["error"]["code"] == "USAGE_ERROR"
    assert path.read_bytes() == original
    staff = tmp_path / "existing.json"
    staff.write_text("keep this file")
    assert extract(path, "agents", staff, code=2)["status"] == "error"
    assert staff.read_text() == "keep this file"
    source = tmp_path / "roster.ep"
    job.agents.git.save(source, sync_coop=False)
    dest = tmp_path / "copy.ep"
    assert extract(source, "agents", dest, code=2)["error"]["code"] == "UNSUPPORTED_OBJECT"
    assert not dest.exists()


def test_inspect_constraint_prevents_saving_entire_job_as_roster(tmp_path, job):
    import shlex

    runner = CliRunner()
    path = tmp_path / "depot pilot.ep"
    dest = tmp_path / "staff panel.ep"
    job.git.save(path, sync_coop=False)
    receipt = runner.invoke(app, ["inspect", str(path), "--ref", "HEAD", "--type", "jobs"])
    assert receipt.exit_code == 0
    data = json.loads(receipt.stdout)["data"]
    assert data["extractable_components"] == ["survey", "agents", "scenarios", "models"]
    assert shlex.split(data["command_templates"]["extract_component"]) == [
        "ep", "jobs", "extract", "--output", "OUTPUT.ep", "--ref", data["revision"]["commit"], "--", str(path), "COMPONENT"
    ]
    failed = runner.invoke(app, ["inspect", str(path), "--type", "agent_list", "--ref", "HEAD", "--save", str(dest)])
    assert failed.exit_code == 5
    detail = json.loads(failed.stdout)["error"]
    assert detail["code"] == "OBJECT_TYPE_MISMATCH"
    assert not dest.exists()
    command = shlex.split(detail["suggestion"])
    assert command[:3] == ["ep", "jobs", "extract"]
    assert command[command.index("--ref") + 1] == data["revision"]["commit"]
    # The handoff should still recover the original staff after the job advances.
    revised = Jobs(survey=job.survey, agents=AgentList([]))
    revised.git.save(path, sync_coop=False)
    assert runner.invoke(app, command[1:]).exit_code == 0
    assert AgentList.git.load(dest, sync_coop=False).to_dict() == job.agents.to_dict()
    for spelling in ("AgentList", "agent_list", "PersonaList", "persona_list"):
        result = runner.invoke(app, ["inspect", str(dest), "--type", spelling])
        assert result.exit_code == 0
        assert json.loads(result.stdout)["data"]["object_type"] == "AgentList"
