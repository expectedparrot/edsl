import asyncio
from types import SimpleNamespace

from edsl.inference_services.services.anthropic_service import AnthropicService


def test_requires_temperature_one_for_models_after_opus_46():
    assert AnthropicService._requires_temperature_one("claude-sonnet-4-6-20260217")
    assert AnthropicService._requires_temperature_one("claude-opus-4-7-20260416")
    assert AnthropicService._requires_temperature_one("claude-opus-4-7")
    assert AnthropicService._requires_temperature_one("claude-sonnet-4-6")
    assert not AnthropicService._requires_temperature_one("claude-opus-4-6")
    assert not AnthropicService._requires_temperature_one("claude-opus-4-6-20260205")
    # Opus-4-6 is exempt even when the date suffix is after the cutoff
    assert not AnthropicService._requires_temperature_one("claude-opus-4-6-20260206")
    assert not AnthropicService._requires_temperature_one("claude-opus-4-5-20251124")
    assert not AnthropicService._requires_temperature_one("claude-3-5-sonnet-20241022")


def test_anthropic_request_uses_temperature_one_for_affected_models(monkeypatch):
    captured_kwargs = {}

    class DummyResponse:
        def model_dump(self, mode=None):
            return {"content": [{"type": "text", "text": "ok"}]}

    class DummyMessages:
        def stream(self, **kwargs):
            captured_kwargs.update(kwargs)
            return self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def __aiter__(self):
            yield SimpleNamespace(type="message_stop")

        async def get_final_message(self):
            return DummyResponse()

    class DummyAnthropicClient:
        def __init__(self, api_key, timeout):
            self.messages = DummyMessages()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

    monkeypatch.setattr(
        "edsl.inference_services.services.anthropic_service.load_sdk",
        lambda module, service: SimpleNamespace(AsyncAnthropic=DummyAnthropicClient),
    )

    model_class = AnthropicService.create_model("claude-sonnet-4-6-20260217")
    model = model_class(temperature=0.2, skip_api_key_check=True)

    asyncio.run(model.async_execute_model_call("hello"))

    assert captured_kwargs["temperature"] == 1.0
    assert model.temperature == 0.2
    assert model.parameters["temperature"] == 0.2


def test_temperature_unsupported_for_fable_and_47_plus():
    for name in [
        "claude-fable-5",
        "claude-mythos-5",
        "claude-mythos-preview",
        "claude-opus-4-7",
        "claude-opus-4-8",
        "claude-sonnet-5",
    ]:
        assert AnthropicService._temperature_unsupported(name), name
    for name in [
        "claude-opus-4-6",
        "claude-sonnet-4-6",
        "claude-opus-4-5-20251124",
        "claude-haiku-4-5",
    ]:
        assert not AnthropicService._temperature_unsupported(name), name


def test_manual_thinking_uses_valid_temperature_and_fits_output_limit(monkeypatch):
    captured_kwargs = {}

    class DummyResponse:
        def model_dump(self, mode=None):
            return {"content": [{"type": "text", "text": "ok"}]}

    class DummyMessages:
        def stream(self, **kwargs):
            captured_kwargs.update(kwargs)
            return self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def __aiter__(self):
            yield SimpleNamespace(type="message_stop")

        async def get_final_message(self):
            return DummyResponse()

    class DummyAnthropicClient:
        def __init__(self, api_key, timeout):
            self.messages = DummyMessages()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

    monkeypatch.setattr(
        "edsl.inference_services.services.anthropic_service.load_sdk",
        lambda module, service: SimpleNamespace(AsyncAnthropic=DummyAnthropicClient),
    )
    model_class = AnthropicService.create_model("claude-3-7-sonnet-20250219")
    model = model_class(max_tokens=5000, skip_api_key_check=True)
    asyncio.run(model.async_execute_model_call("hello"))

    assert captured_kwargs["temperature"] == 1.0
    assert captured_kwargs["thinking"] == {
        "type": "enabled",
        "budget_tokens": 4999,
    }


def test_manual_thinking_is_disabled_when_output_limit_is_too_small(monkeypatch):
    captured_kwargs = {}

    class DummyResponse:
        def model_dump(self, mode=None):
            return {"content": [{"type": "text", "text": "ok"}]}

    class DummyMessages:
        def stream(self, **kwargs):
            captured_kwargs.update(kwargs)
            return self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def __aiter__(self):
            yield SimpleNamespace(type="message_stop")

        async def get_final_message(self):
            return DummyResponse()

    class DummyAnthropicClient:
        def __init__(self, api_key, timeout):
            self.messages = DummyMessages()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

    monkeypatch.setattr(
        "edsl.inference_services.services.anthropic_service.load_sdk",
        lambda module, service: SimpleNamespace(AsyncAnthropic=DummyAnthropicClient),
    )
    model_class = AnthropicService.create_model("claude-3-7-sonnet-20250219")
    model = model_class(max_tokens=1024, skip_api_key_check=True)
    asyncio.run(model.async_execute_model_call("hello"))

    assert "thinking" not in captured_kwargs
    assert captured_kwargs["max_tokens"] == 1024


def test_anthropic_request_omits_temperature_for_fable(monkeypatch):
    captured_kwargs = {}

    class DummyResponse:
        def model_dump(self, mode=None):
            return {"content": [{"type": "text", "text": "ok"}]}

    class DummyMessages:
        def stream(self, **kwargs):
            captured_kwargs.update(kwargs)
            return self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def __aiter__(self):
            yield SimpleNamespace(type="message_stop")

        async def get_final_message(self):
            return DummyResponse()

    class DummyAnthropicClient:
        def __init__(self, api_key, timeout):
            self.messages = DummyMessages()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

    monkeypatch.setattr(
        "edsl.inference_services.services.anthropic_service.load_sdk",
        lambda module, service: SimpleNamespace(AsyncAnthropic=DummyAnthropicClient),
    )

    model_class = AnthropicService.create_model("claude-fable-5")
    model = model_class(temperature=0.2, skip_api_key_check=True)

    asyncio.run(model.async_execute_model_call("hello"))

    # Fable 5 rejects `temperature`; it must be omitted entirely, not set to a value.
    assert "temperature" not in captured_kwargs
    assert model.parameters["temperature"] == 0.2  # local parameter is untouched


def test_anthropic_request_preserves_temperature_for_legacy_models(monkeypatch):
    captured_kwargs = {}

    class DummyResponse:
        def model_dump(self, mode=None):
            return {"content": [{"type": "text", "text": "ok"}]}

    class DummyMessages:
        def stream(self, **kwargs):
            captured_kwargs.update(kwargs)
            return self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def __aiter__(self):
            yield SimpleNamespace(type="message_stop")

        async def get_final_message(self):
            return DummyResponse()

    class DummyAnthropicClient:
        def __init__(self, api_key, timeout):
            self.messages = DummyMessages()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

    monkeypatch.setattr(
        "edsl.inference_services.services.anthropic_service.load_sdk",
        lambda module, service: SimpleNamespace(AsyncAnthropic=DummyAnthropicClient),
    )

    model_class = AnthropicService.create_model("claude-3-5-sonnet-20241022")
    model = model_class(temperature=0.2, skip_api_key_check=True)

    asyncio.run(model.async_execute_model_call("hello"))

    assert captured_kwargs["temperature"] == 0.2
