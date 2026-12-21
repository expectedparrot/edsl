"""An empty legacy Advanced record and an explicit shuffle are different controls."""

from copy import deepcopy
import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.test_cli_qsf import invoke


def battery(split):
    groups = [["intro", "first", "second"], ["more", "control"]] if split else [["intro", "first", "control"]]
    data = instrument(groups)
    elements = data["SurveyElements"]
    for e in elements[:-2]:
        q = e["Payload"]
        name = q["DataExportTag"]
        if name in ("intro", "more"):
            q.update(QuestionType="DB", Selector="TB")
            continue
        ids = ["1", "2", "3"] if name != "second" else ["1", "2"]
        yes = "Often" if name == "control" else "Agree"
        q.update(
            QuestionType="Matrix", Selector="Likert", SubSelector="SingleAnswer",
            ChoiceOrder=ids, Choices={key: {"Display": f"{name} statement {key}"} for key in ids},
            AnswerOrder=["1", "2"], Answers={"1": {"Display": "No"}, "2": {"Display": yes}},
            Validation={"Settings": {"Type": "None", "ForceResponse": "OFF"}},
            Randomization={"Type": "All" if name == "control" else "Advanced",
                           "Advanced": None, "TotalRandSubset": ""},
        )
        if split and name != "control":
            start = 1 if name == "first" else 4
            q["ChoiceDataExportTags"] = {k: f"scale{i}" for i, k in enumerate(ids, start)}
    elements[-2]["Payload"][0]["BlockElements"].insert(2, {"Type": "Page Break"})
    return data


@pytest.mark.parametrize("split", [False, True])
def test_review_legacy_scales(split, tmp_path):
    data = battery(split)
    original = deepcopy(data)
    result = import_qsf(data)
    keys = ["QIDfirst", "QIDsecond"] if split else ["QIDfirst"]
    assert list(result.inferred_matrix_orders) == keys
    assert not result.proposed_choice_layouts
    for key in keys:
        entry = result.inferred_matrix_orders[key]
        assert entry["kind"] == "legacy_listed_order" and entry["scale_pages"] == keys
        assert entry["controls"] == ["QIDcontrol"] and entry["randomization"] == {"Type": "None"}
        assert result.choice_layouts[key]["randomization"] is None
        assert any(d.source_id == key and d.feature == "InferredMatrixOrder" for d in result.diagnostics)
        assert not result.survey[key[3:]].randomize_items
    assert result.survey["control"].randomize_items and data == original
    path = tmp_path / "source.qsf"
    path.write_text(json.dumps(data))
    out = tmp_path / "draft.ep"
    status, receipt = invoke(path, out)
    assert status.exit_code == 0, status.output
    assert receipt["data"]["inferred_matrix_orders"] == result.inferred_matrix_orders
    assert any(w["code"] == "QSF_INFERRED_MATRIX_ORDER" for w in receipt["warnings"])
    saved = Survey.git.load(out, sync_coop=False)
    assert saved["control"].randomize_items and not saved["first"].randomize_items
    strict = tmp_path / "strict.ep"
    status, _ = invoke(path, strict, "--strict")
    assert status.exit_code and not strict.exists()
    for kind in ("All", "None"):
        mapping = {key: dict(row, randomization={"Type": kind}) for key, row in result.choice_layouts.items()}
        confirmed = import_qsf(data, choice_layouts=mapping)
        assert not confirmed.inferred_matrix_orders
        assert confirmed.survey["control"].randomize_items
        assert all(confirmed.survey[k[3:]].randomize_items == (kind == "All") for k in keys)


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("change", [
    "missing_field", "balance", "counter", "answer_counter", "newer_control", "visibility", "translated",
    "draw", "loop", "skip", "no_break", "row_id", "control", "scale", "partial", "recode",
    "no_intro", "different_validation", "second_placement", "duplicate", "reverse", "subset",
])
def test_do_not_treat_missing_policies_as_fixed_in_general(split, change):
    data = battery(split)
    elements = data["SurveyElements"]
    q = elements[1]["Payload"]
    control, blocks, root = [e["Payload"] for e in elements[-3:]]
    if change == "missing_field":
        q["Randomization"].pop("Advanced")
    elif change == "balance":
        q["Randomization"]["EvenPresentation"] = False
    elif change == "counter":
        q["NextChoiceId"] = 4
    elif change == "answer_counter":
        q["NextAnswerId"] = 3
    elif change == "newer_control":
        control["NextChoiceId"] = 4
    elif change == "visibility":
        q["DataVisibility"] = {"Hidden": False}
    elif change == "translated":
        q["Language"] = {"ES": {"QuestionText": "Texto"}}
    elif change == "draw":
        root["Flow"] = [randomizer(root["Flow"])]
    elif change == "loop":
        blocks[0]["Options"] = {"Looping": "Static"}
    elif change == "skip":
        blocks[0]["BlockElements"][0]["SkipLogic"] = [{"Type": "Question"}]
    elif change == "no_break":
        blocks[0]["BlockElements"].pop(2)
    elif change == "row_id":
        q["ChoiceOrder"].reverse()
    elif change == "control":
        control["Randomization"]["Type"] = "None"
    elif change == "scale":
        control["Answers"] = deepcopy(q["Answers"])
    elif change == "partial":
        q["Randomization"]["Advanced"] = {"RandomizeAll": ["1", "2"]}
    elif change == "recode":
        q["RecodeValues"] = {"1": "2", "2": "1"}
    elif change == "no_intro":
        blocks[0]["BlockElements"].pop(0)
    elif change == "different_validation":
        control["Validation"]["Settings"]["ForceResponse"] = "ON"
    elif change == "second_placement":
        root["Flow"].append(dict(root["Flow"][0], FlowID="FL_repeated"))
    elif change == "duplicate":
        elements.insert(0, deepcopy(elements[1]))
    elif change == "reverse":
        q["Randomization"]["ConsistentScaleReversal"] = False
    elif change == "subset":
        q["Randomization"]["TotalRandSubset"] = "2"
    assert not import_qsf(data).inferred_matrix_orders


@pytest.mark.parametrize("change", ["gap", "scale", "missing", "duplicate", "out_of_order"])
def test_split_pages_need_a_continuous_scale(change):
    data = battery(True)
    second = data["SurveyElements"][2]["Payload"]
    if change == "scale":
        second["Answers"]["1"]["Display"] = "Never"
    elif change == "missing":
        second.pop("ChoiceDataExportTags")
    elif change == "out_of_order":
        second["ChoiceDataExportTags"] = {"1": "scale5", "2": "scale4"}
    else:
        second["ChoiceDataExportTags"]["1"] = "scale6" if change == "gap" else "scale1"
    assert not import_qsf(data).inferred_matrix_orders
