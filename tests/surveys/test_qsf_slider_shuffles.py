"""A missing slider layout may borrow only its own balanced siblings' order."""

from copy import deepcopy
import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.test_cli_qsf import invoke


def paired():
    data = instrument([(f"rate{i}", f"decide{i}") for i in range(3)])
    elements = data["SurveyElements"]
    flow = elements[-1]["Payload"]
    flow["Flow"] = [randomizer(flow["Flow"], EvenPresentation=True, SubSet=1)]
    for i, element in enumerate(elements[:-2]):
        q = element["Payload"]
        q.update(
            Choices={"2": {"Display": f"Right {i}"}, "7": {"Display": f"Left {i}"}},
            ChoiceOrder=[7, 2],
            Randomization={"Type": "All" if i else "Advanced", "Advanced": None},
        )
        if i % 2:
            q.update(QuestionType="MC", Selector="SAVR", SubSelector="TX")
        else:
            q.update(
                QuestionType="Slider", Selector="HSLIDER",
                Configuration=dict(CSSliderMin=0, CSSliderMax=100, CustomStart=True,
                                   SliderStartPositions={"7": 0.25, "2": 0.5 + i / 10}),
            )
    return data


def test_separate_draws_and_confirmation():
    data = paired()
    original = deepcopy(data)
    assert not import_qsf(data).inferred_slider_shuffles
    report = import_qsf(data, allocation_scope="demo")
    assert data == original
    assert not report.inferred_card_shuffles
    assert report.inferred_slider_shuffles == {
        "QIDrate0": dict(choice_ids=["7", "2"], randomization={"Type": "All"},
                         witnesses=["QIDrate1", "QIDrate2"], flow_id="FL_order")
    }
    assert report.choice_layouts["QIDrate0"]["randomization"] is None
    assert any(d.feature == "InferredSliderShuffle" for d in report.diagnostics)
    assert len([a for a in report.assignments if a["kind"] == "balanced_allocation"]) == 1
    rows, = [a["rows"] for a in report.assignments if a.get("source_id") == "QIDrate0"]
    survey = Survey.from_dict(report.survey.to_dict())
    assert "decide0" in survey.questions_to_randomize
    assert [report.humanize_schema["questions"][n]["format"]["initial_position"] for n in rows] == [25, 50]
    seen = set()
    for seed in range(20):
        order = survey.draw_question_plan(order_seed=seed)["order"]
        seen.add(tuple(n for n in order if n in rows))
    assert seen == {tuple(rows), tuple(rows[::-1])}
    for kind in ("None", "All"):
        policy = {"QIDrate0": dict(choice_ids=["7", "2"], randomization={"Type": kind})}
        confirmed = import_qsf(data, choice_layouts=policy, allocation_scope="demo")
        assert not confirmed.inferred_slider_shuffles
        assert any(a.get("source_id") == "QIDrate0" for a in confirmed.assignments) == (kind == "All")
        assert "decide0" in confirmed.survey.questions_to_randomize


def test_slider_cli(tmp_path):
    path = tmp_path / "trial.qsf"
    path.write_text(json.dumps(paired()))
    args = ["--allocation-scope", "trial"]
    result, receipt = invoke(path, tmp_path / "draft.json", *args)
    assert result.exit_code == 0, result.output
    assert any(w["code"] == "QSF_INFERRED_SLIDER_SHUFFLE" for w in receipt["warnings"])
    info = receipt["data"]["inferred_slider_shuffles"]
    assert info["QIDrate0"]["choice_ids"] == ["7", "2"]
    assert json.loads((tmp_path / "draft.json.qsf-report.json").read_text())["inferred_slider_shuffles"] == info
    out = tmp_path / "strict.ep"
    result, _ = invoke(path, out, *args, "--strict")
    assert result.exit_code and not out.exists()


@pytest.mark.parametrize("change", [
    "fixed", "absent", "other_scale", "other_choice_ids", "two_missing", "reversal", "subset",
    "other_followup", "different_arms", "unbalanced", "same_block", "no_followup", "script",
    "conditional", "extra_flag", "hidden", "bar",
])
def test_require_unanimous_matching_arms(change):
    data = paired()
    elements = data["SurveyElements"]
    first, decision, other = [item["Payload"] for item in elements[:3]]
    draw, = elements[-1]["Payload"]["Flow"]
    if change == "fixed":
        other["Randomization"] = {"Type": "None"}
    if change == "absent":
        del other["Randomization"]
    if change == "other_scale":
        other["Configuration"]["CSSliderMax"] = 80
    if change == "other_choice_ids":
        other["ChoiceOrder"].reverse()
    if change == "two_missing":
        other["Randomization"] = {"Type": "Advanced"}
    if change == "reversal":
        first["Randomization"]["ConsistentScaleReversal"] = True
    if change == "subset":
        draw["SubSet"] = 2
    if change == "other_followup":
        decision["Randomization"] = {"Type": "None"}
    if change == "different_arms":
        draw["Flow"].pop()
    if change == "unbalanced":
        draw["EvenPresentation"] = False
    if change == "same_block":
        draw["Flow"][2]["ID"] = "BL_1"
    if change == "no_followup":
        for block in elements[-2]["Payload"]:
            block["BlockElements"].pop()
    if change == "script":
        decision["QuestionJS"] = "custom()"
    if change == "conditional":
        other["DisplayLogic"] = {"Type": "BooleanExpression"}
    if change == "extra_flag":
        first["Randomization"]["EvenPresentation"] = True
    if change == "hidden":
        first["Randomization"]["Advanced"] = {"Undisplayed": ["7"]}
    if change == "bar":
        first["Selector"] = "HBAR"
    report = import_qsf(data, allocation_scope="trial")
    assert not report.inferred_slider_shuffles
    assert not any(d.feature == "InferredSliderShuffle" for d in report.diagnostics)
