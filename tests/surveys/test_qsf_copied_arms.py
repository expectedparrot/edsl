"""Preserve local names, missing names and fixed positions in copied arms."""

from copy import deepcopy

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer, set_options


def radio(raw, prompt, options):
    raw.update(
        QuestionType="MC", Selector="SAHR", SubSelector="TX", QuestionText=prompt,
        Choices={str(i): {"Display": v} for i, v in enumerate(options, 1)},
        ChoiceOrder=list(range(1, len(options) + 1)),
    )


def alternatives():
    data = instrument([("1",), ("2",), ("3",)])
    elements = data["SurveyElements"]
    children = elements[-1]["Payload"]["Flow"]
    children[1:] = [dict(Type="Group", FlowID="FL_group", Flow=children[1:])]
    elements[-1]["Payload"]["Flow"] = [randomizer(children, SubSet=1)]
    radio(elements[2]["Payload"], "Rate ${q://QID1/ChoiceTextEntryValue} today",
          ["Never", "&nbsp;", "Often with ${q://QID2/ChoiceTextEntryValue}"])
    return data


def test_excluded_prompt_is_blank_while_labels_use_the_local_entry():
    data = alternatives()
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    assert not any(d.feature in ("PipedText", "Randomizer") for d in report.diagnostics)
    row, = [r for r in report.questions if r.get("excluded_entry_pipe")]
    proof = row["excluded_entry_pipe"]
    assert (proof["source_id"], proof["source_arm"], proof["target_arm"]) == ("QID1", 0, 1)
    survey = Survey.from_dict(report.survey.to_dict())
    one, two, three = [r["edsl_names"][0] for r in report.questions]
    for value in ("", "Alex {{ code }}"):
        item = survey[three].render({one: {"answer": "other"}, two: {"answer": value}})
        assert item.question_text == "Rate today"
        assert item.question_options == ["choice_1", "choice_2", "choice_3"]
        assert item.option_labels == {
            "choice_1": "Never", "choice_2": "", "choice_3": "Often with " + value,
        }


@pytest.mark.parametrize("change", ["default", "same_draw", "unknown", "attribute"])
def test_exclusion_requires_evidence(change):
    data = alternatives()
    elements = data["SurveyElements"]
    if change == "default":
        elements[0]["Payload"]["DefaultChoices"] = {"1": {"Text": "Taylor"}}
    elif change == "same_draw":
        elements[-1]["Payload"]["Flow"][0]["SubSet"] = 2
    elif change == "unknown":
        elements[2]["Payload"]["QuestionText"] = "Rate ${q://QID55/ChoiceTextEntryValue}"
    else:
        elements[2]["Payload"]["QuestionText"] = '<img src="${q://QID1/ChoiceTextEntryValue}">Rate'
    report = import_qsf(data)
    assert not any(r.get("excluded_entry_pipe") for r in report.questions)


def copied():
    data = instrument([("1", "2", "3"), ("4", "5", "6")])
    for i, e in enumerate(data["SurveyElements"][:-2]):
        prompt = f"Rate project {i % 3}"
        radio(e["Payload"], prompt, ["Yes", "No"])
        if i >= 3:
            e["Payload"].update(QuestionText_Unsafe=prompt, QuestionText=prompt + " again")
    for i, pool in enumerate([["2", "3"], ["5", "6"]]):
        layout = set_options(data, pool, index=i)["Randomization"]["Advanced"]
        layout["TotalRandSubset"] = 0
        layout["FixedOrder"].append("QID1")
    return data


def test_original_block_confirms_the_fixed_slot_without_reusing_its_question():
    data = copied()
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    plan, = [p for p in report.assignments if p.get("recovered_slots")]
    assert plan["recovered_slots"] == dict(
        copied_fixed_id="QID1", replacement_id="QID4", witness_block="BL_0",
    )
    survey = Survey.from_dict(report.survey.to_dict())
    name, = [r["edsl_names"][0] for r in report.questions if r["qid"] == "QID4"]
    assert survey[name].question_text == "Rate project 0 again"
    orders = {tuple(survey.draw_question_plan(order_seed=i)["order"]) for i in range(32)}
    assert len(orders) == 4 and all(order[-1] == name for order in orders)


@pytest.mark.parametrize("fault", ["prompt", "recode", "pool", "slot"])
def test_mismatching_copy_requires_review(fault):
    data = copied()
    elements = data["SurveyElements"]
    ref = elements[-2]["Payload"][0]["Options"]["Randomization"]["Advanced"]
    if fault == "prompt":
        elements[4]["Payload"]["QuestionText_Unsafe"] = "Another"
    elif fault == "recode":
        elements[3]["Payload"]["RecodeValues"] = {"1": "2", "2": "1"}
    elif fault == "pool":
        ref["RandomizeAll"].reverse()
    else:
        ref["FixedOrder"].reverse()
    report = import_qsf(data)
    assert not any(p.get("recovered_slots") for p in report.assignments)
    assert any(d.feature == "RandomizeQuestions" for d in report.diagnostics)


def deleted_entry():
    data = instrument([("1",), ("2",)])
    elements = data["SurveyElements"]
    elements[-2]["Payload"][0]["Type"] = "Trash"
    elements[-1]["Payload"]["Flow"].pop(0)
    radio(elements[1]["Payload"], "Rate today",
          ["Never", "With ${q://QID1/ChoiceTextEntryValue} today"])
    return data


def test_deleted_text_in_option_keeps_ids_and_warns(tmp_path):
    import json
    from tests.test_cli_qsf import invoke

    data = deleted_entry()
    report = import_qsf(data, include_archived_questions=True)
    row, = [r for r in report.questions if r.get("deleted_entry_pipes")]
    assert row["deleted_entry_pipes"] == {"2": "QID1"}
    assert any(d.feature == "DeletedEntry" and d.source_id == "QID2" for d in report.diagnostics)
    path = tmp_path / "source.qsf"
    path.write_text(json.dumps(data))
    output = tmp_path / "saved.ep"
    result, receipt = invoke(path, output)
    assert result.exit_code == 0, result.output
    entry, = receipt["data"]["deleted_entry_pipes"]
    assert entry == dict(qid="QID2", flow_id=row["flow_id"], choices={"2": "QID1"})
    saved = Survey.git.load(output, sync_coop=False)
    name, = row["edsl_names"]
    item = saved[name].render({"QID1": {"answer": "wrong"}})
    assert item.question_options == ["choice_1", "choice_2"]
    assert item.option_labels == {"choice_1": "Never", "choice_2": "With today"}
    assert data == deleted_entry()
    result, _ = invoke(path, tmp_path / "strict.ep", "--strict")
    assert result.exit_code != 0


@pytest.mark.parametrize("case", [
    "unused", "retained", "missing", "default", "script", "form", "attribute", "url",
    "only", "collision", "mixed", "duplicate", "incomplete",
])
def test_deleted_option_requires_proof_of_a_blank_value(case):
    data = deleted_entry()
    elements = data["SurveyElements"]
    source = elements[0]["Payload"]
    option = elements[1]["Payload"]["Choices"]["2"]
    token = "${q://QID1/ChoiceTextEntryValue}"
    if case == "unused":
        elements[-2]["Payload"][0]["Type"] = "Standard"
    elif case == "retained":
        elements[-2]["Payload"].append(dict(elements[-2]["Payload"][0], ID="BL_other", Type="Standard"))
    elif case == "missing":
        elements.pop(0)
    elif case == "default":
        source["DefaultChoicesData"] = {"1": {"Text": "Default"}}
    elif case == "script":
        source["QuestionJS"] = "alert(1)"
    elif case == "form":
        source["Selector"] = "FORM"
    elif case == "duplicate":
        elements.insert(0, deepcopy(elements[0]))
    elif case == "incomplete":
        elements[-1]["Payload"]["Flow"].append({"Type": "Standard", "ID": "BL_missing", "FlowID": "FL_lost"})
    else:
        option["Display"] = {
            "attribute": f'<a href="{token}">Visit</a>',
            "url": "https://example.org/" + token,
            "only": token,
            "collision": "Never " + token,
            "mixed": token + " ${e://Field/name}",
        }[case]
    report = import_qsf(data)
    assert not any(r.get("deleted_entry_pipes") for r in report.questions)
    assert not any(d.feature == "DeletedEntry" for d in report.diagnostics)
