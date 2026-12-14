"""The stimulus and the routing value must follow the same allocation."""

import json

import pytest

from edsl import FileStore, Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_piped_writes import write


def picture(key):
    return f'<img style="width: 140px;" src="https://lab.qualtrics.com/CP/Graphic.php?IM=IM_{key}">'


def treatment_source():
    data = instrument([["intro"], ["later"]])
    before, after, _, flow = data["SurveyElements"]
    before["Payload"]["QuestionText"] = "Introduction"
    after["Payload"][
        "QuestionText"
    ] = "Compare ${e://Field/art} and ${e://Field/description}"
    draw = randomizer(
        [
            write(1, art=picture("A"), description="<strong>Tea</strong>", group="red"),
            write(
                2,
                art=picture("B"),
                description="<strong>Coffee</strong>",
                group="green",
            ),
        ],
        SubSet=1,
        EvenPresentation=True,
    )
    flow["Payload"]["Flow"].insert(1, draw)
    return data, draw


def library():
    return {
        "IM_"
        + key: FileStore(
            base64_string=payload,
            mime_type="image/png",
            suffix="png",
            binary=True,
            extracted_text="",
        )
        for key, payload in (("A", "QQ=="), ("B", "Qg=="))
    }


def test_choice_of_picture_and_copy_keeps_the_same_draw_after_reload():
    data, _ = treatment_source()
    result = import_qsf(data, graphics=library(), allocation_scope="study")
    assert not result.diagnostics
    (audit,) = result.assignments
    assert audit["prompt_fields"] == ["art", "description"]
    survey = Survey.from_dict(json.loads(json.dumps(result.survey.to_dict())))
    assert len(result.scenario_list) == 1
    scenario = {k: v.base64_string for k, v in result.scenario_list[0].items()}
    for i, payload, label, group in [
        ("0", "QQ==", "Tea", "red"),
        ("1", "Qg==", "Coffee", "green"),
    ]:
        context = {"scenario": scenario, audit["question"]: {"answer": i}}
        text = survey["later"].render(context).question_text
        assert text == f"Compare ![]({payload}) and **{label}**"
        for key, expected in [
            ("group", group),
            ("description", f"<strong>{label}</strong>"),
        ]:
            assert (
                survey[audit["fields"][key]].answer_question_directly(context)["answer"]
                == expected
            )


def test_picture_grid_preserves_each_slot_and_scopes_width_and_emphasis():
    data, draw = treatment_source()
    data["SurveyElements"][1]["Payload"].update(QuestionType="DB", Selector="TB")
    for i, arm in enumerate(draw["Flow"]):
        cells = [picture(k) for k in ("AB" if i == 0 else "BA")]
        art, description, _ = arm["EmbeddedData"]
        art["Value"] = "<br>".join([" ".join(cells)] * 2)
        description["Value"] = "<strong><u>Read carefully</u></strong>"
    report = import_qsf(data, graphics=library(), allocation_scope="study")
    assert {d.feature for d in report.diagnostics} == {"StimulusContext"}
    css = report.humanize_schema["survey"]["custom_css"]
    assert "repeat(2, minmax(0, 1fr))" in css and "140px" in css and "underline" in css
    assert all(
        rule.startswith('.edsl-survey-item[data-question-name="later"] ')
        for rule in css.splitlines()
    )
    assert len(report.scenario_list[0]) == 2
    draw = report.assignments[0]["question"]
    values = {k: v.base64_string for k, v in report.scenario_list[0].items()}
    text = (
        report.survey["later"]
        .render({"scenario": values, draw: {"answer": "1"}})
        .question_text
    )
    assert (
        text
        == "Compare ![](Qg==)\n![](QQ==)\n![](Qg==)\n![](QQ==) and *Read carefully*"
    )


@pytest.mark.parametrize(
    "problem", ["missing", "active", "dynamic", "mixed", "label", "layout", "attribute"]
)
def test_unresolved_stimulus_keeps_the_whole_draw_under_review(problem):
    data, draw = treatment_source()
    files = library()
    art = draw["Flow"][0]["EmbeddedData"][0]
    after = data["SurveyElements"][1]["Payload"]
    if problem == "missing":
        files.pop("IM_B")
    if problem == "active":
        art["Value"] = art["Value"].replace("<img ", '<img onload="alert()" ')
    if problem == "dynamic":
        art["Value"] += "${e://Field/other}"
    if problem == "mixed":
        art["Value"] += "caption"
    if problem == "label":
        after.update(
            QuestionType="MC",
            Selector="SAVR",
            Choices={"1": {"Display": "${e://Field/art}"}, "2": {"Display": "B"}},
        )
    if problem == "layout":
        art["Value"] += "<br>" + art["Value"]
    if problem == "attribute":
        after["QuestionText"] = '<div title="${e://Field/art}">Hello</div>'
    result = import_qsf(data, graphics=files, allocation_scope="study")
    assert any(d.feature == "Randomizer" for d in result.diagnostics)
    assert not any("prompt_fields" in a for a in result.assignments)
    assert result.scenario_list is None


def test_fixed_sheet_and_randomized_sheet_share_files_and_preserve_grid_order():
    data, _ = treatment_source()
    source = data["SurveyElements"][0]["Payload"]
    source.update(
        QuestionType="DB",
        Selector="TB",
        QuestionText="Order<br>"
        + picture("A")
        + picture("B")
        + "<br>"
        + picture("B")
        + picture("A"),
    )
    report = import_qsf(data, graphics=library(), allocation_scope="study")
    assert {d.feature for d in report.diagnostics} == {"StimulusContext"}
    assert len(report.scenario_list[0]) == 2
    values = {k: v.base64_string for k, v in report.scenario_list[0].items()}
    message = report.survey["intro"].render({"scenario": values})
    assert message.question_text.splitlines() == [
        "Order",
        "![](QQ==)",
        "![](Qg==)",
        "![](Qg==)",
        "![](QQ==)",
    ]
    assert "repeat(2," in report.message_css["intro"]
    missing = import_qsf(data, graphics={}, allocation_scope="study")
    assert any(d.feature == "Media" for d in missing.diagnostics)
