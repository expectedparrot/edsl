"""Tests for the in-sandbox agent protocol. No account or external services."""

import asyncio
from contextlib import asynccontextmanager
import json
from types import SimpleNamespace

import pytest

from edsl.agent_tasks.runner import _answer
from edsl.agent_tasks import Pi, ModalSandbox


def test_scoped_environment(tmp_path):
    env = tmp_path / ".env"
    env.write_text(
        "ANTHROPIC_API_KEY=model-only\nEXPECTED_PARROT_API_KEY=ep-only\n"
        "OPENAI_API_KEY=unused\nMODAL_TOKEN_SECRET=controller-only\n"
    )
    modal = SimpleNamespace(Secret=SimpleNamespace(from_dict=lambda values: values))
    minimal = ModalSandbox(env_file=env)
    assert list(minimal._credentials(modal, "anthropic")) == [
        (
            "api.anthropic.com",
            {"ANTHROPIC_API_KEY": "model-only"},
            {"x-api-key": "$ANTHROPIC_API_KEY"},
        )
    ]
    enabled = ModalSandbox(env_file=env, enable_ep=True)
    assert [keys for _, keys, _ in enabled._credentials(modal, "anthropic")] == [
        {"ANTHROPIC_API_KEY": "model-only"},
        {"EXPECTED_PARROT_API_KEY": "ep-only"},
    ]
    with pytest.raises(ValueError, match="EXPECTED_PARROT_API_KEY"):
        env.write_text("ANTHROPIC_API_KEY=model-only\n")
        list(enabled._credentials(modal, "anthropic"))


def test_single_answer_only():
    assert _answer('Done.\n\n```json\n{"q": {"value": 1}}\n```', "q") == {
        "q": {"value": 1}
    }
    assert _answer('Done.\n{"q": 2}', "q") == {"q": 2}
    for invalid in (
        '{"q": 1}\n{"q": 2}',
        '{"other": 2}',
        "No answer",
        '{"q": 1} extra',
    ):
        with pytest.raises(ValueError):
            _answer(invalid, "q")


def test_native_session_tools_and_no_host_execution():
    sent = []
    observed = []
    incoming = iter(
        [
            dict(type="ready", pi="1", edsl="2"),
            dict(
                type="tool",
                name="write",
                id="1",
                action={"path": "report.md", "content": "Total 60"},
            ),
            dict(type="tool_result", id="1", error=False, output="Saved"),
            dict(type="answer", text='{"draft":"ok"}'),
            dict(type="answer", text='{"review":"Yes"}'),
            dict(type="run", command="not permitted"),
        ]
    )

    class Channel:
        sandbox_id = "fixture"

        async def send(self, obj):
            sent.append(obj)

        async def receive(self):
            return next(incoming)

    class Workspace:
        @asynccontextmanager
        async def open_agent(self):
            yield Channel()

    async def run():
        pi = Pi(trace_files=("report.md",))
        async with pi.connect(
            Workspace(),
            SimpleNamespace(model="test", _inference_service_="anthropic"),
            2,
            lambda kind, **kw: observed.append((kind, kw)),
        ) as session:
            assert json.loads(await session.ask("draft", tools=True)) == {"draft": "ok"}
            assert json.loads(await session.ask("review", tools=False)) == {
                "review": "Yes"
            }
            with pytest.raises(RuntimeError, match="Unexpected message"):
                await session.ask("revise", tools=True)

    asyncio.run(run())
    assert [t["tools"] for t in sent[1:]] == [True, False, True]
    assert [kind for kind, _ in observed] == ["ready", "tool", "tool_result"]
    assert sent[0]["traceFiles"] == ("report.md",)
    assert observed[1][1]["action"]["content"] == "Total 60"
    assert observed[2][1]["output"] == "Saved"
