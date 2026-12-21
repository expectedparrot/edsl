"""Package replay data and the local explorer assets in a single offline page."""

from __future__ import annotations

import json
from copy import deepcopy
from itertools import product
from pathlib import Path

from .explorer import Explorer

ASSETS = Path(__file__).with_name("explorer_assets")


def offline_html(source, *, runs=None, report=None):
    """Embed local data only. Never interpret survey content as HTML or script."""
    info = source.info()
    info["scripted"] = False
    variants = []
    if runs is None:
        events = source.simulate(auto=True)
        if not events:
            raise ValueError("No events to export")
        if (
            source.mode == "survey"
            and events[-1]["kind"] == "question"
            and "answer" not in events[-1]
        ):
            raise ValueError(
                "Supply answers with --people to export a complete survey, or export a partial path from the browser."
            )
        runs = [{"events": events, "position": 0}]
        if source.parallel:
            spec = source.parallel
            options = [e["options"] for e in events if e["label"] == spec.question]
            for a, b, leader in product(*options, range(2)):
                pair = deepcopy(source.people)
                for i, answer in enumerate((a, b)):
                    pair[i]["answers"][spec.question] = answer
                    pair[i]["traits"]["turn"] = int(i != leader)
                variants.append(
                    dict(choices=[a, b], leader=leader, events=source.simulate(pair))
                )
    else:
        # A randomized trace is not the two-phase schedule of the parallel demo.
        info["parallel"] = False
    if info["people"] and not info["parallel"]:
        # Do not embed unrelated agent traits, scenarios or future answers.
        info["people"] = [
            {
                "traits": {
                    k: v
                    for k, v in p.get("traits", {}).items()
                    if k in ("respondent_id", "buyer_id", "bidder_id", "name", "role")
                },
                "round": p.get("round", 1),
            }
            for p in info["people"]
        ]
    payload = json.dumps(
        dict(info=info, runs=runs, variants=variants, report=report),
        ensure_ascii=True,
        allow_nan=False,
        default=str,
        separators=(",", ":"),
    ).replace("<", r"\u003c")
    html = (ASSETS / "index.html").read_text(encoding="utf-8")
    style = (ASSETS / "style.css").read_text(encoding="utf-8")
    script = (ASSETS / "app.js").read_text(encoding="utf-8")
    html = html.replace(
        '<link rel="stylesheet" href="style.css" />', f"<style>{style}</style>"
    )
    html = html.replace(
        '<script defer src="app.js"></script>',
        """<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">""",
    )
    return html.replace(
        "</body>",
        f'<script type="application/json" id="recording">{payload}</script><script>{script}</script></body>',
    )


def write_replay(source, output, **kwargs):
    from edsl.cli_shared import prepare_private_file

    path = Path(output)
    if path.suffix.lower() != ".html":
        raise ValueError("Use an .html output path")
    page = offline_html(source, **kwargs)
    prepare_private_file(path).write_text(page, encoding="utf-8")
    return str(path.resolve())


def export_html(source, output, *, people=None):
    """Export a survey, Jobs, Results or Explorer to a portable HTML replay."""
    explorer = (
        source if isinstance(source, Explorer) else Explorer(source, people=people)
    )
    return write_replay(explorer, output)
