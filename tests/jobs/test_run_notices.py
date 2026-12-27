"""A run says which answers failed, and gives the link to watch it."""

import asyncio

import pytest

from edsl.jobs.run_notices import (
    failed_answers_message,
    notify_failed_answers,
    silence_failed_answers,
)
from edsl.runner.executor import ExecutionWorker
from edsl.tasks import TaskHistory


class Rows(list):
    """Enough of Results for the notice, with the real answer_health."""

    completed = True
    job_uuid = "job-1"
    survey = None

    def answer_health(self):
        from edsl.results.answer_health import answer_health

        return answer_health(self)


def row(model, failure=None, answer=None, validated=None):
    metadata = {"failure": failure} if failure else {}
    return {
        "answer": {"q1": answer},
        "model": {"model": model},
        "raw_model_response": {"q1_response_metadata": metadata},
        "validated_dict": {"q1_validated": validated},
        "comments_dict": {},
    }


TIMEOUT = {"code": "TIMEOUT", "message": "Request timed out."}


def test_groups_failures_by_model_and_reason():
    rows = Rows(
        [row("a", TIMEOUT), row("a", TIMEOUT), row("b", TIMEOUT), row("b", answer="x")]
    )
    message = failed_answers_message(rows, "job-1")
    assert "3 of 4 answers failed, in 3 of 4 interviews" in message
    assert "a: 2 failed. Request timed out." in message
    assert "b: 1 failed. Request timed out." in message
    assert "ep jobs errors job-1" in message


def test_names_the_cause_when_the_server_sends_it():
    failure = {**TIMEOUT, "caused_by": ["httpx.ConnectTimeout"]}
    message = failed_answers_message(Rows([row("a", failure)]))
    assert "Request timed out. (caused by httpx.ConnectTimeout)" in message
    assert "ep jobs errors" not in message


def test_quiet_when_nothing_failed(capsys):
    notify_failed_answers(Rows([row("a", answer="x")]))
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("comment", ["Question skipped.", "Task was skipped."])
def test_skipped_questions_are_not_failures(comment):
    skipped = row("a", validated=False)
    skipped["comments_dict"] = {"q1_comment": comment}
    assert failed_answers_message(Rows([skipped])) is None


def test_piped_cli_output_still_warns(tmp_path):
    from click.testing import CliRunner

    from edsl.__main__ import app

    path = tmp_path / "job.ep"
    _failing_job().save(str(path))
    result = CliRunner().invoke(app, ["run", str(path), "--local", "--output", "-"])
    assert "1 of 1 answers failed" in result.stderr
    assert "WARNING" not in result.stdout


def test_quiet_for_background_runs_and_when_silenced(capsys):
    rows = Rows([row("a", TIMEOUT)])
    with silence_failed_answers():
        notify_failed_answers(rows)
    rows.completed = False
    notify_failed_answers(rows)
    assert capsys.readouterr().err == ""


def _failing_job():
    from edsl import Model, QuestionFreeText

    question = QuestionFreeText(question_name="q1", question_text="Hi?")
    return question.by(Model("test", throw_exception=True, exception_probability=1.0))


@pytest.mark.parametrize("print_exceptions", [True, False])
def test_run_reports_failures_even_when_quiet(capsys, print_exceptions):
    _failing_job().run(
        disable_remote_inference=True,
        verbose=False,
        progress_bar=False,
        print_exceptions=print_exceptions,
    )
    shown = "1 of 1 answers failed" in capsys.readouterr().err
    assert shown is print_exceptions


@pytest.mark.parametrize("verbose", [True, False])
def test_quiet_remote_runs_print_the_progress_link(monkeypatch, capsys, verbose):
    from edsl import Model, QuestionFreeText
    from edsl.coop import Coop
    from edsl.jobs.remote_inference import JobsRemoteInferenceHandler

    monkeypatch.setattr(
        Coop, "remote_inference_create", lambda self, *a, **k: {"uuid": "job-1"}
    )
    job = QuestionFreeText(question_name="q1", question_text="Hi?").by(Model("test"))
    JobsRemoteInferenceHandler(
        job, verbose=verbose, api_key="k"
    ).create_remote_inference_job()
    printed = "Job progress: " in capsys.readouterr().err
    assert printed is not verbose


@pytest.mark.parametrize(
    "error",
    [
        Exception("Request timed out."),  # openai.APITimeoutError's message
        asyncio.TimeoutError(),
        Exception("Model call timeout"),
    ],
)
def test_timeouts_are_recognized(error):
    worker = ExecutionWorker.__new__(ExecutionWorker)
    assert worker._classify_error(error) == "network_timeout"


def test_task_history_can_be_printed():
    assert str(TaskHistory()) == repr(TaskHistory())
