import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from edsl.questions.exceptions import QuestionAnswerValidationError
from tests.surveys.test_qsf_import import instrument


def table():
    data = instrument()
    raw = data["SurveyElements"][0]["Payload"]
    rows = {"3": {"Display": "First"}, "6": {"Display": "Second"}}
    col = {
        "QuestionID": "QID2#4",
        "DataExportTag": "feedback#4",
        "QuestionType": "Matrix",
        "Selector": "Likert",
        "SubSelector": "SingleAnswer",
        "QuestionText": "<b>How often?</b>",
        "Choices": rows,
        "Answers": {"1": {"Display": "Always"}, "7": {"Display": "Never"}},
        "AnswerOrder": [7, 1],
        "RecodeValues": {"7": "0", "1": "-5"},
        "ChoiceDataExportTags": {"3": "first_row"},
    }
    raw.update(
        QuestionType="SBS",
        Selector="SBSMatrix",
        QuestionText="Habits",
        Choices=rows,
        ChoiceOrder=[6, 3],
        NumberOfQuestions=1,
        AdditionalQuestions={"4": col},
    )
    return data, raw, col


@pytest.mark.parametrize("required", [True, False])
def test_roundtrip_column_labels_response_domain_and_export_codes(required):
    data, raw, col = table()
    col["Validation"] = {"Settings": {"ForceResponse": "ON" if required else "OFF"}}
    raw["Randomization"] = {"Type": "All", "Advanced": None, "TotalRandSubset": ""}
    r = import_qsf(data)
    native = Survey.from_dict(r.survey.to_dict()).questions[-1]
    assert native.question_text == "Habits\nHow often?"
    assert native.question_items == ["Second", "First"] and native.randomize_items
    assert native.question_options == ["Never", "Always"]
    mapping = r.side_by_side[native.question_name]
    assert mapping["qid"] == "QID2#4" and mapping["export_tag"] == "feedback#4"
    assert mapping["rows"] == {"6": "Second", "3": "First"}
    assert mapping["row_export_tags"] == {"3": "first_row"}
    assert mapping["choices"] == {"7": "Never", "1": "Always"}
    assert mapping["recodes"] == {"7": "0", "1": "-5"}
    assert native.allow_partial is not required
    response = {"answer": {"First": "Always"}}
    if required:
        with pytest.raises(QuestionAnswerValidationError):
            native._validate_answer(response)
    else:
        assert native._validate_answer(response)["answer"] == response["answer"]


@pytest.mark.parametrize(
    "change",
    [
        "extra_column",
        "missing_column",
        "row_order",
        "answers",
        "script",
        "template",
        "custom_validation",
        "different_rows",
        "contradictory_validation",
    ],
)
def test_incomplete_or_customized_table_is_not_counted(change):
    data, raw, col = table()
    if change == "extra_column":
        raw["AdditionalQuestions"]["9"] = dict(col)
        raw["NumberOfQuestions"] = 2
    elif change == "missing_column":
        raw["NumberOfQuestions"] = 2
    elif change == "row_order":
        raw["ChoiceOrder"] = [3, 3]
    elif change == "answers":
        col["Answers"]["1"]["DisplayLogic"] = {"Type": "BooleanExpression"}
    elif change == "script":
        col["QuestionJS"] = "calculateValue()"
    elif change == "template":
        col["QuestionText"] = "{{ respondent.answer }}"
    elif change == "custom_validation":
        raw["Validation"] = {"Settings": {"Type": "CustomValidation"}}
    elif change == "different_rows":
        col["Choices"] = {"7": {"Display": "extra"}}
    else:
        raw["Validation"] = {"Settings": {"ForceResponse": "ON"}}
        col["Validation"] = {"Settings": {"ForceResponse": "OFF"}}
    r = import_qsf(data)
    assert r.survey.question_names == ["consent"]
    assert not r.side_by_side
    assert any(d.source_id == "QID2" and d.feature == "SBS" for d in r.diagnostics)


def test_archived_matrix_keeps_the_column_crosswalk():
    data, _, _ = table()
    data["SurveyElements"][2]["Payload"][0]["BlockElements"].pop()
    r = import_qsf(data, include_archived_questions=True)
    assert not r.side_by_side
    assert r.archived_questions.side_by_side["feedback"]["qid"] == "QID2#4"
    assert r.archived_questions.survey.questions[0].question_type == "matrix"


def test_mixed_table_keeps_independent_cells_and_nested_export_keys():
    from copy import deepcopy

    data, raw, first = table()
    second = deepcopy(first)
    second.update(
        QuestionID="QID2#9",
        DataExportTag="feedback#9",
        Selector="TE",
        SubSelector="Medium",
        QuestionText="Distance",
        Answers={"5": {"Display": "km"}},
        AnswerOrder=[5],
        RecodeValues={},
        Validation={
            "Settings": {
                "Type": "ContentType",
                "ContentType": "ValidNumber",
                "ForceResponse": "ON",
            }
        },
    )
    raw.update(NumberOfQuestions=2, AdditionalQuestions={"4": first, "9": second})
    report = import_qsf(data)
    q = report.survey.questions[-1]
    assert q.question_type == "side_by_side" and q.question_items == ["Second", "First"]
    assert [c["key"] for c in q.question_columns] == ["4", "9"]
    assert q.question_columns[1]["fields"] == [{"key": "5", "label": "km"}]
    answer = {"First": {"9": {"5": 0}}, "Second": {"4": "Never", "9": {"5": 1.5}}}
    assert q._validate_answer({"answer": answer})["answer"] == answer
    mapping = report.side_by_side[q.question_name]["columns"]
    assert (
        mapping["9"]["export_tag"] == "feedback#9"
        and mapping["4"]["recodes"]["7"] == "0"
    )


def test_request_whole_optional_table_only_when_columns_agree():
    from edsl.coop.coop_humanize_schema import validate_humanize_schema, HumanizeSchemaValidationError

    data, raw, col = table()
    second = dict(col, QuestionID="QID2#9", DataExportTag="feedback#9", QuestionText="Where?")
    raw.update(NumberOfQuestions=2, AdditionalQuestions={"4": col, "9": second},
               Randomization={"Type": "None", "EvenPresentation": True})
    col["Validation"] = {"Settings": {"ForceResponse": "RequestResponse"}}
    assert any(d.feature == "RequestResponse" for d in import_qsf(data).diagnostics)
    second["Validation"] = col["Validation"]
    report = import_qsf(data)
    survey = Survey.from_dict(report.survey.to_dict())
    q = survey.questions[-1]
    assert q.question_type == "side_by_side"
    assert report.humanize_schema["questions"][q.question_name] == {"optional": True, "request_response": True}
    validate_humanize_schema(survey, report.humanize_schema)
    q.question_columns[0]["required"] = True
    with pytest.raises(HumanizeSchemaValidationError, match="required columns"):
        validate_humanize_schema(survey, report.humanize_schema)


def picture_table(tmp_path):
    from PIL import Image
    from edsl import FileStore

    data, raw, col = table()
    images = {}
    for key, color in (("IM_left", "red"), ("IM_right", "blue")):
        path = tmp_path / (key + ".png")
        Image.new("RGB", (2, 3), color).save(path)
        images[key, ""] = FileStore(str(path))
    left = '<img alt="First" width="80" src="https://example.qualtrics.com/CP/Graphic.php?IM=IM_left">'
    right = '<img height="70" src="https://example.qualtrics.com/CP/Graphic.php?IM=IM_right" />'
    raw.update(QuestionText="Compare " + left + " to " + right, NumberOfQuestions=2)
    col["QuestionText"] = right + "</div>"
    raw["AdditionalQuestions"]["9"] = dict(col, QuestionID="QID2#9", QuestionText="<b>Other</b>" + left)
    return data, raw, images


@pytest.mark.parametrize("archived", [False, True])
def test_table_pictures_share_files_and_keep_column_keys(tmp_path, archived):
    from copy import deepcopy
    from edsl import ScenarioList
    from edsl.coop.coop_humanize_schema import validate_humanize_schema
    from edsl.coop.exceptions import HumanizeSchemaValidationError

    data, _, images = picture_table(tmp_path)
    if archived:
        data["SurveyElements"][2]["Payload"][0]["BlockElements"].pop()
    original = deepcopy(data)
    report = import_qsf(data, graphics=images, include_archived_questions=True)
    assert data == original
    package = report.archived_questions if archived else report
    survey = Survey.from_dict(package.survey.to_dict())
    row = ScenarioList.from_dict(package.scenario_list.to_dict())[0]
    item = survey["feedback"]
    assert item.question_type == "side_by_side"
    assert [c["key"] for c in item.question_columns] == ["4", "9"]
    assert "https:" not in item.question_text
    for key, _ in images:
        field = "qsf_graphic_" + key
        assert item.question_text.count("scenario." + field) == 2
        assert row[field].base64_string == images[key, ""].base64_string
    options = deepcopy(package.humanize_schema)
    validate_humanize_schema(survey, options)
    entry = options["questions"]["feedback"]
    assert entry["prompt_content"][1]["width"] == 80
    headers = entry["column_content"]
    assert headers["4"] == [{"tag": "img", "field": "qsf_graphic_IM_right", "height": 70}]
    assert headers["9"][-1]["field"] == "qsf_graphic_IM_left"
    headers["invalid"] = headers.pop("4")
    with pytest.raises(HumanizeSchemaValidationError, match="column keys"):
        validate_humanize_schema(survey, options)


@pytest.mark.parametrize("change", ["missing", "script", "dynamic", "bad_attributes", "invalid_axis"])
def test_failed_table_never_leaks_partial_files(tmp_path, change):
    data, raw, images = picture_table(tmp_path)
    col = raw["AdditionalQuestions"]["9"]
    if change == "missing":
        images.pop(("IM_left", ""))
    elif change == "script":
        col["QuestionText"] += "<script>bad()</script>"
    elif change == "dynamic":
        col["QuestionText"] += "${e://Field/unknown}"
    elif change == "bad_attributes":
        col["QuestionText"] = col["QuestionText"].replace("<img", '<img onerror="bad()"')
    else:
        col["Answers"] = {}
    report = import_qsf(data, graphics=images)
    assert not report.side_by_side
    assert not report.scenario_list
    assert "feedback" not in report.humanize_schema["questions"]


@pytest.mark.parametrize("switch", [None, False, True])
def test_entire_table_replays_one_row_order_in_model_and_validation(switch):
    import random
    from edsl.invigilators.question_item_processor import QuestionItemProcessor
    from edsl.runner.question_resolution import resolve_question_data
    from edsl.surveys.option_draw import draw_row_seeds, replay_row_draw

    data, raw, col = table()
    raw["AdditionalQuestions"]["9"] = dict(col, QuestionID="QID2#9", SubSelector="MultipleAnswer")
    raw.update(NumberOfQuestions=2, Randomization={"Type": "All", "Advanced": None, "TotalRandSubset": ""})
    if switch is not None:
        raw["Randomization"].update(ConsistentScaleReversal=switch, EvenPresentation=False)
    result = import_qsf(data)
    assert not any(d.feature == "Randomization" for d in result.diagnostics)
    survey = Survey.from_dict(result.survey.to_dict())
    item = survey["feedback"]
    rng = random.Random(7)
    seen = set()
    for _ in range(12):
        seed = draw_row_seeds(survey.questions, rng=rng)["feedback"]
        expected = replay_row_draw(["Second", "First"], [], seed)
        shown = QuestionItemProcessor({}, {}).get_question_items(dict(item.to_dict(), item_randomization_seed=seed))
        resolved = resolve_question_data(item.to_dict(), {}, {}, item_randomization_seed=seed)
        assert shown == expected == resolved["question_items"]
        assert [c["key"] for c in resolved["question_columns"]] == ["4", "9"]
        assert item.question_items == ["Second", "First"]
        seen.add(tuple(shown))
    assert len(seen) == 2
    answers = {"First": {"4": "Always", "9": ["Never"]}, "Second": {"4": "Never"}}
    assert item._validate_answer({"answer": answers})["answer"] == answers


@pytest.mark.parametrize("setting", [
    {"EvenPresentation": True}, {"Advanced": {"RandomSubSet": ["3"]}}, {"TotalRandSubset": "1"},
])
def test_full_row_shuffle_cannot_erase_a_sample_or_balancing_request(setting):
    data, raw, col = table()
    raw["AdditionalQuestions"]["9"] = dict(col, QuestionID="QID2#9")
    raw.update(NumberOfQuestions=2, Randomization={"Type": "All", **setting})
    assert not import_qsf(data).side_by_side


def comparison():
    data, raw, left = table()
    left["QuestionText"] = "<b>${e://Field/left}</b>"
    right = dict(left, QuestionID="QID2#9", DataExportTag="feedback#9",
                 QuestionText="Compare ${e://Field/right}")
    raw.update(NumberOfQuestions=2, AdditionalQuestions={"4": left, "9": right},
               Randomization={"Type": "All"})
    draw = dict(
        Type="BlockRandomizer", FlowID="FL_draw", SubSet=1, EvenPresentation=True,
        Flow=[dict(Type="EmbeddedData", FlowID=f"FL_arm{i}", EmbeddedData=[
            dict(Type="Custom", Field="left", Value=a),
            dict(Type="Custom", Field="right", Value=b),
        ]) for i, (a, b) in enumerate([("Train", "Bus"), ("Bus", "Train")])],
    )
    data["SurveyElements"][-1]["Payload"]["Flow"].insert(0, draw)
    return data, raw, draw


def test_saved_draw_changes_headings_without_changing_column_keys(tmp_path):
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app

    data, _, _ = comparison()
    source = tmp_path / "input.qsf"
    path = tmp_path / "output.ep"
    source.write_text(json.dumps(data))
    result = CliRunner().invoke(app, ["surveys", "import-qsf", str(source),
                                      "--output", str(path), "--allocation-scope", "commute"])
    assert result.exit_code == 0, result.output
    receipt = json.loads(result.output)["data"]
    assert receipt["piped_table_headings"] == {"feedback": ["4", "9"]}
    table = Survey.git.load(path, sync_coop=False)["feedback"]
    assert table.randomize_items
    for a, b in (("Train", "Bus"), ("Bus", "Train")):
        inputs = {"qsf_left": {"answer": a}, "qsf_right": {"answer": b}}
        shown = table.render(inputs)
        from edsl.runner.question_resolution import resolve_question_data

        resolved = resolve_question_data(
            table.to_dict(), {key: row["answer"] for key, row in inputs.items()}, {},
            item_randomization_seed=3,
        )
        assert resolved["question_columns"] == shown.question_columns
        assert shown.question_columns == table.render(inputs, return_dict=True)["question_columns"]
        assert [(c["key"], c["label"]) for c in shown.question_columns] == [
            ("4", a), ("9", "Compare " + b)
        ]
        answer = {"First": {"4": "Never", "9": "Always"}}
        assert shown._validate_answer({"answer": answer})["answer"] == answer


@pytest.mark.parametrize("bad", ["absent", "template", "attribute", "collision", "future"])
def test_unsafe_or_ambiguous_table_headings_are_reviewed(bad):
    data, raw, draw = comparison()
    column = raw["AdditionalQuestions"]["9"]
    if bad == "future":
        data["SurveyElements"][-1]["Payload"]["Flow"].reverse()
    elif bad == "collision":
        column["QuestionText"] = "${e://Field/right}"
        draw["Flow"][1]["EmbeddedData"][1]["Value"] = "Bus"
    else:
        column["QuestionText"] = {
            "absent": "${e://Field/unknown}",
            "template": "&#123;&#123; unsafe }} ${e://Field/right}",
            "attribute": '<span title="${e://Field/right}">Title</span>',
        }[bad]
    report = import_qsf(data, allocation_scope="commute")
    assert not report.side_by_side
    assert any(d.feature == "SBS" for d in report.diagnostics)


def test_comparison_model_prompt_keeps_the_assigned_headings():
    import json
    from edsl import Agent, Model

    data, _, _ = comparison()
    report = import_qsf(data, allocation_scope="commute")
    prompts = []

    def respond(user_prompt, system_prompt, files_list):
        prompts.append(user_prompt)
        if "Participer" in user_prompt:
            return '"Oui"'
        return json.dumps({"First": {"4": "Never", "9": "Always"}})

    result = report.survey.by(report.scenario_list[0]).by(Agent(traits={"respondent_id": "one"})).by(
        Model("test", func=respond)
    ).run(cache=False, disable_remote_inference=True, disable_remote_cache=True,
          progress_bar=False, stop_on_exceptions=True)[0]
    assert (result.answer["qsf_left"], result.answer["qsf_right"]) == ("Train", "Bus")
    assert '"4": ' + result.answer["qsf_left"] in prompts[-1]
    assert '"9": Compare ' + result.answer["qsf_right"] in prompts[-1]


def test_direct_agent_receives_assigned_headings():
    from edsl import Agent, Model

    data, _, _ = comparison()
    report = import_qsf(data, allocation_scope="direct")

    def answer(self, question, scenario):
        if question.question_name == "consent":
            return "Oui"
        labels = {c["label"] for c in question.question_columns}
        assert labels == {"Bus", "Compare Train"}
        return {"First": {"4": "Never", "9": "Always"}}

    person = Agent(traits={"respondent_id": "one"})
    person.add_direct_question_answering_method(answer)
    result = report.survey.by(report.scenario_list[1]).by(person).by(Model("test")).run(
        cache=False, disable_remote_inference=True, disable_remote_cache=True,
        progress_bar=False, stop_on_exceptions=True,
    )[0]
    assert result.answer["feedback"]["First"] == {"4": "Never", "9": "Always"}


def conditional_table():
    data, raw, col = table()
    data["SurveyElements"][2]["Payload"][0]["BlockElements"][0].pop("SkipLogic")
    raw["Choices"]["3"]["DisplayLogic"] = {
        "Type": "BooleanExpression", "inPage": False,
        "0": {"Type": "If", "0": {
            "Type": "Expression", "LogicType": "Question", "QuestionID": "QID1",
            "ChoiceLocator": "q://QID1/SelectableChoice/7", "Operator": "Selected",
        }},
    }
    col["Validation"] = {"Settings": {"ForceResponse": "ON"}}
    return data, raw


def test_cli_lists_all_possible_table_keys(tmp_path):
    import json
    from click.testing import CliRunner
    from edsl.__main__ import app

    data, _ = conditional_table()
    source = tmp_path / "input.qsf"
    source.write_text(json.dumps(data))
    result = CliRunner().invoke(app, ["surveys", "import-qsf", str(source),
                                      "--output", str(tmp_path / "output.ep")])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["data"]["conditional_tables"] == {"feedback": ["row_6", "row_3"]}


def test_submitted_rows_survive_reload_and_reject_hidden_cells():
    data, raw = conditional_table()
    report = import_qsf(data)
    item = Survey.from_dict(report.survey.to_dict())["feedback"]
    assert report.side_by_side["feedback"]["columns"]["4"]["rows"] == {"6": "row_6", "3": "row_3"}
    both = item.render({"consent": {"answer": "Oui"}})
    one = item.render({"consent": {"answer": "Non"}})
    assert both.question_items == ["row_6", "row_3"]
    assert one.item_labels == {"row_6": "Second"}
    response = {"answer": {"row_6": {"4": "Never"}}}
    one._validate_answer(response)
    with pytest.raises(QuestionAnswerValidationError):
        both._validate_answer(response)
    with pytest.raises(QuestionAnswerValidationError):
        one._validate_answer(both._simulate_answer())
    with pytest.raises(QuestionAnswerValidationError):
        item._validate_answer(response)
    raw["Choices"]["3"]["DisplayLogic"]["inPage"] = True
    assert not import_qsf(data).side_by_side


def test_loop_table_keeps_source_columns_each_visit_and_exact_field():
    data, raw, col = table()
    block = data["SurveyElements"][2]["Payload"][0]
    block["BlockElements"] = block["BlockElements"][-1:]
    block["Options"] = {"Looping": "Static", "LoopingOptions": {
        "Static": {"1": {"1": "Tea", "2": "Green"}, "2": {"1": "Juice", "2": "Apple"}},
        "Randomization": "All",
    }}
    raw["Choices"]["6"]["Display"] = "${lm://Field/1}"
    col["Answers"]["1"]["Display"] = "${lm://Field/2}"
    raw["Choices"]["3"]["DisplayLogic"] = {
        "Type": "BooleanExpression", "0": {"Type": "If", "0": {
            "Type": "Expression", "LogicType": "EmbeddedField",
            "LeftOperand": "guest", "Operator": "NotEmpty",
        }},
    }
    report = import_qsf(data)
    assert len(report.side_by_side) == 2
    for name, mapping in report.side_by_side.items():
        column = mapping["columns"]["4"]
        assert column["qid"] == "QID2#4"
        label, option = {"1": ("Tea", "Green"), "2": ("Juice", "Apple")}[column["loop_row"]]
        item = report.survey[name]
        assert item.question_columns[0]["options"] == ["Never", option]
        assert item.render({"qsf_guest": {"answer": ""}}).item_labels == {"row_6": label}
        assert item.render({"qsf_guest": {"answer": "yes"}}).question_items == ["row_6", "row_3"]


@pytest.mark.parametrize("direct", [True, False])
def test_table_agent_sees_only_visible_labels_and_answers_by_key(direct):
    import json
    from edsl import Agent, Model, QuestionSideBySide, QuestionMultipleChoice

    table = QuestionSideBySide(
        question_name="rate", question_text="Rate this route",
        question_items="{{ ['a'] if route.answer == 'Bus' else ['a', 'b'] }}",
        item_labels={"a": "By {{ route.answer | verbatim }}", "b": "Private"},
        question_columns=[dict(key="4", label="Used", kind="radio", options=["Yes", "No"])],
    )
    survey = Survey([QuestionMultipleChoice(question_name="route", question_text="Which route?",
                                            question_options=["Bus", "Train"]), table])
    answer = {"a": {"4": "Yes"}}
    person = Agent()
    prompts = []

    def respond(user_prompt, system_prompt, files_list):
        prompts.append(user_prompt)
        return json.dumps("Bus" if "Which route?" in user_prompt else answer)

    def reply(self, question, scenario):
        if question.question_name == "route":
            return "Bus"
        assert question.item_labels == {"a": "By Bus"}
        return answer

    if direct:
        person.add_direct_question_answering_method(reply)
    result = survey.by(person).by(Model("test", func=respond)).run(
        cache=False, disable_remote_inference=True, disable_remote_cache=True,
        progress_bar=False, stop_on_exceptions=True,
    )[0]
    assert result.answer["rate"] == answer
    if not direct:
        assert "By Bus" in prompts[-1] and "Private" not in prompts[-1]
