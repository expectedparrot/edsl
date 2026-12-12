import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_import import instrument


def source(policy):
    qsf = instrument()
    follow, choice, blocks, _ = [e["Payload"] for e in qsf["SurveyElements"]]
    block = blocks[0]
    del block["BlockElements"][0]["SkipLogic"]
    block["Options"] = {
        "Looping": "Static",
        "LoopingOptions": {
            "Static": {"10": {"1": "Tea"}, "2": {"1": "Coffee"}},
            "Randomization": policy,
        },
    }
    choice["QuestionText"] = "Do you like ${lm://Field/1}?"
    follow["QuestionText"] = "Why ${lm://Field/1}?"
    return qsf


@pytest.mark.parametrize("policy", ["None", "All"])
def test_loop_row_ids_and_pages_survive_reload(policy):
    report = import_qsf(source(policy))
    survey = Survey.from_dict(report.survey.to_dict())
    by_row = {}
    for row in report.questions:
        (name,) = row["edsl_names"]
        key = row["loop_row"]
        assert (
            row["export_tag"]
            == key + "_" + {"QID1": "consent", "QID2": "feedback"}[row["qid"]]
        )
        assert {"10": "Tea", "2": "Coffee"}[key] in survey[name].question_text
        by_row.setdefault(key, []).append(name)
    a, b = by_row["2"], by_row["10"]
    assert len(set(a + b)) == 4
    orders = {
        tuple(survey.draw_question_plan(order_seed=i)["order"]) for i in range(20)
    }
    assert orders == (
        {tuple(a + b), tuple(b + a)} if policy == "All" else {tuple(a + b)}
    )


@pytest.mark.parametrize("unsupported", ["missing_cell", "subset", "dependent"])
def test_unresolved_loop_keeps_finding(unsupported):
    data = source("All")
    elements = data["SurveyElements"]
    spec = elements[2]["Payload"][0]["Options"]["LoopingOptions"]
    if unsupported == "missing_cell":
        del spec["Static"]["2"]["1"]
    elif unsupported == "subset":
        spec.update(Randomization="Subset", TotalRandSubset="1")
    else:
        elements[0]["Payload"][
            "QuestionText"
        ] = "${q://QID1/ChoiceGroup/SelectedChoices}"
    report = import_qsf(data)
    assert any(d.feature == "Looping" for d in report.diagnostics)
    assert all("loop_row" not in row for row in report.questions)
