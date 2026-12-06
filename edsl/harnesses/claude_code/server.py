"""Stdio MCP entry point; install mcp>=1.27,<2 in this Python environment."""
import argparse
import json
from pathlib import Path

from mcp.server.fastmcp import Context, FastMCP
from adapter import Adapter


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ep", default="ep")
    parser.add_argument("--state-root", required=True)
    args = parser.parse_args()
    adapter = Adapter(args.ep, Path(args.state_root))
    server = FastMCP("edsl-user-input")

    @server.tool(annotations={"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True})
    async def collect(session_id: str, cwd: str, event: str, ctx: Context) -> str:
        """Host hook: collect a pending EDSL Survey through native user forms.

        Called by the plugin's hooks. Never supply answers as tool arguments.
        """
        if event not in {"PostToolUse", "UserPromptSubmit"}:
            raise ValueError("Unsupported hook event.")

        async def elicit(message, schema):
            result = await ctx.session.elicit_form(message, schema)
            return result.model_dump()

        result = await adapter.collect(session_id, cwd, elicit, event)
        return json.dumps(result, ensure_ascii=False)

    server.run()


if __name__ == "__main__":
    main()
