"""Advanced block exclusions apply per placement, before shuffling or branching."""

from copy import deepcopy

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_constant_branches import displayed
from tests.surveys.test_qsf_native_randomization import instrument, set_options, shuffle


def source():
    data = instrument([["show", "hide"], ["intro", "excluded", "a", "b"], ["end"]])
    for elem, operator in zip(data["SurveyElements"], ["NotDisplayed", "Displayed"]):
        elem["Payload"]["DisplayLogic"] = {
            "Type": "BooleanExpression",
            "0": {"Type": "If", "0": displayed("QIDexcluded", operator)},
        }
    opts = set_options(data, ["a", "b"], index=1)
    layout = opts["Randomization"]["Advanced"]
    layout["FixedOrder"].insert(0, "QIDintro")
    layout.update(Undisplayed=["QIDexcluded"], QuestionsPerPage=0)
    return data


def test_later_exclusion_decides_display_in_every_order(tmp_path):
    data = source()
    shuffle(data)
    original = deepcopy(data)
    report = import_qsf(data, include_archived_questions=True)
    assert data == original
    assert not report.diagnostics
    bank = report.archived_questions
    assert bank.survey.question_names == ["excluded"]
    assert bank.questions[0]["locations"] == [{"block_id": "BL_1", "scope": "undisplayed"}]
    assert all(row["qid"] != "QIDexcluded" for row in report.questions)
    path = str(tmp_path / "excluded.ep")
    report.as_survey(strict=True).save(path)
    saved = Survey.load(path)
    pairs = set()
    for seed in range(32):
        order = saved.draw_question_plan(order_seed=seed)["order"]
        assert "excluded" not in order
        page = saved.next_group(answers={}, order=order)
        served = []
        while not page["is_end"]:
            served.extend(page["question_names"])
            page = saved.next_group(page["group_name"], answers={}, order=order)
        assert sorted(served) == ["a", "b", "end", "intro", "show"]
        pos = served.index("intro")
        pairs.add(tuple(served[pos+1:pos+3]))
    assert pairs == {("a", "b"), ("b", "a")}


def test_singleton_subset_and_excluded_items_preserve_fixed_order():
    data = source()
    layout = set_options(data, ["a"], size=1, index=1)["Randomization"]["Advanced"]
    layout.update(
        Undisplayed={"2": "QIDexcluded"}, QuestionsPerPage=2,
        FixedOrder={"0": "QIDb", "3": "{~SubSet~}", "5": "QIDintro"},
    )
    report = import_qsf(data)
    assert not report.diagnostics
    assert report.survey.question_names == ["show", "hide", "b", "a", "intro", "end"]
    assert (2, 3) in report.survey.question_groups.values()
    assert not report.assignments


def test_another_live_placement_prevents_constant_folding():
    data = source()
    data["SurveyElements"][-2]["Payload"][2]["BlockElements"].append(
        {"Type": "Question", "QuestionID": "QIDexcluded"}
    )
    report = import_qsf(data, include_archived_questions=True)
    assert "excluded" in report.survey.question_names
    assert not report.archived_questions.questions
    assert any(d.feature == "DisplayLogic" for d in report.diagnostics)


@pytest.mark.parametrize("hidden", [
    ["QIDexcluded", "QIDexcluded"], ["QIDmissing"], ["QIDa"], ["QIDintro"],
    ["QIDa", "QIDb", "QIDintro", "QIDexcluded"], "QIDexcluded", [{}],
])
def test_malformed_exclusions_cannot_prove_absence(hidden):
    data = source()
    opts = data["SurveyElements"][-2]["Payload"][1]["Options"]
    opts["Randomization"]["Advanced"]["Undisplayed"] = hidden
    report = import_qsf(data, include_archived_questions=True)
    assert not report.archived_questions.questions
    assert {"DisplayLogic", "RandomizeQuestions"} <= {d.feature for d in report.diagnostics}
