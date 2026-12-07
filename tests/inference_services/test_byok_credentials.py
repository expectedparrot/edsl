"""Mistral and Bedrock must call the provider with each model's own key.

A remote-inference worker runs models for many users in one process, each with
its own key in the model's key_lookup. Mistral used to share one client built
from MISTRAL_API_KEY, and Bedrock built boto3 clients from the process's AWS
credentials, so every user's calls went out on the process's account and a
user's own key was never used. These tests pin the per-model behaviour without
calling any provider: the SDK clients are replaced with recorders.
"""

import asyncio
from types import SimpleNamespace

import pytest

from edsl import Model
import boto3
from edsl.inference_services.services.aws_bedrock import AwsBedrockService
from edsl.inference_services.services.mistral_ai_service import MistralAIService
from edsl.key_management.key_lookup_builder import KeyLookupBuilder


def _lookup(pairs: dict):
    builder = KeyLookupBuilder(fetch_order=())
    builder.update_from_dict({k: (v, "test") for k, v in pairs.items()})
    return builder.build()


def _model(service: str, model_name: str, pairs: dict):
    model = Model(model_name, service_name=service)
    model.set_key_lookup(_lookup(pairs))
    return model


# --- Mistral ------------------------------------------------------------------


class _FakeMistral:
    def __init__(self, api_key=None):
        self.api_key = api_key


@pytest.fixture
def fake_mistral(monkeypatch):
    monkeypatch.setattr(MistralAIService, "_sync_client", _FakeMistral)
    monkeypatch.setattr(MistralAIService, "_async_client", _FakeMistral)
    monkeypatch.setattr(MistralAIService, "_sync_client_instances", {})
    monkeypatch.setattr(MistralAIService, "_async_client_instances", {})
    monkeypatch.setenv("MISTRAL_API_KEY", "platform-key")


def test_mistral_models_use_their_own_key(fake_mistral):
    a = _model("mistral", "mistral-large-latest", {"MISTRAL_API_KEY": "user-a"})
    b = _model("mistral", "mistral-large-latest", {"MISTRAL_API_KEY": "user-b"})

    assert a.async_client().api_key == "user-a"
    assert b.async_client().api_key == "user-b"
    assert a.sync_client().api_key == "user-a"
    assert a.async_client() is not b.async_client()


def test_mistral_reuses_one_client_per_key(fake_mistral):
    a1 = _model("mistral", "mistral-large-latest", {"MISTRAL_API_KEY": "user-a"})
    a2 = _model("mistral", "mistral-small-latest", {"MISTRAL_API_KEY": "user-a"})

    assert a1.async_client() is a2.async_client()


def test_mistral_class_client_falls_back_to_the_environment(fake_mistral):
    assert MistralAIService.async_client().api_key == "platform-key"
    assert MistralAIService.sync_client().api_key == "platform-key"


# --- Bedrock ------------------------------------------------------------------


class _Stop(Exception):
    """Raised by the fake runtime client so no request is attempted."""


@pytest.fixture
def boto_calls(monkeypatch):
    calls = []

    class _Control:
        def list_inference_profiles(self):
            return {
                "inferenceProfileSummaries": [
                    {"inferenceProfileId": "us.meta.llama3-1-70b-instruct-v1:0"}
                ]
            }

    def fake_client(service_name, **kwargs):
        calls.append((service_name, kwargs))
        if service_name == "bedrock":
            return _Control()
        raise _Stop()

    monkeypatch.setattr(boto3, "client", fake_client)
    monkeypatch.setattr(AwsBedrockService, "_profile_cache_by_region", {})
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIAPLATFORM")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "platform-secret")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    return calls


def _call(model):
    with pytest.raises(Exception):
        asyncio.run(model.async_execute_model_call("hi"))


def _user_model(access_key_id, secret, model_name="us.anthropic.claude-3-haiku-20240307-v1:0"):
    return _model(
        "bedrock",
        model_name,
        {"AWS_ACCESS_KEY_ID": access_key_id, "AWS_SECRET_ACCESS_KEY": secret},
    )


def test_bedrock_runtime_client_gets_the_models_own_key_pair(boto_calls):
    _call(_user_model("AKIAUSER", "user-secret"))

    runtime = [kw for name, kw in boto_calls if name == "bedrock-runtime"]
    assert runtime == [
        {
            "region_name": "us-east-1",
            "aws_access_key_id": "AKIAUSER",
            "aws_secret_access_key": "user-secret",
        }
    ]


def test_bedrock_with_the_process_credentials_keeps_the_default_chain(boto_calls):
    # Keys read from this process's environment: let boto3 find them (and any
    # session token), exactly as before.
    model = Model("us.anthropic.claude-3-haiku-20240307-v1:0", service_name="bedrock")
    model.set_key_lookup(KeyLookupBuilder(fetch_order=("env",)).build())
    _call(model)

    runtime = [kw for name, kw in boto_calls if name == "bedrock-runtime"]
    assert runtime == [{"region_name": "us-east-1"}]


def test_a_user_key_with_the_platforms_access_key_id_never_gets_its_credentials(
    boto_calls,
):
    """An access key ID is not secret. A user-supplied key that copies the
    process's ID (with any secret) must be sent as-is, so AWS rejects it; it
    must never switch the call to the process's own credentials."""
    _call(_user_model("AKIAPLATFORM", "guessed-secret"))

    runtime = [kw for name, kw in boto_calls if name == "bedrock-runtime"]
    assert runtime == [
        {
            "region_name": "us-east-1",
            "aws_access_key_id": "AKIAPLATFORM",
            "aws_secret_access_key": "guessed-secret",
        }
    ]


def test_a_user_key_missing_its_access_key_id_raises(boto_calls):
    model = _model(
        "bedrock",
        "us.anthropic.claude-3-haiku-20240307-v1:0",
        {"AWS_SECRET_ACCESS_KEY": "user-secret"},
    )
    _call(model)
    assert not [kw for name, kw in boto_calls if name == "bedrock-runtime"]


def test_bedrock_profile_lookup_uses_and_caches_per_account(boto_calls):
    bare = "meta.llama3-1-70b-instruct-v1:0"
    _call(_user_model("AKIAUSER", "user-secret", bare))
    _call(_user_model("AKIAUSER", "user-secret", bare))  # cached for this account
    _call(_user_model("AKIAOTHER", "other-secret", bare))  # new account, new lookup

    control = [kw for name, kw in boto_calls if name == "bedrock"]
    assert [kw.get("aws_access_key_id") for kw in control] == ["AKIAUSER", "AKIAOTHER"]
    assert sorted(k[:2] for k in AwsBedrockService._profile_cache_by_region) == [
        ("us-east-1", "AKIAOTHER"),
        ("us-east-1", "AKIAUSER"),
    ]
    # The secret itself is never part of the key, only a fingerprint.
    assert not any(
        "user-secret" in str(k) for k in AwsBedrockService._profile_cache_by_region
    )


def test_bedrock_failed_profile_lookup_is_not_cached(monkeypatch):
    calls = []

    class _Denied:
        def list_inference_profiles(self):
            raise RuntimeError("UnrecognizedClientException")

    def fake_client(service_name, **kwargs):
        calls.append(service_name)
        return _Denied()

    monkeypatch.setattr(boto3, "client", fake_client)
    monkeypatch.setattr(AwsBedrockService, "_profile_cache_by_region", {})
    creds = {"aws_access_key_id": "AKIAUSER", "aws_secret_access_key": "wrong"}

    assert AwsBedrockService._load_profile_map("us-east-1", creds) == {}
    assert AwsBedrockService._load_profile_map("us-east-1", creds) == {}
    assert calls == ["bedrock", "bedrock"]  # retried, not served from cache
    assert AwsBedrockService._profile_cache_by_region == {}


def test_a_wrong_secret_cannot_occupy_another_users_cache_entry(boto_calls):
    """Knowing someone's access key ID (not secret) must not let a job with a
    wrong secret replace or share their cached profile map."""
    bare = "meta.llama3-1-70b-instruct-v1:0"
    _call(_user_model("AKIAUSER", "user-secret", bare))
    _call(_user_model("AKIAUSER", "attacker-guess", bare))

    keys = list(AwsBedrockService._profile_cache_by_region)
    assert len(keys) == 2 and keys[0] != keys[1]
    assert all(k[:2] == ("us-east-1", "AKIAUSER") for k in keys)


def _key(access_key_id, secret, token_source, id_source):
    return SimpleNamespace(
        api_id=access_key_id,
        api_token=secret,
        token_source=token_source,
        id_source=id_source,
    )


USER_PAIR = {"aws_access_key_id": "AKIAUSER", "aws_secret_access_key": "user-secret"}


@pytest.mark.parametrize(
    "key,expected",
    [
        # The process's own env/config: boto3's default chain.
        (_key("AKIAPLATFORM", "platform-secret", "env", "env"), {}),
        (_key("AKIAPLATFORM", "platform-secret", "config", "config"), {}),
        (_key(None, "platform-secret", "env", None), {}),
        # Any other source is a user's key and is passed explicitly...
        (_key("AKIAUSER", "user-secret", "worker_injection", "worker_injection"), USER_PAIR),
        # ...even when its ID equals the process's.
        (
            _key("AKIAPLATFORM", "x", "worker_injection", "worker_injection"),
            {"aws_access_key_id": "AKIAPLATFORM", "aws_secret_access_key": "x"},
        ),
        # A user secret with the process's env ID is still explicit (AWS rejects it).
        (
            _key("AKIAPLATFORM", "x", "worker_injection", "env"),
            {"aws_access_key_id": "AKIAPLATFORM", "aws_secret_access_key": "x"},
        ),
    ],
)
def test_client_credentials(monkeypatch, key, expected):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIAPLATFORM")
    assert AwsBedrockService._client_credentials(key) == expected


@pytest.mark.parametrize(
    "key",
    [
        _key(None, "user-secret", "worker_injection", None),
        _key("AKIAUSER", "", "worker_injection", "worker_injection"),
        _key("AKIAUSER", None, None, "worker_injection"),
    ],
)
def test_an_incomplete_user_key_raises_instead_of_using_the_process(key):
    with pytest.raises(ValueError):
        AwsBedrockService._client_credentials(key)
