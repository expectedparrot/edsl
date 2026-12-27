"""Machine-local retrieval, model boundaries and replay."""

from base64 import b64decode
from io import BytesIO
import json
import os
from pathlib import Path
from zipfile import ZipFile

import pytest

from edsl.examples.shared_state.generative_town import PEOPLE, resident, town
from edsl.sharedstate import MemoryStream, Simulation, SimulationResults

rust = pytest.mark.skipif(os.getenv("EDSL_TEST_RUST") != "1", reason="requires Rust")


def test_memory_config():
    with pytest.raises(ValueError, match="identifier"):
        MemoryStream("not a name")
    stream = MemoryStream()
    for bad in (0, -1, True, float("inf")):
        with pytest.raises(ValueError, match="limit"):
            stream.recall("work", now=2, limit=bad)
        with pytest.raises(ValueError, match="half-life"):
            stream.recall("work", now=2, half_life=bad)


def test_private_log_and_reflection():
    with resident(2).session() as person:
        assert person.render_view()["context"] == []
        person.execute("start", {"plan": "Read"})
        person.execute("meet", {"note": "Saw a neighbor", "time": 9})
        assert not person.render_view()["ready"]
        person.execute("hear", {"sender": "Ada", "words": "Join me!"})
        before = person.render_view()
        assert before["ready"]
        assert [m["id"] for m in before["context"]] == [2, 0]
        assert before["memories"][1]["time"] == 9
        person.execute("reflect", {"thought": "I can read tomorrow."})
        after = person.render_view()
        assert not after["ready"]
        assert after["memories"][-1]["sources"] == [2, 0]
        assert after["context"][1]["kind"] == "reflection"
        assert len(after["memories"]) == 4


def test_no_knowledge_no_inference_and_no_reflection():
    contacts = [(8, "Cafe", "Ben", "Dev"), (9, "Bakery", "Ada", "Ben")]
    result = town(reflection=False, contacts=contacts).run()
    assert [d["question"] for d in result.rows["decisions"]] == [
        "offer",
        "speak",
        "revise",
    ]
    final = result.rows["runs"][0]
    assert final["Ben_heard_from"] == "Ada"
    assert final["Dev_heard_from"] == ""
    assert not final["Dev_attending"]
    assert all("lantern" not in m["text"] for m in final["Dev_memories"])


@rust
def test_town_compiles_and_replays_without_model_calls(monkeypatch):
    from edsl.sharedstate.simulation.decisions import Decisions

    plan = Simulation.from_json(town().to_json())
    result = plan.run(backend="rust")
    final = result.rows["runs"][0]
    assert final["rejections"] == 0
    assert [final[f"{p}_heard_from"] for p in PEOPLE] == [
        "self",
        "Ada",
        "Ada",
        "Ben",
        "Cleo",
    ]
    assert len(result.rows["decisions"]) == 16
    for d in result.rows["decisions"]:
        assert len(d["scenario"]["memories"]) <= 4
        if d["question"] == "revise":
            assert any(m["kind"] == "reflection" for m in d["scenario"]["memories"])
    monkeypatch.setattr(
        Decisions, "_infer", lambda *a: pytest.fail("unexpected inference")
    )
    assert (
        plan.run(replay=SimulationResults.from_json(result.to_json())).rows
        == result.rows
    )


def test_offline_steps_preserve_history_and_check_outputs(monkeypatch, tmp_path):
    from edsl.sharedstate.simulation.decisions import Decisions
    from edsl.examples.shared_state.town_explorer import build, timeline

    plan = town()
    result = plan.run()
    monkeypatch.setattr(
        Decisions, "_infer", lambda *a: pytest.fail("unexpected inference")
    )
    frames = plan.replay_steps(result)
    assert frames[0]["round"] == 0
    assert len(frames[0]["states"]["Ada"][0]["memories"]) == 1
    assert not frames[0]["states"]["Ben"][0]["memories"]
    steps = timeline(plan, result)
    assert len(steps) == 26
    assert steps[3]["command"] == "speak"
    assert not steps[3]["states"]["Ben"]["heard_from"]
    assert steps[4]["states"]["Ben"]["heard_from"] == "Ada"
    assert steps[5]["decision"]["question"] == "reflect"
    assert steps[-1]["states"]["Elle"]["attending"]
    assert not result.rows["events"]
    folder = tmp_path / "scripted"
    folder.mkdir()
    (folder / "plan.json").write_text(plan.to_json())
    (folder / "result.json").write_text(result.to_json())
    html = build(tmp_path).read_text()
    payload, _ = json.JSONDecoder().raw_decode(html.split("const data = ", 1)[1])
    assert payload["runs"][0]["label"] == "Scripted · All invite"
    assert payload["runs"][0]["frames"] == steps
    assert "--ollama" not in payload["runs"][0]["commands"]
    from edsl.examples.shared_state import generative_town

    sources = payload["sources"]
    assert sources["generative_town.py"] == Path(generative_town.__file__).read_text()
    assert "__TOWN_DATA__" in sources["town_explorer.html.j2"]
    assert html.count("</script>") == 1
    with ZipFile(BytesIO(b64decode(payload["archive"]))) as archive:
        for name, text in sources.items():
            directory = "reference" if name == "memory.py" else "lantern_walk"
            assert archive.read(f"{directory}/{name}").decode() == text
        assert b"python -m lantern_walk.generative_town" in archive.read("README.md")
    result.rows["runs"][0]["Ada_attending"] = False
    with pytest.raises(ValueError, match="final outputs"):
        plan.replay_steps(result)
    with pytest.raises(TypeError):
        plan.replay_steps(None)


def test_report_escapes_private_data(tmp_path):
    plan = town(contacts=[(9, "</script>", "Ada", "Ben")])
    result = plan.run()
    report = result.decision_report(
        tmp_path / "test.html", title="<script>"
    ).read_text()
    assert "&lt;/script&gt;" in report and "&lt;script&gt;" in report


def test_run_commands_match_variant():
    from shlex import split
    from edsl.examples.shared_state.town_explorer import run_commands

    model = "local model"
    for folder in ("scripted", "reflection", "no-reflection"):
        command, build = run_commands(folder, model).splitlines()
        args = split(command)
        assert ("--no-reflection" in args) == (folder == "no-reflection")
        assert ("--ollama" in args) == (folder != "scripted")
        if folder != "scripted":
            assert args[args.index("--ollama") + 1] == model
        assert args[-1] == f"artifacts/generative-town/{folder}"
        assert build == "python -m edsl.examples.shared_state.town_explorer"
