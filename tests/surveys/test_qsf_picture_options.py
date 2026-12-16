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
