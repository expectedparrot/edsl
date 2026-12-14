"""Exposure-dependent values after nested, balanced block draws."""

import json

from click.testing import CliRunner
import pytest

from edsl import Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_balanced_allocation import run
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_piped_writes import write
from tests.surveys.test_qsf_stratified_allocation import branch


def exposure(name, tag, *, negative=False, **fields):
    qid = "QID" + name
    node = branch(qid, 1, [write(tag, **fields)], "FL_if_" + tag)
    node["BranchLogic"]["0"]["0"].update(
        Operator="NotDisplayed" if negative else "Displayed",
        ChoiceLocator=f"q://{qid}/DisplayableQuestion/1",
    )
    return node


def source():
    data = instrument([[q] for q in ("red", "blue", "price", "quality", "plain", "end")])
    elements = data["SurveyElements"]
    for element in elements[:2]:
        element["Payload"].update(QuestionType="DB", Selector="TB")
    flow = elements[-1]["Payload"]["Flow"]
    stimulus = randomizer(flow[:2], "FL_color", SubSet=1, EvenPresentation=True)
    ratings = randomizer([
        {"Type": "Group", "FlowID": "FL_r" + str(i), "Flow": [item]}
        for i, item in enumerate(flow[2:4])
    ], "FL_ratings", EvenPresentation=True)
    arms = [
        {"Type": "Group", "FlowID": "FL_color_arm", "Flow": [
            stimulus, ratings,
            exposure("red", "red", color="red"),
            exposure("red", "other", negative=True, color="blue", alternate="blue"),
        ]},
        {"Type": "Group", "FlowID": "FL_plain_arm", "Flow": [
            flow[4], exposure("plain", "plain", color="plain"),
        ]},
    ]
    flow[:] = [
        randomizer(arms, "FL_parent", SubSet=1, EvenPresentation=True),
        exposure("price", "price", rated="yes"),
        flow[-1],
    ]
    return data


def test_terminal_writes_after_shuffled_ratings(tmp_path):
    report = import_qsf(source(), allocation_scope="study")
    assert [d.feature for d in report.diagnostics] == ["StimulusContext"] * 2
    plans = report.assignments
    fields = {k: v for p in plans if p["kind"] == "conditional_literal_write"
              for k, v in p["fields"].items()}
    path = tmp_path / "colors.ep"
    report.survey.save(str(path))
    results = run(Survey.load(str(path)), ["A", "B", "C", "D"])
    seen = []
    for row in results:
        answers = row.answer
        chosen, = [q for q in ("plain", "red", "blue") if answers.get(q)]
        seen.append(chosen)
        assert answers[fields["color"]] == chosen
        assert answers[fields["alternate"]] == ("blue" if chosen == "blue" else "")
        assert bool(answers.get("price")) == bool(answers.get("quality")) == (chosen != "plain")
        assert answers[fields["rated"]] == ("" if chosen == "plain" else "yes")
        assert answers["end"] == "ok"
    assert sorted(seen) == ["blue", "plain", "plain", "red"]


def test_cli_links_assignment_to_terminal_writes(tmp_path):
    src = tmp_path / "colors.qsf"
    src.write_text(json.dumps(source()))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(src), "--allocation-scope", "study",
        "--output", str(tmp_path / "colors.ep"),
    ])
    assert result.exit_code == 0, result.output
    receipt = json.loads(result.output)["data"]
    parent = next(a for a in receipt["allocations"] if a["flow_id"] == "FL_parent")
    assert [arm["write_branches"] for arm in parent["alternatives"]] == [
        ["FL_if_red", "FL_if_other"], ["FL_if_plain"]
    ]


@pytest.mark.parametrize("problem", ["interleaved", "collision", "pipe", "metadata"])
def test_unsafe_arm_writes_remain_for_review(problem):
    data = source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    arm = flow[0]["Flow"][0]["Flow"]
    if problem == "interleaved":
        arm.insert(1, arm.pop())
    elif problem == "collision":
        flow.append(write("again", Color="another"))
    elif problem == "pipe":
        arm[-1]["Flow"][0]["EmbeddedData"][0]["Value"] = "${e://Field/another}"
    else:
        arm[-1]["Options"] = {"Unknown": True}
    report = import_qsf(data, allocation_scope="study")
    assert any(d.feature == "Randomizer" and d.source_id == "FL_parent" for d in report.diagnostics)
