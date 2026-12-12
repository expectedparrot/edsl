import json
import subprocess
import sys

import pytest

from edsl import Agent, Model, QuestionFreeText, Survey
from edsl.runner.service import JobService
from edsl.runner.storage import InMemoryStorage
from edsl.surveys.exceptions import SurveyError


def make_survey():
    return Survey(
        [
            QuestionFreeText(question_name=name, question_text=f"{name}?")
            for name in ("intro", "q1", "q2", "q3", "q4", "end")
        ]
    )


def test_sampling_two_members_of_one_display_page():
    survey = make_survey()
    survey.add_question_group("intro", "q4", "timed")
    survey.add_question_group("end", "end", "next")
    pool = ["q1", "q2", "q3", "q4"]
    survey.randomize_question_order("shuffled", pool)
    survey.sample_questions(pool, 2)
    seen = set()
    for seed in range(96):
        plan = survey.draw_question_plan(sampling_seed=seed, order_seed=seed)
        route = {"order": plan["order"], "unselected": plan["unselected"]}
        page = survey.next_group(**route)
        assert page["group_name"] == "timed"
        heading, *draw = page["question_names"]
        assert heading == "intro" and set(draw) == set(plan["sampled"])
        assert len(draw) == len(set(draw)) == 2
        seen.add(tuple(draw))
        assert survey.next_group("timed", **route)["question_names"] == ["end"]
    assert len(seen) == 12
    with pytest.raises(SurveyError, match="crosses the boundary"):
        survey.sample_questions(["q1", "end"], 1)
    assert survey.question_sampling["eligible_questions"] == pool


def test_question_sampling_policy_round_trips_json_jsonl_and_ep(tmp_path):
    survey = make_survey().sample_questions(
        ["q1", "q2", "q3", "q4"], sample_size=2, required_questions=["q1"]
    )
    expected = {
        "version": 1,
        "eligible_questions": ["q1", "q2", "q3", "q4"],
        "sample_size": 2,
        "required_questions": ["q1"],
        "method": "uniform_without_replacement",
    }

    assert survey.question_sampling == expected
    assert Survey.from_dict(survey.to_dict()).question_sampling == expected
    assert Survey.from_jsonl(survey.to_jsonl()).question_sampling == expected
    package_path = tmp_path / "sampling.ep"
    survey.git.save(package_path)
    assert Survey.git.load(package_path).question_sampling == expected


def test_sampling_validates_exact_count_and_required_boundaries():
    eligible = ["q1", "q2", "q3"]
    for sample_size in (0, -1, 4, True, 1.5):
        with pytest.raises(SurveyError):
            make_survey().sample_questions(eligible, sample_size)
    with pytest.raises(SurveyError, match="required"):
        make_survey().sample_questions(eligible, 1, required_questions=["q1", "q2"])
    with pytest.raises(SurveyError, match="unknown"):
        make_survey().sample_questions(["missing", "q1"], 1)
    with pytest.raises(SurveyError, match="duplicate"):
        make_survey().sample_questions(["q1", "q1"], 1)
    assert (
        make_survey()
        .sample_questions(eligible, 1, required_questions=["q1"])
        .question_sampling["sample_size"]
        == 1
    )
    assert make_survey().sample_questions(eligible, len(eligible)).question_sampling[
        "sample_size"
    ] == len(eligible)

    invalid_policy = {
        "version": True,
        "eligible_questions": eligible,
        "sample_size": 1,
        "required_questions": [],
        "method": "uniform_without_replacement",
    }
    with pytest.raises(SurveyError, match="version"):
        Survey(make_survey().questions, question_sampling=invalid_policy)


def test_sampling_rejects_dependencies_that_cannot_be_guaranteed():
    survey = Survey(
        [
            QuestionFreeText(question_name="prerequisite", question_text="Prior?"),
            QuestionFreeText(
                question_name="dependent",
                question_text="You said {{ prerequisite.answer }}. Follow-up?",
            ),
            QuestionFreeText(question_name="other", question_text="Other?"),
        ]
    )
    with pytest.raises(SurveyError, match="prerequisite"):
        survey.sample_questions(["prerequisite", "dependent", "other"], 2)

    # A required prerequisite makes the dependent question safe to include.
    configured = survey.sample_questions(
        ["prerequisite", "dependent", "other"],
        2,
        required_questions=["prerequisite"],
    )
    assert configured.question_sampling["required_questions"] == ["prerequisite"]


def test_survey_subset_and_rename_preserve_or_reject_sampling_policy():
    survey = make_survey().sample_questions(["q1", "q2", "q3"], sample_size=2)
    with pytest.raises(SurveyError, match="part of the question-sampling pool"):
        survey.subset("intro", "q1", "q2")
    retained = survey.subset("intro", "q1", "q2", "q3", "end")
    assert retained.question_sampling == survey.question_sampling
    renamed = survey.rename({"q2": "renamed_q2"})
    assert "renamed_q2" in renamed.question_sampling["eligible_questions"]


def test_realized_selection_is_exact_shared_across_models_and_queryable(tmp_path):
    survey = make_survey().sample_questions(
        ["q1", "q2", "q3", "q4"], sample_size=2, required_questions=["q1"]
    )
    job = survey.by(Agent()).by(
        [Model("test", temperature=0.1), Model("test", temperature=0.9)]
    )
    service = JobService(InMemoryStorage())
    job_id, _, _ = service.submit_job(job, job_id="question-sampling")
    job_definition = service.jobs.get_definition(job_id)
    definitions = service.interviews.get_definitions_batch(
        job_id, job_definition.interview_ids
    )

    assert (
        len(
            {tuple(definition.sampled_questions) for definition in definitions.values()}
        )
        == 1
    )
    sampled = next(iter(definitions.values())).sampled_questions
    assert len(sampled) == 2
    assert "q1" in sampled
    for definition in definitions.values():
        assert set(definition.sampled_questions).isdisjoint(
            definition.unselected_questions
        )
        assert set(definition.sampled_questions) | set(
            definition.unselected_questions
        ) == {
            "q1",
            "q2",
            "q3",
            "q4",
        }
        restored = type(definition).from_dict(
            definition.interview_id, job_id, definition.to_dict()
        )
        assert restored.sampled_questions == definition.sampled_questions
        assert restored.unselected_questions == definition.unselected_questions
        assert restored.question_sampling_seed == definition.question_sampling_seed

        for task_id in definition.task_ids:
            service.on_task_completed(
                job_id, definition.interview_id, task_id, "answer"
            )

    results = service.build_edsl_results(job_id)
    assert len(results) == 2
    assert len({result["randomization"]["assignment_id"] for result in results}) == 1
    for result in results:
        provenance = result["randomization"]
        assert len(provenance["sampled_questions"]) == 2
        assert (
            provenance["unselected_questions"]
            == next(iter(definitions.values())).unselected_questions
        )
        # The synthetic task completions below do not include prompt history, so
        # provenance may mark other questions as not presented when exposure is
        # unknown. Planned omissions must still be included in that set.
        assert set(provenance["unselected_questions"]).issubset(
            provenance["not_presented_questions"]
        )
        assert all(
            provenance["exposure_events"][name]["presented"] is False
            for name in provenance["unselected_questions"]
        )
        assert all(
            result.answer[name] is None for name in provenance["unselected_questions"]
        )

    restored = type(results).from_dict(results.to_dict())
    assert [r["randomization"] for r in restored] == [
        r["randomization"] for r in results
    ]
    package_path = tmp_path / "sampled-results.ep"
    results.git.save(package_path)
    package_restored = type(results).git.load(package_path)
    assert [r["randomization"] for r in package_restored] == [
        r["randomization"] for r in results
    ]

    columns = subprocess.run(
        [
            sys.executable,
            "-m",
            "edsl",
            "results",
            "columns",
            "--file",
            str(package_path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    column_data = json.loads(columns.stdout)
    assert column_data["status"] == "ok"
    assert "randomization.unselected_questions" in column_data["data"]["columns"]
    selected = subprocess.run(
        [
            sys.executable,
            "-m",
            "edsl",
            "results",
            "select",
            "--file",
            str(package_path),
            "--column",
            "randomization.sampled_questions",
            "--column",
            "randomization.unselected_questions",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    selected_data = json.loads(selected.stdout)
    assert selected_data["status"] == "ok"
    assert len(selected_data["data"]["data"]) == 2

    csv_path = tmp_path / "sample-omissions.csv"
    exported = subprocess.run(
        [
            sys.executable,
            "-m",
            "edsl",
            "results",
            "export",
            str(package_path),
            "--column",
            "randomization.unselected_questions",
            "--output",
            str(csv_path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert json.loads(exported.stdout)["status"] == "ok"
    assert csv_path.exists()


def test_question_sampling_runs_with_local_test_model_and_marks_omissions():
    survey = make_survey().sample_questions(
        ["q1", "q2", "q3", "q4"], sample_size=2, required_questions=["q1"]
    )
    job = survey.by(Agent()).by(
        [
            Model("test", temperature=0.1, canned_response="local answer"),
            Model("test", temperature=0.9, canned_response="local answer"),
        ]
    )

    results = job.run(
        n=1,
        cache=False,
        disable_remote_inference=True,
        disable_remote_cache=True,
        progress_bar=False,
    )

    assert len(results) == 2
    realized = [result["randomization"] for result in results]
    assert realized[0]["assignment_id"] == realized[1]["assignment_id"]
    assert realized[0]["sampled_questions"] == realized[1]["sampled_questions"]
    for result, provenance in zip(results, realized):
        assert len(provenance["sampled_questions"]) == 2
        assert "q1" in provenance["sampled_questions"]
        assert len(provenance["unselected_questions"]) == 2
        assert set(provenance["sampled_questions"]).isdisjoint(
            provenance["unselected_questions"]
        )
        for name in provenance["unselected_questions"]:
            assert result.answer[name] is None
            assert provenance["exposure_events"][name] == {
                "presented": False,
                "answered": False,
                "answered_at": None,
            }


def test_drop_required_item_preserves_feasible_draw_and_order_on_disk(tmp_path):
    survey = make_survey().sample_questions(["q1", "q2", "q3", "q4"], 2, ["q1", "q2"])
    survey.randomize_question_order("first_pair", ["q1", "q2"])
    survey.randomize_question_order("second_pair", ["q3", "q4"])
    survey.delete_question("q1")
    path = tmp_path / "short.ep"
    survey.git.save(path, sync_coop=False)
    saved = Survey.git.load(path, sync_coop=False)
    assert saved.question_sampling["sample_size"] == 2
    assert saved.question_sampling["eligible_questions"] == ["q2", "q3", "q4"]
    assert saved.question_sampling["required_questions"] == ["q2"]
    assert [b["name"] for b in saved.question_order["blocks"]] == ["second_pair"]


def test_drop_that_would_break_draw_preserves_survey_and_destination(tmp_path):
    from click.testing import CliRunner
    from edsl.__main__ import app

    survey = make_survey().sample_questions(["q1", "q2"], 2)
    survey.randomize_question_order("pair", ["q1", "q2"])
    original = survey.to_dict()
    with pytest.raises(SurveyError, match="eligible pool of 1 for a sample of 2"):
        survey.delete_question(1)
    assert survey.to_dict() == original
    path, output = tmp_path / "pilot.ep", tmp_path / "published.ep"
    survey.git.save(path, sync_coop=False)
    source = path.read_bytes()
    output.write_bytes(b"published")
    result = CliRunner().invoke(app, ["surveys", "drop-question", str(path), "--question", "q1", "-o", str(output)])
    assert result.exit_code == 5
    diagnostic = json.loads(result.output)["error"]
    assert diagnostic["code"] == "VALIDATION_ERROR"
    assert "set-question-sampling" in diagnostic["suggestion"]
    assert diagnostic["details"] == [{"question": "q1", "remaining_eligible": 1, "sample_size": 2}]
    assert path.read_bytes() == source and output.read_bytes() == b"published"


def test_drop_cleans_option_shuffle_and_pins_for_only_the_retired_item():
    from edsl import QuestionMultipleChoice

    questions = [QuestionMultipleChoice(question_name=n, question_text=n, question_options=["A", "B", "Other"])
                 for n in ["first", "retire", "last"]]
    survey = Survey(questions, questions_to_randomize=["retire", "last"],
                    options_to_pin={"retire": ["Other"], "last": ["B"]})
    survey.randomize_question_order("choices", survey.question_names)
    survey.delete_question("retire")
    saved = Survey.from_dict(survey.to_dict())
    assert saved.questions_to_randomize == ["last"]
    assert saved.options_to_pin == {"last": ["B"]}
    assert saved.question_order["blocks"][0]["questions"] == ["first", "last"]
