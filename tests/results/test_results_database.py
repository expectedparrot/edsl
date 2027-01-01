import json
import sqlite3
from contextlib import closing
from types import SimpleNamespace

import pytest

from edsl import Agent, Model, Question, Results, Scenario, Survey
from edsl.interviews.exception_tracking import (
    InterviewExceptionCollection,
    InterviewExceptionEntry,
)
from edsl.results import Result, ResultsDatabase
from edsl.prompts import Prompt


@pytest.fixture(params=["sqlite", "duckdb"])
def engine(request):
    if request.param == "duckdb":
        pytest.importorskip("duckdb")
    return request.param


def picks(kind="rank", **kwargs):
    survey = Survey(
        [
            Question(
                kind,
                question_name="picks",
                question_text=f"{kind} colors",
                question_options=["red", "blue"],
            )
        ]
    )
    row = Result(
        agent=Agent(name="same", traits={"city": "Lima"}),
        scenario=Scenario({"wave": 2}),
        model=Model("test"),
        indices={"agent": 0, "model": 0, "scenario": 0},
        iteration=0,
        survey=survey,
        answer={"picks": ["red", "blue"]},
        **kwargs,
    )
    return Results(survey=survey, data=[row])


def test_snapshot_lifetime_and_read_only(engine):
    source = picks()
    session = source.database(engine=engine)
    query = "SELECT option FROM rankings ORDER BY rank"
    with session as db:
        source[0].answer["picks"].reverse()
        assert db.sql(query).to_list() == ["red", "blue"]
        if engine == "sqlite":
            with pytest.raises(sqlite3.OperationalError, match="no such column"):
                db.sql("SELECT missing_column FROM interviews")
            assert db.schema()["tables"]["interviews"]["row_count"] == 1
        for statement in (
            "DELETE FROM interviews",
            "SELECT 1; SELECT 2",
            "SELECT 1 AS n, 2 AS n",
        ):
            with pytest.raises((ValueError, sqlite3.DatabaseError)):
                db.sql(statement)
        assert db.schema()["views"]["rankings"]["row_count"] == 2
        assert db.sql(query).to_list() == ["red", "blue"]
    with pytest.raises(RuntimeError, match="with"):
        session.sql(query)
    with session as db:
        assert db.sql(query).to_list() == ["blue", "red"]


@pytest.mark.parametrize(
    "options, count, history",
    [
        (["--limit", "2"], 2, 1),
        (["--filter", "iteration.iteration == 0"], 2, 1),
        (["--limit", "1"], 1, 0),
    ],
)
def test_cli_source_details(tmp_path, monkeypatch, options, count, history):
    from click.testing import CliRunner
    from edsl.__main__ import app

    results = picks()
    results.append(picks()[0])
    results.name = "pilot"
    results._job_uuid = "job-id"
    exceptions = InterviewExceptionCollection()
    exceptions["picks"] = [
        InterviewExceptionEntry(exception=ValueError("retry"), invigilator=None)
    ]
    results.task_history.total_interviews.append(SimpleNamespace(exceptions=exceptions))
    source = tmp_path / "input.ep"
    source.touch()
    monkeypatch.setattr(
        "edsl.cli_commands.results.load_results_object", lambda *a, **kw: results
    )
    path = tmp_path / "output.sqlite"
    result = CliRunner().invoke(
        app, ["results", "export", str(source), *options, "-o", str(path)]
    )
    assert result.exit_code == 0, result.output
    with closing(sqlite3.connect(path)) as db:
        assert db.execute(
            "SELECT source_name, job_uuid, interview_count FROM result_sets"
        ).fetchall() == [("pilot", "job-id", count)]
        assert db.execute("SELECT COUNT(*) FROM exceptions").fetchone() == (history,)


def test_local_answers_do_not_count_as_model_calls(engine):
    results = picks(
        cache_used_dict={"picks": False, "cached": True, "free": False},
        raw_model_response={
            "picks_response_metadata": {"provider_calls_attempted": 0},
            "picks_raw_model_response": None,
            "picks_cost": 0,
            "picks_input_tokens": 0,
            "picks_output_tokens": 0,
            "cached_response_metadata": {"provider_calls_attempted": 0},
            "cached_cost": 0,
            "free_response_metadata": {"provider_calls_attempted": 1},
            "free_cost": 0,
        },
    )
    with results.database(engine=engine) as db:
        assert db.sql("SELECT COUNT(*) AS n FROM responses").to_list() == [1]
        assert db.sql(
            "SELECT question_name, cache_status, cost_usd FROM inference_calls ORDER BY 1"
        ).to_list() == [("cached", "cached", 0.0), ("free", "fresh", 0.0)]


def test_multi_survey_session_and_file(engine, tmp_path):
    sources = {"pilot": picks(), "main": picks("checkbox"), "repeat": picks()}
    combined = ResultsDatabase(sources, engine=engine)
    query = """
        SELECT i.result_set_id, q.question_type, a.name, t.value, f.value AS wave
        FROM interviews i JOIN agents a USING (agent_id)
        JOIN agent_traits t USING (agent_id)
        JOIN scenario_fields f USING (scenario_id)
        JOIN responses r ON r.interview_id = i._id
        JOIN questions q ON q.question_id = r.question_id AND q.result_set_id = i.result_set_id
        WHERE t.trait='city' AND f.field='wave' ORDER BY i.result_set_id
    """
    expected = [
        ("main", "checkbox", "same", "Lima", "2"),
        ("pilot", "rank", "same", "Lima", "2"),
        ("repeat", "rank", "same", "Lima", "2"),
    ]
    with combined as db:
        schema = db.schema()
        for table in ("result_sets", "agents", "models", "scenarios", "questions"):
            assert schema["tables"][table]["row_count"] == 3
        assert db.sql(query).to_list() == expected
        assert db.sql("SELECT DISTINCT result_set_id FROM selections").to_list() == [
            "main"
        ]
        assert db.sql(schema["examples"]["first_choices"]).to_list() == [
            ("pilot", "picks", "red", 1),
            ("repeat", "picks", "red", 1),
        ]
        for example in schema["examples"].values():
            db.sql(example)

    path = tmp_path / f"both.{engine}"
    counts = combined.to_database(path)
    assert counts["answer__picks"] == 6
    driver = sqlite3 if engine == "sqlite" else pytest.importorskip("duckdb")
    with closing(driver.connect(str(path))) as db:
        assert db.execute(query).fetchall() == expected
        if engine == "sqlite":
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
    with pytest.raises(FileExistsError):
        combined.to_database(path)


def test_execution_metadata_and_missing_answers(engine):
    reply = {
        "usage": {
            "prompt_tokens": 8,
            "completion_tokens": 5,
            "completion_tokens_details": {"reasoning_tokens": 2},
        }
    }
    results = picks(
        prompt={
            "picks_system_prompt": {"text": "system"},
            "picks_user_prompt": Prompt(text="choose"),
        },
        raw_model_response={
            "picks_raw_model_response": reply,
            "picks_cost": 0.25,
            "picks_input_tokens": 10,
            "picks_response_metadata": {
                "provider_calls_attempted": 2,
                "retry_count": 1,
            },
            "cached_cost": 0.0,
            "unknown_cost": 0.5,
            "bad_cost": -1,
            "bad_response_metadata": {
                "task_status": "failed",
                "provider_calls_attempted": 1,
                "failure": {"stage": "model", "code": "TIMEOUT", "message": "slow"},
            },
            "skip_response_metadata": {
                "task_status": "skipped",
                "provider_calls_attempted": 0,
            },
        },
        cache_used_dict={"picks": False, "cached": True},
        generated_tokens={"picks_generated_tokens": "red blue"},
        validated_dict={"picks_validated": False, "picks_answer_source": "model"},
        comments_dict={"picks_comment": "comment"},
    )
    exceptions = InterviewExceptionCollection()
    exceptions["bad"] = [
        InterviewExceptionEntry(exception=ValueError("retry"), invigilator=None)
    ]
    exceptions.fixed.add("bad")
    results.task_history.total_interviews.append(SimpleNamespace(exceptions=exceptions))
    with results.database(engine=engine) as db:
        assert db.sql(
            "SELECT question_name, cache_status, cost_usd FROM inference_calls ORDER BY 1"
        ).to_list() == [
            ("bad", "unknown", None),
            ("cached", "cached", 0.0),
            ("picks", "fresh", 0.25),
            ("unknown", "unknown", 0.5),
        ]
        assert (
            db.sql(
                """SELECT model, question_type, input_tokens, output_tokens,
            thinking_tokens, provider_calls_attempted, retry_count, validated
            FROM inference_calls WHERE question_name='picks'"""
            ).to_list()
            == [("test", "rank", 10, 3, 2, 2, 1, False)]
        )
        assert (
            db.sql(
                """SELECT system_prompt, user_prompt, answer_source, comment, generated_tokens
            FROM prompts JOIN validations USING (interview_id, question_id)
            JOIN raw_responses USING (interview_id, question_id)"""
            ).to_list()
            == [("system", "choose", "model", "comment", "red blue")]
        )
        assert (
            json.loads(
                db.sql(
                    "SELECT raw_response_json FROM raw_responses WHERE raw_response_json IS NOT NULL"
                ).to_list()[0]
            )
            == reply
        )
        assert (
            db.sql(
                """SELECT source, interview_id, question_name, code, message, fixed
            FROM exceptions ORDER BY source"""
            ).to_list()
            == [
                ("response_metadata", 1, "bad", "TIMEOUT", "slow", None),
                ("task_history", None, "bad", "ValueError", "retry", True),
            ]
        )
        assert db.sql("SELECT COUNT(*) AS n FROM responses").to_list() == [1]
    with results.database(engine=engine, columns=["answer.picks"]) as db:
        tables = db.schema()["tables"]
        for table in (
            "agents",
            "models",
            "scenarios",
            "prompts",
            "validations",
            "exceptions",
            "raw_responses",
            "inference_usage",
        ):
            assert tables[table]["row_count"] == 0
        assert db.sql("SELECT question_name FROM questions").to_list() == ["picks"]


def test_question_specific_model_and_provider_error(engine):
    from edsl.questions.question_thinking import thinking_question

    results = picks(
        raw_model_response={
            "picks_raw_model_response": {
                "error": {"code": 429, "message": "rate limited"}
            }
        }
    )
    override = Model("test", canned_response="override")
    results.survey = Survey(
        [thinking_question(results.survey.questions[0], model=override)]
    )
    with results.database(engine=engine) as db:
        assert (
            db.sql(
                """
            SELECT p.value, e.code, e.message
            FROM inference_calls c
            JOIN model_parameters p ON p.model_id=c.model_id
            JOIN exceptions e ON e.question_id=c.question_id AND e.interview_id=c.interview_id
            JOIN interviews i ON i._id=c.interview_id
            WHERE p.parameter='canned_response' AND c.model_id <> i.model_id
        """
            ).to_list()
            == [("override", "429", "rate limited")]
        )
