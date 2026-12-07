import os
from typing import Any, List, Optional, TYPE_CHECKING

from ..inference_service_abc import InferenceServiceABC
from ..decorators import report_errors_async
from ..dependencies import load_sdk

# Use TYPE_CHECKING to avoid circular imports at runtime
if TYPE_CHECKING:
    from ...language_models import LanguageModel
    from ...scenarios.file_store import FileStore


class MistralAIService(InferenceServiceABC):
    """Mistral AI service class."""

    key_sequence = ["choices", 0, "message", "content"]
    usage_sequence = ["usage"]

    _inference_service_ = "mistral"
    _env_key_name_ = "MISTRAL_API_KEY"  # Environment variable for Mistral API key
    input_token_name = "prompt_tokens"
    output_token_name = "completion_tokens"

    # One client per API key. A single process (e.g. a remote-inference worker)
    # serves many users at once, each with their own key in the model's
    # key_lookup, so a client must never be shared across keys.
    _sync_client_instances: dict = {}
    _async_client_instances: dict = {}

    _sync_client = None
    _async_client = None

    @classmethod
    def get_model_info(cls):
        """Get raw model info without wrapping in ModelInfo."""
        api_key = os.environ.get("MISTRAL_API_KEY")
        if not api_key:
            raise ValueError("MISTRAL_API_KEY environment variable not set.")

        client = load_sdk("mistralai", cls._inference_service_).Mistral(api_key=api_key)
        models_response = client.models.list()
        return models_response.data

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        # so subclasses have to create their own instances of the clients
        cls._sync_client_instances = {}
        cls._async_client_instances = {}

    @classmethod
    def sync_client(cls, api_key: Optional[str] = None):
        """Client for ``api_key``, falling back to ``MISTRAL_API_KEY``."""
        key = api_key or os.getenv(cls._env_key_name_)
        if key not in cls._sync_client_instances:
            if cls._sync_client is None:
                cls._sync_client = load_sdk(
                    "mistralai", cls._inference_service_
                ).Mistral
            cls._sync_client_instances[key] = cls._sync_client(api_key=key)
        return cls._sync_client_instances[key]

    @classmethod
    def async_client(cls, api_key: Optional[str] = None):
        """Client for ``api_key``, falling back to ``MISTRAL_API_KEY``."""
        key = api_key or os.getenv(cls._env_key_name_)
        if key not in cls._async_client_instances:
            if cls._async_client is None:
                cls._async_client = load_sdk(
                    "mistralai", cls._inference_service_
                ).Mistral
            cls._async_client_instances[key] = cls._async_client(api_key=key)
        return cls._async_client_instances[key]

    @classmethod
    def available(cls) -> list[str]:
        if not cls._models_list_cache:
            cls._models_list_cache = [
                m.id for m in cls.sync_client().models.list().data
            ]

        return cls._models_list_cache

    @classmethod
    def create_model(
        cls, model_name: str = "mistral", model_class_name=None
    ) -> "LanguageModel":
        if model_class_name is None:
            model_class_name = cls.to_class_name(model_name)

        # Import LanguageModel only when actually creating a model
        from ...language_models import LanguageModel

        class LLM(LanguageModel):
            """
            Child class of LanguageModel for interacting with Mistral models.
            """

            key_sequence = cls.key_sequence
            usage_sequence = cls.usage_sequence

            input_token_name = cls.input_token_name
            output_token_name = cls.output_token_name

            _inference_service_ = cls._inference_service_
            _model_ = model_name
            _parameters_ = {
                "temperature": 0.5,
                "max_tokens": 16000 if "magistral" in model_name.lower() else 512,
                "top_p": 0.9,
            }

            # Use this model's own key (its key_lookup), not the process
            # environment, so concurrent models with different keys never
            # share a client.
            def sync_client(self):
                return cls.sync_client(api_key=self.api_token)

            def async_client(self):
                return cls.async_client(api_key=self.api_token)

            @report_errors_async
            async def async_execute_model_call(
                self,
                user_prompt: str,
                system_prompt: str = "",
                files_list: Optional[List["FileStore"]] = None,
                cache_key: Optional[str] = None,  # Cache key for tracking
            ) -> dict[str, Any]:
                """Calls the Mistral API and returns the API response."""

                s = self.async_client()

                res = await s.chat.complete_async(
                    model=model_name,
                    max_tokens=self.max_tokens,
                    messages=[
                        {
                            "content": user_prompt,
                            "role": "user",
                        },
                    ],
                )
                return res.model_dump()

        LLM.__name__ = model_class_name

        return LLM
