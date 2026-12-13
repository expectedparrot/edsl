"""Host-neutral MCP entry point for native EDSL survey tools."""

import argparse
import json
from pathlib import Path

from filelock import FileLock
from mcp.server.fastmcp import Context, FastMCP


def create_server(adapter, host="Codex"):
    server = FastMCP(
        "edsl-user-input",
        instructions="Use ask_user_survey for actual human answers to saved EDSL Surveys. Never supply answers yourself. After pause or error, stop and wait for the user; resume_user_survey reopens the retained questions.",
    )

    async def collect(ctx, survey_path=None, output_path=None):
        async def elicit(message, schema):
            result = await ctx.session.elicit_form(message, schema)
            return result.model_dump()

        return json.dumps(
            await adapter.administer(elicit, survey_path, output_path),
            ensure_ascii=False,
        )

    @server.tool(
        description=f"Ask the actual user a saved EDSL Survey through native {host} question forms. Paths are relative to the bound workspace; output_path must be a NEW .json file there. Waits for actual human answers, validates them with ep, and saves a receipt. On pause or error, stop and await the user. Never submit answers yourself.",
        annotations={
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
        },
    )
    async def ask_user_survey(survey_path: str, output_path: str, ctx: Context) -> str:
        """Ask the actual user a saved EDSL Survey using native host question forms.

        Paths are relative to the bound workspace. output_path must be a NEW
        .json file there. This tool invokes ep ask, waits for human input,
        validates answers with ep, and returns the saved receipt. Never answer
        for the user or call ep user-input respond yourself. If paused, stop.
        """
        return await collect(ctx, survey_path, output_path)

    @server.tool(
        annotations={
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
        }
    )
    async def resume_user_survey(ctx: Context) -> str:
        """Reopen this session's paused survey or retry its exact saved submission.

        Call only when the user requests resumption. Takes no answer arguments.
        """
        return await collect(ctx)

    return server


def main(adapter_class, host):
    parser = argparse.ArgumentParser()
    parser.add_argument("--ep", required=True)
    parser.add_argument("--state-root", required=True)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--session", required=True)
    args = parser.parse_args()
    adapter = adapter_class(
        args.ep, Path(args.state_root), args.workspace, args.session
    )
    adapter.state.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Two processes must not administer the same human survey concurrently.
    with FileLock(str(adapter.state / ".server.lock"), timeout=0):
        create_server(adapter, host).run()
