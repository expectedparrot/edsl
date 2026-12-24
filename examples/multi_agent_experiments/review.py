"""Self-contained operator report. Participant text is displayed as text only."""

import json
from pathlib import Path

from .runner import read


def render(root):
    config = read(root / "design.json")
    summary = read(root / "summary.json")
    cases = {}
    for task, info in summary.items():
        cases[task] = []
        for i in range(config["pairs"]):
            folder = root / task / f"{i:04d}"
            pair = read(folder / "pair.json")
            pair["diff"] = (folder / "policy.diff").read_text(encoding="utf-8")
            for arm in (info["control"], info["treatment"]):
                log = read(folder / f"{arm}.json")
                pair[arm] = dict(
                    metrics=log["metrics"],
                    events=[
                        dict(
                            agent=e["request"]["agent"],
                            phase=e["request"]["phase"],
                            view=e["request"]["view"],
                            raw=e["raw"],
                            error=e["reason"],
                        )
                        for e in log["events"]
                    ],
                )
            cases[task].append(pair)
    html = Path(__file__).with_name("review.html.in").read_text(encoding="utf-8")
    payload = json.dumps(
        [config, summary, cases], separators=(",", ":"), allow_nan=False
    )
    path = root / "index.html"
    path.write_text(
        html.replace("__DATA__", payload.replace("<", r"\u003c")), encoding="utf-8"
    )
    return path
