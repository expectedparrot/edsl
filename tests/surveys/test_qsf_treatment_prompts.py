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


def copied_passage():
    data, draw = treatment_source()
    source, dest = [e["Payload"] for e in data["SurveyElements"][:2]]
    source.update(QuestionType="DB", Selector="TB",
                  QuestionText="<ol><li><strong>Tea</strong> &amp; fruit</li><li><p>Coffee</p></li></ol>")
    dest.update(QuestionText="${e://Field/description}", QuestionType="DB", Selector="TB")
    for index, arm in enumerate(draw["Flow"]):
        picture, description, group = arm["EmbeddedData"]
        description["Value"] = "Menu " + str(index) + ": ${q://" + source["QuestionID"] + "/QuestionText}"
        arm["EmbeddedData"] = [description, group]
    return data, draw


def test_copied_numbered_passage_and_routing_field_share_the_saved_allocation():
    from copy import deepcopy

    data, draw = copied_passage()
    original = deepcopy(data)
    result = import_qsf(data, allocation_scope="study")
    assert data == original
    plan, = result.assignments
    assert plan["prompt_fields"] == ["description"]
    survey = Survey.from_dict(result.survey.to_dict())
    for index, group in enumerate(("red", "green")):
        ctx = {plan["question"]: {"answer": str(index)}}
        assert survey[plan["fields"]["group"]].answer_question_directly(ctx)["answer"] == group
        text = survey["later"].render(ctx).question_text
        assert text.startswith(f"Menu {index}")
        assert "\n\n1. **Tea** " in text and text.endswith("\n2. Coffee")
        assert "${" not in text


@pytest.mark.parametrize("case", ["nested", "answer", "attribute", "active", "duplicate", "missing", "gap"])
def test_copied_passage_requires_a_unique_static_definition(case):
    from copy import deepcopy

    data, draw = copied_passage()
    element = data["SurveyElements"][0]
    source = element["Payload"]
    field = draw["Flow"][0]["EmbeddedData"][0]
    if case == "nested":
        source["QuestionText"] = "<ol><li><ol><li>Nested</li></ol></li></ol>"
    elif case == "answer":
        field["Value"] = field["Value"].replace("QuestionText", "ChoiceTextEntryValue")
    elif case == "attribute":
        field["Value"] = '<p title="' + field["Value"] + '">Hello</p>'
    elif case == "active":
        source["QuestionText"] += "<script>go()</script>"
    elif case == "duplicate":
        data["SurveyElements"].insert(0, deepcopy(element))
    elif case == "gap":
        source["QuestionText"] = "<ol><li>One</li>lost<li>Two</li></ol>"
    else:
        field["Value"] = "${q://QID999/QuestionText}"
    result = import_qsf(data, allocation_scope="study")
    assert not any(p.get("prompt_fields") for p in result.assignments)
    assert any(d.feature == "Randomizer" for d in result.diagnostics)


def treatment_grid():
    data, draw = treatment_source()
    for arm in draw["Flow"]:
        arm["EmbeddedData"] = arm["EmbeddedData"][-1:]
    data["SurveyElements"][1]["Payload"].update(
        QuestionType="Matrix", Selector="Likert", SubSelector="SingleAnswer",
        QuestionText="Rate the colors.",
        Choices={"1": {"Display": "Favorite"}, "2": {"Display": "Familiar"}},
        ChoiceOrder=[1, 2],
        Answers={
            "7": {"Display": "Like ${e://Field/group}"},
            "3": {"Display": "&nbsp;"},
            "1": {"Display": "Dislike ${e://Field/group}"},
        },
        AnswerOrder=[7, 3, 1],
    )
    return data, draw


def test_treatment_labels_keep_matrix_column_order_and_blank_codes():
    data, _ = treatment_grid()
    result = import_qsf(data, allocation_scope="study")
    plan, = result.assignments
    survey = Survey.from_dict(result.survey.to_dict())
    field = plan["fields"]["group"]
    for index, color in enumerate(("red", "green")):
        value = survey[field].answer_question_directly({plan["question"]: {"answer": str(index)}})
        rendered = survey["later"].render({field: value})
        assert rendered.question_options == ["Like " + color, "[3]", "Dislike " + color]
        answers = {"Favorite": "Like " + color, "Familiar": "[3]"}
        assert rendered.create_response_model()(answer=answers).model_dump()["answer"] == answers


def test_treatment_scale_collision_in_one_arm_preserves_finding():
    data, draw = treatment_grid()
    data["SurveyElements"][1]["Payload"]["Answers"]["7"]["Display"] = "${e://Field/group}"
    draw["Flow"][1]["EmbeddedData"][0]["Value"] = "[3]"
    result = import_qsf(data, allocation_scope="study")
    assert any(d.feature == "PipedText" for d in result.diagnostics)
