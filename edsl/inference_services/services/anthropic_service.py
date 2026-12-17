import os
import re
from typing import Any, Optional, List, TYPE_CHECKING

from ..inference_service_abc import InferenceServiceABC
from ..decorators import report_errors_async
from ..dependencies import load_sdk
from .message_builder import MessageBuilder

# Use TYPE_CHECKING to avoid circular imports at runtime
if TYPE_CHECKING:
    from ...language_models import LanguageModel
    from ...scenarios.file_store import FileStore as Files


class AnthropicService(InferenceServiceABC):
    """Anthropic service class."""

    _inference_service_ = "anthropic"
    _env_key_name_ = "ANTHROPIC_API_KEY"
    key_sequence = ["content", 0, "text"]
    usage_sequence = ["usage"]
    reasoning_sequence = ["content"]
    input_token_name = "input_tokens"
    output_token_name = "output_tokens"
    available_models_url = "https://docs.anthropic.com/en/docs/about-claude/models"
    _temperature_deprecation_date = 20260205
    _temperature_deprecation_version = (4, 6)

    @classmethod
    def get_model_info(cls, api_key: Optional[str] = None):
        """Get raw model info without wrapping in ModelInfo."""
        import requests

        if api_key is None:
            api_key = os.environ.get("ANTHROPIC_API_KEY")
        headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01"}
        response = requests.get("https://api.anthropic.com/v1/models", headers=headers)
        response.raise_for_status()
        return response.json()["data"]

    @classmethod
    def _requires_temperature_one(cls, model_name: str) -> bool:
        """Return whether Anthropic only accepts temperature=1.0 for this model."""
        model_name = model_name.lower()

        version_match = re.search(
            r"claude-(?P<family>opus|sonnet|haiku)-(?P<major>\d+)-(?P<minor>\d+)",
            model_name,
        )

        if version_match:
            version = (
                int(version_match.group("major")),
                int(version_match.group("minor")),
            )
            family = version_match.group("family")

            if version > cls._temperature_deprecation_version:
                return True
            # Opus at the boundary version is exempt regardless of any date suffix
            if version == cls._temperature_deprecation_version and family == "opus":
                return False

        date_match = re.search(r"(?<!\d)(\d{8})(?!\d)", model_name)
        if date_match:
            return int(date_match.group(1)) > cls._temperature_deprecation_date

        if not version_match:
            return False

        return version == cls._temperature_deprecation_version and family != "opus"

    @classmethod
    def _temperature_unsupported(cls, model_name: str) -> bool:
        """Return whether this Anthropic model rejects the ``temperature`` parameter.

        Claude Fable 5 / Mythos 5 and the Claude 4.7+/5 generation removed sampling
        parameters: sending ``temperature`` at all (any value, including 1.0) returns
        ``400 invalid_request_error``. It must be omitted from the request, not set.
        """
        name = model_name.lower()
        if re.search(r"claude-(fable|mythos)", name):
            return True
        version_match = re.search(
            r"claude-(?:opus|sonnet|haiku)-(\d+)-(\d+)", name
        )
        if version_match:
            version = (int(version_match.group(1)), int(version_match.group(2)))
            return version >= (4, 7)
        # Single-number generation ids (e.g. claude-sonnet-5) also reject it.
        single_version = re.search(r"claude-(?:opus|sonnet|haiku)-(\d+)(?!-?\d)", name)
        if single_version:
            return int(single_version.group(1)) >= 5
        return False

    @classmethod
    def _supports_adaptive_thinking(cls, model_name: str) -> bool:
        """Return whether a Claude model supports adaptive thinking."""
        name = model_name.lower()
        if re.search(r"claude-(?:fable|mythos)", name):
            return True

        version_match = re.search(
            r"claude-(?:opus|sonnet|haiku)-(\d+)-(\d+)", name
        )
        if version_match:
            return (int(version_match.group(1)), int(version_match.group(2))) >= (4, 6)

        single_version = re.search(r"claude-(?:opus|sonnet|haiku)-(\d+)(?!-?\d)", name)
        return bool(single_version and int(single_version.group(1)) >= 5)

    @classmethod
    def _supports_manual_thinking(cls, model_name: str) -> bool:
        """Return whether this Claude model supports budget-based thinking."""
        name = model_name.lower()
        return bool(
            re.search(r"claude-3-7-sonnet", name)
            or re.search(r"claude-(?:opus|sonnet|haiku)-4-(?:0|1|5)(?:[-:]|$)", name)
            or re.search(r"claude-(?:opus|sonnet|haiku)-4-\d{8}(?:[-:]|$)", name)
        )

    @classmethod
    def _api_temperature(cls, model_name: str, temperature: float) -> float:
        if cls._requires_temperature_one(model_name):
            return 1.0
        return temperature

    @classmethod
    def create_model(
        cls, model_name: str = "claude-3-opus-20240229", model_class_name=None
    ) -> "LanguageModel":
        if model_class_name is None:
            model_class_name = cls.to_class_name(model_name)

        # Import LanguageModel only when actually creating a model
        from ...language_models import LanguageModel

        class LLM(LanguageModel):
            """
            Child class of LanguageModel for interacting with Anthropic models
            """

            key_sequence = cls.key_sequence
            usage_sequence = cls.usage_sequence
            reasoning_sequence = cls.reasoning_sequence
            input_token_name = cls.input_token_name
            output_token_name = cls.output_token_name

            _inference_service_ = cls._inference_service_
            _model_ = model_name
            _parameters_ = {
                "temperature": 0.5,
                "max_tokens": 16000 if (
                    cls._supports_adaptive_thinking(model_name)
                    or cls._supports_manual_thinking(model_name)
                ) else 1000,
                "top_p": 1,
                "frequency_penalty": 0,
                "presence_penalty": 0,
                "logprobs": False,
                "top_logprobs": 3,
                "thinking": (
                    {"type": "adaptive"}
                    if cls._supports_adaptive_thinking(model_name)
                    else (
                        {"type": "enabled", "budget_tokens": 10000}
                        if cls._supports_manual_thinking(model_name)
                        else None
                    )
                ),
                "output_config": (
                    {"effort": "high"}
                    if cls._supports_adaptive_thinking(model_name)
                    else None
                ),
            }

            def __init__(self, *args, **kwargs):
                budget_policy = kwargs.pop("thinking_budget_policy", None)
                if budget_policy not in (None, "exact"):
                    raise ValueError("Unsupported Anthropic thinking_budget_policy")
                # Older serialized models recorded an unadjusted manual budget
                # and clamped it only at request time. Their original explicit
                # versus default provenance is unavailable; retain that behavior.
                legacy_saved_model = (
                    "model" in kwargs
                    and "parameters" in kwargs
                    and budget_policy is None
                )
                super().__init__(*args, **kwargs)
                # Adapt only the default manual-thinking budget. Explicit user
                # settings go to Anthropic unchanged, including invalid ones.
                supplied = kwargs.get("parameters", kwargs)
                if (
                    ("thinking" not in supplied or legacy_saved_model)
                    and isinstance(self.thinking, dict)
                    and self.thinking.get("type") == "enabled"
                    and self.thinking.get("budget_tokens", 0) >= self.max_tokens
                ):
                    safe_budget = self.max_tokens - 1
                    self.thinking = (
                        {**self.thinking, "budget_tokens": safe_budget}
                        if safe_budget >= 1024
                        else None
                    )
                    self.parameters = {**self.parameters, "thinking": self.thinking}

            def to_dict(self, add_edsl_version=True):
                data = super().to_dict(add_edsl_version=add_edsl_version)
                if (
                    isinstance(self.thinking, dict)
                    and self.thinking.get("type") == "enabled"
                ):
                    # Outside provider parameters and response cache identity.
                    # New explicit budgets remain exact after a round trip.
                    data["thinking_budget_policy"] = "exact"
                return data

            @report_errors_async
            async def async_execute_model_call(
                self,
                user_prompt: str,
                system_prompt: str = "",
                files_list: Optional[List["Files"]] = None,
                cache_key: Optional[str] = None,  # Cache key for tracking
            ) -> dict[str, Any]:
                """Calls the Anthropic API and returns the API response.

                Args:
                    user_prompt: The user message or input prompt
                    system_prompt: The system message or context
                    files_list: Optional list of files to include
                    cache_key: Optional cache key for tracking
                """

                messages = [
                    {
                        "role": "user",
                        "content": [{"type": "text", "text": user_prompt}],
                    }
                ]
                if files_list:
                    # Create a MessageBuilder instance to use its helper methods
                    msg_builder = MessageBuilder(model=model_name)

                    for file_entry in files_list:
                        # Handle text files by including their decoded content
                        if msg_builder._is_text_file(file_entry):
                            text_content = msg_builder.decode_text_file(file_entry)
                            filename = getattr(file_entry, "filename", "text_file")
                            messages[0]["content"].append(
                                {
                                    "type": "text",
                                    "text": f"\n--- Content from '{filename}' ---\n{text_content}\n--- End of {filename} ---\n",
                                }
                            )
                        # Handle .docx by including their extracted text
                        elif msg_builder._is_docx_file(file_entry):
                            text_content = msg_builder.decode_docx_text(file_entry)
                            filename = getattr(
                                file_entry, "filename", "document.docx"
                            )
                            messages[0]["content"].append(
                                {
                                    "type": "text",
                                    "text": f"\n--- Content from '{filename}' ---\n{text_content}\n--- End of {filename} ---\n",
                                }
                            )
                        # Handle PDFs as documents
                        elif msg_builder._is_pdf_file(file_entry):
                            encoded_data = file_entry.base64_string
                            messages[0]["content"].append(
                                {
                                    "type": "document",
                                    "source": {
                                        "type": "base64",
                                        "media_type": file_entry.mime_type,
                                        "data": encoded_data,
                                    },
                                }
                            )
                        # Handle images
                        elif msg_builder._is_image_file(file_entry):
                            encoded_data = file_entry.base64_string
                            messages[0]["content"].append(
                                {
                                    "type": "image",
                                    "source": {
                                        "type": "base64",
                                        "media_type": file_entry.mime_type,
                                        "data": encoded_data,
                                    },
                                }
                            )
                        # Handle unsupported file types
                        else:
                            filename = getattr(file_entry, "filename", "unknown")
                            messages[0]["content"].append(
                                {
                                    "type": "text",
                                    "text": f"[Unsupported file '{filename}' of type '{file_entry.mime_type}'. File content cannot be processed.]",
                                }
                            )
                create_kwargs = dict(
                    model=model_name,
                    max_tokens=self.max_tokens,
                    system=system_prompt,  # note that the Anthropic API uses "system" parameter rather than put it in the message
                    messages=messages,
                )
                # Fable 5 / Opus 4.7+ / Sonnet 5 reject `temperature` entirely; omit it.
                if not cls._temperature_unsupported(model_name):
                    create_kwargs["temperature"] = cls._api_temperature(
                        model_name, self.temperature
                    )
                request_thinking = self.thinking
                if request_thinking is not None:
                    create_kwargs["thinking"] = request_thinking
                    if (
                        isinstance(request_thinking, dict)
                        and request_thinking.get("type") == "enabled"
                        and not cls._temperature_unsupported(model_name)
                    ):
                        create_kwargs["temperature"] = 1.0
                if self.output_config is not None:
                    create_kwargs["output_config"] = self.output_config

                tools = self.parameters.get("tools")
                tool_choice = self.parameters.get("tool_choice")
                if tools is not None:
                    create_kwargs["tools"] = tools
                if tool_choice is not None:
                    create_kwargs["tool_choice"] = tool_choice

                # Stream every request: the SDK's nonstreaming allowance depends
                # on model and token budget. Return only the complete Message,
                # preserving thinking/signatures, tools, usage and stop metadata.
                async with load_sdk("anthropic", cls._inference_service_).AsyncAnthropic(
                    api_key=self.api_token, timeout=self._compute_timeout(files_list)
                ) as client:
                    async with client.messages.stream(**create_kwargs) as stream:
                        completed = False
                        async for event in stream:
                            if event.type == "message_stop":
                                completed = True
                        if not completed:
                            from ...language_models.exceptions import (
                                LanguageModelBadResponseError,
                            )

                            raise LanguageModelBadResponseError(
                                "Anthropic stream ended before message_stop; "
                                "the partial response was not cached. Retrying "
                                "may incur additional provider charges."
                            )
                        response = await stream.get_final_message()
                # Server tool responses can include datetime metadata (for example,
                # code-execution container expiry). Cache and Results payloads must
                # remain JSON serializable, so normalize SDK values at the boundary.
                response_model = response.model_dump(mode="json")
                return response_model

        LLM.__name__ = model_class_name

        return LLM
