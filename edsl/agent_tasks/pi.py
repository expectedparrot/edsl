"""Pi conversation over the sandbox's private JSON channel."""

from contextlib import asynccontextmanager
from dataclasses import dataclass


@dataclass(frozen=True)
class Pi:
    """Connect to a persistent native Pi process on a runtime's JSON channel."""

    trace_files: tuple[str, ...] = ()

    @asynccontextmanager
    async def connect(self, workspace, model, limit, record):
        async with workspace.open_agent() as channel:
            await channel.send(
                dict(
                    provider=model._inference_service_,
                    model=model.model,
                    limit=limit,
                    traceFiles=self.trace_files,
                )
            )
            ready = await channel.receive()
            if ready["type"] != "ready":
                raise RuntimeError("Pi did not start in the sandbox")
            record(
                "ready",
                pi=ready["pi"],
                edsl=ready["edsl"],
                sandbox_id=channel.sandbox_id,
            )
            yield _NativeSession(channel, record)


class _NativeSession:
    def __init__(self, channel, record):
        self.channel = channel
        self.record = record

    async def ask(self, prompt, *, tools):
        # The channel only carries questions and observations. It cannot
        # request command execution by the controller.
        await self.channel.send(dict(prompt=prompt, tools=tools))
        while True:
            message = await self.channel.receive()
            kind = message["type"]
            if kind == "answer":
                return message["text"]
            if kind == "usage":
                self.record("model_calls", calls=[message])
            elif kind == "tool" and tools:
                self.record(
                    "tool",
                    tool=message["name"],
                    id=message["id"],
                    action=message.get("action"),
                )
            elif kind == "tool_result" and tools:
                self.record(
                    "tool_result",
                    id=message["id"],
                    error=message["error"],
                    output=message.get("output"),
                )
            elif kind == "error":
                raise RuntimeError(message["message"])
            else:
                raise RuntimeError("Unexpected message from sandbox")
