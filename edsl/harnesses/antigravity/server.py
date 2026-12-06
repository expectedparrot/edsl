"""Run the native EDSL survey tools in Antigravity."""

from pathlib import Path

if __package__:
    from .adapter import Adapter
    from edsl.harnesses.mcp_forms.service import main
else:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mcp_forms"))
    from adapter import Adapter
    from service import main

if __name__ == "__main__":
    main(Adapter, "Antigravity")
