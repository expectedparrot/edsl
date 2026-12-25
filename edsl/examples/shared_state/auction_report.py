"""Build an offline comparison after running auction_scm with --paper and --ollama."""

import csv
import json
from pathlib import Path

from jinja2 import Template

from edsl.sharedstate import FittedSCM, SCM
from .auction_scm import LEVELS


def build(root=Path("artifacts/auction-scm")):
    def read(name):
        return json.loads((root / f"{name}.json").read_text())

    with (root / "figure.csv").open() as stream:
        points = [
            {k: float(v) if v else None for k, v in r.items()}
            for r in csv.DictReader(stream)
        ]
    fitted = FittedSCM.from_dict(read("figure_fit"))
    proposal = SCM.from_dict(read("proposal"))
    if proposal.paths != fitted.scm.paths:
        raise ValueError("Review differing paths before comparison")
    runs = read("model_runs")["runs"]
    policies = read("strategy_runs")["decisions"]
    archive = read("archive") if (root / "archive.json").exists() else {}
    files = ["auction_scm.py", "auction_figure.py", "replication_check.py"]
    source = {name: Path(__file__).with_name(name).read_text() for name in files}

    def eq(name):
        return read(name + "_fit")["equations"]["final_price"]

    html = Template(
        Path(__file__).with_suffix(".html.j2").read_text(), autoescape=True
    ).render(
        points=points,
        levels=LEVELS,
        model=policies[0]["model"],
        runs=runs,
        matches=sum(p["answer"] == p["scenario"]["budget"] for p in policies),
        proposals=proposal.paths["final_price"],
        text=proposal.hypothesis.text,
        observed=eq("figure"),
        clock=eq("model"),
        theory=eq("theory"),
        scores=read("scores"),
        source=source,
        archive=archive,
    )
    output = root / "index.html"
    output.write_text(html)
    return output


if __name__ == "__main__":
    print(build())
