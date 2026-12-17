from PIL import Image
import pytest

from edsl import FileStore, Survey
from edsl.interop.qsf import import_qsf
from edsl.surveys.base import EndOfSurvey
from tests.surveys.test_qsf_import import instrument


def pictures(tmp_path):
    files = {}
    for key, color in [("IM_a", "blue"), ("IM_b", "red")]:
        path = tmp_path / f"{key}.png"
        Image.new("RGB", (4, 4), color).save(path)
        files[key] = FileStore(str(path))
    data = instrument()
    raw = data["SurveyElements"][1]["Payload"]
    raw.update(
        Choices={
            "3": {"Display": "", "Image": {"ImageLocation": "IM_b", "Display": "secret"},
                  "GraphicSize": [120, None]},
            "7": {"Display": 'Before <img alt="Left" src="https://school.qualtrics.com/CP/Graphic.php?IM=IM_a" style="width: 29px;" /> after'},
        },
        Randomization={"Type": "All"},
    )
    return data, files


def test_original_numeric_ids_survive_reload_shuffle_and_skip(tmp_path):
    data, files = pictures(tmp_path)
    report = import_qsf(data, graphics=files)
    assert not [d for d in report.diagnostics if d.feature in ("Media", "SkipLogic")]
    survey = Survey.from_dict(report.survey.to_dict())
    assert survey.questions_to_randomize == ["consent"]
    q = survey["consent"]
    assert "secret" not in str(q.to_dict())
    assert q.question_options == ["choice_7", "choice_3"]
    assert q.option_content["choice_3"] == [{"field": "qsf_graphic_IM_b", "width": 120}]
    assert q.option_content["choice_7"] == [
        "Before ", {"field": "qsf_graphic_IM_a", "width": 29, "alt": "Left"}, " after",
    ]
    assert survey.next_question("consent", {"consent.answer": "choice_3"}) == EndOfSurvey
    assert survey.next_question("consent", {"consent.answer": "choice_7"}).question_name == "feedback"


def test_checkbox_image_columns_preserve_source_ids(tmp_path):
    data, files = pictures(tmp_path)
    data["SurveyElements"][1]["Payload"]["Selector"] = "MAVR"
    report = import_qsf(data, graphics=files)
    questions = report.survey.questions
    q = questions[0]
    assert q.question_type == "checkbox"
    assert q.option_content["choice_3"][0]["width"] == 120
    assert report.checkboxes["consent"].encode(["choice_3"]) == {"selected": ["3"], "write_ins": {}}


@pytest.mark.parametrize("fault", ["missing", "active", "version", "size"])
def test_picture_pool_fails_atomically(tmp_path, fault):
    data, files = pictures(tmp_path)
    c = data["SurveyElements"][1]["Payload"]["Choices"]["3"]
    if fault == "missing":
        del files["IM_b"]
    elif fault == "active":
        c["Display"] = '<img onload="oops()" src="https://example.org/b">'
    elif fault == "version":
        c["Image"]["GraphicVersion"] = "7"
    else:
        c["GraphicSize"] = [0, 100]
    report = import_qsf(data, graphics=files)
    assert any(d.feature == "Media" for d in report.diagnostics)
    assert not report.survey["consent"].option_content
    assert not report.scenario_list


@pytest.mark.parametrize("balanced", [True, False])
def test_sampled_pictures_use_one_draw_and_never_serve_hidden_ids(tmp_path, balanced):
    from tests.surveys.test_qsf_choice_slots import subset_source

    data = subset_source(balanced=balanced, count=2)
    _, graphics = pictures(tmp_path)
    for cid, c in data["SurveyElements"][0]["Payload"]["Choices"].items():
        c["Image"] = {"ImageLocation": "IM_b" if cid == "3" else "IM_a"}
    report = import_qsf(data, graphics=graphics, allocation_scope="trial")
    survey = Survey.from_dict(report.survey.to_dict())
    q = survey["answer"]
    assert set(q.option_content) == {"choice_1", "choice_3", "choice_4"}
    if balanced:
        plan, = [a for a in report.assignments if a.get("kind") == "balanced_choice_subset"]
        shown = q.render({plan["question"]: {"answer": "|3|1|"}})
        assert shown.question_options == ["choice_3", "choice_1"]
        assert list(shown.option_content) == shown.question_options
        assert shown.option_sample_size is None
    else:
        assert q.option_sample_size == 2
    assert survey.next_question("follow", {"answer": "choice_3"}).question_name == "last"
    assert survey.next_question("follow", {"answer": "choice_1"}) == EndOfSurvey


@pytest.mark.parametrize("selector", ["SACOL", "MAVR"])
@pytest.mark.parametrize("required", [False, True])
def test_shuffled_write_in_follows_the_picture_key(tmp_path, selector, required):
    data, files = pictures(tmp_path)
    raw = data["SurveyElements"][1]["Payload"]
    raw["Selector"] = selector
    raw["Choices"]["3"].update(TextEntry="true", TextEntryForceResponse=str(required).lower())
    report = import_qsf(data, graphics=files)
    assert not any(d.feature in ("Media", "Randomization") for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    question = survey["consent"]
    assert "consent" in survey.questions_to_randomize
    assert question.write_in_options == {"choice_3": "required" if required else "optional"}
    assert question.other_option_text == "choice_3"
    assert "secret" not in str(question.to_dict())
    assert len(set(question.option_image_fields())) == 2
    positions = set()
    for seed in range(12):
        drawn = question.draw(random_seed=seed)
        positions.add(drawn.question_options.index("choice_3"))
        assert drawn.option_content == question.option_content
        assert drawn.option_content["choice_3"][0]["width"] == 120
        assert drawn.write_in_options == question.write_in_options
        value = "choice_3: extra"
        if selector == "MAVR":
            value = [value]
            assert report.checkboxes["consent"].encode(value) == {"selected": ["3"], "write_ins": {"3": "extra"}}
        assert drawn._validate_answer({"answer": value})["answer"] == value
    assert positions == {0, 1}


def test_picture_caption_accepts_combined_editor_styles_but_rejects_behavior(tmp_path):
    data, files = pictures(tmp_path)
    choices = data["SurveyElements"][1]["Payload"]["Choices"]
    for item in choices.values():
        item["Display"] += (
            '<span style="font-size: 16px; color: rgb(0, 0, 0); '
            'font-family: Arial, Helvetica, sans-serif;">Caption</span>'
        )
    report = import_qsf(data, graphics=files)
    css = report.humanize_schema["survey"]["custom_css"]
    assert "font-size:16px" in css and "color:#000000" in css
    assert "font-family:arial,helvetica,sans-serif" in css
    choices["3"]["Display"] += '<span style="font-size: 16px; display:none;">Hidden</span>'
    assert any(d.feature == "Media" for d in import_qsf(data, graphics=files).diagnostics)


def pictured_prompt(tmp_path, kind):
    data, files = pictures(tmp_path)
    elements = data["SurveyElements"]
    elements[2]["Payload"][0]["BlockElements"][0].pop("SkipLogic")
    raw = elements[1]["Payload"]
    for key in ("ChoiceOrder", "Choices", "Randomization"):
        raw.pop(key)
    raw.update(
        QuestionType=kind, Selector="TB" if kind == "DB" else "ML",
        QuestionText=(
            '<div><img src="https://school.qualtrics.com/CP/Graphic.php?IM=IM_a" '
            'style="width: 120px; height: 70px;"/><br>'
            '<span style="display: none;">&nbsp;</span><strong>${e://Field/trait}</strong></div>'
        ),
    )
    entry = {"Type": "Custom", "Field": "trait", "Value": "Similar to you"}
    # Assign after an earlier block. A field in the root prefix can be
    # changed by replacing its scenario and must stay dynamic.
    elements[2]["Payload"].append({
        "ID": "BL_intro", "BlockElements": [elements[2]["Payload"][0]["BlockElements"].pop()],
    })
    elements[2]["Payload"][0]["BlockElements"].pop()
    elements[3]["Payload"]["Flow"][:0] = [
        dict(Type="Block", FlowID="FL_first", ID="BL_intro"),
        dict(Type="EmbeddedData", FlowID="FL_intro", EmbeddedData=[entry]),
    ]
    return data, files, entry


@pytest.mark.parametrize("kind", ["TE", "DB"])
def test_fixed_field_and_picture_survive_together_in_both_presentations(tmp_path, kind):
    data, files, _ = pictured_prompt(tmp_path, kind)
    report = import_qsf(data, graphics=files)
    assert not any(d.feature in ("Media", "PipedText") for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    item = survey["consent"]
    assert item.question_type == ("free_text" if kind == "TE" else "survey_message")
    nodes = report.humanize_schema["questions"]["consent"]["prompt_content"][0]["children"]
    picture, br, caption = nodes
    assert picture["width"] == 120 and picture["height"] == 70 and br["tag"] == "br"
    assert caption == {"tag": "strong", "children": ["Similar to you"]}
    assert report.scenario_list[0][picture["field"]].base64_string == files["IM_a"].base64_string
    assert "scenario." + picture["field"] in item.question_text and "Similar to you" in item.question_text


@pytest.mark.parametrize("bad", ["recipient", "markup", "late", "scenario", "missing"])
def test_a_variable_or_unbound_caption_is_never_frozen(tmp_path, bad):
    data, files, entry = pictured_prompt(tmp_path, "TE")
    if bad == "recipient":
        entry.update(Type="Recipient", Value=None)
    elif bad == "markup":
        entry["Value"] = "<strong>Different</strong>"
    elif bad == "late":
        data["SurveyElements"][3]["Payload"]["Flow"].reverse()
    elif bad == "scenario":
        data["SurveyElements"][3]["Payload"]["Flow"].pop(0)
    else:
        files.pop("IM_a")
    report = import_qsf(data, graphics=files)
    assert any(d.feature == "Media" for d in report.diagnostics)
    assert "consent" not in report.message_prompts


def price_pool():
    from tests.surveys.test_qsf_native_randomization import instrument

    data = instrument([["1"], ["pick"], ["end"]])
    bid, pick, _ = [e["Payload"] for e in data["SurveyElements"] if e["Element"] == "SQ"]
    bid.update(DataExportTag="bid", Validation={"Settings": {"Type": "ContentType", "ContentType": "ValidNumber"}})
    price = "$${q://QID1/ChoiceTextEntryValue}"
    pick.update(
        QuestionType="MC", Selector="SAHR", ChoiceOrder=["3", "7"], Randomization={"Type": "All"},
        Choices={
            "3": {"Display": '<table border="0"><tbody><tr><td><img src="https://school.qualtrics.com/CP/Graphic.php?IM=IM_a"/></td>'
                             f'<td>{price}</td></tr></tbody></table>'},
            "7": {"Display": "Cash " + price},
        },
    )
    return data


def test_picture_prices_round_trip(tmp_path):
    _, files = pictures(tmp_path)
    report = import_qsf(price_pool(), graphics=files)
    assert not [d for d in report.diagnostics if d.feature in ("Media", "PipedText")]
    survey = Survey.from_dict(report.survey.to_dict())
    assert survey.questions_to_randomize == ["pick"]
    pick = survey["pick"]
    assert pick.option_content == {
        "choice_3": [{"field": "qsf_graphic_IM_a"}, " ", "$", {"numeric_answer": "bid"}],
        "choice_7": ["Cash $", {"numeric_answer": "bid"}],
    }
    for value in [0, 4.25]:
        rendered = pick.render({"bid": {"answer": value}})
        assert all(parts[-1] == str(value) for parts in rendered.option_content.values())


@pytest.mark.parametrize("fault", ["late", "text", "broken", "border", "script", "missing", "math"])
def test_unresolved_picture_price_stays_in_review(tmp_path, fault):
    _, files = pictures(tmp_path)
    data = price_pool()
    elements = data["SurveyElements"]
    choice = elements[1]["Payload"]["Choices"]["3"]
    if fault == "text":
        del elements[0]["Payload"]["Validation"]
    elif fault == "late":
        elements[-1]["Payload"]["Flow"].reverse()
    elif fault == "missing":
        files.clear()
    else:
        before, after = {
            "broken": ("</tr>", ""),
            "border": ('border="0"', 'border="1"'),
            "script": ("<td>", '<td onclick="x()">'),
            "math": ("</td>", "$e{q://QID1/ChoiceTextEntryValue + 1}</td>"),
        }[fault]
        choice["Display"] = choice["Display"].replace(before, after)
    report = import_qsf(data, graphics=files)
    assert {"Media", "PipedText"} <= {d.feature for d in report.diagnostics}
    assert not report.survey["pick"].option_content
    assert not report.scenario_list


def test_cli_shows_picture_price_dependencies(tmp_path):
    import json
    from tests.test_cli_qsf import invoke

    pictures(tmp_path)
    source = tmp_path / "prices.qsf"
    source.write_text(json.dumps(price_pool()))
    result, envelope = invoke(source, tmp_path / "prices.ep", "--strict",
                              "--graphic", "IM_a", str(tmp_path / "IM_a.png"))
    assert result.exit_code == 0, result.output
    assert envelope["data"]["numeric_option_answers"] == {
        "pick": {"choice_3": ["bid"], "choice_7": ["bid"]}
    }


def test_picture_stem_survives_alongside_shuffled_picture_options(tmp_path):
    data, files = pictures(tmp_path)
    raw = data["SurveyElements"][1]["Payload"]
    raw["QuestionText"] = '<img src="https://school.qualtrics.com/CP/Graphic.php?IM=IM_b" /> Pick a match.'
    report = import_qsf(data, graphics=files)
    assert not [d for d in report.diagnostics if d.feature == "Media"]
    survey = Survey.from_dict(report.survey.to_dict())
    q = survey["consent"]
    assert survey.questions_to_randomize == ["consent"]
    nodes = report.humanize_schema["questions"]["consent"]["prompt_content"]
    stem, = [n for n in nodes if isinstance(n, dict) and n.get("tag") == "img"]
    assert stem["field"] in q.question_text and "Pick a match." in q.question_text
    assert report.scenario_list[0][stem["field"]] == files["IM_b"]
    assert q.option_content["choice_3"][0]["field"] == "qsf_graphic_IM_b"
    assert q.option_content["choice_7"][1]["field"] == "qsf_graphic_IM_a"


def matrix_pictures(tmp_path):
    data, files = pictures(tmp_path)
    raw = data["SurveyElements"][1]["Payload"]
    data["SurveyElements"][2]["Payload"][0]["BlockElements"][0].pop("SkipLogic")
    raw.update(
        QuestionType="Matrix", Selector="Likert", SubSelector="SingleAnswer",
        Answers={"1": {"Display": "Yes"}, "2": {"Display": "No"}}, AnswerOrder=[1, 2],
        Validation={"Settings": {"Type": "None", "ForceResponse": "OFF"}},
    )
    raw["Choices"]["7"] = {"Display": "Map", "Image": {"ImageLocation": "IM_a", "Display": "secret"}}
    return data, files


def test_import_matrix_images_follow_row_ids_and_cli(tmp_path):
    import json
    from tests.test_cli_qsf import invoke

    data, files = matrix_pictures(tmp_path)
    report = import_qsf(data, graphics=files)
    q = Survey.from_dict(report.survey.to_dict())["consent"]
    assert q.question_items == ["row_7", "row_3"] and q.randomize_items
    assert q.item_content == {
        "row_7": [{"field": "qsf_graphic_IM_a"}, "Map"],
        "row_3": [{"field": "qsf_graphic_IM_b", "width": 120}],
    }
    assert report.scenario_list[0]["qsf_graphic_IM_a"] == files["IM_a"]
    assert "secret" not in str(q.to_dict())
    path = tmp_path / "pictures.qsf"
    path.write_text(json.dumps(data))
    result, envelope = invoke(path, tmp_path / "grid.ep", "--graphic", "IM_a", str(tmp_path / "IM_a.png"),
                              "--graphic", "IM_b", str(tmp_path / "IM_b.png"))
    assert result.exit_code == 0, result.output
    assert envelope["data"]["matrix_row_content"]["consent"] == q.item_content


@pytest.mark.parametrize("issue", ["missing", "version", "invalid_size", "write_in"])
def test_matrix_never_substitutes_row_numbers_for_unresolved_images(tmp_path, issue):
    data, files = matrix_pictures(tmp_path)
    choice = data["SurveyElements"][1]["Payload"]["Choices"]["3"]
    if issue == "missing":
        del files["IM_b"]
    elif issue == "version":
        choice["Image"]["GraphicVersion"] = 2
    elif issue == "write_in":
        choice["TextEntry"] = "true"
    else:
        choice["GraphicSize"] = [-1, 48]
    report = import_qsf(data, graphics=files)
    assert "consent" not in report.survey.question_names
    assert report.scenario_list is None
