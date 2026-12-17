import copy
import json

import pytest

from edsl import Agent, Model, QuestionFreeText, Results, Scenario, Survey
from edsl.results.result import Result


def response(text="ok", reason="stop"):
    return {
        "choices": [{"finish_reason": reason, "message": {"content": text}}],
        "usage": {"prompt_tokens": 4, "completion_tokens": 10},
    }


def make_results(answer, raw=None, metadata=None, validated=None):
    row = Result(
        agent=Agent(),
        scenario=Scenario(),
        model=Model("test"),
        iteration=0,
        answer=answer,
        raw_model_response={
            "q_raw_model_response": raw,
            "q_response_metadata": metadata or {},
        },
        validated_dict={} if validated is None else {"q_validated": validated},
    )
    return Results(
        survey=Survey([QuestionFreeText(question_name="q", question_text="Hi")]),
        data=[row],
    )


@pytest.mark.parametrize("answer", ["answer", 0, False, [], {}])
def test_nonempty_and_structured_answers_are_not_treated_as_missing(answer):
    row = make_results({"q": answer}).answer_health()[0]
    assert row["answer_present"] is True
    assert row["empty_answer"] is False
    assert row["status"] == "answered"
    assert row["finish_reason"] == "unknown"
    assert row["generated_token_count"] is None
    assert row["possibly_truncated"] is None


@pytest.mark.parametrize("answer", ["", " \n\t"])
def test_successful_empty_response_is_visible_even_if_schema_validated(answer):
    results = make_results({"q": answer}, response(answer), validated=True)
    row = results.answer_health()[0]
    assert row["status"] == "empty"
    assert row["answer_present"] is False
    assert row["empty_answer"] is True
    assert row["validated"] is True
    assert results.completion_summary()["empty_answers"] == 1


@pytest.mark.parametrize(
    "raw,metadata,validated,status",
    [
        (response("partial", "length"), {}, True, "truncated"),
        (
            {
                "stop_reason": "end_turn",
                "content": [{"type": "thinking", "thinking": "work"}],
            },
            {},
            True,
            "reasoning_only",
        ),
        ({"candidates": [{"finishReason": "SAFETY"}]}, {}, True, "blocked"),
        (
            None,
            {"failure": {"stage": "provider", "code": "NETWORK_TIMEOUT"}},
            False,
            "failed",
        ),
        (response("bad number"), {}, False, "failed"),
        ({"status": "failed", "error": {"code": "server_error"}}, {}, None, "failed"),
        (
            None,
            {"task_status": "skipped", "provider_calls_attempted": 0},
            None,
            "skipped",
        ),
        ({"status": "incomplete", "output": []}, {}, None, "incomplete"),
        ({"stop_reason": "tool_use", "content": []}, {}, None, "tool_call"),
    ],
)
def test_health_distinguishes_termination_and_runtime_outcomes(
    raw, metadata, validated, status
):
    row = make_results({"q": ""}, raw, metadata, validated).answer_health()[0]
    assert row["status"] == status
    assert row["exception_or_refusal"] is (status in {"failed", "blocked"})


def test_missing_answer_is_not_a_known_empty_string():
    row = make_results({}).answer_health()[0]
    assert row["status"] == "missing"
    assert row["empty_answer"] is False
    assert row["answer_present"] is False
    assert row["provider_calls_attempted"] is None


def test_summary_counts_overlapping_health_dimensions():
    thinking = make_results(
        {"q": ""},
        {
            "stop_reason": "max_tokens",
            "content": [{"type": "thinking", "thinking": "work"}],
        },
    )
    blocked = make_results({"q": ""}, {"candidates": [{"finishReason": "SAFETY"}]})
    results = Results(survey=thinking.survey, data=[thinking[0], blocked[0]])
    summary = results.completion_summary()
    assert summary["empty_answers"] == 2
    assert summary["reasoning_only_responses"] == 1
    assert summary["truncated_responses"] == 1
    assert summary["blocked_responses"] == 1
    assert [row["status"] for row in results.answer_health()] == [
        "truncated",
        "blocked",
    ]


def test_old_artifacts_gain_health_without_changing_saved_data(tmp_path):
    # No new response-metadata fields were saved in this older result.
    results = make_results({"q": "partial"}, response("partial", "length"))
    before = copy.deepcopy(results.to_dict())
    expected = results.answer_health().to_dict()
    assert results.to_dict() == before
    json_restored = Results.from_dict(json.loads(json.dumps(before)))
    assert json_restored.answer_health().to_dict() == expected
    package = tmp_path / "old-results.ep"
    results.git.save(package)
    assert (
        Results.git.load(package, sync_coop=False).answer_health().to_dict() == expected
    )
    jsonl_restored = Results.from_jsonl(list(results.to_jsonl_rows()))
    assert jsonl_restored.answer_health().to_dict() == expected


def test_report_retains_provider_evidence_and_row_identity():
    first = make_results({"q": "ok"}, response())
    second = make_results({"q": "partial"}, response("partial", "length"))
    combined = Results(survey=first.survey, data=[first[0], second[0]])
    report = combined.answer_health()
    assert [row["result_index"] for row in report] == [0, 1]
    assert [row["question_name"] for row in report] == ["q", "q"]
    assert [row["status"] for row in report] == ["answered", "truncated"]
    assert report[1]["finish_reason"] == "length"
    assert report[1]["provider_finish_reason"] == "length"
    assert report[1]["generated_token_count"] == 10
    assert report[1]["possibly_truncated"] is True


def test_cached_runner_results_preserve_health_and_skip_second_call(monkeypatch):
    from edsl.caching import Cache
    from edsl.runner.runner import Runner
    from edsl.runner.service import JobService

    model = Model("test")
    calls = []

    async def execute(**kwargs):
        calls.append(kwargs)
        return response("", "stop")

    monkeypatch.setattr(model, "async_execute_model_call", execute)
    monkeypatch.setattr(JobService, "get_model_for_task", lambda *args: model)
    job = QuestionFreeText(question_name="q", question_text="Hi").by(model)
    cache = Cache()
    first = Runner().submit(job, cache=cache).results()
    second = Runner().submit(job, cache=cache).results()
    assert len(calls) == 1
    assert (
        first.answer_health()[0]["status"]
        == second.answer_health()[0]["status"]
        == "empty"
    )
    assert first.answer_health()[0]["provider_calls_attempted"] == 1
    assert second.answer_health()[0]["provider_calls_attempted"] == 0
    metadata = second[0]["raw_model_response"]["q_response_metadata"]
    assert metadata["normalized_finish_reason"] == "stop"
