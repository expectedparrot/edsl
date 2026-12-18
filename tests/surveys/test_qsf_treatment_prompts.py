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


def stratified_source():
    data, first = treatment_source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    second = randomizer(
        [
            write(
                3, art=picture("B"), description="<strong>Juice</strong>", group="blue"
            ),
            write(
                4, art=picture("A"), description="<strong>Milk</strong>", group="gold"
            ),
        ],
        "FL_west",
        SubSet=1,
        EvenPresentation=True,
    )
    entry = randomizer(
        [write(5, store="East"), write(6, store="West")],
        "FL_store",
        SubSet=1,
        EvenPresentation=True,
    )

    def branch(store, draw):
        term = dict(
            Type="Expression",
            LogicType="EmbeddedField",
            Operator="EqualTo",
            LeftOperand="store",
            RightOperand=store,
        )
        return dict(
            Type="Branch",
            FlowID="FL_if_" + store,
            Flow=[draw],
            BranchLogic={"Type": "BooleanExpression", "0": {"Type": "If", "0": term}},
        )

    flow[1:2] = [entry, branch("East", first), branch("West", second)]
    return data


def test_stratified_prompts_reuse_one_reached_draw_and_keep_the_latest_field():
    from edsl.cli_commands.surveys import _survey_summary

    result = import_qsf(
        stratified_source(), graphics=library(), allocation_scope="study"
    )
    assert not result.diagnostics
    entry, east, west = result.assignments
    assert east["machine"] != west["machine"]
    assert east["prompt_index"] == west["prompt_index"]
    assert [east["prompt_offset"], west["prompt_offset"]] == [0, 2]
    survey = Survey.from_dict(json.loads(json.dumps(result.survey.to_dict())))
    assert _survey_summary(survey)["randomization_guides"][0].endswith(
        "/stratified-images.md"
    )
    scenario = {k: v.base64_string for k, v in result.scenario_list[0].items()}
    for plan, code, payload, label, group in [
        (east, "0", "QQ==", "Tea", "red"),
        (east, "1", "Qg==", "Coffee", "green"),
        (west, "0", "Qg==", "Juice", "blue"),
        (west, "1", "QQ==", "Milk", "gold"),
    ]:
        context = {"scenario": scenario, plan["question"]: {"answer": code}}
        for step in (east, west):
            for name in step["fields"].values():
                context[name] = survey[name].answer_question_directly(context)
        assert context[west["fields"]["group"]]["answer"] == group
        name = plan["prompt_index"]
        context[name] = survey[name].answer_question_directly(context)
        assert (
            survey["later"].render(context).question_text
            == f"Compare ![]({payload}) and **{label}**"
        )


@pytest.mark.parametrize(
    "problem", ["overlap", "gap", "uniform", "layout", "duplicate"]
)
def test_ambiguous_stratified_prompts_stay_under_review(problem):
    data = stratified_source()
    _, entry, east, west, _ = data["SurveyElements"][-1]["Payload"]["Flow"]
    draw = west["Flow"][0]
    if problem == "overlap":
        west["BranchLogic"]["0"]["0"]["RightOperand"] = "East"
    elif problem == "gap":
        entry["Flow"].append(write(7, store="South"))
    elif problem == "uniform":
        draw["EvenPresentation"] = False
    elif problem == "layout":
        draw["Flow"][0]["EmbeddedData"][0]["Value"] = picture("A").replace("140", "130")
    else:
        draw["FlowID"] = east["Flow"][0]["FlowID"]
    result = import_qsf(data, graphics=library(), allocation_scope="study")
    assert result.diagnostics
    assert not any("prompt_index" in a for a in result.assignments)


def test_stratified_reservations_advance_only_in_the_reached_store(tmp_path):
    from collections import Counter
    from tests.surveys.test_qsf_stratified_allocation import run

    report = import_qsf(
        stratified_source(), graphics=library(), allocation_scope=str(tmp_path)
    )
    entry, east, west = report.assignments
    survey = Survey.from_dict(json.loads(json.dumps(report.survey.to_dict())))
    counts = Counter()
    for row in run(survey, [(str(i), "", "") for i in range(8)]):
        answers = row.answer
        store = answers[entry["fields"]["store"]]
        reached, skipped = (east, west) if store == "East" else (west, east)
        assert answers.get(skipped["question"]) is None
        code = answers[reached["question"]]
        slot = int(answers[reached["prompt_index"]])
        assert slot == (0 if store == "East" else 2) + int(code)
        assert (
            answers[west["fields"]["group"]] == ["red", "green", "blue", "gold"][slot]
        )
        counts[slot] += 1
    assert counts == Counter({0: 2, 1: 2, 2: 2, 3: 2})


def test_formatted_anchors_keep_raw_branch_codes_and_render_plain_labels():
    data, draw = treatment_grid()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    data["SurveyElements"][1]["Payload"]["Choices"]["1"]["Display"] = "Rate ${e://Field/row}"
    codes = ["choose <strong>&#39;red&#39;</strong>", "try<b> green</b>"]
    for i, (arm, code) in enumerate(zip(draw["Flow"], codes)):
        arm["EmbeddedData"][0]["Value"] = code
        term = dict(
            Type="Expression", LogicType="EmbeddedField", LeftOperand="group",
            Operator="EqualTo", RightOperand=code,
        )
        flow.insert(-1, dict(
            Type="Branch", FlowID=f"FL_if_{i}",
            Flow=[write(10 + i, row=f"<strong>Option {i}</strong>")],
            BranchLogic={"Type": "BooleanExpression", "0": {"Type": "If", "0": term}},
        ))
    result = import_qsf(data, allocation_scope="study")
    assert not any(d.feature in {"PipedText", "Randomizer", "Branch"} for d in result.diagnostics)
    plan, left, right = result.assignments
    saved = Survey.from_dict(result.survey.to_dict())
    field = plan["fields"]["group"]
    for i, text in enumerate(("choose 'red'", "try green")):
        value = saved[field].answer_question_directly({plan["question"]: {"answer": str(i)}})
        assert value["answer"] == codes[i]
        context = {field: value}
        for j, branch in enumerate([left, right]):
            if j == i:
                context[branch["condition_question"]] = {"answer": "taken"}
            row = branch["fields"]["row"]
            context[row] = saved[row].answer_question_directly(context)
        q = saved["later"].render(context)
        assert q.question_items == [f"Rate Option {i}", "Familiar"]
        assert q.question_options == ["Like " + text, "[3]", "Dislike " + text]


@pytest.mark.parametrize("value", [
    "<b>[3]</b>", "<b>&#123;&#123;unsafe&#125;&#125;</b>", "<b>open",
    "<strong style='color:red'>red</strong>", "<img src='bad'>",
])
def test_unresolved_or_colliding_formatted_anchor_keeps_finding(value):
    data, draw = treatment_grid()
    data["SurveyElements"][1]["Payload"]["Answers"]["7"]["Display"] = "${e://Field/group}"
    draw["Flow"][0]["EmbeddedData"][0]["Value"] = value
    result = import_qsf(data, allocation_scope="study")
    assert any(d.feature == "PipedText" for d in result.diagnostics)


def test_common_highlight_uses_question_css_and_preserves_bold_text():
    data, draw = treatment_source()
    data["SurveyElements"][1]["Payload"]["QuestionText"] = "Try ${e://Field/description}"
    for arm in draw["Flow"]:
        arm["EmbeddedData"].pop(0)
        entry = arm["EmbeddedData"][0]
        entry["Value"] = '<span style="background-color:#ffff00;">a ' + entry["Value"] + '</span>'
    result = import_qsf(data, allocation_scope="study")
    plan, = result.assignments
    assert plan["prompt_fields"] == ["description"]
    css = result.humanize_schema["survey"]["custom_css"]
    assert 'data-question-name="later"' in css and "background-color: #ffff00" in css
    saved = Survey.from_dict(result.survey.to_dict())
    for i, label in enumerate(("Tea", "Coffee")):
        q = saved["later"].render({plan["question"]: {"answer": str(i)}})
        assert q.question_text == "Try _a **" + label + "**_"
    entry["Value"] = entry["Value"].replace("#ffff00", "#abcdef")
    assert any(d.feature == "Randomizer" for d in import_qsf(data, allocation_scope="study").diagnostics)


def strip_source():
    data, draw = treatment_source()
    data["SurveyElements"][1]["Payload"].update(
        QuestionType="DB", Selector="TB",
        QuestionText=(
            '<b>Offer</b><table border="0" cellpadding="0" cellspacing="0" style="width:400px;">'
            '<tbody><tr><td>' + picture("A").replace("140px", "70px") + '</td>'
            '<td>${e://Field/art}</td></tr></tbody></table>${e://Field/description}'
        ),
    )
    first, second = draw["Flow"]
    first["EmbeddedData"][1] = {
        "Field": "description", "Type": "Recipient",
        "Description": "description", "VariableType": "String",
    }
    second["EmbeddedData"][1]["Value"] = '<div>Choose <b>coffee</b></div><div><u>Today<br></u>'
    return data, draw


def test_literal_and_recipient_passages_share_one_balanced_picture_strip():
    data, _ = strip_source()
    result = import_qsf(data, graphics=library(), allocation_scope="offers")
    assert {d.feature for d in result.diagnostics} == {"StimulusContext"}
    plan, = result.assignments
    survey = Survey.from_dict(result.survey.to_dict())
    css = result.message_css["later"]
    assert "70fr" in css and "140fr" in css and "underline" in css
    field = plan["fields"]["description"]
    for index, extra, picture_code, passage in [
        ("0", {}, "QQ==", ""),
        ("0", {"description": "{{ 1 + 2 }}"}, "QQ==", "{{ 1 + 2 }}"),
        ("1", {"description": "unused"}, "Qg==", "Choose **coffee** *Today*"),
    ]:
        scenario = {k: v.base64_string for k, v in result.scenario_list[0].items()}
        context = {"scenario": {**scenario, **extra}, plan["question"]: {"answer": index}}
        context[field] = survey[field].answer_question_directly(context)
        text = survey["later"].render(context).question_text
        expected = f"**Offer** ![](QQ==) ![]({picture_code}) {passage}"
        assert " ".join(text.split()) == expected.strip()


@pytest.mark.parametrize("problem", ["active", "ragged", "sparse_picture", "mixed_emphasis"])
def test_unresolved_strip_or_ambiguous_copy_stays_under_review(problem):
    data, draw = strip_source()
    source = data["SurveyElements"][1]["Payload"]
    if problem == "active":
        source["QuestionText"] = source["QuestionText"].replace("<td>", '<td onclick="run()">')
    elif problem == "ragged":
        source["QuestionText"] = source["QuestionText"].replace("<tr>", "<tr><td>caption</td>")
    elif problem == "sparse_picture":
        draw["Flow"][0]["EmbeddedData"].pop(0)
    else:
        draw["Flow"][1]["EmbeddedData"][1]["Value"] += "<em>Other</em>"
    result = import_qsf(data, graphics=library(), allocation_scope="offers")
    assert {"Media", "Randomizer"}.intersection(d.feature for d in result.diagnostics)
    assert "grid-template-columns" not in result.message_css.get("later", "")


def test_only_selected_arm_discloses_a_prior_draw_alongside_an_image():
    data, draw = treatment_source()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow.insert(0, randomizer(
        [write(3, prize="Tea"), write(4, prize="Coffee")], "FL_prize", SubSet=1,
    ))
    draw["Flow"][1]["EmbeddedData"].extend(
        write(5, disclosure="You won ${e://Field/prize}.")["EmbeddedData"]
    )
    result = import_qsf(data, graphics=library(), allocation_scope="offers")
    prior, plan = result.assignments
    assert plan["field_inputs"] == prior["fields"]
    field = result.survey[plan["fields"]["disclosure"]]
    for row in result.scenario_list:
        context = {"scenario": row}
        name = prior["fields"]["prize"]
        context[name] = result.survey[name].answer_question_directly(context)
        for arm in ("0", "1"):
            context[plan["question"]] = {"answer": arm}
            expected = "" if arm == "0" else f"You won {row['prize']}."
            assert field.answer_question_directly(context)["answer"] == expected
