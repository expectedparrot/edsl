"""Parallel blocks can suggest an order without authorizing it."""

from copy import deepcopy
import json

import pytest

from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument
from tests.test_cli_qsf import invoke


def source(matrix=False):
    size = 3 if matrix else 5
    data = instrument([[f"item{group}_{i}" for i in range(size)] for group in range(4 if matrix else 1)])
    elements = data["SurveyElements"]
    for block in elements[-2]["Payload"]:
        pool = [e["QuestionID"] for e in block["BlockElements"]]
        layout = dict(FixedOrder=["{~Randomized~}"] * size, RandomizeAll=pool, Undisplayed=[],
                      RandomSubSet=[], TotalRandSubset=0, QuestionsPerPage=0)
        block["Options"] = dict(RandomizeQuestions="Advanced", Randomization={"Advanced": layout})
    for i, item in enumerate(elements[:-2]):
        q = item["Payload"]
        if matrix:
            q.update(QuestionType="Matrix", Selector="Likert", SubSelector="SingleAnswer",
                     QuestionText=f"Rate group {i % size}", ChoiceOrder=["1", "3"],
                     Choices={"1": {"Display": "Coffee"}, "3": {"Display": "Tea"}},
                     AnswerOrder=["1", "2"], Answers={"1": {"Display": "Low"}, "2": {"Display": "High"}},
                     Randomization={"Type": "None"})
        else:
            q.update(QuestionType="MC", Selector="SAHR", SubSelector="TX", ChoiceOrder=[1, 2, 3, 4, 5],
                     Choices={str(k): {"Display": f"{k}<br>Level {k}"} for k in range(1, 6)})
    elements[0]["Payload"]["Randomization"] = {"Type": "Advanced", "Advanced": None}
    return data


@pytest.mark.parametrize("matrix", [False, True])
def test_proposals_preserve_original_and_require_confirmation(matrix, tmp_path):
    data = source(matrix)
    original = deepcopy(data)
    key = "QIDitem0_0"
    report = import_qsf(data)
    ids = ["1", "3"] if matrix else list("12345")
    assert report.choice_layouts[key] == {"choice_ids": ids, "randomization": None}
    assert report.proposed_choice_layouts == {key: {"choice_ids": ids, "randomization": {"Type": "None"}}}
    assert report.order_evidence[key]["witnesses"] == (
        [f"QIDitem{i}_0" for i in range(1, 4)] if matrix else [f"QIDitem0_{i}" for i in range(1, 5)]
    )
    assert any(d.feature == "Randomization" and d.source_id == key for d in report.diagnostics)
    path = tmp_path / "input.qsf"
    path.write_text(json.dumps(data))
    _, result = invoke(path, tmp_path / "review.ep")
    assert result["data"]["proposed_choice_layouts"] == report.proposed_choice_layouts
    assert result["data"]["order_evidence"] == report.order_evidence
    for order in ("None", "All"):
        confirmed = {key: {"choice_ids": ids, "randomization": {"Type": order}}}
        restored = import_qsf(data, choice_layouts=confirmed)
        assert restored.choice_layouts == confirmed and not restored.proposed_choice_layouts
        assert not any(d.feature == "Randomization" and d.source_id == key for d in restored.diagnostics)
    assert data == original


@pytest.mark.parametrize("change", [
    "one_option", "one_prompt", "inactive", "repeat", "row_order", "conflict", "hidden", "balance", "script",
])
def test_repeated_matrix_witnesses_require_entire_matching_pools(change):
    data = source(True)
    elements = data["SurveyElements"]
    other = elements[10]["Payload"]
    if change == "one_option":
        other["Answers"]["1"]["Display"] = "Maybe"
    elif change == "one_prompt":
        other["QuestionText"] += " today"
    elif change == "inactive":
        elements[-1]["Payload"]["Flow"].pop()
    elif change == "repeat":
        elements[-1]["Payload"]["Flow"].append(dict(elements[-1]["Payload"]["Flow"][-1], FlowID="FL_extra"))
    elif change == "row_order":
        other["ChoiceOrder"].reverse()
    elif change == "conflict":
        elements[9]["Payload"]["Randomization"]["Type"] = "All"
    elif change == "hidden":
        elements[-2]["Payload"][-1]["Options"]["Randomization"]["Advanced"]["Undisplayed"] = ["QIDitem3_1"]
    elif change == "balance":
        elements[0]["Payload"]["Randomization"]["EvenPresentation"] = True
    else:
        other["QuestionJS"] = "/* custom */"
    assert not import_qsf(data).proposed_choice_layouts


@pytest.mark.parametrize("change", ["unnumbered", "reverse_order", "different", "shuffle", "reverse_flag"])
def test_numbered_scale_requires_consistent_visible_positions(change):
    data = source()
    elements = data["SurveyElements"]
    if change == "unnumbered":
        for e in elements[:-2]:
            e["Payload"]["Choices"]["2"]["Display"] = "Low"
    elif change == "reverse_order":
        for e in elements[:-2]:
            e["Payload"]["ChoiceOrder"].reverse()
    elif change == "different":
        elements[3]["Payload"]["Choices"]["1"]["Display"] = "1 Never"
    elif change == "shuffle":
        elements[3]["Payload"]["Randomization"] = {"Type": "All"}
    else:
        elements[0]["Payload"]["Randomization"]["ConsistentScaleReversal"] = True
    assert not import_qsf(data).proposed_choice_layouts


def shuffled_source(quiz):
    size = 9 if quiz else 2
    data = instrument([[f"g{g}_{i}" for i in range(size)] for g in range(1 if quiz else 3)])
    elements = data["SurveyElements"]
    for block in elements[-2]["Payload"]:
        block["Options"] = {"RandomizeQuestions": "RandomWithXPerPage" if quiz else "false"}
    for i, item in enumerate(elements[:-2]):
        q = item["Payload"]
        policy = "All"
        if quiz:
            q.update(QuestionType="MC", Selector="SAVR", SubSelector="TX",
                     GradingData=[{"ChoiceID": "1", "Grades": {"SC_group": "1"}}])
            labels = ["Red", "Green", "Blue"]
            if i >= 6:
                labels = ["1st", "2nd", "3rd"]
                policy = "None"
        else:
            q.update(QuestionType="Matrix", Selector="Likert", SubSelector="SingleAnswer",
                     AnswerOrder=[1, 2], Answers={"1": {"Display": "No"}, "2": {"Display": "Yes"}})
            labels = ["Red", "Green", "Blue"] if i % 2 == 0 else ["West", "East", "South"]
        q.update(Choices={str(j): {"Display": label} for j, label in enumerate(labels, 1)},
                 ChoiceOrder=[1, 2, 3], Randomization={"Type": policy})
    elements[0]["Payload"]["Randomization"] = {"Type": "Advanced", "Advanced": None}
    return data


@pytest.mark.parametrize("quiz", [True, False])
def test_parallel_shuffle_is_a_proposal_until_confirmed(quiz, tmp_path):
    data = shuffled_source(quiz)
    original = deepcopy(data)
    report = import_qsf(data)
    evidence = report.order_evidence["QIDg0_0"]
    if quiz:
        assert evidence["kind"] == "graded_text_choices"
        assert evidence["fixed_controls"] == ["QIDg0_6", "QIDg0_7", "QIDg0_8"]
        assert evidence["witnesses"] == [f"QIDg0_{i}" for i in range(1, 6)]
    else:
        assert evidence["kind"] == "parallel_shuffled_grids"
        assert evidence["shuffled_controls"] == [f"QIDg{g}_1" for g in range(3)]
        assert evidence["witnesses"] == ["QIDg1_0", "QIDg2_0"]
    assert report.choice_layouts["QIDg0_0"]["randomization"] is None
    assert report.proposed_choice_layouts == {
        "QIDg0_0": {"choice_ids": ["1", "2", "3"], "randomization": {"Type": "All"}}
    }
    path = tmp_path / "input.qsf"
    path.write_text(json.dumps(data))
    _, receipt = invoke(path, tmp_path / "review.ep")
    assert receipt["data"]["order_evidence"] == report.order_evidence
    assert receipt["data"]["proposed_choice_layouts"] == report.proposed_choice_layouts
    restored = import_qsf(data, choice_layouts=report.proposed_choice_layouts)
    assert not restored.proposed_choice_layouts
    assert restored.choice_layouts == report.proposed_choice_layouts
    assert data == original


@pytest.mark.parametrize("change", ["control", "bank", "balance", "grade", "numbers", "mixed", "duplicate"])
def test_conflicting_quiz_evidence(change):
    data = shuffled_source(True)
    items = data["SurveyElements"]
    if change == "control":
        items[6]["Payload"]["Randomization"]["Type"] = "All"
    elif change == "bank":
        items[3]["Payload"]["Randomization"]["Type"] = "None"
    elif change == "balance":
        items[0]["Payload"]["Randomization"]["EvenPresentation"] = True
    elif change == "grade":
        items[2]["Payload"].pop("GradingData")
    elif change == "numbers":
        items[6]["Payload"]["ChoiceOrder"].reverse()
    elif change == "mixed":
        items[0]["Payload"]["Choices"]["2"]["Display"] = "Room 4"
    else:
        items[-2]["Payload"][0]["BlockElements"].append(dict(items[-2]["Payload"][0]["BlockElements"][1]))
    assert not import_qsf(data).proposed_choice_layouts


@pytest.mark.parametrize("change", ["control", "peer", "axis", "subset", "inactive", "flag", "hidden"])
def test_conflicting_parallel_evidence(change):
    data = shuffled_source(False)
    items = data["SurveyElements"]
    if change == "control":
        items[1]["Payload"]["Randomization"]["Type"] = "None"
    elif change == "peer":
        items[2]["Payload"]["Randomization"]["Type"] = "None"
    elif change == "axis":
        items[2]["Payload"]["AnswerOrder"].reverse()
    elif change == "subset":
        items[2]["Payload"]["Randomization"]["TotalRandSubset"] = 2
    elif change == "inactive":
        items[-1]["Payload"]["Flow"].pop()
    elif change == "flag":
        items[0]["Payload"]["Randomization"]["ConsistentScaleReversal"] = True
    else:
        items[2]["Payload"]["DataVisibility"] = {"Hidden": True}
    assert not import_qsf(data).proposed_choice_layouts


def checkbox_grids():
    data = instrument([["first", "second", "third", "fixed"]])
    for i, element in enumerate(data["SurveyElements"][:-2]):
        q = element["Payload"]
        ids = ["2", "5", "6", str(8 + i)]
        choices = {k: {"Display": f"Item {k}"} for k in ids}
        choices[ids[-1]] = dict(Display="Other:" if i else "Other", TextEntry="true")
        q.update(QuestionType="Matrix", Selector="Likert", SubSelector="MultipleAnswer",
                 ChoiceOrder=ids, Choices=choices, QuestionText=f"Choose activities {i}",
                 AnswerOrder=["1"], Answers={"1": {"Display": "Important"}},
                 Randomization={"Type": "Advanced", "Advanced": {
                     "FixedOrder": ["{~Randomized~}"] * 3 + ids[-1:], "RandomizeAll": ids[:-1],
                     "RandomSubSet": [], "Undisplayed": [], "TotalRandSubset": 0,
                 }})
    data["SurveyElements"][0]["Payload"]["Randomization"]["Advanced"] = None
    data["SurveyElements"][3]["Payload"]["Randomization"] = {"Type": "None"}
    return data


def test_proposed_write_in_uses_target_ids_and_keeps_other_last():
    data = checkbox_grids()
    original = deepcopy(data)
    draft = import_qsf(data)
    assert draft.order_evidence == {"QIDfirst": {
        "kind": "pinned_write_in", "witnesses": ["QIDsecond", "QIDthird"], "fixed_controls": ["QIDfixed"],
    }}
    assert draft.choice_layouts["QIDfirst"]["randomization"] is None
    assert not draft.survey["first"].randomize_items
    assert any(d.feature == "Randomization" and d.source_id == "QIDfirst" for d in draft.diagnostics)
    proposed = draft.proposed_choice_layouts
    layout = proposed["QIDfirst"]["randomization"]["Advanced"]
    assert layout["RandomizeAll"] == ["2", "5", "6"]
    assert layout["FixedOrder"] == ["{~Randomized~}"] * 3 + ["8"]
    confirmed = import_qsf(data, choice_layouts=proposed)
    assert confirmed.survey["first"].randomize_items
    assert confirmed.survey["first"].items_to_pin == ["Other"]
    assert not confirmed.proposed_choice_layouts and data == original


@pytest.mark.parametrize("change", ["other_column", "unpin", "subset", "other_label", "second_write_in",
                                     "missing", "duplicate", "hidden", "fixed_advanced", "answer_shuffle"])
def test_require_agreement_on_pinned_write_in(change):
    data = checkbox_grids()
    q = data["SurveyElements"][1]["Payload"]
    if change == "other_column":
        q["Answers"]["1"]["Display"] = "Different"
    elif change == "unpin":
        q["Randomization"] = {"Type": "All"}
    elif change == "subset":
        q["Randomization"]["Advanced"]["RandomSubSet"] = ["5"]
    elif change == "other_label":
        q["Choices"]["9"]["Display"] = "Your name"
    elif change == "second_write_in":
        q["Choices"]["5"]["TextEntry"] = "true"
    elif change == "missing":
        q["Randomization"]["Advanced"] = None
    elif change == "duplicate":
        q["Choices"]["5"]["Display"] = "Item 6"
    elif change == "hidden":
        q["DataVisibility"] = {"Hidden": True}
    elif change == "answer_shuffle":
        q["AnswerRandomization"] = {"Type": "All"}
    else:
        data["SurveyElements"][3]["Payload"]["Randomization"] = {
            "Type": "Advanced", "Advanced": {"FixedOrder": ["2", "5", "6", "11"]}
        }
    assert not import_qsf(data).proposed_choice_layouts
