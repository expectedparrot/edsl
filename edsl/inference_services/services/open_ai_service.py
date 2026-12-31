from __future__ import annotations
from copy import deepcopy
from typing import Any, List, Optional, Dict, NewType, TYPE_CHECKING
import os

from ..inference_service_abc import InferenceServiceABC
from .message_builder import MessageBuilder
from ..decorators import report_errors_async
from .service_enums import is_openai_reasoning_model, openai_requires_temperature_one

# Use TYPE_CHECKING to avoid circular imports at runtime
if TYPE_CHECKING:
    from ...language_models import LanguageModel

rate_limits = {}

if TYPE_CHECKING:
    from ...scenarios.file_store import FileStore as Files
    from ...invigilators.invigilator_base import InvigilatorBase as InvigilatorAI


APIToken = NewType("APIToken", str)


def _get_openai():
    """Lazy import of the openai package."""
    import openai

    return openai


def _strict_response_schema(schema: dict) -> dict:
    """Close model objects on the outgoing request only.

    Walk schema positions, not arbitrary dictionaries such as property names
    or example values. References are handled at their definitions.
    """

    def close_objects(node):
        if not isinstance(node, dict):
            return
        if "properties" in node:
            node["additionalProperties"] = False
        for key in ("properties", "$defs", "definitions"):
            for child in node.get(key, {}).values():
                close_objects(child)
        for key in ("anyOf", "oneOf", "allOf", "prefixItems"):
            for child in node.get(key, []):
                close_objects(child)
        close_objects(node.get("items"))

    result = deepcopy(schema)
    close_objects(result)
    return result


class OpenAIParameterBuilder:
    """Helper class to construct API parameters based on model type."""

    @staticmethod
    def build_params(model: str, messages: list, **model_params) -> dict:
        """Build API parameters, adjusting for specific model types."""

        from ...language_models.output_token_policy import resolve_output_token_limit

        default_max_tokens = (
            model_params["max_tokens"]
            if "max_tokens" in model_params
            else resolve_output_token_limit(model)
        )
        default_temperature = model_params.get("temperature", 0.5)
        # Substring match so suffixed variants (e.g. gpt-5.6-terra) are still
        # recognized as reasoning models, consistent with the other services.
        is_reasoning_model = model_params.get(
            "is_reasoning_model",
            is_openai_reasoning_model(model),
        )
        # Defaults must not overwrite explicit limits, including small ones.
        max_tokens = default_max_tokens
        reasoning_effort = model_params.get("reasoning_effort")
        if reasoning_effort is None and is_reasoning_model:
            reasoning_effort = model_params.get("default_reasoning_effort", "high")

        # GPT-5+ and o-series models reject any temperature other than 1, even
        # when the exact model id isn't in OPENAI_REASONING_MODELS (e.g. dated
        # variants of gpt-5.6).
        if openai_requires_temperature_one(model):
            temperature = 1
        else:
            temperature = default_temperature

        # Base parameters
        params = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_completion_tokens": max_tokens,
            "top_p": model_params.get("top_p", 1),
            "frequency_penalty": model_params.get("frequency_penalty", 0),
            "presence_penalty": model_params.get("presence_penalty", 0),
            "logprobs": model_params.get("logprobs", False),
            "top_logprobs": (
                model_params.get("top_logprobs", 3)
                if model_params.get("logprobs", False)
                else None
            ),
        }

        # Forward explicit values even for unrecognized models so the provider
        # can validate support instead of silently discarding the user's choice.
        if reasoning_effort is not None:
            params["reasoning_effort"] = reasoning_effort

        return params


class OpenAIService(InferenceServiceABC):
    """OpenAI service class."""

    _inference_service_ = "openai"
    _env_key_name_ = "OPENAI_API_KEY"
    _base_url_ = None
    _supports_files_api_ = True

    _sync_client_ = None  # resolved lazily via _get_openai()
    _async_client_ = None  # resolved lazily via _get_openai()

    _sync_client_instances: Dict[str, Any] = {}
    _async_client_instances: Dict[str, Any] = {}

    key_sequence = ["choices", 0, "message", "content"]
    usage_sequence = ["usage"]
    input_token_name = "prompt_tokens"
    output_token_name = "completion_tokens"
    thinking_token_sequence = ["completion_tokens_details", "reasoning_tokens"]

    available_models_url = "https://platform.openai.com/docs/models/gp"

    @classmethod
    def _is_reasoning_model(cls, model_name: str) -> bool:
        return is_openai_reasoning_model(model_name)

    @classmethod
    def _default_max_tokens(cls, model_name: str) -> int:
        from ...language_models.output_token_policy import resolve_output_token_limit

        return resolve_output_token_limit(model_name)

    @classmethod
    def _default_reasoning_effort(cls, model_name: str) -> Optional[str]:
        return "high" if cls._is_reasoning_model(model_name) else None

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        # so subclasses that use the OpenAI api key have to create their own instances of the clients
        cls._sync_client_instances = {}
        cls._async_client_instances = {}

    @classmethod
    async def close_async_clients(cls):
        """Close all cached async clients to avoid 'Unclosed client session' warnings."""
        for client in cls._async_client_instances.values():
            if hasattr(client, "close"):
                await client.close()
        cls._async_client_instances = {}

    @classmethod
    def _resolve_clients(cls):
        """Resolve lazy client classes on first use."""
        if cls._sync_client_ is None:
            openai = _get_openai()
            cls._sync_client_ = openai.OpenAI
            cls._async_client_ = openai.AsyncOpenAI

    @classmethod
    def sync_client(cls, api_key, base_url=None):
        cls._resolve_clients()
        resolved_base_url = base_url if base_url is not None else cls._base_url_
        cache_key = (api_key, resolved_base_url)
        if cache_key not in cls._sync_client_instances:
            client = cls._sync_client_(
                api_key=api_key,
                base_url=resolved_base_url,
            )
            cls._sync_client_instances[cache_key] = client
        client = cls._sync_client_instances[cache_key]
        return client

    @classmethod
    def async_client(cls, api_key, base_url=None):
        cls._resolve_clients()
        resolved_base_url = base_url if base_url is not None else cls._base_url_
        cache_key = (api_key, resolved_base_url)
        if cache_key not in cls._async_client_instances:
            from openai import DefaultAioHttpClient

            client = cls._async_client_(
                api_key=api_key,
                base_url=resolved_base_url,
                http_client=DefaultAioHttpClient(),
            )
            cls._async_client_instances[cache_key] = client
        client = cls._async_client_instances[cache_key]
        return client

    @classmethod
    def get_model_info(cls, api_key=None):
        """Get raw model info without wrapping in ModelInfo."""
        if api_key is None:
            api_key = os.getenv(cls._env_key_name_)
        if api_key is None:
            raise ValueError(f"API key for {cls._inference_service_} is not set")
        raw_list = cls.sync_client(api_key).models.list()
        if hasattr(raw_list, "data"):
            return raw_list.data
        else:
            return raw_list

    # @classmethod
    # def available(cls, api_token=None) -> List[str]:
    #     if api_token is None:
    #         api_token = os.getenv(cls._env_key_name_)
    #     if not cls._models_list_cache:
    #         try:
    #             cls._models_list_cache = [
    #                 m.id
    #                 for m in cls.get_model_list(api_key=api_token)
    #                 if m.id not in cls.model_exclude_list
    #             ]
    #         except Exception:
    #             raise
    #     return cls._models_list_cache

    @classmethod
    def create_model(cls, model_name, model_class_name=None) -> "LanguageModel":
        if model_class_name is None:
            model_class_name = cls.to_class_name(model_name)

        # Import LanguageModel only when actually creating a model
        from ...language_models import LanguageModel

        class LLM(LanguageModel):
            """
            Child class of LanguageModel for interacting with OpenAI models
            """

            key_sequence = cls.key_sequence
            usage_sequence = cls.usage_sequence
            input_token_name = cls.input_token_name
            output_token_name = cls.output_token_name
            thinking_token_sequence = cls.thinking_token_sequence

            _inference_service_ = cls._inference_service_
            _model_ = model_name

            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)

            _parameters_ = {
                "temperature": 0.5,
                "max_tokens": cls._default_max_tokens(model_name),
                "top_p": 1,
                "frequency_penalty": 0,
                "presence_penalty": 0,
                "logprobs": False,
                "top_logprobs": 3,
                "reasoning_effort": None,
            }

            def sync_client(self):
                api_key = os.getenv(self.api_key_env) if getattr(self, "api_key_env", None) else self.api_token
                return cls.sync_client(api_key=api_key, base_url=getattr(self, "base_url", None))

            def async_client(self):
                api_key = os.getenv(self.api_key_env) if getattr(self, "api_key_env", None) else self.api_token
                return cls.async_client(api_key=api_key, base_url=getattr(self, "base_url", None))

            @classmethod
            def available(cls) -> list[str]:
                return cls.sync_client().models.list()

            def get_headers(self) -> dict[str, Any]:
                client = self.sync_client()
                response = client.chat.completions.with_raw_response.create(
                    messages=[
                        {
                            "role": "user",
                            "content": "Say this is a test",
                        }
                    ],
                    model=self.model,
                )
                return dict(response.headers)

            def get_rate_limits(self) -> dict[str, Any]:
                try:
                    if "openai" in rate_limits:
                        headers = rate_limits["openai"]

                    else:
                        headers = self.get_headers()

                except Exception:
                    return {
                        "rpm": 10_000,
                        "tpm": 2_000_000,
                    }
                else:
                    return {
                        "rpm": int(headers["x-ratelimit-limit-requests"]),
                        "tpm": int(headers["x-ratelimit-limit-tokens"]),
                    }

            def _filter_parameters_for_service(self, params: dict) -> dict:
                """
                Apply service-specific parameter filtering before sending to API.

                Args:
                    params: Dictionary of API parameters

                Returns:
                    Filtered parameters dictionary with service-specific adjustments
                """
                # XAI service specific filtering — most grok models
                # don't support penalty parameters
                if self._inference_service_ == "xai":
                    params.pop("presence_penalty", None)
                    params.pop("frequency_penalty", None)

                # Add additional service-specific filtering logic here as needed
                # Example:
                # elif self._inference_service_ == "another_service":
                #     # Apply other service-specific filters
                #     pass

                return params

            @report_errors_async
            async def async_execute_model_call(
                self,
                user_prompt: str,
                system_prompt: str = "",
                question_name: Optional[str] = None,
                files_list: Optional[List["Files"]] = None,
                invigilator: Optional[
                    "InvigilatorAI"
                ] = None,  # TBD - can eventually be used for function-calling
                cache_key: Optional[str] = None,  # Cache key for tracking
                response_schema: Optional[dict] = None,
                response_schema_name: Optional[str] = None,
            ) -> dict[str, Any]:
                """Calls the OpenAI API and returns the API response.

                Args:
                    user_prompt: The user's message or input
                    system_prompt: System context or instructions
                    question_name: Optional name of the question being asked
                    files_list: Optional list of files to include
                    invigilator: Optional invigilator for additional context
                    cache_key: Optional cache key for tracking
                    response_schema: Optional JSON schema for structured output (Pydantic model schema)
                    response_schema_name: Optional name of the Pydantic model for the schema

                Returns:
                    dict: The model's response as a dictionary
                """

                # Use MessageBuilder to construct messages
                supports_files_api = getattr(cls, "_supports_files_api_", True)
                message_builder = MessageBuilder(
                    model=self.model,
                    files_list=files_list,
                    user_prompt=user_prompt,
                    system_prompt=system_prompt,
                    omit_system_prompt_if_empty=self.omit_system_prompt_if_empty,
                    supports_files_api=supports_files_api,
                )

                client = self.async_client()
                messages = message_builder.get_messages(sync_client=self.sync_client())

                # Use OpenAIParameterBuilder to construct parameters
                params = OpenAIParameterBuilder.build_params(
                    model=self.model,
                    messages=messages,
                    temperature=self.temperature,
                    max_tokens=self.max_tokens,
                    top_p=self.top_p,
                    frequency_penalty=self.frequency_penalty,
                    presence_penalty=self.presence_penalty,
                    logprobs=self.logprobs,
                    top_logprobs=self.top_logprobs,
                    reasoning_effort=self.reasoning_effort,
                    is_reasoning_model=cls._is_reasoning_model(self.model),
                    default_reasoning_effort=cls._default_reasoning_effort(self.model),
                )

                # Add structured output support if response_schema is provided
                if response_schema is not None:
                    # OpenAI's JSON schema mode for structured output
                    params["response_format"] = {
                        "type": "json_schema",
                        "json_schema": {
                            "name": response_schema_name or "response_schema",
                            "strict": True,
                            "schema": _strict_response_schema(response_schema),
                        },
                    }

                # Apply service-specific parameter filtering
                params = self._filter_parameters_for_service(params)

                response = await client.chat.completions.create(**params)

                return response.model_dump()

        # Ensure the class name is "LanguageModel" for proper serialization
        LLM.__name__ = "LanguageModel"
        LLM.__qualname__ = "LanguageModel"

        return LLM
