"""Provider clients are optional for object preparation and cloud submission."""

import os
from pathlib import Path
import subprocess
import sys
import textwrap


def test_sdk_free_cli_and_remote_workflow(tmp_path):
    # A fresh interpreter prevents already imported provider SDKs from hiding
    # eager imports. Block imports instead of uninstalling the developer's SDKs.
    script = r'''
import asyncio
import importlib.abc
import json
from pathlib import Path
import sys

attempts = []
class NoProviderSDKs(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        roots = ("anthropic", "boto3", "botocore", "azure", "mistralai", "openai", "groq", "google.genai")
        if any(fullname == root or fullname.startswith(root + ".") for root in roots):
            attempts.append(fullname)
            raise ModuleNotFoundError(f"Blocked provider SDK: {fullname}", name=fullname)
sys.meta_path.insert(0, NoProviderSDKs())

import requests
from click.testing import CliRunner
from edsl import Agent, Coop, Jobs, ModelList, QuestionFreeText, Results, Scenario, Survey
from edsl.__main__ import app
from edsl.inference_services.inference_service_registry import InferenceServiceRegistry
from edsl.inference_services.exceptions import InferenceServiceDependencyError
from edsl.results.result import Result

# This test must never call an external endpoint, even if credentials exist.
def no_network(*args, **kwargs):
    raise AssertionError("Unexpected network request")
requests.sessions.Session.request = no_network

root = Path(sys.argv[1])
services = InferenceServiceRegistry._default_service_preferences
model_path = root / "panel.ep"
args = ["models", "create", "--output", str(model_path)]
for service in services:
    args += ["--model-spec", json.dumps({"model": "sdk-probe", "service": service})]
reply = CliRunner().invoke(app, args)
assert reply.exit_code == 0, reply.output
assert json.loads(reply.output)["data"]["model_count"] == len(services)
panel = ModelList.git.load(model_path)
assert {m._inference_service_ for m in panel} == set(services)
assert ModelList.from_dict(panel.to_dict()).to_dict() == panel.to_dict()

survey = Survey([QuestionFreeText(question_name="q", question_text="Hello?")])
job = survey.by(panel)
job_path = root / "job.ep"
job.git.save(job_path)
reopened_job = Jobs.git.load(job_path)
assert reopened_job.to_dict() == job.to_dict()

results = Results(survey=survey, data=[
    Result(agent=Agent(), scenario=Scenario(), model=model, iteration=0, answer={"q": "ok"})
    for model in panel
])
result_path = root / "results.ep"
results.git.save(result_path)
reopened_results = Results.git.load(result_path)
assert len(reopened_results) == len(panel)
assert reopened_results.to_dict() == results.to_dict()

# Exercise actual submission/serialization; replace only HTTP transport.
calls = []
uploaded = []
def response(data):
    value = requests.Response()
    value.status_code = 200
    value._content = json.dumps(data).encode()
    return value

def send(uri, method, payload):
    calls.append(uri)
    assert method == "POST"
    if uri == "api/v0/new-remote-inference":
        return response({"job_uuid": "sdk-free-job", "upload_signed_url": "https://upload.invalid/job"})
    assert uri == "api/v0/new-remote-inference/uploaded"
    return response({"job_uuid": "sdk-free-job", "status": "queued"})

def upload(url, data, headers, *, timeout):
    assert timeout == 60
    assert url == "https://upload.invalid/job"
    uploaded.append(json.loads(data))
    return response({})

coop = Coop(api_key="sdk-free-test-key")
coop._send_server_request = send
requests.put = upload
receipt = coop.remote_inference_create(reopened_job)
assert receipt["uuid"] == "sdk-free-job"
assert calls == ["api/v0/new-remote-inference", "api/v0/new-remote-inference/uploaded"]
assert len(uploaded) == 1
assert Jobs.from_dict(uploaded[0]).to_dict() == reopened_job.to_dict()
assert attempts == [], attempts

# Direct execution still requires the selected provider SDK and gives a useful
# install error. Bypass only the telemetry decorator, not the execution body.
for service in ("anthropic", "bedrock", "mistral", "azure"):
    model = next(m for m in panel if m._inference_service_ == service)
    model._api_token = "sdk-free-test-key"
    if service == "azure":
        model.get_model_info_dict = lambda: {"sdk-probe": {
            "azure_endpoint_key": "sdk-free-test-key", "endpoint": "https://azure.invalid",
            "type": "azure_non_openai",
        }}
    try:
        asyncio.run(type(model).async_execute_model_call.__wrapped__(model, "hello"))
    except InferenceServiceDependencyError as exc:
        assert service in str(exc)
        assert "edsl[inference]" in str(exc)
        assert isinstance(exc.__cause__, ModuleNotFoundError)
    else:
        raise AssertionError(f"{service} did not require its SDK during execution")
print(f"Verified {len(panel)} SDK-free providers, package round trips, remote upload, and local dependency errors")
'''
    repo = Path(__file__).resolve().parents[2]
    completed = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(script), str(tmp_path)],
        cwd=tmp_path,
        env=dict(os.environ, PYTHONPATH=str(repo)),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "SDK-free providers" in completed.stdout


def test_azure_execution_loads_native_sdk_only_when_needed(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock
    from edsl.inference_services.services import azure_ai

    model = azure_ai.AzureAIService.create_model("azure:demo")(skip_api_key_check=True)
    monkeypatch.setattr(model, "get_model_info_dict", lambda: {"azure:demo": {
        "azure_endpoint_key": "test-key", "endpoint": "https://azure.invalid",
        "type": "azure_non_openai",
    }})
    answer = {"choices": [{"message": {"content": "ok"}}]}
    client = SimpleNamespace(
        complete=AsyncMock(return_value=SimpleNamespace(as_dict=lambda: answer)),
        close=AsyncMock(),
    )
    constructor = Mock(return_value=client)
    credential = Mock(return_value="credential")
    modules = {
        "azure.ai.inference.aio": SimpleNamespace(ChatCompletionsClient=constructor),
        "azure.core.credentials": SimpleNamespace(AzureKeyCredential=credential),
        "azure.ai.inference.models": SimpleNamespace(SystemMessage=SimpleNamespace, UserMessage=SimpleNamespace),
    }
    loaded = []
    def load(module, service):
        assert service == "azure"
        loaded.append(module)
        return modules[module]
    monkeypatch.setattr(azure_ai, "load_sdk", load)
    assert asyncio.run(model.async_execute_model_call("hello", "directions")) == answer
    assert loaded == list(modules)
    credential.assert_called_once_with("test-key")
    constructor.assert_called_once_with(endpoint="https://azure.invalid", credential="credential")
    assert client.complete.call_args.kwargs["messages"][1].content == "hello"
    client.close.assert_awaited_once()


def test_mistral_lazily_initializes_and_reuses_clients(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock
    from edsl.inference_services.services import mistral_ai_service

    service = mistral_ai_service.MistralAIService
    for attr in ("_sync_client", "_async_client"):
        monkeypatch.setattr(service, attr, None)
    # Clients are cached per API key.
    for attr in ("_sync_client_instances", "_async_client_instances"):
        monkeypatch.setattr(service, attr, {})
    monkeypatch.setenv("MISTRAL_API_KEY", "test-key")
    answer = {"choices": []}
    complete = AsyncMock(return_value=SimpleNamespace(model_dump=lambda: answer))
    client = SimpleNamespace(chat=SimpleNamespace(complete_async=complete))
    constructor = Mock(return_value=client)
    loader = Mock(return_value=SimpleNamespace(Mistral=constructor))
    monkeypatch.setattr(mistral_ai_service, "load_sdk", loader)
    model = service.create_model("mistral-small-latest")(skip_api_key_check=True)
    loader.assert_not_called()
    assert asyncio.run(model.async_execute_model_call("hello")) == answer
    assert service.async_client() is client
    assert service.sync_client() is client
    assert service.sync_client() is client
    assert constructor.call_count == 2  # One instance for each client cache.
    assert loader.call_count == 2
    constructor.assert_called_with(api_key="test-key")
    loader.assert_called_with("mistralai", "mistral")


def test_bedrock_runtime_loads_sdk_at_execution(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import Mock
    from edsl.inference_services.services import aws_bedrock

    service = aws_bedrock.AwsBedrockService
    client = object()
    constructor = Mock(return_value=client)
    loader = Mock(return_value=SimpleNamespace(client=constructor))
    monkeypatch.setattr(aws_bedrock, "load_sdk", loader)
    reply = {"output": {"message": {"content": [{"text": "ok"}]}}}
    converse = Mock(return_value=reply)
    monkeypatch.setattr(service, "_converse_with_param_retry", converse)
    model = service.create_model("us.example-model")(skip_api_key_check=True)
    loader.assert_not_called()
    assert asyncio.run(model.async_execute_model_call("hello")) == reply
    loader.assert_called_once_with("boto3", "bedrock")
    assert constructor.call_args.args == ("bedrock-runtime",)
    assert converse.call_args.args[0] is client
    assert converse.call_args.args[1]["messages"][0]["content"] == [{"text": "hello"}]
