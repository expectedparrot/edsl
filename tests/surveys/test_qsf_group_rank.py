import pytest

from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_import import choice_free_passage


def survey_source():
    data, raw = choice_free_passage()
    raw.update(
        QuestionType="PGR",
        Selector="DragAndDrop",
        SubSelector="Columns",
        Groups=["A", "B"],
        NumberOfGroups="2",
        Choices={
            "7": {"Display": "Red"},
            "2": {"Display": "Blue"},
            "9": {"Display": "Green"},
        },
        ChoiceOrder=[9, 7, 2],
        Configuration={"Stack": False, "StackItemsInGroups": False},
        Randomization={"Type": "All", "TotalRandSubset": "", "Advanced": None},
        Validation={
            "Settings": {
                "Type": "GroupChoiceRange",
                "ForceResponse": "ON",
                "MinChoices": "1",
                "MaxChoices": "1",
            }
        },
    )
    return data, raw


def test_qsf_preserves_group_order_choice_ids_and_validation():
    data, _ = survey_source()
    report = import_qsf(data)
    q = report.survey["consent"]
    assert q.question_options == ["Green", "Red", "Blue"] and q.group_labels == [
        "A",
        "B",
    ]
    assert q.min_items == 1 and q.min_per_group == q.max_per_group == 1
    assert q.question_name in report.survey.questions_to_randomize
    assert report.humanize_schema["questions"]["consent"]["columns"] == 2
    assert report.humanize_schema["questions"]["consent"]["optional"] is False
    g, r = report.group_ranks["consent"].encode({"B": ["Green"], "A": ["Blue"]})
    assert g == {"9": "1", "7": "", "2": "0"} and r == {"9": "1", "7": "", "2": "1"}


@pytest.mark.parametrize(
    "changes",
    [
        {"Configuration": {"StackItemsInGroups": True}},
        {"QuestionJS": "customQuestion();"},
        {"ChoiceOrder": [2, 7, 7]},
        {"Validation": {"Settings": {"Type": "CustomValidation"}}},
        {"Groups": ["A", "A"]},
        {"Randomization": {"Type": "SubSet", "TotalRandSubset": 1}},
        {"Validation": {"Settings": {"ForceResponse": "ON", "Type": "None"}}},
    ],
)
def test_unresolved_group_rank_features_retain_source_finding(changes):
    data, raw = survey_source()
    raw.update(changes)
    report = import_qsf(data)
    assert "consent" not in report.survey.question_names
    assert any(d.source_id == "QID1" and d.feature == "PGR" for d in report.diagnostics)


def test_formatted_sort_keeps_labels_and_original_export_keys():
    data, raw = survey_source()
    raw["Choices"]["9"]["Display"] = '<span style="color:green">Green</span>'
    raw["Groups"][1] = "<b>B</b>"
    raw.update(
        RecodeValues={"9": 9, "7": "7", "2": 2},
        VariableNaming={"9": "oak", "7": "elm", "2": "pine"},
        Randomization={"Type": "None"},
        AnswerRandomization={"TotalRandSubset": ""},
    )
    report = import_qsf(data)
    mapping = report.group_ranks["consent"]
    assert mapping.variable_names == raw["VariableNaming"]
    assert mapping.recode_values == raw["RecodeValues"]
    assert mapping.choices["9"] == "Green" and mapping.groups == ["A", "B"]
    assert "consent" not in (report.survey.questions_to_randomize or [])
    ui = report.humanize_schema["questions"]["consent"]
    assert set(ui["choice_content"]) == {"Green"}
    assert set(ui["group_content"]) == {"B"}
    assert ".edsl-group-rank-label" in str(report.humanize_schema)


@pytest.mark.parametrize("change", [
    {"RecodeValues": {"9": 10, "7": 7, "2": 2}},
    {"RecodeValues": {"9": 9}},
    {"VariableNaming": {"9": "a", "7": "a", "2": "b"}},
    {"Groups": ["A", "<b>A</b>"]},
    {"Groups": ["A", "<script>alert(1)</script>B"]},
    {"QuestionText_Unsafe": "Something else", "QuestionDescription": "Other"},
])
def test_unverified_group_labels_or_export_values_require_review(change):
    data, raw = survey_source()
    raw.update(change)
    assert "consent" not in import_qsf(data).group_ranks


def _sort_and_followup(operator, placement="9/1"):
    from tests.surveys.test_qsf_native_randomization import instrument
    from tests.surveys.test_qsf_constant_branches import displayed

    data = instrument([["sort"], ["later"]])
    _, raw = survey_source()
    elements = data["SurveyElements"]
    raw.update(QuestionID="QIDsort", DataExportTag="sort")
    elements[0]["Payload"] = raw
    if not operator:
        raw["Validation"]["Settings"]["Type"] = "ChoiceRange"
        elements[1]["Payload"]["QuestionText"] = "Recall ${q://QIDsort/ChoiceGroup/SelectedChoices}"
    else:
        locator = "q://QIDsort/SelectableChoice/Group/" + placement
        test = dict(displayed("QIDsort", operator), ChoiceLocator=locator, LeftOperand=locator)
        flow = elements[-1]["Payload"]["Flow"]
        flow[1] = {
            "Type": "Branch", "FlowID": "FL_check", "Flow": [flow[1]],
            "BranchLogic": {"Type": "BooleanExpression", "0": {"Type": "If", "0": test}},
        }
    return data


@pytest.mark.parametrize("operator", ["Selected", "NotSelected"])
def test_imported_card_branch_uses_id_and_zero_based_group(operator):
    report = import_qsf(_sort_and_followup(operator))
    assert not report.diagnostics
    for a, b in [("Blue", "Green"), ("Green", "Blue")]:
        session = report.survey.draw().start_session()
        session.answer("sort", {"A": [a], "B": [b]})
        session.forward()
        assert (session.current_name == "later") == ((operator == "Selected") == (b == "Green"))


@pytest.mark.parametrize("placement", ["9/2", "8/1", "9/01", "9"])
def test_bad_placement_locator_keeps_branch_diagnostic(placement):
    report = import_qsf(_sort_and_followup("Selected", placement))
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


def test_single_placement_prompt_uses_only_a_sole_label():
    data = _sort_and_followup(None)
    report = import_qsf(data)
    assert not report.diagnostics
    for a, b, expected in [([], ["Red"], "Red"), ([], [], ""), (["Blue"], ["Red"], "")]:
        values = {"sort": {"answer": {"A": a, "B": b}}}
        assert report.survey["later"].render(values).question_text.strip() == ("Recall " + expected).strip()
    data["SurveyElements"][0]["Payload"]["Validation"]["Settings"]["Type"] = "GroupChoiceRange"
    assert import_qsf(data).diagnostics


@pytest.mark.parametrize("selected", [True, False])
def test_card_membership_skipped_and_escaped_values(selected):
    from edsl import Survey, QuestionFreeText, QuestionGroupRank
    from edsl.surveys.rules import group_rank_condition

    item, group = "Rider's pick", 'Group "A"'
    cards = QuestionGroupRank("cards", "Sort", [item, "Blue"], [group, "Other"])
    study = Survey([cards, QuestionFreeText("later", "Why?")])
    study.add_question_group("cards", "cards", "page")
    study.add_question_group("later", "later", "next")
    study.add_skip_rule("later", group_rank_condition(cards, item, group, selected=selected))
    for answers in [{}, {"cards": None}, {"cards": {}}]:
        assert study.next_group("page", answers)["question_names"] == ["later"]
    for placed in [True, False]:
        answer = {group: [item] if placed else [], "Other": [] if placed else [item]}
        assert study.next_group("page", {"cards": answer})["is_end"] == (placed == selected)


def _picture_task(tmp_path, operator="EqualTo", position="1"):
    from edsl import FileStore
    from PIL import Image

    data = _sort_and_followup("Selected")
    raw = data["SurveyElements"][0]["Payload"]
    raw.update(Groups=["Chosen"], NumberOfGroups=1)
    raw["Validation"]["Settings"].update(MaxChoices="2", MinChoices="1")
    path = tmp_path / "shape.png"
    Image.new("RGB", (4, 2), "orange").save(path)
    files = {("IM_shape", "2"): FileStore(str(path))}
    for cid in ("7", "9"):
        raw["Choices"][cid] = {
            "Display": "&nbsp;" if cid == "9" else "Red",
            "Image": {"ImageLocation": "IM_shape", "Display": "Private title", "GraphicVersion": 2},
        }
    test = data["SurveyElements"][-1]["Payload"]["Flow"][1]["BranchLogic"]["0"]["0"]
    locator = "q://QIDsort/ChoiceNumericEntryValue/Rank/9"
    test.update(ChoiceLocator=locator, LeftOperand=locator, RightOperand=position, Operator=operator)
    return data, files


def test_image_cards_keep_identity_and_rank_routes_after_shuffle(tmp_path):
    from edsl import Survey

    data, files = _picture_task(tmp_path)
    report = import_qsf(data, graphics=files)
    assert not report.diagnostics
    path = str(tmp_path / "cards.ep")
    report.survey.git.save(path, sync_coop=False)
    saved = Survey.git.load(path, sync_coop=False)
    assert "Private title" not in str(saved.to_dict())
    assert saved["sort"].choice_images == {
        "card_9": {"field": "qsf_graphic_IM_shape_2", "show_label": False},
        "Red": {"field": "qsf_graphic_IM_shape_2", "show_label": True},
    }
    assert report.scenario_list[0]["qsf_graphic_IM_shape_2"].base64_string == files["IM_shape", "2"].base64_string
    for cards in [["card_9", "Red"], ["Red", "card_9"], ["Red"]]:
        session = saved.draw().start_session()
        answer = {"Chosen": cards}
        session.answer("sort", answer)
        session.forward()
        assert (session.current_name == "later") == (cards[0] == "card_9")
        columns = report.group_ranks["sort"].encode(answer)
        assert report.group_ranks["sort"].decode(*columns) == answer


@pytest.mark.parametrize("operator, rank", [("NotEqualTo", "1"), ("EqualTo", "0"), ("EqualTo", "3"),
                                             ("EqualTo", "1.5"), ("EqualTo", "01")])
def test_unresolved_card_rank_requires_review(tmp_path, operator, rank):
    data, files = _picture_task(tmp_path, operator, rank)
    result = import_qsf(data, graphics=files)
    assert any(d.feature == "BranchLogic" for d in result.diagnostics)


def test_unscoped_card_rank_must_have_one_group(tmp_path):
    data, files = _picture_task(tmp_path)
    data["SurveyElements"][0]["Payload"].update(Groups=["Chosen", "Other"], NumberOfGroups=2)
    assert any(d.feature == "BranchLogic" for d in import_qsf(data, graphics=files).diagnostics)


@pytest.mark.parametrize("case", ["wrong_version", "no_file", "invalid_id", "extra_behavior", "collision"])
def test_incomplete_card_images_leave_no_fields(tmp_path, case):
    data, files = _picture_task(tmp_path)
    pool = data["SurveyElements"][0]["Payload"]["Choices"]
    if case == "no_file":
        files.clear()
    elif case == "wrong_version":
        pool["7"]["Image"]["GraphicVersion"] = 3
    elif case == "invalid_id":
        pool["7"]["Image"]["ImageLocation"] = "../example"
    elif case == "extra_behavior":
        pool["7"]["Image"]["Link"] = "example"
    else:
        pool["7"]["Display"] = "card_9"
    report = import_qsf(data, graphics=files)
    assert "sort" not in report.survey.question_names
    assert any(d.feature == "PGR" for d in report.diagnostics)
    assert not report.scenario_list


def _inline_deck(tmp_path):
    data, files = _picture_task(tmp_path)
    raw = data["SurveyElements"][0]["Payload"]
    url = "https://example.org/picture.png"
    raw["QuestionText"] = f'<div>Look <span><img src="{url}" width="60" height="30"></span> here.</div>'
    raw["Choices"]["9"] = {
        "Display": f'<span><img src="{url}" width="90" style="width: 90px; height:45px;" alt="Example" /></span><br>&nbsp;\u200b'
    }
    raw["Choices"]["7"] = {"Display": f'<img src="{url}" height="45" width="90">'}
    return data, {url: files["IM_shape", "2"]}


def test_repeated_inline_pictures_have_distinct_answer_keys(tmp_path):
    from edsl import Survey
    from edsl.coop.coop_humanize_schema import PromptElement

    data, files = _inline_deck(tmp_path)
    report = import_qsf(data, graphics=files)
    deck = Survey.from_dict(report.survey.to_dict())["sort"]
    field, = report.scenario_list[0]
    assert deck.question_text == "Look ![]({{ scenario." + field + " }}) here."
    assert set(deck.question_options) == {"card_9", "card_7", "Blue"}
    assert deck.choice_images["card_9"] == {
        "field": field, "width": 90, "height": 45, "alt": "Example", "show_label": False,
    }
    assert deck.choice_images["card_7"]["field"] == field
    content = report.humanize_schema["questions"]["sort"]["prompt_content"]
    image = PromptElement.model_validate(content[0]).children[1].children[0]
    assert (image.tag, image.field, image.width, image.height) == ("img", field, 60, 30)
    assert "example.org" not in str(deck.data)
    assert "example.org" not in str(content)


@pytest.mark.parametrize("bad", [
    ' onerror="alert(1)"', ' src="https://example.org/other"', ' width="0"',
    ' style="width:99px"', ' style="background:url(other)"', ' alt="{{ secret }}"',
    '/>caption<br', '/><img src="https://example.org/picture.png"',
])
def test_inline_card_rejects_ambiguous_or_active_content(tmp_path, bad):
    data, files = _inline_deck(tmp_path)
    item = data["SurveyElements"][0]["Payload"]["Choices"]["7"]
    item["Display"] = item["Display"][:-1] + bad + ">"
    report = import_qsf(data, graphics=files)
    assert not report.scenario_list and "sort" not in report.survey.question_names


@pytest.mark.parametrize("props", [
    {"tag": "img"}, {"tag": "img", "field": "pic", "src": "https://example.org"},
    {"tag": "img", "field": "pic", "children": ["text"]}, {"tag": "b", "width": 60},
    {"tag": "img", "field": "pic", "height": -1}, {"tag": "img", "field": "a.b"},
])
def test_prompt_image_has_no_arbitrary_url_or_nested_content(props):
    from edsl.coop.coop_humanize_schema import PromptElement
    with pytest.raises(ValueError):
        PromptElement.model_validate(props)


def test_bundle_arm_binds_each_occurrence_and_retains_display_rule(tmp_path):
    from tests.surveys.test_qsf_native_randomization import instrument
    from tests.surveys.test_qsf_constant_branches import displayed

    from tests.surveys.test_qsf_native_randomization import randomizer

    data = instrument([["bundle"], ["other"], ["later"]])
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[:2] = [randomizer(flow[:2], SubSet=1)]
    first, _, later = data["SurveyElements"][:3]
    _, files = _inline_deck(tmp_path)
    a = '<img src="https://school.qualtrics.com/CP/Graphic.php?IM=IM_a">'
    b = a.replace("IM_a", "IM_b")
    first["Payload"].update(
        QuestionType="MC", Selector="SAVR", ChoiceOrder=["1", "2"], QuestionText=a + " or " + b,
        Choices={"1": {"Display": a + a + b}, "2": {"Display": b + b + a}},
    )
    test = displayed("QIDbundle")
    test.update(ChoiceLocator="q://QIDbundle/SelectableChoice/1", LeftOperand="q://QIDbundle/ChoiceDisplayed/1")
    later["Payload"]["DisplayLogic"] = {
        "Type": "BooleanExpression", "0": {"Type": "If", "0": test},
    }
    file, = files.values()
    report = import_qsf(data, graphics={"IM_a": file, "IM_b": file})
    assert not any(d.feature in ("Media", "DisplayLogic") for d in report.diagnostics)
    bundle = report.survey["bundle"]
    assert bundle.question_options == ["choice_1", "choice_2"]
    assert [[p["field"] for p in bundle.option_content[k]] for k in bundle.question_options] == [
        ["qsf_graphic_IM_a", "qsf_graphic_IM_a", "qsf_graphic_IM_b"],
        ["qsf_graphic_IM_b", "qsf_graphic_IM_b", "qsf_graphic_IM_a"],
    ]
    assert len(report.scenario_list[0]) == 2
    partial = import_qsf(data, graphics={"IM_a": file})
    assert any(d.feature == "Media" for d in partial.diagnostics)
    assert not partial.scenario_list


def write_in_deck():
    data, raw = survey_source()
    raw["Choices"]["9"].update(Display="Other:", TextEntry="true", TextEntryForceResponse="ON")
    raw["Choices"]["2"].update(TextEntry=True)
    raw["DefaultChoices"] = {
        "Groups": {"Number": 2},
        "7": {"Group": "1", "Rank": "1"},
        "2": {"Group": "0", "Rank": "1"},
    }
    return data, raw


def test_card_details_and_starts_survive_reload_and_shuffle():
    from edsl import Survey

    report = import_qsf(write_in_deck()[0])
    survey = Survey.from_dict(report.survey.to_dict())
    q = survey.draw()["consent"]
    assert q.write_in_options == {"Other:": "required", "Blue": "optional"}
    assert q.initial_groups == {"A": ["Blue"], "B": ["Red"]}
    assert '<option selected>A</option>' in q.question_html_content
    assert q.question_html_content.count("Details") == 2
    model = q.create_response_model()
    assert model(**q._simulate_answer()).answer
    detail = "  Oak: forest  "
    answer = {"A": ["Blue"], "B": ["Other:: " + detail]}
    assert model(answer=answer).answer == answer
    columns = report.group_ranks["consent"]
    groups, ranks, text = columns.encode_with_text(answer)
    assert groups == {"9": "1", "2": "0", "7": ""}
    assert ranks == {"9": "1", "2": "1", "7": ""}
    assert text == {"9": detail, "2": ""}
    assert columns.decode(groups, ranks, text_cells=text) == answer
    with pytest.raises(ValueError, match="encode_with_text"):
        columns.encode(answer)
    with pytest.raises(ValueError, match="required"):
        columns.decode(groups, ranks)
    with pytest.raises(ValueError, match="assigned"):
        columns.decode(dict.fromkeys(groups, ""), dict.fromkeys(ranks, ""), text_cells=text)
    for a, b in [("Blue", "Other:"), ("Blue: ", "Red"), ("Other:: x", "Other:: y"), ("Red: x", "Blue")]:
        with pytest.raises(ValueError):
            model(answer={"A": [a], "B": [b]})


@pytest.mark.parametrize("case", ["duplicate", "missing", "ambiguous", "validation", "unknown"])
def test_bad_card_config_needs_review(case):
    data, raw = write_in_deck()
    if case == "duplicate":
        raw["DefaultChoices"]["7"]["Group"] = "0"
    elif case == "missing":
        del raw["DefaultChoices"]["7"]["Rank"]
    elif case == "ambiguous":
        raw["Choices"]["7"]["Display"] = "Blue: sky"
    elif case == "validation":
        raw["Choices"]["2"]["TextEntryValidation"] = "Numeric"
    else:
        raw["DefaultChoices"]["42"] = {"Group": "1", "Rank": "2"}
    assert "consent" not in import_qsf(data).group_ranks


@pytest.mark.parametrize("rank", [None, 1, 2])
def test_card_predicate_uses_original_label(rank):
    from edsl import Survey, QuestionFreeText, QuestionGroupRank
    from edsl.surveys.rules import group_rank_condition

    cards = QuestionGroupRank("cards", "Sort", ["Blue", "Red"], ["A"], write_in_options={"Blue": "optional"})
    study = Survey([cards, QuestionFreeText("why", "Why?")])
    study.add_question_group("cards", "cards", "page")
    study.add_question_group("why", "why", "next")
    study.add_skip_rule("why", group_rank_condition(cards, "Blue", "A", rank=rank))
    for answer, skip in [(["Red", "Blue: sky"], rank != 1), (["Blue"], rank != 2), (["Red"], False)]:
        assert study.next_group("page", {"cards": {"A": answer}})["is_end"] == skip


@pytest.mark.parametrize("suffix, display", [("", "Green"), ("TextEntry", "green: apple")])
def test_single_group_pipe_obeys_rank_and_requested_value(suffix, display):
    data = _sort_and_followup(None)
    raw, later = [e["Payload"] for e in data["SurveyElements"][:2]]
    raw.update(Groups=["A"], NumberOfGroups="1")
    raw["Choices"]["9"]["TextEntry"] = True
    raw["Validation"]["Settings"]["MaxChoices"] = "3"
    later["QuestionText"] = later["QuestionText"].replace("SelectedChoices", "SelectedChoices" + suffix)
    report = import_qsf(data)
    assert not report.diagnostics
    values = {"sort": {"answer": {"A": ["Blue", "Green: green: apple", "Red"]}}}
    assert report.survey["later"].render(values).question_text == f"Recall Blue, {display}, Red"


def matching_source():
    data, raw = survey_source()
    del raw["Choices"]["7"]
    raw["ChoiceOrder"] = [9, 2]
    clause = {"Type": "If"}
    for i, cid in enumerate([2, 9]):
        locator = f"q://QID1/SelectableChoice/Group/{cid}/{i}"
        clause[str(i)] = dict(
            LogicType="Question", Type="Expression", QuestionID="QID1", Operator="Selected",
            LeftOperand=locator, ChoiceLocator=locator, **({"Conjuction": "And"} if i else {}),
        )
    raw["Validation"]["Settings"].update(
        Type="CustomValidation",
        CustomValidation={"Logic": {"Type": "BooleanExpression", "0": clause},
                          "Message": {"messageID": "MS_retry"}},
    )
    return data, clause


def test_matching_preserves_source_ids_through_shuffle_roundtrip_and_cli(tmp_path):
    import json
    from edsl import Survey
    from tests.test_cli_qsf import invoke

    data, _ = matching_source()
    report = import_qsf(data)
    cards = Survey.from_dict(report.survey.to_dict())["consent"]
    assert report.group_ranks["consent"].validation_message == {"messageID": "MS_retry"}
    assert cards.required_matches == {"A": "Blue", "B": "Green"}
    for order in [["Green", "Blue"], ["Blue", "Green"]]:
        cards.question_options = order
        model = cards.create_response_model()
        assert model(**cards._simulate_answer()).answer == {"A": ["Blue"], "B": ["Green"]}
        with pytest.raises(ValueError, match="Check each match"):
            model(answer={"B": ["Blue"], "A": ["Green"]})
    source = tmp_path / "cards.qsf"
    source.write_text(json.dumps(data))
    result, payload = invoke(source, tmp_path / "cards.ep")
    assert result.exit_code == 0, result.output
    assert payload["data"]["required_matches"] == {"consent": cards.required_matches}


@pytest.mark.parametrize("change", [
    {"Operator": "NotSelected"}, {"Conjuction": "Or"}, {"QuestionID": "QID3"},
    {"QuestionIsInLoop": "yes"}, {"ChoiceLocator": "other"},
    *[{"LeftOperand": loc, "ChoiceLocator": loc}
      for loc in ("q://QID1/SelectableChoice/Group/9/0", "q://QID1/SelectableChoice/Group/2/1",
                  "q://QID1/SelectableChoice/Group/9/2", "q://QID1/SelectableChoice/Group/7/1")],
    None,
])
def test_matching_rejects_ambiguous_custom_checks(change):
    data, clause = matching_source()
    if change is None:
        del clause["1"]
    else:
        clause["1"].update(change)
    assert "consent" not in import_qsf(data).survey.question_names


@pytest.mark.parametrize("kwargs", [
    {"required_matches": {"A": "Blue", "B": "Blue"}},
    {"required_matches": {"A": "Blue", "B": []}},
    {"max_items": 1}, {"min_per_group": 2},
    {"initial_groups": {"A": ["Blue"], "B": ["Green"]}},
    {"write_in_options": {"Blue": "optional"}},
])
def test_invalid_matching_constraints(kwargs):
    from edsl import QuestionGroupRank
    from edsl.questions.exceptions import QuestionCreationValidationError

    kwargs.setdefault("required_matches", {"A": "Blue", "B": "Green"})
    with pytest.raises(QuestionCreationValidationError):
        QuestionGroupRank("cards", "Match", ["Blue", "Green"], ["A", "B"], **kwargs)


def illustrated_draft(tmp_path):
    data, files = _inline_deck(tmp_path)
    raw = data["SurveyElements"][0]["Payload"]
    raw["Configuration"]["QuestionDescriptionOption"] = "UseText"
    intro = "Sort the pictures of fruit into two groups. " * 3
    raw["QuestionDescription"] = intro[:97] + "..."
    raw["QuestionText"] = intro + raw["QuestionText"]
    raw["Choices"]["2"] = raw["Choices"]["7"].copy()
    raw["QuestionText_Unsafe"] = 'Sort the tools <img src="https://example.org/tools.png">'
    return data, raw, files


def test_card_images_and_generated_summary_identify_current_prompt(tmp_path):
    data, raw, files = illustrated_draft(tmp_path)
    report = import_qsf(data, graphics=files)
    assert report.group_ranks["sort"].alternate_prompt == raw["QuestionText_Unsafe"]
    assert len(report.scenario_list[0]) == 1
    assert "fruit" in report.survey["sort"].question_text
    assert "tools" not in str(report.humanize_schema) + str(report.survey.to_dict())


@pytest.mark.parametrize("fault", ["shared", "prefix", "active", "mismatch", "custom"])
def test_inconsistent_illustrated_draft_cannot_choose_the_stimulus(tmp_path, fault):
    data, raw, files = illustrated_draft(tmp_path)
    if fault == "shared":
        raw["QuestionText_Unsafe"] = raw["QuestionText_Unsafe"].replace("tools.png", "picture.png")
    elif fault == "prefix":
        raw["QuestionText_Unsafe"] = raw["QuestionDescription"][:-3] + raw["QuestionText_Unsafe"]
    elif fault == "active":
        raw["QuestionText_Unsafe"] += '<script>alert(1)</script>'
    elif fault == "mismatch":
        files["https://example.org/other.png"] = next(iter(files.values()))
        raw["QuestionText"] = raw["QuestionText"].replace("picture.png", "other.png")
    else:
        raw["Configuration"]["QuestionDescriptionOption"] = "Specify"
    report = import_qsf(data, graphics=files)
    assert not report.scenario_list and "sort" not in report.survey.question_names
