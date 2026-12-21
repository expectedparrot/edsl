"""Minimal native-form reproducer for Antigravity CLI 1.5.25 (stdio MCP).

Register this file as a local MCP server and ask the agent to call probe.
It makes no EDSL or external API calls and accepts no answer arguments.
Run with --copy-progress to repeat Antigravity's tool progress token.
"""

import argparse
import json
from mcp import types
from mcp.server.fastmcp import Context, FastMCP
from mcp.shared.message import ServerMessageMetadata


def create_server(copy_progress=False):
    server = FastMCP("EDSL native form compatibility probe")

    @server.tool()
    async def probe(ctx: Context) -> str:
        """Ask the actual user one native choice question; return the exact form result."""
        schema = {
            "type": "object",
            "properties": {
                "answer": {
                    "type": "string",
                    "title": "Bakery improvement",
                    "enum": ["Bread, cakes", "Service"],
                }
            },
            "required": ["answer"],
        }
        if copy_progress:
            meta = ctx.request_context.meta
            token = meta.progressToken if meta else None
            params = types.ElicitRequestFormParams(
                message="Demo only: what should the bakery improve?",
                requestedSchema=schema,
                _meta={"progressToken": token} if token is not None else None,
            )
            result = await ctx.session.send_request(
                types.ServerRequest(types.ElicitRequest(params=params)),
                types.ElicitResult,
                metadata=ServerMessageMetadata(related_request_id=ctx.request_id),
            )
        else:
            result = await ctx.session.elicit_form(
                "Demo only: what should the bakery improve?",
                schema,
                related_request_id=ctx.request_id,
            )
        return json.dumps(result.model_dump(), ensure_ascii=False)

    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--copy-progress", action="store_true")
    args = parser.parse_args()
    create_server(args.copy_progress).run()
