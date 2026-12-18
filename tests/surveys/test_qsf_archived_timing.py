"""An archived timer can depend on choices outside the block being restored."""

from copy import deepcopy
import json

from click.testing import CliRunner
import pytest

from edsl import Survey
from edsl.__main__ import app
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_page_timers import source


def condition(*terms):
    return {"Type": "BooleanExpression", "0": {
        "Type": "If", **{str(i): dict(term, Type="Expression", **({"Conjuction": "Or"} if i else {}))
                         for i, term in enumerate(terms)}
    }}


def study(balanced=False):
    labels = ["A", "B"] if balanced else ["A"]
    data = instrument([["live"], labels, ["follow", "anchor", "timer"]])
    elements = data["SurveyElements"]
    flow = elements[-1]["Payload"]["Flow"]
    del flow[1:]
    blocks = elements[-2]["Payload"]
    blocks[1]["Type"] = "Trash"
    blocks[2]["Type"] = "Standard"
    if balanced:
        flow.insert(0, randomizer([
            {"Type": "EmbeddedData", "FlowID": "FL_" + arm, "EmbeddedData": [{"Field": "arm", "Value": arm}]}
            for arm in labels
        ], SubSet=1, EvenPresentation=True))
    terms = []
    for entry, arm in zip(elements[1:-5], labels, strict=True):
        raw = entry["Payload"]
        raw.update(
            QuestionType="MC", Selector="SAVR", SubSelector="TX",
            Choices={"1": {"Display": "Yes"}, "2": {"Display": "No"}}, ChoiceOrder=[1, 2],
            Validation={"Settings": {"Type": "None", "ForceResponse": "ON", "ForceResponseType": "ON"}},
        )
        if balanced:
            raw["DisplayLogic"] = condition(dict(LogicType="EmbeddedField", LeftOperand="arm",
                                                 Operator="EqualTo", RightOperand=arm))
            raw["Randomization"] = {"Type": "All"}
        locator = f"q://QID{arm}/SelectableChoice/2"
        terms.append(dict(LogicType="Question", QuestionID="QID" + arm, ChoiceLocator=locator,
                          LeftOperand=locator, Operator="Selected" if balanced else "NotSelected"))
    elements[-5]["Payload"]["DisplayLogic"] = condition(*terms)
    elements[-3]["Payload"] = dict(source()[2], QuestionID="QIDtimer")
    return data


@pytest.mark.parametrize("balanced", [False, True])
def test_prior_page_and_choice_guards_survive_roundtrip(balanced):
    data = study(balanced)
    original = deepcopy(data)
    live = import_qsf(data)
    result = import_qsf(data, include_archived_questions=True)
    assert data == original and result.survey.question_names == live.survey.question_names
    assert result.page_timers == []
    package = result.archived_questions.timed_blocks["BL_2"]
    saved = Survey.from_dict(package.survey.to_dict())
    validate_humanize_schema(saved, package.humanize_schema)
    timer, = package.page_timers
    first, last = saved.question_groups[timer["timer"]["page"]["group"]]
    assert saved.question_names[first:last+1] == ["follow", "anchor"]
    previous = timer["prior_answers"]
    assert previous["block_id"] == "BL_1"
    assert previous["question_ids"] == (["QIDA", "QIDB"] if balanced else ["QIDA"])
    rule, = [r for r in saved.rule_collection if r.before_rule and r.current_q == first]
    if balanced:
        assert previous["draw_flow_id"] == "FL_order"
        assert package.scenario_list_method == "balanced"
        assert set(saved.questions_to_randomize) == {"A", "B"}
        for arm, other in (("A", "B"), ("B", "A")):
            assert rule.evaluate({"qsf_arm": arm, arm: "Yes", other: "No"})
            assert not rule.evaluate({"qsf_arm": arm, arm: "No", other: "Yes"})
    else:
        assert not rule.evaluate({"A": "Yes"})
        assert rule.evaluate({"A": "No"})


@pytest.mark.parametrize("problem", ["live", "duplicate", "optional", "unknown", "draw", "guard", "skip"])
def test_ambiguous_or_unavailable_inputs_do_not_create_a_timer(problem):
    data = study(problem in {"draw", "guard"})
    elements = data["SurveyElements"]
    raw = elements[1]["Payload"]
    blocks = elements[-2]["Payload"]
    flow = elements[-1]["Payload"]["Flow"]
    if problem == "live":
        blocks[1]["Type"] = "Standard"
        flow.append({"Type": "Block", "ID": "BL_1", "FlowID": "FL_1"})
    elif problem == "duplicate":
        blocks[1]["BlockElements"] *= 2
    elif problem == "optional":
        raw.pop("Validation")
    elif problem == "unknown":
        raw["Choices"].pop("2")
    elif problem == "draw":
        flow[0]["SubSet"] = 2
    elif problem == "guard":
        raw["DisplayLogic"]["0"]["0"]["RightOperand"] = "B"
    elif problem == "skip":
        blocks[1]["BlockElements"][0]["SkipLogic"] = [{}]
    assert not import_qsf(data, include_archived_questions=True).archived_questions.timed_blocks


def test_cli_lists_prior_answers(tmp_path):
    path = tmp_path / "test.qsf"
    path.write_text(json.dumps(study()))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "--include-archived-questions",
        "--output", str(tmp_path / "test.ep"),
    ])
    assert result.exit_code == 0, result.output
    row, = json.loads(result.output)["data"]["archived_timer_inputs"]
    assert row == {"block_id": "BL_2", "qid": "QIDtimer",
                   "prior_answers": {"block_id": "BL_1", "question_ids": ["QIDA"]}}


def test_picture_above_required_choices_keeps_size_and_prompt():
    from edsl import QuestionImageClick

    image = QuestionImageClick.example().stimulus_file()
    data = study()
    raw = data["SurveyElements"][1]["Payload"]
    raw["QuestionText"] = ('<div><img style="width: 129px; height: 337px;" '
                           'src="https://example.qualtrics.com/CP/Graphic.php?IM=IM_chart">Choose one</div>')
    result = import_qsf(data, graphics={"IM_chart": image}, include_archived_questions=True)
    package = result.archived_questions.timed_blocks["BL_2"]
    saved = Survey.from_dict(package.survey.to_dict())
    validate_humanize_schema(saved, package.humanize_schema)
    assert saved["A"].question_options == ["Yes", "No"]
    picture, text = package.humanize_schema["questions"]["A"]["prompt_content"][0]["children"]
    assert text == "Choose one" and (picture["width"], picture["height"]) == (129, 337)
    assert picture["field"] in saved["A"].question_text
    assert package.scenario_list[0][picture["field"]].base64_string == image.base64_string


def shuffled_history():
    data = study()
    elements = data["SurveyElements"]
    parent, block = elements[-2]["Payload"][1:]
    parent["Type"] = "Standard"
    block["Options"] = {"RandomizeQuestions": "Advanced", "Randomization": {"Advanced": {
        "FixedOrder": ["QIDtimer", "{~Randomized~}", "{~Randomized~}"],
        "RandomizeAll": ["QIDfollow", "QIDanchor"], "QuestionsPerPage": "0", "TotalRandSubset": 0,
    }}}
    elements[1]["Payload"].pop("Validation")
    term = elements[2]["Payload"]["DisplayLogic"]["0"]["0"]
    term.update(Operator="NotDisplayed", LeftOperand="q://QIDA/ChoiceDisplayed/2")
    elements[3]["Payload"]["DisplayLogic"] = condition(dict(
        term, Operator="Selected", LeftOperand=term["ChoiceLocator"],
    ))
    return data


def test_shuffled_history_round_trip(tmp_path):
    from edsl.interop.qsf import with_choice_history

    data = shuffled_history()
    report = import_qsf(data, include_archived_questions=True)
    assert report.survey.question_names == ["live"]
    package = report.archived_questions.timed_blocks["BL_2"]
    timer, = package.page_timers
    history = timer["choice_history"]["QIDA"]
    assert history["block_id"] == "BL_1" and history["displayed"]["2"] != history["selected"]["2"]
    survey = Survey.from_dict(package.survey.to_dict())
    validate_humanize_schema(survey, package.humanize_schema)
    assert set(survey.question_order["blocks"][0]["questions"]) == {"follow", "anchor"}
    for shown, ids, expected in [
        ([], [], ["follow"]), (["QIDA"], [], []),
        (["QIDA"], ["1"], []), (["QIDA"], ["2"], ["anchor"]),
    ]:
        bound = with_choice_history(package, displayed=shown, selected={"QIDA": ids})
        row, = bound.scenario_list
        prior = survey.questions[0]
        env = {prior.question_name: prior.answer_question_directly({"scenario": row})["answer"]}
        assert env[prior.question_name] == dict(row)
        assert [name for i, name in enumerate(survey.question_names)
                if i and not survey.rule_collection.skip_question_before_running(i, env)] == expected
    assert not any(package.scenario_list[0].values())
    for shown, ids in [([], ["1"]), (["QIDA"], ["missing"]), (["QIDA"], "1"), (["QIDA"], ["1", "2"])]:
        with pytest.raises(ValueError):
            with_choice_history(package, displayed=shown, selected={"QIDA": ids})

    path = tmp_path / "shuffled.qsf"
    path.write_text(json.dumps(data))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "--include-archived-questions",
        "--output", str(tmp_path / "test.ep"),
    ])
    assert result.exit_code == 0, result.output
    row, = json.loads(result.output)["data"]["archived_timer_inputs"]
    assert row["choice_history"] == timer["choice_history"]


@pytest.mark.parametrize("problem", ["live", "filtered", "missing", "operand", "local", "unknown"])
def test_ambiguous_prior_display_cannot_bind_shuffled_timer(problem):
    data = shuffled_history()
    elements = data["SurveyElements"]
    raw = elements[1]["Payload"]
    term = elements[2]["Payload"]["DisplayLogic"]["0"]["0"]
    if problem == "live":
        elements[-1]["Payload"]["Flow"].append({"Type": "Block", "ID": "BL_1", "FlowID": "FL_1"})
    elif problem == "filtered":
        raw["Choices"]["2"]["DisplayLogic"] = {"Type": "BooleanExpression"}
    elif problem == "missing":
        raw["Choices"].pop("2")
    elif problem == "operand":
        term["LeftOperand"] = "q://QIDA/ChoiceDisplayed/1"
    elif problem == "local":
        term["QuestionID"] = "QIDanchor"
    elif problem == "unknown":
        term["Operator"] = "Other"
    assert not import_qsf(data, include_archived_questions=True).archived_questions.timed_blocks


def flash_study():
    data = instrument([["live"], ["title", "asset", "timer"]])
    elems = data["SurveyElements"]
    elems[-2]["Payload"][1]["Type"] = "Standard"
    elems[-1]["Payload"]["Flow"].pop()
    elems[-3]["Payload"] = dict(source()[2], QuestionID="QIDtimer",
                                Configuration={"MinSeconds": 21, "MaxSeconds": 20})
    url = "https://lab.qualtrics.com/ControlPanel/File.php?F=F_Xy123"
    html = (
        '<object classid="clsid:D27CDB6E-AE6D-11cf-96B8-444553540000" '
        'codebase="http://download.macromedia.com/pub/shockwave/cabs/flash/swflash.cab#version=6,0,29,0" '
        'height="120" width="320"><param name="movie" value="' + url + '" />'
        '<param name="quality" value="high" /><embed height="120" '
        'pluginspage="http://www.macromedia.com/go/getflashplayer" quality="high" src="' + url +
        '" type="application/x-shockwave-flash" width="320"></embed></object>'
    )
    elems[2]["Payload"].update(QuestionType="DB", Selector="TB", QuestionText=html)
    return data, url


def test_archived_flash_locator_keeps_its_timer_without_running_markup(tmp_path):
    data, url = flash_study()
    report = import_qsf(data, include_archived_questions=True)
    assert report.page_timers == [] and "asset" not in report.survey.question_names
    archive = report.archived_questions
    package = archive.timed_blocks["BL_1"]
    for bank in (archive, package):
        saved = Survey.from_dict(bank.survey.to_dict())
        record, = [r for r in bank.questions if r["qid"] == "QIDasset"]
        assert record["archived_flash_object"] == dict(
            url=url, height=120, width=320, quality="high", requires_replacement=True
        )
        assert saved["asset"].question_type == "survey_message"
        assert "F_Xy123" in saved["asset"].question_text
        assert "http" not in saved["asset"].question_text and "<" not in saved["asset"].question_text
        assert not bank.video_settings and "asset" not in bank.message_prompts
    validate_humanize_schema(saved, package.humanize_schema)
    timer, = package.humanize_schema["survey"]["page_timers"]
    assert timer["min_seconds"] == 21 and timer["auto_advance_seconds"] == 20
    assert saved.question_groups[timer["page"]["group"]] == (0, 1)
    path = tmp_path / "asset.qsf"
    path.write_text(json.dumps(data))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "--include-archived-questions",
        "--output", str(tmp_path / "archived.ep"),
    ])
    assert result.exit_code == 0, result.output
    entry, = json.loads(result.output)["data"]["archived_flash_objects"]
    assert entry["qid"] == "QIDasset" and entry["url"] == url and entry["requires_replacement"]


@pytest.mark.parametrize("fault", ["live", "different", "event", "size", "url", "draft", "multiple"])
def test_do_not_map_untrusted_or_active_plugin_as_an_archived_display(fault):
    data, url = flash_study()
    elems = data["SurveyElements"]
    raw = elems[2]["Payload"]
    text = raw["QuestionText"]
    if fault == "live":
        elems[-1]["Payload"]["Flow"].append(dict(Type="Block", ID="BL_1", FlowID="FL_live"))
    elif fault == "different":
        raw["QuestionText"] = text.replace(url, url + "x", 1)
    elif fault == "event":
        raw["QuestionText"] = text.replace("<object", '<object onload="x"')
    elif fault == "size":
        raw["QuestionText"] = text.replace("320", "321", 1)
    elif fault == "url":
        raw["QuestionText"] = text.replace("lab.qualtrics.com", "lab.qualtrics.com.example.org")
    elif fault == "draft":
        raw["QuestionText_Unsafe"] = "other"
    else:
        elems[-2]["Payload"][1]["BlockElements"].append(dict(Type="Question", QuestionID="QIDasset"))
    report = import_qsf(data, include_archived_questions=True)
    archive = report.archived_questions
    for bank in (report, archive, *archive.timed_blocks.values()):
        assert not any("archived_flash_object" in r for r in bank.questions)


def country_notice():
    data = study()
    elements = data["SurveyElements"]
    elements[-2]["Payload"][1]["Type"] = "Standard"
    elements[-1]["Payload"]["Flow"].append(dict(Type="Standard", FlowID="FL_source", ID="BL_1"))
    elements[-5]["Payload"].update(
        QuestionType="DB", Selector="TB", QuestionText="Outside the area",
        DisplayLogic=condition(dict(LogicType="GeoIP", LeftOperand="loc://CountryName",
                                    Operator="DoesNotContain", RightOperand="United States")),
    )
    elements[-4]["Payload"].update(QuestionType="DB", Selector="TB",
                                   QuestionText="Your choice: ${q://QIDA/ChoiceGroup/SelectedChoices}")
    return data


def test_archived_country_notice_restores_submitted_answers_before_clock(tmp_path):
    data = country_notice()
    original = deepcopy(data)
    report = import_qsf(data, include_archived_questions=True)
    assert data == original and not report.country_name_checks and not report.page_timers
    block = report.archived_questions.timed_blocks["BL_2"]
    timer, = block.page_timers
    assert timer["prior_answers"]["question_ids"] == ["QIDA"]
    saved = Survey.from_dict(block.survey.to_dict())
    validate_humanize_schema(saved, block.humanize_schema)
    assert saved.question_groups[timer["timer"]["page"]["group"]] == (1, 2)
    for label in ("Yes", "No"):
        assert saved["anchor"].render({"A": {"answer": label}}).question_text == f"Your choice: {label}"
    check, = block.country_name_checks
    rule, = saved.rule_collection.applicable_rules(1, before_rule=True)
    for value in (True, False, None):
        assert bool(rule.evaluate({"scenario." + check["field"]: value})) == (value is not False)
    path = tmp_path / "notice.qsf"
    path.write_text(json.dumps(data))
    result = CliRunner().invoke(app, ["surveys", "import-qsf", str(path), "--include-archived-questions",
                                      "-o", str(tmp_path / "notice.ep")])
    assert result.exit_code == 0, result.output
    summary = json.loads(result.output)["data"]
    assert summary["archived_country_name_checks"] == {"BL_2": [check]}
    assert not summary["country_name_checks"]


def test_ambiguous_prior_choice_cannot_silently_become_literal_text():
    data = country_notice()
    data["SurveyElements"][-1]["Payload"]["Flow"].append(dict(Type="Standard", FlowID="again", ID="BL_1"))
    assert not import_qsf(data, include_archived_questions=True).archived_questions.timed_blocks
