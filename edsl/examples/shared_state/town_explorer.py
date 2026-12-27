"""Package saved town plans and runs into a single offline replay."""

from base64 import b64encode
from io import BytesIO
import json
from pathlib import Path
from shlex import join
from zipfile import ZIP_DEFLATED, ZipFile

from edsl.sharedstate import Simulation, SimulationResults
from edsl.sharedstate.simulation import memory
from .generative_town import CONTACTS, PEOPLE


def timeline(plan, result):
    """Summarize setup and simultaneous encounters, retaining every decision."""
    frames = []
    contacts = iter(CONTACTS)
    meeting = None
    for snapshot in plan.replay_steps(result):
        (event,) = snapshot["events"]
        name, command = event["machine"], event["command"]
        if command == "start":
            continue
        if command == "organize":
            hour, place, a, b = 0, "Pier", name, None
        if command == "meet":
            if meeting is None:
                meeting = name
                continue
            hour, place, a, b = next(contacts)
            if (meeting, name, event["inputs"]["time"]) != (a, b, hour):
                raise ValueError("Encounter does not match the town map")
            meeting = None
            name = a
        frames.append(
            dict(
                hour=hour,
                place=place,
                a=a,
                b=b,
                focus=name,
                command=command,
                step=snapshot["step"],
                round=snapshot["round"],
                decision=next(iter(snapshot["decisions"]), None),
                states={k: v[0] for k, v in snapshot["states"].items()},
            )
        )
    return frames


def run_commands(folder, model, package="edsl.examples.shared_state"):
    """Generate the two shell commands for this recorded variant."""
    args = ["python", "-m", f"{package}.generative_town"]
    if folder != "scripted":
        if not model:
            raise ValueError("A live town run requires a recorded model name")
        args.extend(["--ollama", model])
    if folder == "no-reflection":
        args.append("--no-reflection")
    args.extend(["--output", f"artifacts/generative-town/{folder}"])
    return join(args) + "\n" + join(["python", "-m", f"{package}.town_explorer"])


def source_archive(sources, runs):
    """Export a standalone example package for the same EDSL installation."""
    guide = [
        "# Lantern Walk",
        "Use Python with the EDSL checkout that built this explorer and Rust "
        "with Cargo. Run the commands from the directory containing this file.",
        "The scripted example runs locally. Live variants also require Ollama "
        "with the named model installed. New model answers can differ.",
        "Open artifacts/generative-town/index.html after building. "
        "reference/memory.py shows the MemoryStream implementation in EDSL.",
    ]
    for run in runs:
        commands = run_commands(run["folder"], run["model"], "lantern_walk")
        guide.append(f"## {run['label']}\n\n```sh\n{commands}\n```")
    buffer = BytesIO()
    with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("README.md", "\n\n".join(guide) + "\n")
        archive.writestr("lantern_walk/__init__.py", "")
        for name, text in sources.items():
            directory = "reference" if name == "memory.py" else "lantern_walk"
            archive.writestr(f"{directory}/{name}", text)
    return b64encode(buffer.getvalue()).decode("ascii")


def build(root=Path("artifacts/generative-town")):
    root = Path(root)
    data = dict(people=PEOPLE, runs=[])
    for folder in ("reflection", "no-reflection", "scripted"):
        directory = root / folder
        if not directory.is_dir():
            continue
        plan = Simulation.from_json((directory / "plan.json").read_text())
        result = SimulationResults.from_json((directory / "result.json").read_text())
        frames = timeline(plan, result)
        model = next((f["decision"]["model"] for f in frames if f["decision"]), None)
        label = "Scripted · All invite"
        if folder != "scripted":
            label = f"{model or 'Local model'} · Reflection " + (
                "on" if folder == "reflection" else "off"
            )
        data["runs"].append(
            dict(
                label=label,
                frames=frames,
                folder=folder,
                model=model,
                commands=run_commands(folder, model),
            )
        )
    if not data["runs"]:
        raise ValueError("Save a town run under reflection, no-reflection or scripted")
    here = Path(__file__)
    sources = {
        path.name: path.read_text(encoding="utf-8")
        for path in (
            here.with_name("generative_town.py"),
            Path(memory.__file__),
            here,
            here.with_name("town_explorer.html.j2"),
        )
    }
    data["sources"] = sources
    data["archive"] = source_archive(sources, data["runs"])
    template = sources["town_explorer.html.j2"]
    payload = json.dumps(data, allow_nan=False, ensure_ascii=True).replace(
        "<", r"\u003c"
    )
    page = root / "index.html"
    page.write_text(template.replace("__TOWN_DATA__", payload), encoding="utf-8")
    return page


if __name__ == "__main__":
    print(build())
