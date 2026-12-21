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


def field_tree(*, even=True, direct=False):
    data = instrument([["start"], ["closing"]])
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]

    def write(value):
        return {
            "Type": "EmbeddedData",
            "FlowID": f"FL_write_{value}",
            "EmbeddedData": [{"Field": "group", "Type": "Custom", "Value": value}],
        }

    def inner(name):
        return randomizer(
            [write(name + "0"), write(name + "1")],
            name="FL_" + name,
            SubSet=1,
            EvenPresentation=even,
        )

    flow.insert(
        1,
        randomizer(
            [write("a") if direct else inner("a"), inner("b")],
            name="FL_parent",
            SubSet=1,
            EvenPresentation=True,
        ),
    )
    data["SurveyElements"][1]["Payload"]["QuestionText"] = "Group ${e://Field/group}"
    return data


@pytest.mark.parametrize("even", [True, False])
@pytest.mark.parametrize("direct", [True, False])
def test_pick_one_keeps_each_child_draw_as_one_alternative(even, direct):
    report = import_qsf(
        field_tree(even=even, direct=direct), allocation_scope=uuid4().hex
    )
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    parent, *children = report.assignments
    final = children[-1]["fields"]["group"]
    seen = Counter()
    for row in run(survey, [f"person{i}" for i in range(8)]):
        i = int(row.answer[parent["question"]])
        expected = "a"
        for child in children:
            letter = child["flow_id"][-1]
            value = row.answer.get(child["question" if even else "draw"])
            if letter == "ab"[i]:
                expected = letter + str(int(value) if even else int(value * 2))
            else:
                assert value is None
        assert row.answer[final] == expected
        assert row.answer["closing"] == "ok"
        seen[expected] += 1
    assert sum(n for key, n in seen.items() if key.startswith("b")) == 4
    if even:
        assert seen == (
            {"a": 4, "b0": 2, "b1": 2}
            if direct
            else {"a0": 2, "a1": 2, "b0": 2, "b1": 2}
        )


@pytest.mark.parametrize("fault", ["later", "dynamic", "unknown", "duplicate", "count"])
def test_reject_ambiguous_field_trees_before_installing_parent(fault):
    data = field_tree()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    left, right = flow[1]["Flow"]
    leaf = right["Flow"][1]
    if fault == "later":
        flow.append(dict(leaf, FlowID="FL_later"))
    elif fault == "dynamic":
        leaf["EmbeddedData"][0]["Value"] = "${e://Field/other}"
    elif fault == "unknown":
        leaf["Unrecognized"] = True
    elif fault == "duplicate":
        right["FlowID"] = left["FlowID"]
    else:
        right["SubSet"] = 2
    report = import_qsf(data, allocation_scope="reject")
    assert any(
        d.feature == "Randomizer" and d.source_id == "FL_parent"
        for d in report.diagnostics
    )
    assert not any(p["flow_id"] == "FL_parent" for p in report.assignments)


@pytest.mark.parametrize("parent_even", [False, True])
def test_skipped_sparse_draw_preserves_last_column_and_skips_unreached_writes(
    parent_even,
):
    data = field_tree()
    parent = data["SurveyElements"][-1]["Payload"]["Flow"][1]
    parent["EvenPresentation"] = parent_even
    for arm in parent["Flow"]:
        arm["Flow"][0]["EmbeddedData"][0]["Field"] = "other"
    report = import_qsf(data, allocation_scope=uuid4().hex)
    assert not report.diagnostics
    outer, left, right = report.assignments
    survey = Survey.from_dict(report.survey.to_dict())
    assert not outer["fields"]
    assert left["eligibility"] and right["eligibility"]
    for row in run(survey, [f"r{i}" for i in range(6)]):
        side = (
            int(row.answer[outer["question"]])
            if parent_even
            else int(row.answer[outer["draw"]] * 2)
        )
        child = (left, right)[side]
        skipped = (right, left)[side]
        assert row.answer.get(skipped["question"]) is None
        selected = int(row.answer[child["question"]])
        expected = "ab"[side] + str(selected)
        assert row.answer[right["fields"]["group"]] == (expected if selected else "")
        assert row.answer[right["fields"]["other"]] == ("" if selected else expected)
