"""Render an offline viewer from the saved default-size suite, without rerunning it."""

import json
from pathlib import Path

from . import MODELS


def render(directory):
    data = {}
    for name in MODELS:
        folder = directory / name
        data[name] = json.loads((folder / "results.json").read_text())["rounds"]
    network = json.loads((directory / "virus_on_network" / "plan.json").read_text())
    data["links"] = [row["near"] for row in network["machines"]["nodes"]["members"]]
    template = Path(__file__).with_name("viewer.html.in").read_text()
    if not all((directory / name / "rust/src/plan.rs").exists() for name in MODELS):
        template = template.replace(
            '<a id="rust">Rust</a> · ', '<a id="rust" hidden>Rust</a>'
        )
    encoded = json.dumps(data, separators=(",", ":"), allow_nan=False).replace(
        "<", r"\u003c"
    )
    path = directory / "index.html"
    path.write_text(template.replace("/*DATA*/", encoded), encoding="utf-8")
    return path


if __name__ == "__main__":
    import sys

    print(render(Path(sys.argv[1])))
