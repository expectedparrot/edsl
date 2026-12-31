"""A full shuffle changes order, while reached treatment draws select membership."""

from collections import Counter
from copy import deepcopy

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_balanced_allocation import run
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_piped_writes import write


def source():
    data = instrument([[name] for name in ("base", "north", "south", "a", "b", "c", "d", "end")])
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]

    def draw(tag, steps):
        return randomizer([
            dict(Type="Group", FlowID=f"FL_{tag}_{i}", Flow=arm) for i, arm in enumerate(steps)
        ], "FL_" + tag, SubSet=1, EvenPresentation=True)

    site = draw("site", [[write(k, site=k), page] for k, page in zip(("north", "south"), flow[1:3])])
    parent = draw("parent", [
        [write("group" + str(i), group=str(i)), draw("child" + str(i), [
            [flow[3+j], write("item" + str(j), item=str(j))] for j in (2*i, 2*i+1)
        ])] for i in range(2)
    ])
    flow[:] = [randomizer([flow[0], site, parent], EvenPresentation=True), flow[-1]]
    return data


def test_independent_allocations_travel_with_their_pages(tmp_path):
    data = source()
    original = deepcopy(data)
    report = import_qsf(data, allocation_scope="section_test")
    assert data == original and not report.diagnostics
    path = str(tmp_path / "nested.ep")
    report.survey.save(path)
    survey = Survey.load(path)
    draws = {a["flow_id"]: a for a in report.assignments if a["kind"] == "balanced_allocation"}
    assert len(draws) == 4
    last = draws["FL_child1"]["fields"]["item"]
    assert draws["FL_child1"]["alternatives"][1]["fields_flow_ids"] == ["FL_write_item3"]
    for seed in range(12):
        order = survey.draw_question_plan(order_seed=seed)["order"]
        assert order[-1] == "end"
        assert order.index("d") < order.index(last)
    seen = Counter()
    for result in run(survey, [f"r{i}" for i in range(8)]):
        answers = result.answer
        group = int(answers[draws["FL_parent"]["question"]])
        child = draws["FL_child" + str(group)]
        assert answers.get(draws["FL_child" + str(1 - group)]["question"]) is None
        item = 2 * group + int(answers[child["question"]])
        assert int(answers[last]) == item
        assert [k for k in "abcd" if answers.get(k)] == ["abcd"[item]]
        region = answers[draws["FL_site"]["fields"]["site"]]
        assert [k for k in ("north", "south") if answers.get(k)] == [region]
        assert answers["base"] == answers["end"] == "ok"
        seen[item] += 1
    assert seen == {0: 2, 1: 2, 2: 2, 3: 2}


@pytest.mark.parametrize("conflict", ["read", "write", "no_scope", "duplicate_id"])
def test_shuffle_requires_independent_treatments(conflict):
    data = source()
    elements = data["SurveyElements"]
    members = elements[-1]["Payload"]["Flow"][0]["Flow"]
    if conflict == "read":
        elements[0]["Payload"]["QuestionText"] = "Read ${e://Field/site}"
    elif conflict == "write":
        for group in members[1]["Flow"]:
            group["Flow"][0]["EmbeddedData"][0]["Field"] = "item"
    elif conflict == "duplicate_id":
        members[1]["FlowID"] = members[2]["FlowID"]
    report = import_qsf(data, allocation_scope=None if conflict == "no_scope" else "test")
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
    assert not any(a["kind"] == "block_order" for a in report.assignments)
