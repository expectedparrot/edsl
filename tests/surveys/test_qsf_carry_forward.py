import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_loop_rows import source


def choices(deleted=False):
    data = source("All")
    follow, first, blocks, _ = [e["Payload"] for e in data["SurveyElements"]]
    first.update(Selector="MAVR")
    follow.update(
        QuestionType="MC", Selector="MACOL", Choices=[], ChoiceOrder=[],
        Randomization={"Type": "All"},
        DynamicChoices={
            "DynamicType": "ChoiceGroup", "Type": "Dynamic",
            "Locator": "q://QID1/ChoiceGroup/SelectedChoices",
        },
    )
    if deleted:
        elements = blocks[0]["BlockElements"]
        blocks.append({"ID": "BL_trash", "Type": "Trash", "BlockElements": [elements.pop()]})
        elements.pop()
    return data


@pytest.mark.parametrize("deleted", [True, False])
def test_row_scoped_selection_and_restoration(deleted):
    data = choices(deleted)
    before = json.dumps(data)
    result = import_qsf(data, include_archived_questions=True)
    if deleted:
        assert all(row["qid"] == "QID1" for row in result.questions)
        assert not result.archived_questions.survey.questions
        result = result.archived_questions.carry_forward_blocks["QID2"]
    assert json.dumps(data) == before
    survey = Survey.from_dict(json.loads(json.dumps(result.survey.to_dict())))
    assert len(result.questions) == 4
    for key in ("2", "10"):
        first = f"loop_{key}_consent"
        name = f"loop_{key}_feedback"
        assert survey[name].question_options == "{{ " + first + ".answer }}"
        assert name in survey.questions_to_randomize
        assert result.checkboxes[name].encode(["Non"])["selected"] == ["3"]
        rule, = [r for r in survey.rule_collection.non_default_rules if r.current_q == survey.question_names.index(name)]
        assert not rule.evaluate({first + ".answer": ["Oui"]})
        for answer in ([], None):
            assert rule.evaluate({first + ".answer": answer})


@pytest.mark.parametrize("setting", [
    {"Choices": {"4": {"Display": "Extra"}}},
    {"Validation": {"Settings": {"ForceResponse": "ON"}}},
    {"DynamicChoices": {"Locator": "q://QID1/ChoiceGroup/UnselectedChoices"}},
    {"QuestionJS": "authored()"},
    {"Randomization": {"Type": "Subset"}},
])
def test_incomplete_restorations_stay_in_review(setting):
    data = choices(True)
    data["SurveyElements"][0]["Payload"].update(setting)
    bank = import_qsf(data, include_archived_questions=True).archived_questions
    assert not bank.carry_forward_blocks


def test_same_page_cannot_supply_submitted_choices():
    data = choices()
    del data["SurveyElements"][2]["Payload"][0]["BlockElements"][1]
    report = import_qsf(data)
    assert any(d.feature == "DynamicChoices" for d in report.diagnostics)


def test_missing_source_placement_cannot_restore_follow_up():
    data = choices(True)
    data["SurveyElements"][-1]["Payload"]["Flow"] = []
    bank = import_qsf(data, include_archived_questions=True).archived_questions
    assert not bank.carry_forward_blocks


def plain_pair(*, trash=False):
    data = choices()
    follow, first, blocks, flow = [e["Payload"] for e in data["SurveyElements"]]
    del blocks[0]["Options"]
    first.update(QuestionText="Which days work?", Choices={
        "7": {"Display": "Monday"}, "3": {"Display": "Tuesday"},
        "5": {"Display": "Wednesday"},
    }, ChoiceOrder=["7", "3", "5"], Randomization={"Type": "All"},
        Validation={"Settings": {"Type": "None", "ForceResponse": "OFF"}})
    follow.update(QuestionText="Which is best?", Selector="SAVR",
                  Validation={"Settings": {"ForceResponse": "ON", "Type": "None"}})
    del follow["Randomization"]
    if trash:
        blocks[0]["Type"] = "Trash"
        blocks[0]["BlockElements"].pop(1)
        flow["Flow"] = []
    return data


@pytest.mark.parametrize("selector,kind", [("SAVR", "multiple_choice"), ("MACOL", "checkbox")])
@pytest.mark.parametrize("trash", [True, False])
def test_unshuffled_choices_follow_answers_including_one_option(selector, kind, trash):
    data = plain_pair(trash=trash)
    data["SurveyElements"][0]["Payload"]["Selector"] = selector
    result = import_qsf(data, include_archived_questions=True)
    if trash:
        assert not result.questions
        result = result.archived_questions.carry_forward_blocks["QID2"]
    survey = Survey.from_dict(json.loads(json.dumps(result.survey.to_dict())))
    assert survey.questions_to_randomize == ["consent"]
    assert survey["feedback"].question_type == kind
    assert result.humanize_schema["questions"]["consent"]["optional"]
    assert not result.humanize_schema["questions"].get("feedback", {}).get("optional")
    for answer in (["Tuesday"], ["Wednesday", "Monday"]):
        rendered = survey["feedback"].render({"consent": {"answer": answer}})
        assert rendered.question_options == answer
    rule, = survey.rule_collection.non_default_rules
    assert rule.evaluate({"consent.answer": []})
    assert not rule.evaluate({"consent.answer": ["Tuesday"]})


@pytest.mark.parametrize("trash", [True, False])
def test_single_label_stays_one_choice_after_reload(trash):
    data = plain_pair(trash=trash)
    follow, first, _, flow = [e["Payload"] for e in data["SurveyElements"]]
    first.update(Selector="DL", Choices={
        "7": {"Display": "001"}, "3": {"Display": "O'Hara"}, "5": {"Display": "Café"},
    })
    del first["Randomization"]
    follow["QuestionText"] = "&nbsp;"
    if not trash:
        flow["Flow"].append(dict(flow["Flow"][0], FlowID="FL_3"))
    result = import_qsf(data, include_archived_questions=True)
    if trash:
        assert not result.questions
        result = result.archived_questions.carry_forward_blocks["QID2"]
    survey = Survey.from_dict(json.loads(json.dumps(result.survey.to_dict())))
    for suffix in ([""] if trash else ["", "_2"]):
        name, target = "consent" + suffix, "feedback" + suffix
        mapping, = [r for r in result.questions if r["edsl_names"] == [target]]
        assert mapping["selected_choice_source"] == name
        css = result.message_css[target]
        assert f'data-question-name="{target}"] .edsl-question-text' in css
        assert css in result.humanize_schema["survey"]["custom_css"]
        rule, = [r for r in survey.rule_collection.non_default_rules
                 if r.current_q == survey.question_names.index(target)]
        for value in [None, "", [], ["001"], "0", "001", "O'Hara", "Café"]:
            skip = rule.evaluate({name + ".answer": value})
            assert bool(skip) == (not isinstance(value, str) or not value)
            if not skip:
                assert survey[target].render({name: {"answer": value}}).question_options == [value]


@pytest.mark.parametrize("change", ["same_page", "write_in", "multiple", "ambiguous"])
def test_single_selection_requires_an_unambiguous_submitted_label(change):
    data = plain_pair()
    follow, first, blocks, flow = [e["Payload"] for e in data["SurveyElements"]]
    first["Selector"] = "SAVR"
    if change == "same_page":
        del blocks[0]["BlockElements"][1]
    elif change == "write_in":
        first["Choices"]["7"]["TextEntry"] = "true"
    elif change == "multiple":
        follow["Selector"] = "MAVR"
    else:
        blocks.append({"ID": "BL_2", "BlockElements": [blocks[0]["BlockElements"][0]]})
        flow["Flow"].append(dict(flow["Flow"][0], ID="BL_2", FlowID="FL_3"))
    report = import_qsf(data)
    assert any(d.feature == "DynamicChoices" for d in report.diagnostics)


def test_cli_describes_single_selection_piping(tmp_path):
    from click.testing import CliRunner
    from edsl.__main__ import app

    data = plain_pair()
    data["SurveyElements"][1]["Payload"]["Selector"] = "SAVR"
    path = tmp_path / "days.qsf"
    path.write_text(json.dumps(data))
    result = CliRunner().invoke(app, ["surveys", "import-qsf", str(path), "--output", str(tmp_path / "days.ep")])
    assert result.exit_code == 0, result.output
    info = json.loads(result.output)["data"]
    assert info["answer_piping_questions"] == ["feedback"]
    assert "answer-piping.md" in info["answer_piping_guide"]


def rank_pair(trash=False):
    data = plain_pair(trash=trash)
    follow, first = [e["Payload"] for e in data["SurveyElements"][:2]]
    first["Validation"]["Settings"].update(
        Type="ChoiceRange", MinChoices="2", MaxChoices="2", ForceResponse="ON"
    )
    follow.update(QuestionType="RO", Selector="DND", RecodeValues={"x7": "2", "x9": "1"})
    return data


@pytest.mark.parametrize("trash", [True, False])
def test_rank_only_selected_labels_after_a_fixed_size_draw(trash):
    data = rank_pair(trash)
    before = json.dumps(data)
    result = import_qsf(data, include_archived_questions=True)
    if trash:
        result = result.archived_questions.carry_forward_blocks["QID2"]
    assert json.dumps(data) == before
    survey = Survey.from_dict(json.loads(json.dumps(result.survey.to_dict())))
    assert survey["consent"].min_selections == survey["consent"].max_selections == 2
    assert survey["feedback"].question_type == "rank"
    selected = ["Wednesday", "Monday"]
    rank = survey["feedback"].render({"consent": {"answer": selected}})
    assert rank.question_options == selected and rank.num_selections == 2
    assert result.rankings["feedback"].encode(selected) == {"x7": "2", "x3": "", "x5": "1"}
    assert result.humanize_schema["questions"]["feedback"] == {
        "initial_ranking": "empty", "optional": False,
    }
    assert any(d.feature == "RecodeValues" for d in result.diagnostics)


def test_variable_rank_count_is_not_assumed_and_duplicate_source_is_ambiguous():
    data = rank_pair(True)
    data["SurveyElements"][1]["Payload"]["Validation"]["Settings"]["MinChoices"] = "1"
    assert not import_qsf(data, include_archived_questions=True).archived_questions.carry_forward_blocks
    data = plain_pair(trash=True)
    elements = data["SurveyElements"][2]["Payload"][0]["BlockElements"]
    elements.append(elements[0].copy())
    assert not import_qsf(data, include_archived_questions=True).archived_questions.carry_forward_blocks


def inherited_slider(trash=False):
    data = plain_pair(trash=trash)
    follow = data["SurveyElements"][0]["Payload"]
    follow.update(QuestionType="Slider", Selector="HSLIDER", Configuration={
        "CSSliderMin": 0, "CSSliderMax": 100, "CustomStart": True,
        "SliderStartPositions": {"x7": 0.25, "x3": 0.5, "x5": 1},
    })
    follow["DynamicChoices"]["Locator"] = "q://QID1/ChoiceGroup/AllChoices?displayLogic=0"
    return data


@pytest.mark.parametrize("trash", [True, False])
def test_inherited_slider_uses_definition_order_and_target_positions(trash):
    data = inherited_slider(trash)
    if trash:
        data["SurveyElements"][1]["Payload"]["Choices"]["7"]["Display"] = "${e://Field/day}"
    before = json.dumps(data)
    report = import_qsf(data, include_archived_questions=True)
    bank = report.archived_questions if trash else report
    assert json.dumps(data) == before
    target = next(r for r in bank.questions if r["qid"] == "QID2")
    mapping = target["carried_slider_rows"]
    assert mapping["scenario_fields"] == (["day"] if trash else [])
    assert list(mapping["rows"]) == ["x7", "x3", "x5"]
    survey = Survey.from_dict(bank.survey.to_dict())
    names = target["edsl_names"]
    assert [bank.slider_settings[n]["format"]["initial_position"] for n in names] == [25, 50, 100]
    assert survey[names[1]].question_text.endswith("Tuesday")
    if trash:
        assert bank.humanize_schema["survey"]["presentation"] == "group"
        assert survey[names[0]].render({"scenario": {"day": "Friday"}}).question_text.endswith("Friday")


@pytest.mark.parametrize("change", ["filtered", "write_in", "live_field", "malformed"])
def test_unresolved_row_banks_do_not_invent_answer_slots(change):
    data = inherited_slider()
    follow, first = [e["Payload"] for e in data["SurveyElements"][:2]]
    if change == "filtered":
        follow["DynamicChoices"]["Locator"] = "q://QID1/ChoiceGroup/AllChoices?displayLogic=1"
    elif change == "write_in":
        first["Choices"]["3"]["TextEntry"] = "true"
    elif change == "live_field":
        first["Choices"]["3"]["Display"] = "${e://Field/day}"
    else:
        first["ChoiceOrder"] = ["7", "5"]
    result = import_qsf(data)
    assert not next(r for r in result.questions if r["qid"] == "QID2")["edsl_names"]


def test_cli_publishes_restore_pair_and_rehearses_rank_recipe(tmp_path, monkeypatch):
    import runpy
    from click.testing import CliRunner
    from edsl.__main__ import app

    monkeypatch.chdir(tmp_path)
    runner = CliRunner()

    def invoke(*args):
        reply = runner.invoke(app, args)
        assert reply.exit_code == 0, reply.output
        return json.loads(reply.output)["data"]

    data = rank_pair(True)
    # Include a separate live question so the CLI can publish its package.
    from tests.surveys.test_qsf_import import instrument
    live = instrument()
    question = live["SurveyElements"][0]
    question["Payload"].update(QuestionID="QID3", DataExportTag="live")
    question["PrimaryAttribute"] = "QID3"
    data["SurveyElements"].append(question)
    data["SurveyElements"][2]["Payload"].append({
        "Type": "Standard", "ID": "BL_live",
        "BlockElements": [{"Type": "Question", "QuestionID": "QID3"}],
    })
    data["SurveyElements"][3]["Payload"]["Flow"] = [{"Type": "Block", "ID": "BL_live"}]
    path = tmp_path / "rank.qsf"
    path.write_text(json.dumps(data))
    info = invoke("surveys", "import-qsf", str(path), "--include-archived-questions", "--output", "live.ep")
    archive = json.loads((tmp_path / info["report"]["path"]).read_text())["archived_questions"]
    pair = archive["carry_forward_blocks"]["QID2"]
    assert Survey.from_dict(pair["survey"])["feedback"].question_type == "rank"
    assert Survey.git.load("live.ep", sync_coop=False).question_names == ["live"]
    assert pair["answer_piping_questions"] == ["feedback"]
    recipe = invoke(*pair["answer_piping_guide"].split()[1:], "--json")["files"][0]["content"]
    script = tmp_path / "stores.py"
    script.write_text(recipe.split("## Rank the three")[1].split("```python\n")[1].split("```")[0])
    runpy.run_path(str(script))
    assert invoke("surveys", "show", "stores.ep")["answer_piping_questions"] == ["preference"]

@pytest.mark.parametrize("trash", [True, False])
@pytest.mark.parametrize("target", ["MC", "Matrix", "TE"])
def test_unfiltered_bank_uses_labels_and_local_ids(trash, target):
    data = plain_pair(trash=trash)
    follow, first = [e["Payload"] for e in data["SurveyElements"][:2]]
    follow["DynamicChoices"]["Locator"] = "q://QID1/ChoiceGroup/AllChoices?displayLogic=0"
    if target != "MC":
        first["Choices"]["3"]["TextEntry"] = "true"
    if target == "Matrix":
        follow.update(QuestionType=target, Selector="Likert", SubSelector="SingleAnswer",
                      Answers={"1": {"Display": "No"}, "2": {"Display": "Yes"}})
    elif target == "TE":
        follow.update(QuestionType=target, Selector="FORM")
    else:
        follow.update(Randomization={"Type": "All"}, RecodeValues={"x7": "11", "x3": "12", "x5": "13"})
    original = json.dumps(data)
    result = import_qsf(data, include_archived_questions=True)
    assert json.dumps(data) == original
    bank = result.archived_questions if trash else result
    row = next(r for r in bank.questions if r["qid"] == "QID2")
    assert row["copied_choices"] == {"source_id": "QID1", "choice_ids": {"7": "x7", "3": "x3", "5": "x5"}}
    saved = Survey.from_dict(bank.survey.to_dict())
    items = [saved[name] for name in row["edsl_names"]]
    labels = ["Monday", "Tuesday", "Wednesday"]
    if target == "TE":
        assert [q.question_text.splitlines()[-1] for q in items] == labels
    elif target == "Matrix":
        assert items[0].question_items == labels
    else:
        assert items[0].question_options == labels
        assert items[0].question_name in saved.questions_to_randomize


@pytest.mark.parametrize("variant", ["entered", "partial", "code", "unknown", "pipe"])
def test_ambiguous_banks_do_not_become_static(variant):
    data = plain_pair(trash=True)
    follow, first = [e["Payload"] for e in data["SurveyElements"][:2]]
    follow["DynamicChoices"]["Locator"] = "q://QID1/ChoiceGroup/AllChoices?displayLogic=0"
    if variant == "entered":
        follow["DynamicChoices"]["Locator"] = "q://QID1/ChoiceGroup/AllChoicesTextEntry"
    elif variant == "partial":
        first["ChoiceOrder"].pop()
    elif variant == "code":
        follow["RecodeValues"] = {"x99": "4"}
    elif variant == "unknown":
        follow["DynamicChoices"]["Action"] = "filter"
    elif variant == "pipe":
        first["Choices"]["3"]["Display"] = "${e://Field/day}"
    bank = import_qsf(data, include_archived_questions=True).archived_questions
    assert not any(row.get("copied_choices") for row in bank.questions)


@pytest.mark.parametrize("scalar", [True, False])
@pytest.mark.parametrize("archived", [True, False])
def test_written_detail_is_not_a_follow_up_option(scalar, archived):
    from edsl.cli_commands.surveys import _answer_piping_guidance

    data = plain_pair()
    follow, first, blocks, flow = [e["Payload"] for e in data["SurveyElements"]]
    first["Choices"]["5"] = {"Display": "Other (specify)", "TextEntry": "true"}
    if scalar:
        first["Selector"] = "SAVR"
        del first["Randomization"]
    else:
        follow["RecodeValues"] = {"x" + key: key for key in first["ChoiceOrder"]}
        del blocks[0]["BlockElements"][1]
    if archived:
        blocks[0]["Type"] = "Standard"
        flow["Flow"] = []
    before = json.dumps(data)
    report = import_qsf(data, include_archived_questions=True)
    if archived:
        assert not report.questions
        report = report.archived_questions.carry_forward_blocks["QID2"]
    assert json.dumps(data) == before
    assert report.questions[-1]["selected_choice_source"] == "consent"
    survey = Survey.from_dict(json.loads(json.dumps(report.survey.to_dict())))
    assert _answer_piping_guidance(survey)["answer_piping_questions"] == ["feedback"]
    assert not any(a <= 0 < 1 <= b for a, b in survey.question_groups.values())
    other = "Other (specify)"
    for selection in (other, other + ": respondent's {{ secret }}", other + ": 001"):
        value = selection if scalar else ["Monday", selection]
        target = survey["feedback"].render({"consent": {"answer": value}, "secret": "hidden"})
        assert target.question_options == ([other] if scalar else ["Monday", other])
    rule, = survey.rule_collection.non_default_rules
    assert rule.evaluate({"consent.answer": None})
    assert rule.evaluate({"consent.answer": "" if scalar else []})


@pytest.mark.parametrize("change", ["stale_recode", "prefix_collision", "reversed", "split"])
def test_uncertain_selection_does_not_become_a_restoration(change):
    data = plain_pair()
    follow, first, blocks, flow = [e["Payload"] for e in data["SurveyElements"]]
    first["Choices"]["5"] = {"Display": "Other", "TextEntry": "true"}
    blocks[0]["Type"] = "Standard"
    flow["Flow"] = []
    if change == "stale_recode":
        follow["RecodeValues"] = {"x5": "1"}
    elif change == "prefix_collision":
        first["Choices"]["3"]["Display"] = "Other: unlisted"
    elif change == "reversed":
        blocks[0]["BlockElements"].reverse()
    else:
        blocks.append({"ID": "BL_2", "Type": "Standard", "BlockElements": [blocks[0]["BlockElements"].pop()]})
    assert not import_qsf(data, include_archived_questions=True).archived_questions.carry_forward_blocks


def test_restored_selection_keeps_its_controller_and_rejects_stale_answers():
    data = plain_pair()
    follow, first, blocks, _ = [e["Payload"] for e in data["SurveyElements"]]
    first["Selector"] = "SAVR"
    del first["Randomization"]
    control = dict(first, QuestionID="QID3", DataExportTag="gate")
    data["SurveyElements"].insert(0, {"Element": "SQ", "PrimaryAttribute": "QID3", "Payload": control})
    elements = blocks[0]["BlockElements"]
    blocks.append({"ID": "BL_trash", "Type": "Trash", "BlockElements": [elements.pop()]})
    elements.insert(0, {"Type": "Question", "QuestionID": "QID3"})
    elements.insert(1, {"Type": "Page Break"})
    locator = "q://QID3/SelectableChoice/7"
    first["DisplayLogic"] = {"Type": "BooleanExpression", "inPage": False, "0": {
        "Type": "If", "0": {"Type": "Expression", "LogicType": "Question", "QuestionID": "QID3",
                           "ChoiceLocator": locator, "LeftOperand": locator, "Operator": "Selected"},
    }}
    report = import_qsf(data, include_archived_questions=True)
    assert "feedback" not in report.survey.question_names
    restored = report.archived_questions.carry_forward_blocks["QID2"]
    survey = Survey.from_dict(restored.survey.to_dict())
    assert survey.question_names == ["gate", "consent", "feedback"]
    gate, skip = survey.rule_collection.non_default_rules
    for value in ("Tuesday", "Monday"):
        assert gate.evaluate({"gate.answer": value}) == (value != "Monday")
        assert skip.evaluate({"gate.answer": value, "consent.answer": "Wednesday"}) == (value != "Monday")
        assert skip.evaluate({"gate.answer": value, "consent.answer": None})


def archived_source_sliders():
    data = inherited_slider(trash=True)
    follow, first = [e["Payload"] for e in data["SurveyElements"][:2]]
    first.update(QuestionType="Slider", Selector="HSLIDER",
                 Configuration={"CSSliderMin": 0, "CSSliderMax": 100})
    follow["Randomization"] = {"Type": "Advanced", "Advanced": {
        "FixedOrder": ["{~Randomized~}"] * 3, "RandomizeAll": ["1", "2", "3"],
    }}
    return data, first, follow


@pytest.mark.parametrize("displayed", [False, True])
def test_archived_slider_shuffle_uses_all_copied_rows(displayed):
    data, first, follow = archived_source_sliders()
    if displayed:
        follow["DynamicChoices"]["Locator"] = "q://QID1/ChoiceGroup/DisplayedChoices"
    archive = import_qsf(data, include_archived_questions=True).archived_questions
    row, = [r for r in archive.questions if r["qid"] == "QID2"]
    assert list(row["carried_slider_rows"]["rows"]) == ["x7", "x3", "x5"]
    saved = Survey.from_dict(archive.survey.to_dict())
    assert any(plan["questions"] == row["edsl_names"] and plan["method"] == "permute"
               for plan in saved.question_order["blocks"])


@pytest.mark.parametrize("change", ["subset", "choice", "hidden", "unresolved"])
def test_archived_slider_does_not_infer_which_rows_were_shown(change):
    data, first, follow = archived_source_sliders()
    follow["DynamicChoices"]["Locator"] = "q://QID1/ChoiceGroup/DisplayedChoices"
    if change == "subset":
        first["Randomization"] = {"Type": "Advanced", "Advanced": {"RandomSubSet": ["7", "5"]}}
    elif change == "choice":
        first["Choices"]["3"]["DisplayLogic"] = {"Type": "BooleanExpression"}
    elif change == "hidden":
        follow["Randomization"]["Advanced"]["Undisplayed"] = ["3"]
    else:
        follow["Randomization"]["Advanced"]["RandomizeAll"] = ["1", "1", "2"]
    archive = import_qsf(data, include_archived_questions=True).archived_questions
    assert not next(r for r in archive.questions if r["qid"] == "QID2")["edsl_names"]


def test_deleted_gauge_keeps_original_link_and_labels_without_adding_live_answers():
    data, first, follow = archived_source_sliders()
    first["Choices"]["7"]["Display"] = "Rate ${e://Field/day}"
    follow.pop("Randomization")
    follow.update(QuestionType="SS", Selector="TA", Category="Gauges", Scale="TenGauge",
                  Configuration={}, Choices=[{"Display": i} for i in range(11)])
    report = import_qsf(data, include_archived_questions=True)
    archive = report.archived_questions
    row, = [r for r in archive.questions if r["qid"] == "QID2"]
    saved = row["deleted_rating"]
    assert saved["link"] == follow["DynamicChoices"] and saved["source_id"] == "QID1"
    assert saved["labels"]["7"] == "Rate ${e://Field/day}" and saved["scenario_fields"] == ["day"]
    name, = row["edsl_names"]
    assert archive.slider_settings[name]["format"]["appearance"] == "gauge"
    assert not report.survey.question_names


def across_blocks():
    data = plain_pair()
    follow, first, blocks, flow = [e["Payload"] for e in data["SurveyElements"]]
    first["Selector"] = "SAVR"
    elements = blocks[0]["BlockElements"]
    blocks.append({"ID": "BL_2", "Type": "Standard", "BlockElements": [elements.pop()]})
    elements.pop()
    flow["Flow"].append({"Type": "Standard", "ID": "BL_2", "FlowID": "FL_3"})
    return data


def test_cross_block_selection_requires_one_submitted_source():
    data = across_blocks()
    result = import_qsf(data)
    assert result.questions[-1]["selected_choice_source"] == "consent"
    survey = Survey.from_dict(result.survey.to_dict())
    assert survey["feedback"].render({"consent": {"answer": "Monday"}}).question_options == ["Monday"]
    rule, = survey.rule_collection.non_default_rules
    assert rule.evaluate({"consent.answer": None})
    assert not rule.evaluate({"consent.answer": "Monday"})


@pytest.mark.parametrize("problem", ["repeated", "future"])
def test_cross_block_selection_rejects_ambiguous_order(problem):
    data = across_blocks()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    if problem == "future":
        flow.reverse()
    else:
        flow.insert(0, dict(flow[0], FlowID="FL_4"))
    result = import_qsf(data)
    assert all("selected_choice_source" not in r for r in result.questions)
    assert any(d.feature == "DynamicChoices" for d in result.diagnostics)


def test_cross_block_selection_rechecks_a_skipped_parent_after_edits():
    data = across_blocks()
    follow, first, blocks, flow = [e["Payload"] for e in data["SurveyElements"]]
    gate = dict(first, QuestionID="QID3", DataExportTag="gate")
    data["SurveyElements"].insert(0, {"Element": "SQ", "PrimaryAttribute": "QID3", "Payload": gate})
    blocks[0]["BlockElements"][:0] = [{"Type": "Question", "QuestionID": "QID3"}, {"Type": "Page Break"}]
    first["DisplayLogic"] = {"Type": "BooleanExpression", "inPage": False, "0": {
        "Type": "If", "0": {"Type": "Expression", "LogicType": "Question", "QuestionID": "QID3",
                           "ChoiceLocator": "q://QID3/SelectableChoice/7", "Operator": "Selected"},
    }}
    result = import_qsf(data)
    assert result.questions[-1]["selected_choice_source"] == "consent"
    survey = Survey.from_dict(result.survey.to_dict())
    rule, = survey.rule_collection.applicable_rules(2, before_rule=True)
    assert rule.evaluate({"gate.answer": "Tuesday", "consent.answer": "Wednesday"})
    assert rule.evaluate({"gate.answer": "Monday", "consent.answer": None})
    assert not rule.evaluate({"gate.answer": "Monday", "consent.answer": "Wednesday"})
