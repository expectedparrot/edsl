import asyncio

import pytest
from pydantic import ValidationError

from edsl import Agent, Cache, Model, Question, QuestionImageClick, Scenario, Survey
from edsl.questions.exceptions import QuestionCreationValidationError


def test_model_receives_image_bytes_and_returns_ordered_positions():
    stimulus = QuestionImageClick.example().stimulus_file()
    question = Question(
        "image_click",
        question_name="map",
        question_text="Choose two locations.",
        image=stimulus,
        image_width=560,
        image_height=627,
        max_clicks=2,
    )
    survey = Survey.from_dict(Survey([question]).to_dict())
    question = survey["map"]
    received = []

    def respond(user_prompt, system_prompt, files_list):
        assert len(files_list) == 1
        received.append(files_list[0].base64_string)
        assert stimulus.base64_string not in user_prompt
        assert "560 by 627" in user_prompt
        return '[{"x": 2.25, "y": 8}, {"x": 1, "y": 4}]'

    invigilator = Agent().invigilator.create_invigilator(
        question=question,
        survey=survey,
        scenario=Scenario(),
        model=Model("test", func=respond),
        memory_plan=survey.memory_plan,
        current_answers={},
        cache=Cache(),
    )
    result = asyncio.run(invigilator.async_answer_question())
    assert result.answer == [{"x": 2.25, "y": 8}, {"x": 1, "y": 4}]
    assert received == [stimulus.base64_string]


def test_region_membership_is_independent_and_optional():
    polygon = [{"x": 0, "y": 0}, {"x": 10, "y": 0}, {"x": 0, "y": 10}]
    other = [{"x": 15, "y": 0}, {"x": 17, "y": 0}, {"x": 15, "y": 2}]
    q = QuestionImageClick(
        "map",
        "Click",
        QuestionImageClick.example().stimulus_file(),
        20,
        20,
        regions=[
            {"name": "first", "polygons": [polygon, other]},
            {"name": "overlap", "polygons": [polygon]},
        ],
    )
    assert q.region_hits([]) == [False, False]
    assert q.region_hits([{"x": 15.5, "y": 0.5}]) == [True, False]
    assert q.region_hits([{"x": 5, "y": 5}]) == [True, True]
    assert q.region_hits([{"x": 21, "y": 20}]) == [False, False]
    assert q.response_model(answer=[]).answer == []
    for invalid in (
        [{"x": 0, "y": 1}] * 2,
        [{"x": False, "y": 1}],
        [{"x": -1, "y": 0}],
        [{"x": 0, "y": -1}],
        [{"x": 20, "y": 0}],
        [{"x": 0, "y": 20}],
        [{"x": float("inf"), "y": 0}],
        [{"x": 0}],
        [{"x": 0, "y": 0, "r": 1}],
    ):
        with pytest.raises(ValidationError):
            q.response_model(answer=invalid)


def test_required_and_invalid_configurations():
    image = QuestionImageClick.example().stimulus_file()
    q = QuestionImageClick("map", "Click", image, 2, 2, min_clicks=1)
    with pytest.raises(ValidationError):
        q.response_model(answer=[])
    for kwargs in ({"max_clicks": 0}, {"min_clicks": 2}, {"max_clicks": True}):
        with pytest.raises(QuestionCreationValidationError):
            QuestionImageClick("map", "Click", image, 2, 2, **kwargs)


def test_hashing_keeps_the_complete_raster_and_distinguishes_matching_prefixes():
    import base64

    original = QuestionImageClick.example().stimulus_file()
    raw = base64.b64decode(original.base64_string)

    def question(tail):
        # Insert a valid PNG text chunk before IEND. The image bodies share
        # the first 1000 base64 characters and differ in the chunk's tail.
        import struct
        import zlib

        text = b"tEXt" + b"Note\x00" + b"a" * 1800 + tail
        chunk = (
            struct.pack(">I", len(text) - 4)
            + text
            + struct.pack(">I", zlib.crc32(text))
        )
        encoded = base64.b64encode(raw[:-12] + chunk + raw[-12:]).decode()
        q = QuestionImageClick(
            "city", "Click.", {"mime_type": "image/png", "base64_string": encoded}, 2, 2
        )
        return q, encoded

    first, encoded = question(b"first")
    second, other = question(b"other")
    assert encoded[:1000] == other[:1000]
    assert hash(first) != hash(second)
    assert first.stimulus_file().base64_string == encoded
    assert first.render({}).stimulus_file().base64_string == encoded


def test_overlap_satisfies_both_groups_and_invalid_indices_fail():
    from edsl.questions.exceptions import QuestionCreationValidationError

    corner = [{"x": 0, "y": 0}, {"x": 4, "y": 0}, {"x": 0, "y": 4}]
    region = {"name": "repeated", "polygons": [corner]}

    def question(groups):
        return QuestionImageClick(
            "spot",
            "Choose a point.",
            QuestionImageClick.example().stimulus_file(),
            10,
            10,
            regions=[region, region],
            required_region_groups=groups,
        )

    saved = Survey.from_dict(Survey([question([[0], [1]])]).to_dict())["spot"]
    assert saved.response_model(answer=[{"x": 2, "y": 2}]).answer[0].x == 2
    assert saved.region_hits([{"x": 2, "y": 2}]) == [True, True]
    for groups in ([[]], [[True]], [[-1]], [[2]], ["0"], [1], "all"):
        with pytest.raises(QuestionCreationValidationError):
            question(groups)
    for index in (True, -1, 2):
        with pytest.raises(ValueError):
            saved.region_condition(index)
