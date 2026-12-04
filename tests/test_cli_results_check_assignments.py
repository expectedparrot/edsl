import csv
import json

from click.testing import CliRunner

from edsl import Agent, Model, QuestionFreeText, Results, Scenario, Survey
from edsl.__main__ import app
from edsl.results.result import Result


def test_reconcile_planned_multiplicity_iterations_and_fields(tmp_path):
    survey = Survey(
        [QuestionFreeText(question_name="q", question_text="Review {{ scenario.stimulus }} at {{ scenario.site }}.")]
    )
    job = (
        survey.by(Agent(name="Lou"))
        .by(
            Scenario({"site": "A", "stimulus": "blue"}),
            Scenario({"site": "B", "stimulus": "green"}),
        )
        .by(Model("test"))
        .assign([(0, 0, 0), (0, 0, 0), (0, 1, 0)])
    )
    path = tmp_path / "job.ep"
    delivery = tmp_path / "delivery.ep"
    report = tmp_path / "exceptions.csv"
    job.git.save(path)
    rows = [
        Result(
            agent=iv.agent,
            scenario=iv.scenario,
            model=iv.model,
            iteration=i,
            answer={"q": "OK"},
            survey=survey,
        )
        for iv in job.generate_interviews()
        for i in range(2)
    ]

    def run(*fields, extra=()):
        args = [
            "results",
            "check-assignments",
            str(delivery),
            "--against",
            str(path),
            "-n",
            "2",
            "--output",
            str(report),
        ]
        for field in fields:
            args.extend(["--by", field])
        result = CliRunner().invoke(app, [*args, *extra])
        return result.exit_code, json.loads(result.output)

    def save(items):
        Results(survey=survey, data=items).git.save(delivery, allow_new_commit=True)

    fields = (
        "agent.agent_name=person",
        "scenario.site=site",
        "model.temperature=temp",
        "iteration=round",
    )
    save(list(reversed(rows)))
    code, receipt = run(*fields)
    assert code == 0 and receipt["data"]["planned"] == receipt["data"]["received"] == 6
    assert report.read_text().splitlines() == [
        "person,site,temp,round,planned,received"
    ]

    save(rows[:-1] + [rows[-2]])
    code, receipt = run(*fields, extra=["--limit", "1"])
    assert code == 5 and receipt["error"]["code"] == "ASSIGNMENT_MISMATCH"
    (evidence,) = receipt["error"]["details"]
    assert (
        evidence["missing"] == evidence["extra"] == evidence["examples_truncated"] == 1
    )
    with report.open() as stream:
        found = list(csv.DictReader(stream))
    assert [(r["site"], r["round"], r["planned"], r["received"]) for r in found] == [
        ("B", "0", "1", "2"),
        ("B", "1", "1", "0"),
    ]

    previous = report.read_bytes()
    assert run("scenario.missing")[0] == 5
    assert run("scenario.site=planned")[0] == 2
    assert report.read_bytes() == previous

    # Different stimuli are visible only when the researcher selects that dimension.
    rows[-1].scenario = Scenario({"site": "B", "stimulus": "purple"})
    save(rows)
    assert run("scenario.site")[0] == 0
    assert run("scenario.site", "scenario.stimulus")[0] == 5


def test_saved_treatment_labels_match_schedule_and_survive_job_edits(tmp_path):
    from edsl import Jobs, ScenarioList

    survey = Survey(
        [
            QuestionFreeText(
                question_name="q", question_text="How did cup {{ scenario.cup }} taste?"
            )
        ]
    )
    job = (
        survey.by(Agent(name="Lou"))
        .by(Scenario(cup="01"), Scenario(cup="02"))
        .by(Model("test"))
    )
    job.set_treatment_assignment(
        {
            "version": 1,
            "conditions": {"red": 0, "blue": 1},
            "unit": "agent_iteration",
            "planned_iterations": 2,
            "schedule": {"agent:0|iteration:0": "red", "agent:0|iteration:1": "blue"},
        }
    )
    job_path = tmp_path / "study.ep"
    job.git.save(job_path, sync_coop=False)
    runner = CliRunner()
    scenarios = tmp_path / "cups.ep"
    ScenarioList([Scenario(cup="A")]).git.save(scenarios)
    before = job_path.read_bytes()
    edit = ["jobs", "edit", str(job_path), "--scenarios", str(scenarios)]
    rejected = runner.invoke(app, edit)
    assert rejected.exit_code == 5
    assert "unknown scenario index" in json.loads(rejected.output)["error"]["message"]
    assert job_path.read_bytes() == before

    ScenarioList([Scenario(cup="A"), Scenario(cup="B")]).git.save(
        scenarios, allow_new_commit=True
    )
    accepted = runner.invoke(app, edit)
    assert accepted.exit_code == 0, accepted.output
    reopened = Jobs.git.load(job_path, sync_coop=False)
    assert reopened.treatment_assignment.to_dict() == job.treatment_assignment.to_dict()

    delivery = tmp_path / "delivery.ep"
    rows = [
        Result(
            agent=job.agents[0],
            scenario=reopened.scenarios[i],
            model=job.models[0],
            iteration=i,
            answer={"q": "OK"},
            survey=survey,
            randomization={"treatment_assignment": {"condition": arm}},
        )
        for i, arm in enumerate(["red", "blue"])
    ]
    check = [
        "results",
        "check-assignments",
        str(delivery),
        "--against",
        str(job_path),
        "-n",
        "2",
        "--by",
        "treatment.condition",
    ]
    Results(survey=survey, data=rows).git.save(delivery)
    matched = runner.invoke(app, check)
    assert matched.exit_code == 0, matched.output
    assert json.loads(matched.output)["data"]["matches_selected_fields"]
    rows[1]["randomization"]["treatment_assignment"]["condition"] = "red"
    Results(survey=survey, data=rows).git.save(delivery, allow_new_commit=True)
    mismatch = runner.invoke(app, check)
    assert mismatch.exit_code == 5
    problem = json.loads(mismatch.output)["error"]
    assert problem["code"] == "ASSIGNMENT_MISMATCH"
    assert problem["details"][0]["missing"] == problem["details"][0]["extra"] == 1
