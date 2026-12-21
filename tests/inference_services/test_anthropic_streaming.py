import asyncio
import copy
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

Message = pytest.importorskip("anthropic.types").Message

from edsl import Jobs, QuestionFreeText
from edsl.caching import Cache
from edsl.inference_services.services.anthropic_service import AnthropicService
from edsl.language_models import LanguageModel
from edsl.language_models.exceptions import LanguageModelValueError


@pytest.fixture
def sdk(monkeypatch):
    message = Message(
        id="msg_complete",
        type="message",
        role="assistant",
        model="claude-opus-4-6",
        content=[
            {"type": "thinking", "thinking": "Reasoning", "signature": "signature"},
            {"type": "text", "text": "The answer"},
        ],
        stop_reason="end_turn",
        stop_sequence=None,
        usage={"input_tokens": 10, "output_tokens": 60000},
    )
    stream = MagicMock()
    stream.__aenter__ = AsyncMock(return_value=stream)
    stream.__aexit__ = AsyncMock(return_value=False)
    stream.get_final_message = AsyncMock(return_value=message)
    stream.__aiter__.return_value = [SimpleNamespace(type="message_stop")]
    client = MagicMock()
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)
    client.messages.stream.return_value = stream
    client.messages.create.side_effect = AssertionError("must stream")
    factory = MagicMock(return_value=client)
    monkeypatch.setattr(
        "edsl.inference_services.services.anthropic_service.load_sdk",
        lambda module, service: SimpleNamespace(AsyncAnthropic=factory),
    )
    monkeypatch.setattr("edsl.coop.Coop.report_error", AsyncMock())
    return SimpleNamespace(
        factory=factory, client=client, stream=stream, message=message
    )


def make_model(**kwargs):
    return AnthropicService.create_model("claude-opus-4-6")(
        skip_api_key_check=True, **kwargs
    )


@pytest.mark.parametrize("max_tokens", [1000, 64000])
def test_streams_complete_message_without_changing_reasoning(sdk, max_tokens):
    model = make_model(
        max_tokens=max_tokens,
        thinking={"type": "adaptive"},
        output_config={"effort": "max"},
        api_timeout=1800,
    )
    before = copy.deepcopy(model.parameters)
    result = asyncio.run(model.async_execute_model_call("hello", "system"))
    assert result == sdk.message.model_dump(mode="json")
    json.dumps(result)
    kwargs = sdk.client.messages.stream.call_args.kwargs
    assert kwargs["max_tokens"] == max_tokens
    assert kwargs["thinking"] == {"type": "adaptive"}
    assert kwargs["output_config"] == {"effort": "max"}
    assert kwargs["system"] == "system"
    assert "api_timeout" not in kwargs
    assert sdk.factory.call_args.kwargs["timeout"] == 1800
    assert model.parameters == before
    sdk.stream.get_final_message.assert_awaited_once()
    sdk.stream.__aexit__.assert_awaited_once()
    sdk.client.__aexit__.assert_awaited_once()
    sdk.client.messages.create.assert_not_called()


def test_explicit_manual_thinking_is_not_silently_reduced(sdk):
    model = AnthropicService.create_model("claude-3-7-sonnet-20250219")(
        max_tokens=5000,
        thinking={"type": "enabled", "budget_tokens": 10000},
        skip_api_key_check=True,
    )
    asyncio.run(model.async_execute_model_call("hello"))
    assert sdk.client.messages.stream.call_args.kwargs["thinking"] == model.thinking
    assert model.thinking["budget_tokens"] == 10000


def test_default_manual_budget_survives_serialization():
    model = AnthropicService.create_model("claude-3-7-sonnet-20250219")(
        max_tokens=5000, skip_api_key_check=True
    )
    restored = LanguageModel.from_dict(json.loads(json.dumps(model.to_dict())))
    assert (
        restored.thinking
        == model.thinking
        == {"type": "enabled", "budget_tokens": 4999}
    )


@pytest.mark.parametrize(
    "max_tokens,expected",
    [
        (5000, {"type": "enabled", "budget_tokens": 4999}),
        (1024, None),
    ],
)
def test_older_saved_manual_budgets_keep_historical_behavior(sdk, max_tokens, expected):
    original = {
        "model": "claude-3-7-sonnet-20250219",
        "inference_service": "anthropic",
        "parameters": {
            "max_tokens": max_tokens,
            "thinking": {"type": "enabled", "budget_tokens": 10000},
        },
    }
    model = LanguageModel.from_dict(original)
    model._api_token = "test-key"
    asyncio.run(model.async_execute_model_call("hello"))
    assert sdk.client.messages.stream.call_args.kwargs.get("thinking") == expected
    assert original["parameters"]["thinking"]["budget_tokens"] == 10000
    restored = LanguageModel.from_dict(model.to_dict())
    assert restored.thinking == expected


@pytest.mark.parametrize("nested_parameters", [False, True])
def test_new_explicit_manual_budget_stays_exact_after_round_trip(
    sdk, nested_parameters
):
    kwargs = {
        "max_tokens": 5000,
        "thinking": {"type": "enabled", "budget_tokens": 10000},
    }
    if nested_parameters:
        kwargs = {"parameters": kwargs}
    model = AnthropicService.create_model("claude-3-7-sonnet-20250219")(
        skip_api_key_check=True, **kwargs
    )
    serialized = json.loads(json.dumps(model.to_dict()))
    assert serialized["thinking_budget_policy"] == "exact"
    restored = LanguageModel.from_dict(serialized)
    restored._api_token = "test-key"
    asyncio.run(restored.async_execute_model_call("hello"))
    assert (
        sdk.client.messages.stream.call_args.kwargs["thinking"]["budget_tokens"]
        == 10000
    )
    assert "thinking_budget_policy" not in sdk.client.messages.stream.call_args.kwargs


def test_deadline_only_changes_reuse_cache_including_runner_keys(sdk, monkeypatch):
    from edsl.runner.render import RenderService
    from edsl.runner.storage import InMemoryStorage

    def fake_cost(_):
        return SimpleNamespace(
            input_tokens=10,
            output_tokens=60000,
            input_price_per_million_tokens=0,
            output_price_per_million_tokens=0,
            total_cost=0,
            thinking_tokens=None,
        )

    cache = Cache()
    renderer = RenderService(InMemoryStorage())
    keys = []
    for index, kwargs in enumerate([{}, {"api_timeout": 60}, {"api_timeout": 1800}]):
        model = make_model(max_tokens=64000, **kwargs)
        monkeypatch.setattr(model, "cost", fake_cost)
        result = asyncio.run(
            model._async_get_intended_model_call_outcome("hi", "", cache)
        )
        assert result.cache_used is (index > 0)
        keys.append(result.cache_key)
        assert (
            renderer._compute_cache_key(model.to_dict(), "", "hi", 0)
            == result.cache_key
        )
        if kwargs:
            assert model.to_dict()["parameters"]["api_timeout"] == kwargs["api_timeout"]
    assert len(set(keys)) == 1
    assert "api_timeout" not in next(iter(cache.values())).parameters
    sdk.client.messages.stream.assert_called_once()


@pytest.mark.parametrize("failure_point", ["open", "consume"])
def test_stream_error_propagates_and_is_not_cached(sdk, failure_point):
    model = make_model()
    cache = Cache()
    error = RuntimeError("interrupted stream")
    target = (
        sdk.stream.__aenter__
        if failure_point == "open"
        else sdk.stream.get_final_message
    )
    target.side_effect = error
    with pytest.raises(RuntimeError, match="interrupted stream"):
        asyncio.run(model._async_get_intended_model_call_outcome("hi", "", cache))
    assert len(cache) == 0
    sdk.client.__aexit__.assert_awaited_once()
    if failure_point == "consume":
        sdk.stream.__aexit__.assert_awaited_once()
    sdk.client.messages.stream.assert_called_once()


def test_outer_timeout_cancels_stream_and_cleans_up(sdk, monkeypatch):
    model = make_model(api_timeout=1800)
    cache = Cache()
    real_wait_for = asyncio.wait_for
    deadlines = []

    async def shortened_wait_for(awaitable, timeout):
        deadlines.append(timeout)
        # Exercise the actual asyncio deadline/cancellation mechanism without
        # making the test wait for a long reasoning call.
        return await real_wait_for(awaitable, timeout=0.01)

    async def blocked():
        await asyncio.Event().wait()

    sdk.stream.get_final_message.side_effect = blocked
    monkeypatch.setattr(asyncio, "wait_for", shortened_wait_for)
    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(model._async_get_intended_model_call_outcome("hi", "", cache))
    assert deadlines == [1800]
    assert len(cache) == 0
    assert sdk.stream.__aexit__.call_args.args[0] is asyncio.CancelledError
    assert sdk.client.__aexit__.call_args.args[0] is asyncio.CancelledError
    sdk.stream.__aexit__.assert_awaited_once()
    sdk.client.__aexit__.assert_awaited_once()


def test_explicit_cancellation_never_returns_partial_success(sdk):
    cache = Cache()

    async def exercise():
        started = asyncio.Event()

        async def blocked():
            started.set()
            await asyncio.Event().wait()

        sdk.stream.get_final_message.side_effect = blocked
        task = asyncio.create_task(
            make_model()._async_get_intended_model_call_outcome("hi", "", cache)
        )
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(exercise())
    assert len(cache) == 0
    sdk.stream.__aexit__.assert_awaited_once()
    sdk.client.__aexit__.assert_awaited_once()


def test_job_serialization_preserves_allowance_and_execution_deadline(sdk, monkeypatch):
    model = make_model(
        max_tokens=64000,
        api_timeout=1800,
        thinking={"type": "adaptive"},
        output_config={"effort": "max"},
    )
    job = QuestionFreeText(question_name="q", question_text="Hello").by(model)
    # Remote workers reconstruct the submitted Jobs dictionary by this path.
    restored = Jobs.from_dict(json.loads(json.dumps(job.to_dict())))
    restored_model = restored.models[0]
    restored_model._api_token = "test-key"
    assert restored_model.parameters == model.parameters
    assert restored_model._compute_timeout() == 1800
    monkeypatch.setattr(
        restored_model,
        "cost",
        lambda _: SimpleNamespace(
            input_tokens=10,
            output_tokens=60000,
            input_price_per_million_tokens=0,
            output_price_per_million_tokens=0,
            total_cost=0,
            thinking_tokens=None,
        ),
    )
    cache = Cache()
    result = asyncio.run(
        restored_model._async_get_intended_model_call_outcome("hi", "", cache)
    )
    assert result.response == sdk.message.model_dump(mode="json")
    assert len(cache) == 1
    request = sdk.client.messages.stream.call_args.kwargs
    assert request["max_tokens"] == 64000
    assert request["output_config"] == {"effort": "max"}
    assert sdk.factory.call_args.kwargs["timeout"] == 1800


@pytest.mark.parametrize(
    "value", [0, -1, True, None, "1800", float("inf"), float("nan")]
)
@pytest.mark.parametrize("serialized", [False, True])
def test_invalid_deadlines_rejected(value, serialized):
    kwargs = {"api_timeout": value}
    if serialized:
        kwargs = {"parameters": kwargs}
    with pytest.raises(LanguageModelValueError, match="positive, finite"):
        make_model(**kwargs)


def test_explicit_deadline_includes_files_and_default_keeps_existing_policy(
    monkeypatch,
):
    from edsl.config import CONFIG

    monkeypatch.setattr(CONFIG, "EDSL_API_TIMEOUT", "60")
    files = [SimpleNamespace(content="x" * 1024 * 1024)]
    default = make_model()
    assert default._compute_timeout() == 60
    assert default._compute_timeout(files) == 70
    assert "api_timeout" not in default.to_dict()["parameters"]
    explicit = make_model(api_timeout=1800)
    assert explicit._compute_timeout(files) == 1800
    assert explicit.duplicate()._compute_timeout() == 1800


@pytest.mark.parametrize("complete", [True, False])
def test_real_sdk_stream_requires_message_stop(monkeypatch, complete):
    """An orderly HTTP EOF can still contain an incomplete Anthropic message."""
    import httpx
    from anthropic import AsyncAnthropic
    from edsl.language_models.exceptions import LanguageModelBadResponseError

    events = [
        {
            "type": "message_start",
            "message": {
                "id": "msg_sse",
                "type": "message",
                "role": "assistant",
                "model": "claude-opus-4-6",
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {"input_tokens": 10, "output_tokens": 0},
            },
        },
        {
            "type": "content_block_start",
            "index": 0,
            "content_block": {"type": "text", "text": ""},
        },
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": "Complete text"},
        },
        {"type": "content_block_stop", "index": 0},
        {
            "type": "message_delta",
            "delta": {
                "stop_reason": "end_turn",
                "stop_sequence": None,
            },
            "usage": {"output_tokens": 2},
        },
    ]
    if complete:
        events.append({"type": "message_stop"})
    wire = "".join(
        f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events
    ).encode()
    responses = []

    def handler(request):
        assert json.loads(request.content)["stream"] is True
        assert json.loads(request.content)["max_tokens"] == 64000
        response = httpx.Response(
            200, headers={"content-type": "text/event-stream"}, content=wire
        )
        responses.append(response)
        return response

    clients = []

    def factory(**kwargs):
        kwargs["api_key"] = "test-key"
        client = AsyncAnthropic(
            **kwargs,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        clients.append(client)
        return client

    monkeypatch.setattr(
        "edsl.inference_services.services.anthropic_service.load_sdk",
        lambda module, service: SimpleNamespace(AsyncAnthropic=factory),
    )
    monkeypatch.setattr("edsl.coop.Coop.report_error", AsyncMock())
    model = make_model(max_tokens=64000)
    if complete:
        result = asyncio.run(model.async_execute_model_call("hi"))
        assert result["content"][0]["text"] == "Complete text"
        assert result["stop_reason"] == "end_turn"
        assert result["usage"]["output_tokens"] == 2
    else:
        cache = Cache()
        with pytest.raises(LanguageModelBadResponseError, match="before message_stop"):
            asyncio.run(model._async_get_intended_model_call_outcome("hi", "", cache))
        assert len(cache) == 0
    assert len(responses) == 1  # No adapter retry after partial consumption.
    assert responses[0].is_closed
    assert clients[0].is_closed()
