import json

import pytest

from edsl import Model, Question, QuestionGroupRank, Survey
from edsl.questions.exceptions import (
    QuestionAnswerValidationError,
    QuestionCreationValidationError,
)
from edsl.interop.qsf.group_rank import GroupRankColumns


def question(**limits):
    return Question(
        "group_rank",
        question_name="sort",
        question_text="Assign the jobs.",
        question_options=["Math", "Words", "Music"],
        group_labels=["A", "B"],
        **limits
    )


def test_reopened_question_and_model_interview(tmp_path):
    q = question(min_items=2, min_per_group=1, max_per_group=2)
    path = str(tmp_path / "jobs.ep")
    Survey([q]).save(path, sync_coop=False)
    restored = Survey.git.load(path, sync_coop=False)["sort"]
    assert isinstance(restored, QuestionGroupRank) and restored == q
    answer = {"B": ["Words"], "A": ["Music", "Math"]}
    row = (
        restored.by(Model("test", canned_response=json.dumps(answer)))
        .run(
            cache=False,
            disable_remote_cache=True,
            disable_remote_inference=True,
            stop_on_exceptions=True,
        )
        .first()
    )
    assert row.answer["sort"] == answer
    prompt = str(row.data["prompt"]["sort_user_prompt"])
    assert '["Math", "Words", "Music"]' in prompt
    assert "2 to 3 choices in total, with 1 to 2 choices in each group" in prompt


@pytest.mark.parametrize(
    "answer",
    [
        {"A": ["Math"]},
        {"A": ["Math"], "B": ["Math"]},
        {"A": ["Music", "Music"], "B": []},
        {"A": [], "B": ["unknown"]},
        {"A": ["Words"], "B": []},
        {"A": [], "B": ["Words", "Math", "Music"]},
        {"A": ["Words"], "B": ["Math"], "C": []},
    ],
)
def test_rejects_invalid_assignments(answer):
    with pytest.raises(QuestionAnswerValidationError):
        question(min_items=2, max_per_group=2)._validate_answer({"answer": answer})


@pytest.mark.parametrize(
    "limits",
    [
        {"min_items": 4},
        {"min_per_group": 2},
        {"min_items": 3, "max_per_group": 1},
        {"min_items": -1},
        {"max_items": True},
    ],
)
def test_impossible_bounds(limits):
    with pytest.raises(QuestionCreationValidationError):
        question(**limits)


def test_draw_preserves_group_names_and_membership():
    original = question(min_items=2)
    survey = Survey([original], questions_to_randomize=["sort"])
    drawn = survey.draw()["sort"]
    assert set(drawn.question_options) == set(original.question_options)
    assert drawn.group_labels == original.group_labels
    assert drawn._validate_answer({"answer": {"A": ["Words", "Math"], "B": []}})[
        "answer"
    ]["A"] == ["Words", "Math"]


def test_partial_group_rank_roundtrip():
    mapping = GroupRankColumns({"7": "Math", "2": "Words", "9": "Music"}, ["A", "B"])
    for blank in ("", "NA"):
        groups = {"2": "0", "9": blank, "7": "0"}
        ranks = {"7": "2", "2": "1", "9": blank}
        answer = mapping.decode(groups, ranks, blank=blank)
        assert answer == {"A": ["Words", "Math"], "B": []}
        assert mapping.encode(answer, blank=blank) == (groups, ranks)
        assert mapping.decode(*mapping.encode(None, blank=blank), blank=blank) is None
        for bad in (
            {"7": "1", "2": "1", "9": blank},
            {"7": "3", "2": "1", "9": blank},
            {"7": blank, "2": "1", "9": blank},
        ):
            with pytest.raises(ValueError):
                mapping.decode(groups, bad, blank=blank)


def test_model_sees_only_current_cards_and_attaches_a_shared_file_once(tmp_path):
    from edsl import FileStore, Scenario
    from PIL import Image

    cards = question(choice_images={"Words": {"field": "tree"}, "Music": {"field": "tree"}})
    path = tmp_path / "tree.png"
    Image.new("RGB", (3, 2), "red").save(path)
    scenario = Scenario({"tree": FileStore(str(path)), "irrelevant": FileStore(str(path))})
    calls = []

    def respond(user_prompt, system_prompt, files_list):
        calls.append((user_prompt, files_list))
        return json.dumps({"A": ["Words"], "B": ["Music"]})

    Survey([cards]).by(scenario).by(Model("test", func=respond)).run(
        disable_remote_inference=True, disable_remote_cache=True, cache=False, stop_on_exceptions=True
    )
    (prompt, files), = calls
    assert 'Image for "Words": <see file tree>' in prompt
    assert 'Image for "Music": <see file tree>' in prompt
    assert "irrelevant" not in prompt and len(files) == 1


@pytest.mark.parametrize("images", [
    {"Unknown": {"field": "file"}}, {"Words": {"field": "file()"}},
    {"Words": {"field": "one", "show_label": "true"}}, {"Music": {"field": "all"}},
    {"Words": {"field": "one", "url": "http://example.com"}},
])
def test_invalid_card_image_binding(images):
    with pytest.raises(QuestionCreationValidationError):
        question(choice_images=images)
