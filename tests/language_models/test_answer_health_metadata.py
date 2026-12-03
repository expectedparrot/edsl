import copy

import pytest

from edsl.language_models.response_metadata import response_metadata


@pytest.mark.parametrize(
    "raw,finish,present,thinking,blocked",
    [
        (
            {"choices": [{"finish_reason": "stop", "message": {"content": "ok"}}]},
            "stop",
            True,
            False,
            False,
        ),
        (
            {
                "choices": [
                    {"finish_reason": "length", "message": {"content": "partial"}}
                ]
            },
            "length",
            True,
            False,
            False,
        ),
        (
            {"choices": [{"finish_reason": "stop", "message": {"content": "  "}}]},
            "stop",
            False,
            False,
            False,
        ),
        (
            {
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": None, "reasoning_content": "reasoning"},
                    }
                ]
            },
            "stop",
            False,
            True,
            False,
        ),
        (
            {
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": None, "refusal": "refused"},
                    }
                ]
            },
            "content_filter",
            False,
            False,
            True,
        ),
        (
            {
                "choices": [
                    {
                        "finish_reason": "tool_calls",
                        "message": {"content": None, "tool_calls": [{}]},
                    }
                ]
            },
            "tool_call",
            False,
            False,
            False,
        ),
        (
            {
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "content": [{"type": "output_text", "text": "ok"}],
                    }
                ],
            },
            "stop",
            True,
            False,
            False,
        ),
        (
            {
                "status": "completed",
                "output": [
                    {"type": "function_call", "name": "search", "arguments": "{}"}
                ],
            },
            "tool_call",
            False,
            False,
            False,
        ),
        (
            {
                "status": "incomplete",
                "incomplete_details": {"reason": "max_output_tokens"},
                "output": [{"type": "reasoning", "summary": []}],
            },
            "length",
            False,
            True,
            False,
        ),
        (
            {
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "content": [{"type": "refusal", "refusal": "no"}],
                    }
                ],
            },
            "content_filter",
            False,
            False,
            True,
        ),
        (
            {
                "status": "incomplete",
                "incomplete_details": {"reason": "other"},
                "output": [],
            },
            "incomplete",
            False,
            False,
            False,
        ),
        (
            {"stop_reason": "end_turn", "content": [{"type": "text", "text": "ok"}]},
            "stop",
            True,
            False,
            False,
        ),
        (
            {
                "stop_reason": "end_turn",
                "content": [
                    {"type": "thinking", "thinking": "work", "signature": "sig"}
                ],
            },
            "stop",
            False,
            True,
            False,
        ),
        (
            {
                "stop_reason": "max_tokens",
                "content": [{"type": "redacted_thinking", "data": "hidden"}],
            },
            "length",
            False,
            True,
            False,
        ),
        (
            {"stop_reason": "refusal", "content": []},
            "content_filter",
            False,
            False,
            True,
        ),
        (
            {
                "candidates": [
                    {
                        "finishReason": "MAX_TOKENS",
                        "content": {"parts": [{"text": "partial"}]},
                    }
                ]
            },
            "length",
            True,
            False,
            False,
        ),
        (
            {
                "candidates": [
                    {
                        "finish_reason": "STOP",
                        "content": {"parts": [{"thought": True, "text": "work"}]},
                    }
                ]
            },
            "stop",
            False,
            True,
            False,
        ),
        (
            {"candidates": [{"finishReason": "SAFETY", "content": {"parts": []}}]},
            "content_filter",
            False,
            False,
            True,
        ),
        (
            {"promptFeedback": {"blockReason": "PROHIBITED_CONTENT"}, "candidates": []},
            "content_filter",
            False,
            False,
            True,
        ),
        (
            {
                "stopReason": "end_turn",
                "output": {
                    "message": {"content": [{"reasoningContent": {"text": "work"}}]}
                },
            },
            "stop",
            False,
            True,
            False,
        ),
    ],
)
def test_provider_termination_normalization(raw, finish, present, thinking, blocked):
    before = copy.deepcopy(raw)
    metadata = response_metadata(raw)
    assert metadata["normalized_finish_reason"] == finish
    assert metadata["visible_answer_present"] is present
    assert metadata["reasoning_only"] is thinking
    assert metadata["refusal_or_block"] is blocked
    assert metadata["truncated"] is (finish == "length")
    assert metadata["provider_finish_reason"] == metadata["finish_reason"]
    assert raw == before


def test_missing_usage_is_not_an_estimated_token_count():
    metadata = response_metadata({"content": [{"type": "text", "text": "some text"}]})
    assert metadata["completion_tokens"] is None
    assert metadata["normalized_finish_reason"] == "unknown"
    assert metadata["visible_answer_present"] is True


def test_reasoning_usage_can_identify_hidden_reasoning_only():
    raw = {
        "choices": [{"finish_reason": "length", "message": {"content": None}}],
        "usage": {
            "completion_tokens": 100,
            "completion_tokens_details": {"reasoning_tokens": 100},
        },
    }
    assert response_metadata(raw)["reasoning_only"] is True


def test_provider_error_without_content_is_not_an_empty_success():
    metadata = response_metadata(
        {"status": "failed", "error": {"code": "server_error"}}
    )
    assert metadata["provider_error"] is True
    assert metadata["normalized_finish_reason"] == "error"
    assert metadata["visible_answer_present"] is None


@pytest.mark.parametrize(
    "raw",
    [
        None,
        {},
        "invalid",
        {"choices": [None]},
        {
            "usage": "invalid",
            "candidates": [None],
            "output": {"message": []},
        },
    ],
)
def test_diagnostics_tolerate_missing_or_malformed_evidence(raw):
    response_metadata(raw)
