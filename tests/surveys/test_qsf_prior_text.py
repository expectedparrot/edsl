"""Ordinary follow-ups on text and form entries, including earlier block exits."""

import pytest
from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_entry_conditions import source
from tests.surveys.test_qsf_native_randomization import instrument, shuffle


def filled(name="entry", suffix=""):
    logic = source("NotEmpty", None)["SurveyElements"][-1]["Payload"]["Flow"][1]["BranchLogic"]
    locator = f"q://QID{name}/ChoiceTextEntryValue{suffix}"
    logic["0"]["0"].update(QuestionID="QID" + name, ChoiceLocator=locator, LeftOperand=locator)
    return logic


def form_data(suffix="/2"):
    data = instrument([("entry", "follow", "later"), ("end",)])
    elements = data["SurveyElements"]
    elements[0]["Payload"].update(
        Selector="FORM", Choices={"2": {"Display": "Note"}, "5": {"Display": "Comment"}},
        ChoiceOrder=["5", "2"],
    )
    elements[1]["Payload"]["DisplayLogic"] = filled(suffix=suffix)
    elements[2]["Payload"]["DisplayLogic"] = filled("follow")
    return data


def test_form_uses_source_id_and_skips_stale_followup(tmp_path):
    report = import_qsf(form_data())
    assert not any(d.feature == "DisplayLogic" for d in report.diagnostics)
    path = tmp_path / "form.ep"
    report.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    first = survey.next_group()
    assert first["question_names"] == ["entry_5", "entry_2"]
    for value in (None, "", " ", "0", "None", "it's filled"):
        answers = {"entry_5": "other", "entry_2": value}
        page = survey.next_group(first["group_name"], answers)
        assert page["question_names"] == (["follow"] if value else ["end"])
        if value:
            for reply in ("", "ok"):
                later = survey.next_group(page["group_name"], {**answers, "follow": reply})
                assert later["question_names"] == (["later"] if reply else ["end"])
    assert survey.next_group(
        first["group_name"], {"entry_2": "", "follow": "stale"}
    )["question_names"] == ["end"]


@pytest.mark.parametrize("suffix", ["", "/1", "/5/2"])
def test_unbound_form_field_requires_review(suffix):
    assert any(d.feature == "DisplayLogic" for d in import_qsf(form_data(suffix)).diagnostics)


def early_exit(condition="Empty"):
    data = instrument([("entry", "next_text"), ("follow",), ("end",)])
    elements = data["SurveyElements"]
    elements[2]["Payload"]["DisplayLogic"] = filled("next_text")
    elements[-2]["Payload"][0]["BlockElements"][0]["SkipLogic"] = [{
        "ChoiceLocator": "q://QIDentry/ChoiceTextEntryValue",
        "Condition": condition, "SkipToDestination": "ENDOFBLOCK",
    }]
    return data


@pytest.mark.parametrize("condition,exit_value,stay", [("Empty", "", "0"), ("NotEmpty", "0", "")])
def test_exit_hides_stale_entry_and_later_followup(condition, exit_value, stay):
    report = import_qsf(early_exit(condition))
    assert not any(d.feature in ("DisplayLogic", "SkipLogic") for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    first = survey.next_group()["group_name"]
    assert survey.next_group(first, {"entry": stay})["question_names"] == ["next_text"]
    assert survey.next_group(
        first, {"entry": exit_value, "next_text": "stale"}
    )["question_names"] == ["end"]
    for reply in ("", "hello"):
        nxt = survey.next_question("next_text", {"entry.answer": stay, "next_text.answer": reply})
        assert nxt.question_name == ("follow" if reply else "end")


def test_unknown_exit_and_indeterminate_order_require_review():
    data = early_exit()
    rule = data["SurveyElements"][-2]["Payload"][0]["BlockElements"][0]["SkipLogic"][0]
    rule["Locator"] = "q://QIDother/ChoiceTextEntryValue"
    assert {"SkipLogic", "DisplayLogic"} <= {d.feature for d in import_qsf(data).diagnostics}
    data = instrument([("entry",), ("follow",)])
    data["SurveyElements"][1]["Payload"]["DisplayLogic"] = filled()
    shuffle(data)
    assert any(d.feature == "DisplayLogic" for d in import_qsf(data).diagnostics)
