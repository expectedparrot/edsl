"""No external calls. Synthetic participants test visibility and scorekeeping."""

import json
import pytest
from edsl.sharedstate import Runtime
from examples.information_cascades.pilot import (
    PATHS,
    RULES,
    execute,
    machine,
    prepare,
    read,
    save,
)
from examples.information_cascades.analyze import replay, majority


def choose(req):
    view = req["view"]
    color = majority(view.get("predictions", [])) or view["my_draw"]
    if "draws" in view:
        color = majority(view["draws"] + [view["my_draw"]]) or view["my_draw"]
    return json.dumps(dict(prediction=color))


def test_turn_guard_and_machine_diffs():
    rt = Runtime()
    machines = [machine(PATHS[0], r) for r in RULES]
    m = machines[0]
    s = rt.initial_state(m)
    bad = rt.execute(m, s, "predict", {"prediction": "B"}, current={"name": "Agent2"})
    assert bad.state == s and bad.event["reason_code"] == "wrong_actor"
    defs = [x.to_dict() for x in machines]
    views = [obj.pop("view") for obj in defs]
    assert defs[0] == defs[1] == defs[2]
    assert [set(v) for v in views] == [
        {"my_draw"},
        {"my_draw", "predictions"},
        {"my_draw", "predictions", "draws"},
    ]


def test_full_panel(tmp_path):
    root = tmp_path / "test"
    prepare(root, "stub", False)
    for path in PATHS:
        for rule in RULES:
            execute(path, rule, root, choose)
    summary, events = replay(root)
    stats = summary["by_rule"]
    assert len(events) == 132
    assert stats["private"]["against_draw"] == 0
    assert stats["private"]["changed_on_flip"] == 8
    assert stats["choices"]["signature"] == 2
    assert stats["transparent"]["persistent"] == 0
    assert stats["transparent"]["final_with_evidence"] == 4
    assert stats["transparent"]["changed_on_repeat"] == 0
    file = root / PATHS[0] / "choices.json"
    log = read(file)
    log["events"][3]["request"]["view"]["my_draw"] = "X"
    save(file, log)
    with pytest.raises(ValueError, match="Input mismatch"):
        replay(root)


def test_branches_and_resume(tmp_path):
    root = tmp_path / "test"
    prepare(root, "stub", False)
    calls = []

    def decide(req):
        if len(calls) == 5:
            raise RuntimeError("stop")
        calls.append(req)
        return choose(req)

    with pytest.raises(RuntimeError, match="stop"):
        execute(PATHS[0], "choices", root, decide)
    new = []

    def more(req):
        new.append(req)
        return choose(req)

    result = execute(PATHS[0], "choices", root, more)
    assert len(new) == 6 and len(result["events"]) == 11
    assert new[0]["view"]["predictions"] == list("RRR")
    assert len(result["state"]["draws"]) == 7
