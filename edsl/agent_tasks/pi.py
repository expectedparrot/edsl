"""Pi conversation over the sandbox's private JSON channel."""

from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class PiTool:
    """A trusted sandbox command. Receives tool arguments as JSON on stdin."""

    name: str
    description: str
    parameters: dict
    command: tuple[str, ...]
    trace: bool = False

    def __post_init__(self):
        if not self.command or not self.command[0].startswith("/"):
            raise ValueError("Use an absolute executable path in the sandbox")


@dataclass(frozen=True)
class Pi:
    """Connect to a persistent native Pi process on a runtime's JSON channel."""

    trace_files: tuple[str, ...] = ()
    builtin_tools: tuple[str, ...] = ("read", "write", "edit", "bash")
    custom_tools: tuple[PiTool, ...] = ()

    def __post_init__(self):
        names = [t.name for t in self.custom_tools]
        builtins = {"read", "write", "edit", "bash"}
        if (
            set(self.builtin_tools) - builtins
            or set(names) & builtins
            or len(names) != len(set(names))
        ):
            raise ValueError("Invalid or conflicting Pi tool name")

    @asynccontextmanager
    async def connect(self, workspace, model, limit, record, *, resume=None):
        async with workspace.open_agent() as channel:
            await channel.send(
                dict(
                    provider=model._inference_service_,
                    model=model.model,
                    limit=limit,
                    traceFiles=self.trace_files,
                    builtinTools=self.builtin_tools,
                    customTools=[asdict(t) for t in self.custom_tools],
                    **({"resume": resume} if resume is not None else {}),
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
        self.remaining = None

    def set_tool_budget(self, remaining):
        self.remaining = remaining

    async def checkpoint(self):
        # The opaque transcript is only passed to sibling Pi processes. Never
        # send it to the event recorder, a Results object or a public artifact.
        await self.channel.send({"checkpoint": True})
        response = await self.channel.receive()
        if response.get("type") != "checkpoint" or not isinstance(
            response.get("state"), str
        ):
            raise RuntimeError("Could not checkpoint Pi conversation")
        return response["state"]

    async def ask(self, prompt, *, tools):
        # The channel only carries questions and observations. It cannot
        # request command execution by the controller.
        await self.channel.send(
            dict(prompt=prompt, tools=tools, remaining=self.remaining)
        )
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
