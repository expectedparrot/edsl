"""Review, deliberate acceptance, and atomic multi-item edits through normal entry points."""

from copy import deepcopy
import json

import pytest
from click.testing import CliRunner

from edsl import Model, QuestionFreeText, QuestionMultipleChoice, Survey
from edsl.__main__ import app


def instrument():
    survey = Survey(
        [
            QuestionMultipleChoice(
                question_name="used",
                question_text="Did you use the service yesterday?",
                question_options=["Yes", "No"],
            ),
            QuestionFreeText(
                question_name="reason", question_text="What was your reason?"
            ),
            QuestionFreeText(
                question_name="other", question_text="Any other comments?"
            ),
        ]
    )
    survey.add_skip_rule("reason", "{{ used.answer }} == 'No'")
    survey.add_targeted_memory("reason", "used")
    return survey


def proposals():
    return [
        dict(
            question="used",
            problem="Recall window",
            effect="Changes eligible events",
            measurement_change="From occurrence yesterday to a weekly count",
            patch={"question_text": "How many visits did you make last week?"},
        ),
        dict(
            question="reason",
            problem="Unclear reference",
            effect="Ambiguous reasons",
            measurement_change="Clarifies the service",
            patch={"question_text": "Why did you use the service?"},
        ),
        dict(
            question="other",
            problem="Needs researcher input",
            effect="Scope unclear",
            measurement_change="No proposal",
            patch={},
        ),
    ]


def cli(*args):
    result = CliRunner().invoke(app, ["surveys", *map(str, args)])
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)["data"]


def test_review_selection_preserves_flow_and_reports_measurement_changes():
    survey = instrument()
    original = deepcopy(survey.to_dict())
    review = survey.review_questionnaire(proposals=proposals())
    assert [c["field"] for c in review["findings"][0]["checks"]] == [
        "recall_period",
        "response_wording",
    ]
    revised = survey.apply_review(review, ["reason"])
    assert revised.get("used").question_text == survey.get("used").question_text
    assert (
        revised.get("reason").question_text == proposals()[1]["patch"]["question_text"]
    )
    assert revised.memory_plan.question_texts == [
        q.question_text for q in revised.questions
    ]
    assert revised.to_dict()["rule_collection"] == original["rule_collection"]
    assert revised.memory_plan.to_dict()["data"] == survey.memory_plan.to_dict()["data"]
    assert survey.to_dict() == original
    for accepted in (["other"], ["reason", "reason"], ["missing"], []):
        with pytest.raises(ValueError):
            survey.apply_review(review, accepted)
    with pytest.raises(ValueError, match="revision"):
        revised.apply_review(review, ["reason"])
    tampered = deepcopy(review)
    tampered["findings"][1]["after"]["question_text"] = "different"
    with pytest.raises(ValueError, match="preview"):
        survey.apply_review(tampered, ["reason"])


def test_cli_review_and_bulk_update_save_once(tmp_path):
    survey = instrument()
    path = tmp_path / "survey.ep"
    survey.git.save(path, sync_coop=False)
    brief = cli("audit", path)
    assert "What was your reason?" in brief["instrument"]
    report = tmp_path / "review.json"
    cli(
        "audit",
        path,
        "--proposals",
        json.dumps({"source_digest": brief["source_digest"], "findings": proposals()}),
        "-o",
        report,
    )
    saved = cli("apply-review", path, report, "--accept-all")
    assert saved["accepted"] == ["used", "reason"]
    reopened = Survey.git.load(path)
    assert len(reopened.git.history()) == 2
    assert reopened.get("other").to_dict() == survey.get("other").to_dict()
    initial_bytes = path.read_bytes()
    result = CliRunner().invoke(
        app,
        [
            "surveys",
            "update-questions",
            str(path),
            "--patches",
            '{"reason":{"question_text":"First edit"},"missing":{"question_text":"Second edit"}}',
        ],
    )
    assert result.exit_code == 5
    assert path.read_bytes() == initial_bytes
    cli(
        "update-questions",
        path,
        "--patches",
        '{"reason":{"question_text":"Reason?"},"other":{"question_text":"Comments?"}}',
    )
    final = Survey.git.load(path)
    assert len(final.git.history()) == 3
    assert final.get("reason").question_text == "Reason?"
    assert final.get("other").question_text == "Comments?"


def test_browser_download_only_selected_items(tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from edsl.surveys.survey_review_server import create_review_app

    survey = instrument()
    path = tmp_path / "review.ep"
    survey.git.save(path, sync_coop=False)
    review = survey.review_questionnaire(proposals=proposals())
    client = TestClient(create_review_app(path, review=review))
    assert client.get("/api/survey").json()["review"] == review
    data = client.post("/api/revised-survey", json={"accepted": ["reason"]})
    assert data.status_code == 200
    assert (
        Survey.from_dict(data.json()).to_dict()
        == survey.apply_review(review, ["reason"]).to_dict()
    )
    assert Survey.git.load(path).to_dict() == survey.to_dict()
    survey.update_questions({"used": {"question_text": "Different?"}}).git.save(
        path, sync_coop=False
    )
    assert (
        client.post("/api/revised-survey", json={"accepted": ["reason"]}).status_code
        == 409
    )


def test_native_model_review(monkeypatch):
    from edsl.jobs.jobs import Jobs
    from edsl import Cache

    run = Jobs.run
    monkeypatch.setattr(
        Jobs,
        "run",
        lambda self: run(
            self,
            disable_remote_inference=True,
            disable_remote_cache=True,
            cache=Cache(),
            progress_bar=False,
        ),
    )
    survey = instrument()
    review = survey.review_questionnaire(
        model=Model("test", canned_response=json.dumps(proposals()))
    )
    assert review == survey.review_questionnaire(proposals=proposals())


def test_changed_options_expose_dependent_routing_and_advice_can_stand_alone():
    survey = instrument()
    finding = dict(proposals()[0], patch={"question_options": ["Yes", "No", "Unsure"]})
    review = survey.review_questionnaire(proposals=[finding, proposals()[2]])
    row = review["findings"][0]
    assert row["after"]["question_options"] == ["Yes", "No", "Unsure"]
    assert [c["field"] for c in row["checks"]] == [
        "response_options",
        "dependent_routing",
    ]
    assert review["findings"][1]["patch"] == {}
    assert survey.review_questionnaire(proposals=[])["findings"] == []


def test_review_preserves_templated_matrix_labels():
    from edsl import QuestionMatrix

    question = QuestionMatrix(
        question_name="reason",
        question_text="Rate these items",
        question_items=["Service", "Cost"],
        question_options=[1, 2],
        option_labels="{{ labels }}",
    )
    review = Survey([question]).review_questionnaire(proposals=[proposals()[1]])
    finding = review["findings"][0]
    assert finding["before"]["option_labels"] == "{{ labels }}"
    assert finding["after"]["option_labels"] == "{{ labels }}"


@pytest.mark.parametrize("options", [[1, 2], "{{ choices }}"])
@pytest.mark.parametrize("kind", ["matrix", "linear_scale"])
def test_templated_labels_reach_every_audit_entry_point(
    tmp_path, monkeypatch, kind, options
):
    from edsl import Cache, QuestionLinearScale, QuestionMatrix
    from edsl.jobs.jobs import Jobs

    fields = dict(
        question_name="reason",
        question_text="Rate this",
        question_options=options,
        option_labels="{{ labels }}",
    )
    question = (
        QuestionMatrix(question_items=["Service", "Cost"], **fields)
        if kind == "matrix"
        else QuestionLinearScale(**fields)
    )
    survey = Survey([question])
    path = tmp_path / "survey.ep"
    survey.git.save(path, sync_coop=False)

    assert "{{ labels }}" in cli("audit", path)["instrument"]
    supplied = survey.review_questionnaire(proposals=[proposals()[1]])
    assert supplied["findings"][0]["after"]["option_labels"] == "{{ labels }}"

    run = Jobs.run
    prompts = []

    def local_run(self):
        results = run(
            self,
            disable_remote_inference=True,
            disable_remote_cache=True,
            cache=Cache(),
            progress_bar=False,
        )
        prompts.append(str(results[0]["prompt"]["findings_user_prompt"]))
        return results

    monkeypatch.setattr(Jobs, "run", local_run)
    model = Model("test", canned_response=json.dumps([proposals()[1]]))
    assert survey.review_questionnaire(model=model) == supplied
    assert "{{ labels }}" in prompts[0]
