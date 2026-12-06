import json
import shlex

import pytest
from click.testing import CliRunner

from edsl import Agent, AgentList, Model, ModelList, Scenario, ScenarioList
from edsl.__main__ import app
from edsl.base.git_accessor import GitBackedInstanceAccessor


@pytest.mark.parametrize(
    "group,items,patch,expected",
    [
        (
            "agents",
            lambda: AgentList([Agent(name="Alice", traits={"x": 1, "y": 2})]),
            {"traits": {"x": 4}},
            {"traits": {"x": 4, "y": 2}, "name": "Alice"},
        ),
        (
            "scenarios",
            lambda: ScenarioList([Scenario({"x": 1, "y": 2})]),
            {"x": 4},
            {"x": 4, "y": 2},
        ),
        (
            "models",
            lambda: ModelList([Model("test", canned_response="A")]),
            {"parameters": {"canned_response": "B"}},
            {"model": "test"},
        ),
    ],
)
def test_local_list_edits(tmp_path, monkeypatch, group, items, patch, expected):
    original = items()
    path = tmp_path / "original.ep"
    original.git.save(path)
    dest = tmp_path / "revised.ep"

    def reject_sync(*args, **kwargs):
        raise AssertionError("Local editing contacted Coop")

    monkeypatch.setattr(
        GitBackedInstanceAccessor, "_coop_pull_if_remote_updated", reject_sync
    )

    def run(*args, success=True):
        res = CliRunner().invoke(app, [group, "edit-item", *map(str, args)])
        assert (res.exit_code == 0) == success, res.output
        assert json.loads(res.output)["status"] == ("ok" if success else "error")

    before = path.read_bytes()
    run(path, "--index", "0", "--patch", json.dumps(patch), "-o", dest)
    assert path.read_bytes() == before
    edited = type(original).git.load(dest, sync_coop=False)
    data = edited[0].to_dict(add_edsl_version=False)
    for key, value in expected.items():
        assert data[key] == value
    if group == "models":
        assert edited[0].canned_response == "B"

    run(dest, "--insert", json.dumps(data))
    assert len(type(original).git.load(dest, sync_coop=False)) == 2
    run(dest, "--remove", "--index", "0")
    assert len(type(original).git.load(dest, sync_coop=False)) == 1
    before = dest.read_bytes()
    run(dest, "--remove", "--index", "1", success=False)
    assert dest.read_bytes() == before
    if group == "agents":
        run(dest, "--patch", '{"traitz":{"x":5}}', "--index", "0", success=False)
        assert dest.read_bytes() == before


def test_flat_agent_trait_error_suggests_a_replayable_patch(tmp_path):
    path = tmp_path / "roster.ep"
    AgentList(
        [Agent(name="Noor", traits={"region": "West", "years": 7, "role": "planner"})]
    ).git.save(path)
    original = path.read_bytes()
    command = ["agents", "edit-item", str(path), "--index", "0"]
    fields = {"region": "King's North", "name": "Nora", "traits": {"years": 8}}
    runner = CliRunner()
    result = runner.invoke(app, [*command, "--patch", json.dumps(fields)])
    assert result.exit_code == 5
    problem = json.loads(result.output)["error"]
    assert problem["code"] == "VALIDATION_ERROR"
    assert "region" in problem["message"]
    assert path.read_bytes() == original

    flag, corrected = shlex.split(problem["suggestion"].removeprefix("Use "))
    assert flag == "--patch"
    assert json.loads(corrected) == {
        "name": "Nora",
        "traits": {"region": "King's North", "years": 8},
    }
    retry = runner.invoke(app, [*command, flag, corrected])
    assert retry.exit_code == 0, retry.output
    agent = AgentList.git.load(path, sync_coop=False)[0]
    assert agent.name == "Nora"
    assert dict(agent.traits) == {
        "region": "King's North",
        "years": 8,
        "role": "planner",
    }


def test_edit_job_replaces_selected_components_locally(tmp_path, monkeypatch):
    from edsl import Jobs, QuestionFreeText, Survey

    survey = Survey(
        [QuestionFreeText(question_name="q", question_text="What about {{ topic }}?")]
    )
    path = tmp_path / "study.ep"
    revised_path = tmp_path / "revised.ep"
    scenarios = tmp_path / "scenarios.ep"
    models = tmp_path / "panel.ep"
    job = (
        survey.by(Scenario({"topic": "bus"}))
        .by(Agent(name="Ada", traits={"city": "Boston"}))
        .by(Model("test"))
    )
    job.git.save(path)
    ScenarioList([Scenario({"topic": "rail"})]).git.save(scenarios)
    ModelList([Model("test", canned_response="train")]).git.save(models)

    def reject_sync(*args, **kwargs):
        raise AssertionError("Local editing contacted Coop")

    monkeypatch.setattr(
        GitBackedInstanceAccessor, "_coop_pull_if_remote_updated", reject_sync
    )
    runner = CliRunner()
    before = path.read_bytes()
    args = [
        "jobs",
        "edit",
        str(path),
        "--scenarios",
        str(scenarios),
        "--models",
        str(models),
        "-o",
        str(revised_path),
    ]
    result = runner.invoke(app, args)
    assert json.loads(result.output)["status"] == "ok", result.output
    assert result.exit_code == 0
    edit = Jobs.git.load(revised_path, sync_coop=False)
    assert edit.survey == survey
    assert edit.agents[0].name == "Ada"
    assert edit.models[0].canned_response == "train"
    assert edit.scenarios[0]["topic"] == "rail"
    assert path.read_bytes() == before
    result = runner.invoke(app, ["jobs", "edit", str(path), "--survey", str(models)])
    assert result.exit_code == 5
    assert json.loads(result.output)["error"]["code"] == "VALIDATION_ERROR"
    assert path.read_bytes() == before


def test_agent_name_lookup_and_edit_match_printed_badges(tmp_path):
    agents = AgentList([
        Agent(name=name, traits={"depot": depot}, instruction="Use the spring roster.")
        for name, depot in [(7, "A"), ("7", "B"), ("07", "C"), ("007", "D")]
    ])
    path = tmp_path / "spring wave.ep"
    target = tmp_path / "new.ep"
    agents.git.save(path, sync_coop=False)
    original = path.read_bytes()
    runner = CliRunner()

    def invoke(command, flags, status=0):
        result = runner.invoke(app, ["agents", command, str(path), *flags])
        assert result.exit_code == status, result.output
        return json.loads(result.stdout)

    inspection = runner.invoke(app, ["inspect", str(path), "--sample", "0"])
    assert inspection.exit_code == 0, inspection.output
    commands = json.loads(inspection.stdout)["data"]["commands"]
    assert shlex.split(commands["show_by_name"]) == ["ep", "agents", "show", str(path), "--name", "NAME"]
    assert shlex.split(commands["edit_by_name"]) == [
        "ep", "agents", "edit-item", str(path), "--name", "NAME", "--patch", "PATCH_JSON", "--output", "OUTPUT.ep"
    ]
    snapshot = runner.invoke(app, ["inspect", str(path), "--ref", "HEAD"])
    assert "edit_by_name" not in json.loads(snapshot.stdout)["data"].get("commands", {})
    shown = invoke("show", ["--name", "007"])["data"]
    assert shown == {"index": 3, "agent": agents[3].to_dict(add_edsl_version=False)}
    assert invoke("show", ["--index", "1"])["data"]["agent"]["name"] == "7"
    patch = ["--patch", '{"traits":{"depot":"E"}}', "--output", str(target)]
    for command, flags in [("show", []), ("edit-item", patch)]:
        ambiguous = invoke(command, ["--name", "7", *flags], 5)["error"]
        assert ambiguous["code"] == "AMBIGUOUS_AGENT_NAME"
        assert ambiguous["details"][0]["indices"] == [0, 1]
        assert invoke(command, ["--name", "0007", *flags], 3)["error"]["code"] == "AGENT_NOT_FOUND"
        invoke(command, ["--index", "1", "--name", "007", *flags], 2)
    invoke("edit-item", ["--name", "007", "--insert", '{"traits":{}}', "-o", str(target)], 2)
    assert not target.exists()
    receipt = invoke("edit-item", ["--name", "007", *patch])["data"]
    assert receipt["index"] == 3
    assert receipt["patch"] == {"before": {"traits": {"depot": "D"}}, "after": {"traits": {"depot": "E"}}}
    saved = AgentList.git.load(target, sync_coop=False)
    assert [a.traits["depot"] for a in saved] == ["A", "B", "C", "E"]
    assert saved[3].instruction == agents[3].instruction
    assert path.read_bytes() == original
    invoke("edit-item", ["--name", "007", "--remove", "-o", str(target)])
    assert [a.name for a in AgentList.git.load(target, sync_coop=False)] == [7, "7", "07"]



def test_agent_patch_receipt_distinguishes_absent_and_null(tmp_path):
    path = tmp_path / "panel.ep"
    AgentList([Agent(name="Noor", traits={"hours": None, "team": "Hills"})]).git.save(path, sync_coop=False)
    patch = '{"traits":{"hours":0,"notes":null}}'
    result = CliRunner().invoke(app, ["agents", "edit-item", str(path), "--name", "Noor", "--patch", patch])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["data"]["patch"] == {
        "before": {"traits": {"hours": None}}, "after": {"traits": {"hours": 0, "notes": None}}
    }


@pytest.mark.parametrize("mode", ["explicit", "zip"])
def test_cross_models_on_saved_pairs(tmp_path, mode):
    from edsl import Jobs, QuestionFreeText, Survey

    pilot = Jobs(
        survey=Survey([QuestionFreeText(question_name="note", question_text="Your note on {{ ticket }}?")]),
        agents=[Agent(name=name) for name in ("A", "B")],
        scenarios=[Scenario({"ticket": ticket}) for ticket in ("X", "Y")],
        models=[Model("test", temperature=t) for t in (0.1, 0.2)],
    )
    if mode == "explicit":
        pilot.assign([(1, 0, 1), (0, 1, 0), (1, 0, 1), (1, 1, 0)])
        pairs = [("B", "X"), ("A", "Y"), ("B", "Y")]
    else:
        pilot.zip_assign()
        pairs = [("A", "X"), ("B", "Y")]
    source, panel, destination = (tmp_path / n for n in ("pilot.ep", "panel.ep", "comparison.ep"))
    pilot.git.save(source, sync_coop=False)
    temperatures = [0.3, 0.6, 0.9]
    ModelList([Model("test", temperature=t) for t in temperatures]).git.save(panel, sync_coop=False)
    before = source.read_bytes()
    cmd = ["jobs", "edit", str(source), "--models", str(panel), "-o", str(destination)]
    refused = CliRunner().invoke(app, cmd)
    assert refused.exit_code == 5
    assert "--cross-models" in json.loads(refused.output)["error"]["suggestion"]
    assert not destination.exists()
    result = CliRunner().invoke(app, [*cmd, "--cross-models"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["data"]["interviews_per_iteration"] == len(pairs) * 3
    interviews = Jobs.git.load(destination, sync_coop=False).generate_interviews()
    assert [(i.agent.name, i.scenario["ticket"], i.model.temperature) for i in interviews] == [
        (a, s, t) for a, s in pairs for t in temperatures
    ]
    assert source.read_bytes() == before


def test_cross_models_requires_assigned_pairs_and_nonempty_panel(tmp_path):
    from edsl import Jobs, QuestionFreeText, Survey

    pilot = Jobs(Survey([QuestionFreeText(question_name="note", question_text="Your note?")]),
                 models=[Model("test")])
    source, panel = (tmp_path / n for n in ("pilot.ep", "panel.ep"))
    pilot.git.save(source, sync_coop=False)
    ModelList([Model("test")]).git.save(panel, sync_coop=False)
    cmd = ["jobs", "edit", str(source), "--cross-models"]
    before = source.read_bytes()
    assert CliRunner().invoke(app, cmd).exit_code == 2
    refused = CliRunner().invoke(app, [*cmd, "--models", str(panel)])
    assert refused.exit_code == 5
    assert "explicit or zipped" in json.loads(refused.output)["error"]["message"]
    assert source.read_bytes() == before

    pilot.assign([(0, 0, 0)])
    pilot.git.save(source, sync_coop=False)
    before = source.read_bytes()
    ModelList([]).git.save(panel, sync_coop=False)
    refused = CliRunner().invoke(app, [*cmd, "--models", str(panel)])
    assert refused.exit_code == 5
    assert "at least one model" in json.loads(refused.output)["error"]["message"]
    assert source.read_bytes() == before
