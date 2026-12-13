"""Balanced and uniform treatments nested inside field-writing arms."""

from collections import Counter
from uuid import uuid4
from pathlib import Path
from tempfile import gettempdir

from edsl.sharedstate import SQLiteStateBackend, SharedStateMap

import pytest
from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_balanced_allocation import run
from tests.surveys.test_qsf_native_randomization import instrument, randomizer


def group(name, field, value, body):
    write = {
        "Type": "EmbeddedData", "FlowID": f"FL_write_{name}",
        "EmbeddedData": [{"Field": field, "Type": "Custom", "Value": value}],
    }
    return {"Type": "Group", "FlowID": f"FL_arm_{name}", "Flow": [write, body]}


def source(even=True):
    data = instrument([["a0"], ["a1"], ["b0"], ["b1"], ["closing"]])
    root = data["SurveyElements"][-1]["Payload"]
    blocks = root["Flow"]
    arms = []
    for i, letter in enumerate("ab"):
        inner = randomizer(
            [group(letter + str(j), "Scale", f"{letter}{j}", blocks[i*2+j]) for j in range(2)],
            name=f"FL_inner_{letter}", SubSet=1, EvenPresentation=even,
        )
        arms.append(group(letter, "Order", letter, inner))
    root["Flow"] = [randomizer(arms, name="FL_outer", SubSet=1, EvenPresentation=True), blocks[4]]
    data["SurveyElements"][4]["Payload"]["QuestionText"] = "Assigned ${e://Field/Order} ${e://Field/Scale}"
    return data


@pytest.mark.parametrize("even", [True, False])
def test_only_reached_children_draw_and_later_fields_survive_reload(tmp_path, even):
    scope = "nested_" + uuid4().hex
    report = import_qsf(source(even), allocation_scope=scope)
    assert not report.diagnostics
    path = tmp_path / "nested.ep"
    report.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    outer, left, right = report.assignments
    assert [a["flow_id"] for a in report.assignments] == ["FL_outer", "FL_inner_a", "FL_inner_b"]
    ids = [f"r{i}" for i in range(8)]
    draws = {}
    for row in run(survey, ids):
        i = int(row.answer[outer["question"]])
        child, other = (left, right) if i == 0 else (right, left)
        key = "question" if even else "draw"
        assert row.answer.get(other[key]) is None
        value = row.answer[child[key]]
        j = int(value) if even else int(value * 2)
        letter = "ab"[i]
        selected = letter + str(j)
        assert row.answer[outer["fields"]["Order"]] == letter
        assert row.answer[right["fields"]["Scale"]] == selected
        assert [k for k in ("a0", "a1", "b0", "b1") if row.answer.get(k)] == [selected]
        assert row.answer["closing"] == "ok"
        draws[row.agent.traits["respondent_id"]] = (i, j)
    assert Counter(i for i, _ in draws.values()) == {0: 4, 1: 4}
    if even:
        assert Counter(draws.values()) == {(i, j): 2 for i in range(2) for j in range(2)}
        for row in run(Survey.git.load(path, sync_coop=False), ids[:4]):
            i, j = draws[row.agent.traits["respondent_id"]]
            assert row.answer[outer["question"]] == str(i)
            assert row.answer[(left, right)[i]["question"]] == str(j)
        for plan, n in ((outer, 4), (left, 2), (right, 2)):
            step = survey._state_before_writes[plan["question"]][0]
            backend = SQLiteStateBackend(
                SharedStateMap(step.definition, state_id=step.state_id),
                Path(gettempdir()) / "edsl-shared-state" / f"{step.state_id}.sqlite3",
            )
            state = backend.snapshot(scope).state[plan["machine"]]
            assert state["counts"] == {"0": n, "1": n}
            assert len(state["assignments"]) == 2 * n


@pytest.mark.parametrize("fault", ["unknown", "empty", "dynamic", "external", "misplaced"])
def test_incomplete_nested_draw_does_not_allocate_outer_arm(fault):
    data = source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    group_node = flow[0]["Flow"][1]["Flow"][1]["Flow"][1]
    write, block = group_node["Flow"]
    if fault == "unknown":
        group_node["Unsupported"] = True
    elif fault == "empty":
        write["EmbeddedData"] = []
    elif fault == "dynamic":
        write["EmbeddedData"][0]["Value"] = "${e://Field/other}"
    elif fault == "external":
        flow.append(dict(write, FlowID="FL_other"))
    else:
        group_node["Flow"] = [block, write]
    result = import_qsf(data, allocation_scope="negative")
    assert any(d.feature == "Randomizer" and d.source_id == "FL_outer" for d in result.diagnostics)
    assert not any(a["flow_id"] == "FL_outer" for a in result.assignments)
