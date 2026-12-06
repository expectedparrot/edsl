"""Results.from_human_responses: building Results from stored human survey responses."""

import json

import pytest
from pydantic import ValidationError

from edsl import (
    Instruction,
    QuestionFreeText,
    QuestionInterview,
    QuestionLinearScale,
    QuestionMultipleChoice,
    Survey,
)
from edsl.results import Results
from edsl.results.exceptions import ResultsError
from edsl.results.human_responses import HumanResponseEntry, HumanResponseRow
from edsl.runner.models import _encode_answer_value
from edsl.scenarios import FileStore


def make_survey():
    return Survey(
        [
            Instruction(name="intro", text="Welcome."),
            QuestionFreeText(question_name="name", question_text="Your name?"),
            QuestionMultipleChoice(
                question_name="color",
                question_text="Favorite color?",
                question_options=["red", "blue", "green"],
            ),
        ]
    ).add_skip_rule("color", "{{ name.answer }} == 'skip'")


def make_row(response_uuid="r1", entries=None, traits=None, scenario=None):
    return {
        "response_uuid": response_uuid,
        "response_json_string": json.dumps(entries or {}),
        "agent_traits_json_string": json.dumps(traits or {}),
        "scenario_json_string": json.dumps(scenario) if scenario is not None else None,
    }


ANSWERED = {
    "intro": {"answer": None, "comment": None, "started_at": "t0"},
    "name": {
        "answer": "Ada",
        "comment": "first",
        "started_at": "2026-01-01T12:00:01Z",
        "answered_at": "2026-01-01T12:00:02Z",
        "question_presented": True,
        "question_options": None,
    },
    "color": {
        "answer": "blue",
        "comment": None,
        "started_at": "2026-01-01T12:00:03Z",
        "answered_at": "2026-01-01T12:00:04Z",
        "question_presented": True,
        "question_options": ["green", "blue", "red"],
    },
}


def test_answers_comments_and_agent_come_from_the_row():
    results = Results.from_human_responses(
        make_survey(),
        [make_row(entries=ANSWERED, traits={"respondent_uuid": "p1", "age": 40})],
    )
    row = results.select(
        "agent.agent_name",
        "agent.respondent_uuid",
        "agent.age",
        "answer.name",
        "answer.color",
        "comment.name_comment",
    ).to_dicts(remove_prefix=False)[0]
    assert row == {
        "agent.agent_name": "r1",
        "agent.respondent_uuid": "p1",
        "agent.age": 40,
        "answer.name": "Ada",
        "answer.color": "blue",
        "comment.name_comment": "first",
    }


def test_per_question_fields_land_in_raw_model_response():
    results = Results.from_human_responses(make_survey(), [make_row(entries=ANSWERED)])
    rmr = results[0]["raw_model_response"]
    assert rmr["name_started_at"] == "2026-01-01T12:00:01Z"
    assert rmr["name_answered_at"] == "2026-01-01T12:00:02Z"
    assert rmr["name_question_presented"] is True
    assert rmr["color_answered_at"] == "2026-01-01T12:00:04Z"


def test_randomization_provenance_is_queryable_and_round_trips(tmp_path):
    results = Results.from_human_responses(make_survey(), [make_row(entries=ANSWERED)])
    row = results.select(
        "randomization.assignment_id",
        "randomization.assignment_unit",
        "randomization.presented_options",
        "randomization.exposure_order",
    ).to_dicts(remove_prefix=False)[0]
    assert row["randomization.assignment_id"] == "r1"
    assert row["randomization.assignment_unit"] == "human_response"
    assert row["randomization.presented_options"] == {
        "color": ["green", "blue", "red"]
    }
    assert row["randomization.exposure_order"] == ["name", "color"]
    restored = Results.from_dict(results.to_dict())
    assert restored[0]["randomization"] == results[0]["randomization"]
    package_path = tmp_path / "randomization-results.ep"
    results.git.save(package_path)
    package_restored = Results.git.load(package_path)
    assert package_restored[0]["randomization"] == results[0]["randomization"]


def test_recorded_options_survive_when_presentation_status_is_unknown():
    entries = {"color": {"answer": "blue", "question_options": ["green", "blue", "red"]}}
    results = Results.from_human_responses(make_survey(), [make_row(entries=entries)])

    assert results[0].get_question_options("color") == ["green", "blue", "red"]
    assert "color" not in results[0]["randomization"]["presented_options"]
    assert results[0]["randomization"]["exposure_events"]["color"]["presented"] is None


def test_randomization_question_references_follow_result_rename():
    results = Results.from_human_responses(make_survey(), [make_row(entries=ANSWERED)])
    renamed = results[0].rename({"color": "favorite_color"})

    assert renamed["answer"] == {"name": "Ada", "favorite_color": "blue"}
    assert renamed["randomization"]["presented_options"] == {
        "favorite_color": ["green", "blue", "red"]
    }
    assert "favorite_color" in renamed["randomization"]["exposure_events"]
    assert renamed["randomization"]["exposure_order"] == ["name", "favorite_color"]


def make_scale_survey():
    return Survey(
        [
            QuestionLinearScale(
                question_name="satisfaction",
                question_text="How satisfied are you?",
                question_options=[1, 2, 3, 4, 5],
                option_labels={1: "Very dissatisfied", 5: "Very satisfied"},
            )
        ]
    ).randomize_scale_direction("satisfaction")


SCALE_ENTRIES = {
    "satisfaction": {
        "answer": 1,
        "started_at": "2026-01-01T12:00:01Z",
        "answered_at": "2026-01-01T12:00:02Z",
        "question_presented": True,
        "question_options": [5, 4, 3, 2, 1],
    }
}

STORED_RANDOMIZATION = {
    "schema_version": 1,
    "design_version": 1,
    "assignment_unit": "human_response",
    "scale_directions": {"satisfaction": "reverse"},
    "scale_direction_seeds": {"satisfaction": 1234567890123},
    "scale_direction_assignment_id": "r1",
    "scale_direction_assignment_unit": "human_response",
}


def make_scale_row(randomization=STORED_RANDOMIZATION):
    return {
        **make_row(entries=SCALE_ENTRIES),
        "randomization_json_string": json.dumps(randomization),
    }


def test_missing_human_display_does_not_inherit_the_authored_scale(tmp_path):
    survey = make_scale_survey()
    entries = [
        {"question_presented": True, "answer": 4},
        {"question_presented": False, "question_options": [1, 2, 3, 4, 5]},
        {"question_presented": True, "question_options": [5, 4, 3, 2, 1]},
        {"question_options": [3, 2, 1]},
        {},
    ]
    rows = [make_row(str(i), {"satisfaction": entry}) for i, entry in enumerate(entries)]
    results = Results.from_human_responses(survey, rows)
    column = "question_options.satisfaction_question_options"
    expected = [None, None, [5, 4, 3, 2, 1], [3, 2, 1], None]
    assert results.select(column).to_list() == expected

    # Simulate a saved package from a version that filled these from the survey.
    for row in results[:2]:
        row["question_to_attributes"]["satisfaction"]["question_options"] = [1, 2, 3, 4, 5]
    path = tmp_path / "historical.ep"
    results.git.save(path, sync_coop=False)
    restored = Results.git.load(path, sync_coop=False)
    assert restored.select(column).to_list() == expected
    assert restored[0].answer["satisfaction"] == 4
    assert restored.survey.questions[0].question_options == [1, 2, 3, 4, 5]


def test_stored_randomization_is_queryable_beside_the_derived_record():
    results = Results.from_human_responses(make_scale_survey(), [make_scale_row()])
    row = results.select(
        "randomization.scale_directions",
        "randomization.scale_direction_seeds",
        "randomization.scale_direction_assignment_id",
        "randomization.scale_direction_assignment_unit",
        "randomization.assignment_id",
        "randomization.presented_options",
    ).to_dicts(remove_prefix=False)[0]

    assert row["randomization.scale_directions"] == {"satisfaction": "reverse"}
    assert row["randomization.scale_direction_seeds"] == {"satisfaction": 1234567890123}
    assert row["randomization.scale_direction_assignment_id"] == "r1"
    assert row["randomization.scale_direction_assignment_unit"] == "human_response"
    # Keys the row doesn't carry are still derived from its entries.
    assert row["randomization.assignment_id"] == "r1"
    assert row["randomization.presented_options"] == {"satisfaction": [5, 4, 3, 2, 1]}


def test_stored_randomization_wins_over_the_derived_record():
    stored = {**STORED_RANDOMIZATION, "schema_version": 2, "assignment_id": "attempt-7"}
    results = Results.from_human_responses(make_scale_survey(), [make_scale_row(stored)])

    assert results[0]["randomization"]["schema_version"] == 2
    assert results[0]["randomization"]["assignment_id"] == "attempt-7"


def test_a_row_without_stored_randomization_gets_the_derived_record():
    with_field = Results.from_human_responses(
        make_survey(), [{**make_row(entries=ANSWERED), "randomization_json_string": None}]
    )
    without_field = Results.from_human_responses(
        make_survey(), [make_row(entries=ANSWERED)]
    )

    assert with_field[0]["randomization"] == without_field[0]["randomization"]
    assert "scale_directions" not in without_field[0]["randomization"]


def test_stored_randomization_round_trips_and_follows_rename():
    results = Results.from_human_responses(make_scale_survey(), [make_scale_row()])

    restored = Results.from_dict(results.to_dict())
    assert restored[0]["randomization"] == results[0]["randomization"]
    renamed = results[0].rename({"satisfaction": "overall_satisfaction"})
    assert renamed["randomization"]["scale_directions"] == {
        "overall_satisfaction": "reverse"
    }
    assert renamed["randomization"]["scale_direction_seeds"] == {
        "overall_satisfaction": 1234567890123
    }


@pytest.mark.parametrize(
    "stored", ["{not json", "[1, 2]"], ids=["malformed", "not an object"]
)
def test_unreadable_stored_randomization_is_a_validation_error(stored):
    row = {**make_row(entries=SCALE_ENTRIES), "randomization_json_string": stored}
    with pytest.raises(ValidationError):
        Results.from_human_responses(make_scale_survey(), [row])


RECORDINGS = [
    {
        "role": "respondent",
        "file_store_uuid": "fs1",
        "file_uuid": "f1",
        "mime_type": "audio/wav",
    },
    {
        "role": "interviewer",
        "file_store_uuid": "fs2",
        "file_uuid": "f2",
        "mime_type": "audio/wav",
    },
]


def make_interview_survey():
    return Survey(
        [
            QuestionFreeText(question_name="name", question_text="Your name?"),
            QuestionInterview(
                question_name="chat",
                question_text="Tell us about your work.",
                interview_guide="Ask about their role.",
            ),
        ]
    )


def test_interview_recordings_land_in_raw_model_response():
    entries = {
        "name": ANSWERED["name"],
        "chat": {"answer": "transcript", "voice_recordings": RECORDINGS},
    }
    results = Results.from_human_responses(
        make_interview_survey(), [make_row(entries=entries)]
    )
    assert results[0]["raw_model_response"]["chat_voice_recordings"] == RECORDINGS
    assert "raw_model_response.chat_voice_recordings" in results.columns


def test_interview_without_recordings_reads_none():
    entries = {"chat": {"answer": "transcript"}}
    results = Results.from_human_responses(
        make_interview_survey(), [make_row(entries=entries)]
    )
    assert results[0]["raw_model_response"]["chat_voice_recordings"] is None


def test_only_interviews_get_a_recordings_column():
    results = Results.from_human_responses(
        make_interview_survey(), [make_row(entries={"name": ANSWERED["name"]})]
    )
    assert "name_voice_recordings" not in results[0]["raw_model_response"]


def test_interview_voice_lands_in_raw_model_response():
    entries = {"chat": {"answer": "transcript", "voice_option": "coral"}}
    results = Results.from_human_responses(
        make_interview_survey(), [make_row(entries=entries)]
    )
    assert results[0]["raw_model_response"]["chat_voice_option"] == "coral"
    assert "raw_model_response.chat_voice_option" in results.columns


def test_interview_without_voice_reads_none():
    entries = {"chat": {"answer": "transcript"}}
    results = Results.from_human_responses(
        make_interview_survey(), [make_row(entries=entries)]
    )
    assert results[0]["raw_model_response"]["chat_voice_option"] is None


def test_only_interviews_get_a_voice_column():
    entries = {"name": {**ANSWERED["name"], "voice_option": "coral"}}
    results = Results.from_human_responses(
        make_interview_survey(), [make_row(entries=entries)]
    )
    assert "name_voice_option" not in results[0]["raw_model_response"]


def test_by_question_data_keeps_human_fields():
    entries = {
        "name": ANSWERED["name"],
        "chat": {
            "answer": "transcript",
            "voice_recordings": RECORDINGS,
            "voice_option": "coral",
        },
    }
    results = Results.from_human_responses(
        make_interview_survey(), [make_row(entries=entries)]
    )
    question_data = results[0].by_question_data()["question_data"]
    assert question_data["name"]["started_at"] == "2026-01-01T12:00:01Z"
    assert question_data["name"]["answered_at"] == "2026-01-01T12:00:02Z"
    assert question_data["name"]["question_presented"] is True
    assert "voice_recordings" not in question_data["name"]
    assert question_data["chat"]["voice_recordings"] == RECORDINGS
    assert "voice_option" not in question_data["name"]
    assert question_data["chat"]["voice_option"] == "coral"


def test_by_question_data_question_named_after_a_field():
    survey = Survey(
        [QuestionFreeText(question_name="answered_at", question_text="When?")]
    )
    entries = {
        "answered_at": {"answer": "today", "started_at": "t1", "answered_at": "t2"}
    }
    results = Results.from_human_responses(survey, [make_row(entries=entries)])
    question_data = results[0].by_question_data()["question_data"]
    assert set(question_data) == {"answered_at"}
    assert question_data["answered_at"]["started_at"] == "t1"
    assert question_data["answered_at"]["answered_at"] == "t2"


def test_instructions_get_no_columns():
    results = Results.from_human_responses(make_survey(), [make_row(entries=ANSWERED)])
    assert not any("intro" in column for column in results.columns)


def test_stored_options_replace_the_survey_definition():
    results = Results.from_human_responses(make_survey(), [make_row(entries=ANSWERED)])
    attributes = results[0]["question_to_attributes"]
    assert attributes["color"]["question_options"] == ["green", "blue", "red"]
    # No stored options: the definition's are kept.
    assert attributes["name"]["question_options"] is None


def test_skipped_question_keeps_what_was_recorded():
    # Survey logic isn't re-run: the stored skip is what the Results shows.
    entries = {
        **ANSWERED,
        "name": {**ANSWERED["name"], "answer": "skip"},
        "color": {
            "answer": None,
            "comment": None,
            "started_at": None,
            "answered_at": None,
            "question_presented": False,
            "question_options": ["red", "blue", "green"],
        },
    }
    results = Results.from_human_responses(make_survey(), [make_row(entries=entries)])
    assert results[0]["answer"]["color"] is None
    assert results[0]["raw_model_response"]["color_question_presented"] is False
    health = {row["question_name"]: row for row in results.answer_health()}
    assert health["color"]["status"] == "skipped"
    assert health["color"]["question_presented"] is False
    assert health["name"]["status"] == "answered"
    assert health["name"]["question_presented"] is True


@pytest.mark.parametrize(
    "presentation", [{}, {"question_presented": None}, {"question_presented": True}]
)
def test_unanswered_human_question_is_not_a_skip_without_false_evidence(presentation):
    entries = {"name": {"answer": None, **presentation}}
    results = Results.from_human_responses(make_survey(), [make_row(entries=entries)])
    health = {row["question_name"]: row for row in results.answer_health()}
    assert health["name"]["status"] == "missing"
    assert health["name"]["question_presented"] is presentation.get(
        "question_presented"
    )
    assert health["color"]["status"] == "missing"


def test_question_without_an_entry_reads_none():
    results = Results.from_human_responses(
        make_survey(), [make_row(entries={"name": ANSWERED["name"]})]
    )
    assert results[0]["answer"]["color"] is None
    assert results[0]["comments_dict"]["color_comment"] is None
    assert results[0]["raw_model_response"]["color_started_at"] is None


def test_agent_index_trait_is_not_overwritten():
    rows = [
        make_row("r1", ANSWERED, {"agent_index": 7}),
        make_row("r2", ANSWERED, {"agent_index": None}),
    ]
    results = Results.from_human_responses(make_survey(), rows)
    assert results.select("agent.agent_index").to_list() == [7, None]


def test_agent_instruction_is_empty():
    results = Results.from_human_responses(make_survey(), [make_row(entries=ANSWERED)])
    assert results.select("agent.agent_instruction").to_list() == [""]


def test_scenario_comes_from_the_row():
    results = Results.from_human_responses(
        make_survey(), [make_row(entries=ANSWERED, scenario={"city": "Paris"})]
    )
    assert results.select("scenario.city").to_list() == ["Paris"]


def test_file_upload_answers_decode_unless_asked_not_to(tmp_path):
    path = tmp_path / "note.txt"
    path.write_text("hello")
    stored = _encode_answer_value(FileStore(str(path)))
    entries = {**ANSWERED, "name": {**ANSWERED["name"], "answer": stored}}
    rows = [make_row(entries=entries)]

    decoded = Results.from_human_responses(make_survey(), rows)
    assert isinstance(decoded[0]["answer"]["name"], FileStore)

    raw = Results.from_human_responses(make_survey(), rows, decode_files=False)
    assert raw[0]["answer"]["name"] == stored


def test_scenario_files_decode_unless_asked_not_to(tmp_path):
    path = tmp_path / "photo.txt"
    path.write_text("hello")
    stored = FileStore(str(path)).to_dict()
    rows = [make_row(entries=ANSWERED, scenario={"city": "Paris", "photo": stored})]

    decoded = Results.from_human_responses(make_survey(), rows)
    assert isinstance(decoded[0]["scenario"]["photo"], FileStore)

    raw = Results.from_human_responses(make_survey(), rows, decode_files=False)
    assert raw[0]["scenario"]["photo"] == stored
    assert raw[0]["scenario"]["city"] == "Paris"
    json.dumps(dict(raw[0]["scenario"]))


def test_rows_keep_their_order():
    rows = [make_row(f"r{i}", ANSWERED) for i in range(3)]
    results = Results.from_human_responses(make_survey(), rows)
    assert results.select("agent.agent_name").to_list() == ["r0", "r1", "r2"]


def test_round_trips_through_to_dict():
    results = Results.from_human_responses(
        make_survey(), [make_row(entries=ANSWERED, traits={"agent_index": 3})]
    )
    restored = Results.from_dict(results.to_dict())
    assert restored.select("answer.color").to_list() == ["blue"]
    assert restored.select("agent.agent_index").to_list() == [3]
    assert restored[0]["raw_model_response"]["name_answered_at"] == "2026-01-01T12:00:02Z"
    assert restored[0]["question_to_attributes"]["color"]["question_options"] == [
        "green",
        "blue",
        "red",
    ]


def test_missing_response_uuid_raises():
    row = make_row(entries=ANSWERED)
    row["response_uuid"] = None
    with pytest.raises(ResultsError):
        Results.from_human_responses(make_survey(), [row])


def test_no_responses_gives_empty_results():
    results = Results.from_human_responses(make_survey(), [])
    assert len(results) == 0


def test_typed_rows_are_accepted():
    row = HumanResponseRow(
        response_uuid="r1",
        response_json_string=json.dumps(ANSWERED),
        agent_traits_json_string=json.dumps({"age": 40}),
    )
    results = Results.from_human_responses(make_survey(), [row])
    assert results.select("answer.name").to_list() == ["Ada"]
    assert results.select("agent.age").to_list() == [40]


def test_unknown_keys_are_ignored():
    # A newer server's extra fields must not break an older client.
    entries = {**ANSWERED, "name": {**ANSWERED["name"], "shown_text": "Your name?"}}
    row = {**make_row(entries=entries), "response_status": "complete"}
    results = Results.from_human_responses(make_survey(), [row])
    assert results[0]["answer"]["name"] == "Ada"


@pytest.mark.parametrize(
    "options",
    [[0.5, 1.5, 2.5], [1, "2", 3.5], [["a", "b"], ["c"]]],
    ids=["fractional", "mixed", "nested"],
)
def test_any_supported_options_are_kept_as_is(options):
    # Matrix questions allow fractional options, and multiple choice and dropdown allow
    # lists; a response that recorded them must still build, unchanged.
    entries = {**ANSWERED, "color": {**ANSWERED["color"], "question_options": options}}
    results = Results.from_human_responses(make_survey(), [make_row(entries=entries)])
    assert results[0]["question_to_attributes"]["color"]["question_options"] == options


def test_malformed_entry_is_a_validation_error():
    entries = {**ANSWERED, "color": {**ANSWERED["color"], "question_presented": "maybe"}}
    with pytest.raises(ValidationError, match="question_presented"):
        Results.from_human_responses(make_survey(), [make_row(entries=entries)])


def test_row_parses_its_entries():
    row = HumanResponseRow.coerce(make_row(entries={"name": {"answer": "Ada"}}))
    assert row.entries() == {"name": HumanResponseEntry(answer="Ada")}
