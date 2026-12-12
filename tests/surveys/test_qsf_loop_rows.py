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
        spec.update(Randomization="Subset", TotalRandSubset="3")
    else:
        elements[0]["Payload"][
            "QuestionText"
        ] = "${q://QID1/ChoiceGroup/SelectedChoices}"
    report = import_qsf(data)
    assert any(d.feature == "Looping" for d in report.diagnostics)
    assert all("loop_row" not in row for row in report.questions)


def test_subset_loop_selects_whole_rows_without_replacement():
    data = source("Subset")
    spec = data["SurveyElements"][2]["Payload"][0]["Options"]["LoopingOptions"]
    spec["TotalRandSubset"] = "1"
    report = import_qsf(data)
    selected = set()
    for seed in range(12):
        plan = report.survey.draw_question_plan(sampling_seed=seed, order_seed=0)
        assert len(plan["order"]) == len(plan["unselected"]) == 2
        row_ids = {
            q["loop_row"]
            for q in report.questions
            if q["edsl_names"][0] in plan["order"]
        }
        assert len(row_ids) == 1
        selected.update(row_ids)
    assert selected == {"2", "10"}


def current_row_condition():
    locator = "q://QID1/SelectableChoice/7"
    return {
        "Type": "BooleanExpression", "inPage": False,
        "0": {"Type": "If", "0": {
            "Type": "Expression", "LogicType": "Question", "QuestionID": "QID1",
            "QuestionIDFromLocator": "QID1", "QuestionIsInLoop": "yes",
            "LoopAndMergeLoops": "current", "LoopTarget": "none",
            "ChoiceLocator": locator, "LeftOperand": locator, "Operator": "Selected",
        }},
    }


def test_current_loop_choice_rule_uses_only_its_own_row():
    data = source("All")
    data["SurveyElements"][0]["Payload"]["DisplayLogic"] = current_row_condition()
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    assert len(report.questions) == 4
    for row in ("2", "10"):
        target = f"loop_{row}_feedback"
        rule, = [r for r in survey.rule_collection
                 if r.before_rule and r.current_q == survey.question_name_to_index[target]]
        other = "10" if row == "2" else "2"
        assert rule.evaluate({f"loop_{row}_consent.answer": "Non", f"loop_{other}_consent.answer": "Oui"})
        assert not rule.evaluate({f"loop_{row}_consent.answer": "Oui", f"loop_{other}_consent.answer": "Non"})
    assert data["SurveyElements"][0]["Payload"]["DisplayLogic"] == current_row_condition()


def test_other_iteration_remains_unresolved():
    data = source("None")
    condition = current_row_condition()
    condition["0"]["0"]["LoopAndMergeLoops"] = "previous"
    data["SurveyElements"][0]["Payload"]["DisplayLogic"] = condition
    assert any(d.feature == "Looping" for d in import_qsf(data).diagnostics)


def test_loop_cell_reads_form_choice_id_across_a_page_submission():
    import copy
    data = source("All")
    elements = data["SurveyElements"]
    form = {"QuestionID": "QID3", "QuestionType": "TE", "Selector": "FORM",
            "DataExportTag": "people", "QuestionText": "Names",
            "ChoiceOrder": ["7", "4"], "Choices": {"4": {"Display": "Last"}, "7": {"Display": "First"}}}
    elements.append(dict(Element="SQ", PrimaryAttribute="QID3", Payload=form))
    block = elements[2]["Payload"][0]
    intake = dict(ID="BL_intake", Description="Roster", BlockElements=[dict(Type="Question", QuestionID="QID3")])
    elements[2]["Payload"].insert(0, intake)
    elements[3]["Payload"]["Flow"].insert(0, dict(Type="Block", ID="BL_intake", FlowID="FL_intake"))
    for key, choice in [("10", "7"), ("2", "4")]:
        block["Options"]["LoopingOptions"]["Static"][key]["1"] = "${q://QID3/ChoiceTextEntryValue/" + choice + "}"
    original = copy.deepcopy(data)
    report = import_qsf(data)
    for row, choice in [("10", "7"), ("2", "4")]:
        prompt = report.survey[f"loop_{row}_feedback"].question_text
        assert f"people_{choice}.answer" in prompt
        assert report.survey[f"loop_{row}_feedback"].render({f"people_{choice}": {"answer": "Ada"}}).question_text == "Why Ada?"
    assert data == original
