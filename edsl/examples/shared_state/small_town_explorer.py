"""Build a self-contained visual explorer of saved 25-resident town runs."""

import base64
import io
import json
from pathlib import Path
import shlex
from zipfile import ZIP_DEFLATED, ZipFile

from edsl.sharedstate import Simulation, SimulationResults
from edsl.sharedstate.simulation import memory
from .small_town import STEPS, streets


def summarize(result):
    """Count awareness, ties and actual presence separately from intentions."""
    last = result.rows["runs"][0]
    n = len(last["place"])
    return dict(
        residents=n,
        aware=sum(map(bool, last["invited_by"])),
        campaign=sum(map(bool, last["news_from"])),
        ties=sum(map(len, last["contacts"])) // 2,
        intended=sum(last["going"]),
        present=sum(last["present"]),
        arrived_with_rsvp=sum(
            here and opted for here, opted in zip(last["present"], last["going"])
        ),
        informed_at_cafe=sum(
            here and bool(source)
            for here, source in zip(last["present"], last["invited_by"])
        ),
        changed_destination=sum(
            opted and day["Evening"] != "Cafe"
            for opted, day in zip(last["going"], last["agenda"])
        ),
        reflections=sum(
            d["question"] == "reflection" for d in result.rows["decisions"]
        ),
        decisions=len(result.rows["decisions"]),
    )


def compact(result):
    """Keep one memory log per resident and expose only the prefix seen at a tick."""
    rows = result.rows["rounds"]
    if len(rows) != 2 * STEPS + 1 or result.rows["runs"][0]["rejections"]:
        raise ValueError("Expected a completed two-day town run")
    logs = rows[-1]["memories"]
    frames = []
    for row in rows:
        t = row["round"] - 1
        offset = max(0, t) % STEPS
        # The first frame is setup. The next 98 are post-tick snapshots.
        if any(
            mem != log[: len(mem)]
            for mem, log in zip(row["memories"], logs, strict=True)
        ):
            raise ValueError("Memory stream must be append-only")
        frames.append(
            dict(
                day=1 + max(0, t) // STEPS,
                time="Setup" if t < 0 else f"{8+offset//4:02d}:{15*(offset%4):02d}",
                lengths=list(map(len, row["memories"])),
                decisions=[],
                **{
                    k: row[k]
                    for k in (
                        "place",
                        "destination",
                        "agenda",
                        "invited_by",
                        "news_from",
                        "going",
                        "contacts",
                        "other",
                        "present",
                    )
                },
            )
        )
    for d in result.rows["decisions"]:
        frames[d["round"]]["decisions"].append(d)
    return dict(frames=frames, logs=logs, summary=summarize(result))


def bundle(sources, runs):
    stream = io.BytesIO()
    with ZipFile(stream, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("harbor/__init__.py", "")
        for name, text in sources.items():
            archive.writestr(
                ("reference/" if name == "memory.py" else "harbor/") + name, text
            )
        guide = [
            "# Harbor town",
            "Run from this directory using the same EDSL checkout and Rust. Live runs require the specified model in local Ollama.",
        ]
        for r in runs:
            guide.append(
                "## "
                + r["label"]
                + "\n\n```sh\n"
                + r["commands"].replace("edsl.examples.shared_state.", "harbor.")
                + "\n```"
            )
        archive.writestr("README.md", "\n\n".join(guide))
    return base64.b64encode(stream.getvalue()).decode("ascii")


def build(root=Path("artifacts/small-town")):
    root = Path(root)
    here = Path(__file__)
    files = [
        here,
        here.with_name("small_town.py"),
        Path(memory.__file__),
        here.with_name("town_explorer.html.j2"),
        here.with_name("small_town.js"),
    ]
    sources = {p.name: p.read_text(encoding="utf-8") for p in files}
    runs = []
    people = {}
    for folder in ("live", "no-reflection", "scripted"):
        directory = root / folder
        if not (directory / "result.json").is_file():
            continue
        plan = Simulation.from_json((directory / "plan.json").read_text())
        result = SimulationResults.from_json((directory / "result.json").read_text())
        members = plan.machines["residents"].members
        roster = {p["name"]: [p["bio"], p["home"]] for p in members}
        if runs and roster != people:
            raise ValueError("Compare runs with identical residents")
        people = roster
        first = result.rows["decisions"][0]
        model = first["model"]
        args = [
            "python",
            "-m",
            "edsl.examples.shared_state.small_town",
            "--seed",
            str(plan.seed),
        ]
        if model != "test":
            args.extend(["--ollama", model])
        if folder == "no-reflection":
            args.append("--no-reflection")
        args.extend(["--output", f"artifacts/small-town/{folder}"])
        commands = (
            shlex.join(args)
            + "\npython -m edsl.examples.shared_state.small_town_explorer"
        )
        label = (
            "Scripted test"
            if model == "test"
            else model
            + (" · No reflection" if folder == "no-reflection" else " · Live run")
        )
        runs.append(dict(label=label, commands=commands, **compact(result)))
        (directory / "summary.json").write_text(
            json.dumps(runs[-1]["summary"], indent=2)
        )
    if not runs:
        raise ValueError(
            "Save a simulation under live, no-reflection or scripted first"
        )
    data = dict(
        runs=runs,
        people=people,
        points=streets()[0],
        sources=sources,
        archive=bundle(sources, runs),
    )
    # Both explorers share the canvas, sprites, controls and offline code viewer.
    template = sources["town_explorer.html.j2"]
    before, rest = template.split("// BEGIN SCENE PLAYER")
    _, after = rest.split("// END SCENE PLAYER")
    page = before + sources["small_town.js"] + after
    page = page.replace("LANTERN WALK", "HARBOR  TOWN").replace(
        "Lantern Walk", "Harbor Town"
    )
    payload = json.dumps(data, allow_nan=False, separators=(",", ":")).replace(
        "<", r"\u003c"
    )
    output = root / "index.html"
    output.write_text(page.replace("__TOWN_DATA__", payload), encoding="utf-8")
    return output


if __name__ == "__main__":
    print(build())
