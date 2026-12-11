import json

import pytest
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


def test_run_checks_final_plan_before_local_or_remote_execution(tmp_path, monkeypatch):
    from edsl import Results

    monkeypatch.setenv("EDSL_DATABASE_PATH", f"sqlite:///{tmp_path / 'cache.db'}")
    roster = [Agent(traits={"desk": str(i)}) for i in range(6)]
    rows = [{"owner": str(i)} for i in reversed(range(6))]
    args = save_inputs(tmp_path, roster, rows, [Model("test", canned_response="ok")])
    study = str(tmp_path / "study.ep")
    dest = tmp_path / "results.ep"
    runner = CliRunner()
    source = ["run", "--survey", str(tmp_path / "survey.ep"), "--agents", str(tmp_path / "agents.ep"),
              "--scenarios", str(tmp_path / "scenarios.ep"), "--models", str(tmp_path / "models.ep")]
    with monkeypatch.context() as mp:
        mp.setattr(Jobs, "run", lambda *a, **kw: pytest.fail("count mismatch reached execution"))
        for flags in (["--local", "-o", str(dest)], ["--background"]):
            result = runner.invoke(app, source + flags + ["--expect-interviews", "6"])
            assert result.exit_code == 5, result.output
            issue = json.loads(result.output)["error"]
            assert issue["code"] == "INTERVIEW_COUNT_MISMATCH"
            assert issue["details"][0]["interviews_per_iteration"] == 36
            assert "ep jobs build" in issue["suggestion"] and "--match-agents-scenarios" in issue["suggestion"]
            assert not dest.exists()

    built = runner.invoke(app, args + ["--match-agents-scenarios", "desk", "owner"])
    assert built.exit_code == 0, built.output
    result = runner.invoke(app, ["run", study, "--expect-interviews", "6", "--n", "2", "--local", "-o", str(dest)])
    assert result.exit_code == 0, result.output
    saved = Results.git.load(dest, sync_coop=False)
    assert sorted((r.agent.traits["desk"], r.scenario["owner"]) for r in saved) == [
        (str(i), str(i)) for i in range(6) for _ in range(2)]


def test_run_counts_filtered_assignments(tmp_path):
    job = Jobs.example().include_when("{{ agent._index == 0 }}")
    job.git.save(tmp_path / "filtered.ep", sync_coop=False)
    result = CliRunner().invoke(app, ["run", str(tmp_path / "filtered.ep"), "--background", "--expect-interviews", "99"])
    assert result.exit_code == 5, result.output
    plan, = json.loads(result.output)["error"]["details"]
    assert plan["assignment_mode"] == "filtered"
    assert plan["interviews_per_iteration"] == len(job) > 0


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


@pytest.mark.parametrize("flag,field", [
    ("--match-agents-scenarios", "agent.name"),
    ("--match-personas-scenarios", "persona.name"),
])
def test_matches_agent_name_and_uses_default_model(tmp_path, flag, field):
    args = save_inputs(tmp_path, [Agent(name="A"), Agent(name="B")], [{"owner": "B"}])
    result = CliRunner().invoke(app, args + [flag, field, "owner"])
    assert result.exit_code == 0, result.output
    job = Jobs.git.load(tmp_path / "study.ep", sync_coop=False)
    assert [i.agent.name for i in job.generate_interviews()] == ["B"]


def test_compound_owner_survives_save_with_parallel_models(tmp_path):
    roster = [
        Agent(name="North short", traits={"office": "N", "desk": "07"}),
        Agent(name="South", traits={"office": "S", "desk": "07"}),
        Agent(name="North long", traits={"office": "N", "desk": "007"}),
    ]
    cases = [
        {"office_id": office, "owner": desk, "ticket": ticket}
        for ticket, (office, desk) in enumerate(
            [("S", "07"), ("N", "007"), ("N", "07"), ("S", "07")]
        )
    ]
    models = [Model("test"), Model("test", temperature=0.8)]
    args = save_inputs(tmp_path, roster, cases, models) + [
        "--match-agents-scenarios",
        "office",
        "office_id",
        "--match-agents-scenarios",
        "desk",
        "owner",
        "--expect-interviews",
        "8",
    ]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 0, result.output
    receipt = json.loads(result.output)["data"]["matching"]
    assert receipt["field_pairs"] == [
        {"agent_field": "office", "scenario_field": "office_id"},
        {"agent_field": "desk", "scenario_field": "owner"},
    ]
    job = Jobs.git.load(tmp_path / "study.ep", sync_coop=False)
    assert [
        (i.scenario["ticket"], i.agent.name, i.model.parameters["temperature"])
        for i in job.generate_interviews()
    ] == [
        (ticket, who, model.parameters["temperature"])
        for ticket, who in enumerate(["South", "North long", "North short", "South"])
        for model in models
    ]


def test_no_partial_owner_match_or_overwrite_on_compound_error(tmp_path):
    roster = [
        Agent(name=n, traits={"branch": b, "desk": d})
        for n, b, d in [
            ("Maya", "North", "007"),
            ("Lee", "South", "07"),
            ("Vic", "South", "07"),
        ]
    ]
    cases = [
        {
            "id": "T42",
            "target": "South",
            "owner": "007",
        },  # Only the last component matches Maya.
        {"id": "T43", "target": "South", "owner": "07"},
        {"id": "T50", "target": "North", "owner": []},
    ]
    args = save_inputs(tmp_path, roster, cases)
    path = tmp_path / "study.ep"
    path.write_bytes(b"previous")
    result = CliRunner().invoke(
        app,
        args
        + [
            "--match-agents-scenarios",
            "branch",
            "target",
            "--match-agents-scenarios",
            "desk",
            "owner",
        ],
    )
    assert result.exit_code == 5, result.output
    missing, ambiguous, invalid = json.loads(result.output)["error"]["details"]
    assert missing["reason"] == "unmatched_owner" and missing["key_value"] == {
        "target": "South",
        "owner": "007",
    }
    assert missing["scenarios"] == [{"index": 0, "ids": {"id": "T42"}}]
    assert ambiguous["reason"] == "ambiguous_owner"
    assert [a["name"] for a in ambiguous["candidate_agents"]] == ["Lee", "Vic"]
    assert invalid["reason"] == "invalid_scenario_key" and invalid["key_value"] == {
        "target": "North",
        "owner": None,
    }
    assert path.read_bytes() == b"previous"


def test_matching_another_branch_cannot_pass_interview_count_check(tmp_path):
    args = save_inputs(
        tmp_path,
        [Agent(name="Maya", traits={"branch": "North", "desk": "007"})],
        [{"owner": "007", "target": "South", "id": "T42"}],
    )
    result = CliRunner().invoke(
        app,
        args
        + [
            "--match-agents-scenarios",
            "branch",
            "target",
            "--match-agents-scenarios",
            "desk",
            "owner",
            "--expect-interviews",
            "1",
        ],
    )
    assert result.exit_code == 5, result.output
    (problem,) = json.loads(result.output)["error"]["details"]
    assert problem["key_value"] == {"target": "South", "owner": "007"}
    assert problem["scenarios"][0]["ids"] == {"id": "T42"}
    assert not (tmp_path / "study.ep").exists()
