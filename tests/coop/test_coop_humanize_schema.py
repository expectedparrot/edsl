"""Tests for humanize schema validation (coop_humanize_schema module)."""

import pytest
from pydantic import ValidationError
from edsl.coop.coop_humanize_schema import (
    QUESTION_TYPE_TO_HUMANIZE_CLASS,
    HumanizeSchema,
    validate_humanize_schema,
)
from edsl.coop.exceptions import HumanizeSchemaValidationError
from edsl.instructions import Instruction
from edsl.questions import (
    QuestionCheckBox,
    QuestionCheckboxMatrix,
    QuestionCheckBoxWithOther,
    QuestionDate,
    QuestionDateTime,
    QuestionDemand,
    QuestionDict,
    QuestionDistribution,
    QuestionEdit,
    QuestionEmail,
    QuestionExtract,
    QuestionFileUpload,
    QuestionFreeText,
    QuestionInterview,
    QuestionLinearScale,
    QuestionMatrix,
    QuestionMultipleChoice,
    QuestionNumerical,
    QuestionNumericalRange,
    QuestionPydantic,
    QuestionSideBySide,
    QuestionURL,
    SurveyMessage,
)
from edsl.surveys import Survey


def _distribution_schema(config):
    question = QuestionDistribution(
        question_name="forecast", question_text="Predict.", question_options=["a", "b"]
    )
    validate_humanize_schema(Survey([question]), {"questions": {"forecast": config}})
    return question


@pytest.mark.parametrize("initial", ["uniform", "empty"])
def test_distribution_initial_state_is_humanize_only(initial):
    question = QuestionDistribution(
        question_name="forecast", question_text="Predict.", question_options=["a", "b"]
    )
    original = question.to_dict()
    validate_humanize_schema(
        Survey([question]),
        {"questions": {"forecast": {"initial_distribution": {"type": initial}}}},
    )
    assert question.to_dict() == original


@pytest.mark.parametrize(
    "initial",
    [None, "uniform", {}, {"type": "normal"}, {"type": "empty", "weights": [1]}],
)
def test_distribution_rejects_invalid_initial_state(initial):
    with pytest.raises(HumanizeSchemaValidationError):
        _distribution_schema({"initial_distribution": initial})


def test_distribution_initial_state_default_and_question_type():
    model = QUESTION_TYPE_TO_HUMANIZE_CLASS["distribution"]
    assert model().initial_distribution.type == "uniform"
    assert model().model_dump(exclude_unset=True) == {}
    question = QuestionFreeText.example()
    with pytest.raises(HumanizeSchemaValidationError):
        validate_humanize_schema(
            Survey([question]),
            {
                "questions": {
                    question.question_name: {"initial_distribution": {"type": "empty"}}
                }
            },
        )


@pytest.mark.parametrize(
    "summary, expected",
    [
        ({}, ["mean", "variance"]),
        ({"statistics": [{"type": "variance"}]}, ["variance"]),
        (
            {"statistics": [{"type": "variance"}, {"type": "mean"}]},
            ["variance", "mean"],
        ),
    ],
)
def test_distribution_summary(summary, expected):
    _distribution_schema({"distribution_summary": summary})
    model = QUESTION_TYPE_TO_HUMANIZE_CLASS["distribution"]
    parsed = model.model_validate({"distribution_summary": summary})
    assert [s.type for s in parsed.distribution_summary.statistics] == expected
    assert model().distribution_summary is None


@pytest.mark.parametrize(
    "summary",
    [
        True,
        {"statistics": []},
        {"statistics": ["mean"]},
        {"statistics": [{"type": "median"}]},
        {"statistics": [{"type": "mean"}, {"type": "mean"}]},
    ],
)
def test_distribution_rejects_invalid_summary(summary):
    with pytest.raises(HumanizeSchemaValidationError):
        _distribution_schema({"distribution_summary": summary})


class TestValidateHumanizeSchemaGeneral:
    """General validate_humanize_schema behavior."""

    def test_valid_schema_passes(self):
        """Valid humanize schema for a survey completes without error."""
        survey = Survey(
            [
                QuestionFreeText(
                    question_name="q1",
                    question_text="How are you?",
                ),
            ]
        )
        humanize_schema = {"questions": {"q1": {"optional": True}}}
        validate_humanize_schema(survey, humanize_schema)

    def test_valid_schema_empty_questions_passes(self):
        """Humanize schema with empty questions dict passes."""
        survey = Survey(
            [
                QuestionFreeText(
                    question_name="q1",
                    question_text="How are you?",
                ),
            ]
        )
        humanize_schema = {"questions": {}}
        validate_humanize_schema(survey, humanize_schema)

    def test_valid_schema_with_survey_key_passes(self):
        """Humanize schema with optional survey key passes."""
        survey = Survey(
            [
                QuestionFreeText(
                    question_name="q1",
                    question_text="How are you?",
                ),
            ]
        )
        humanize_schema = {
            "questions": {"q1": {"optional": False}},
            "survey": {"custom_css": None},
        }
        validate_humanize_schema(survey, humanize_schema)

    def test_valid_schema_with_group_presentation_passes(self):
        """Humanize schema can request grouped survey presentation."""
        survey = Survey(
            [
                QuestionFreeText(
                    question_name="q1",
                    question_text="How are you?",
                ),
            ]
        )
        # A survey needs a group before it can be presented by group; see
        # TestValidateGroupPresentation for what is checked once one is asked for.
        survey.add_question_group("q1", "q1", "page_0")
        humanize_schema = {
            "questions": {"q1": {"optional": False}},
            "survey": {"presentation": "group"},
        }
        validate_humanize_schema(survey, humanize_schema)

    def test_navigation_schema_validation(self):
        survey = Survey([QuestionFreeText(question_name="q1", question_text="Q")])
        validate_humanize_schema(
            survey,
            {
                "survey": {"navigation": {"back_button": True}},
                "questions": {"q1": {"navigation": {"allow_back_past": False}}},
            },
        )

        for schema in (
            {"survey": {"navigation": {"unknown": True}}, "questions": {}},
            {"questions": {"q1": {"navigation": {"unknown": True}}}},
            {"questions": {"q1": {"navigation": {"allow_back_past": "false"}}}},
        ):
            with pytest.raises(HumanizeSchemaValidationError):
                validate_humanize_schema(survey, schema)

    def test_valid_schema_with_format_passes(self):
        """Humanize schema with format (radio/dropdown) for supported question type passes."""
        survey = Survey(
            [
                QuestionMultipleChoice(
                    question_name="fruit",
                    question_text="Which fruit do you prefer?",
                    question_options=["Apple", "Banana", "Cherry"],
                ),
            ]
        )
        humanize_schema = {
            "questions": {
                "fruit": {"optional": False, "format": {"type": "dropdown"}},
            },
        }
        validate_humanize_schema(survey, humanize_schema)

    def test_question_not_in_survey_raises(self):
        """Humanize schema referencing a question not in the survey raises."""
        survey = Survey(
            [
                QuestionFreeText(
                    question_name="q1",
                    question_text="How are you?",
                ),
            ]
        )
        humanize_schema = {"questions": {"nonexistent": {"optional": True}}}
        with pytest.raises(HumanizeSchemaValidationError) as exc_info:
            validate_humanize_schema(survey, humanize_schema)
        assert "nonexistent" in str(exc_info.value)
        assert "not in the survey" in str(exc_info.value)

    def test_instruction_in_schema_raises(self):
        """Humanize schema referencing an instruction raises."""
        instruction = Instruction(name="intro", text="Welcome.")
        question = QuestionFreeText(
            question_name="q1",
            question_text="How are you?",
        )
        survey = Survey([instruction, question])
        humanize_schema = {"questions": {"intro": {"optional": True}}}
        with pytest.raises(HumanizeSchemaValidationError) as exc_info:
            validate_humanize_schema(survey, humanize_schema)
        assert "intro" in str(exc_info.value)
        assert "instruction" in str(exc_info.value).lower()

    def test_unsupported_question_type_raises(self):
        """Humanize schema for an unsupported question type (e.g. extract) raises."""
        survey = Survey(
            [
                QuestionExtract(
                    question_name="extract_q",
                    question_text="My name is Alex and I live in Boston.",
                    answer_template={"name": "Jane", "city": "Paris"},
                ),
            ]
        )
        humanize_schema = {"questions": {"extract_q": {"optional": True}}}
        with pytest.raises(HumanizeSchemaValidationError) as exc_info:
            validate_humanize_schema(survey, humanize_schema)
        assert "extract_q" in str(exc_info.value)
        assert "not supported" in str(exc_info.value).lower()

    def test_demand_accepts_its_settings(self):
        """A demand question takes a comment, time limit, submitting indicator and
        script."""
        survey = Survey(
            [
                QuestionDemand(
                    question_name="demand_q",
                    question_text="How many would you buy at each price?",
                    prices=[1.0, 2.0, 3.0],
                ),
            ]
        )
        humanize_schema = {
            "questions": {
                "demand_q": {
                    "comment": {"label": "Anything to add?"},
                    "time_limit": {"duration": {"type": "fixed", "seconds": 300}},
                    "submitting_indicator": {"type": "callout"},
                }
            }
        }
        validate_humanize_schema(survey, humanize_schema)

    def test_demand_rejects_optional(self):
        """Demand has no `optional` field."""
        survey = Survey(
            [
                QuestionDemand(
                    question_name="demand_q",
                    question_text="How many would you buy at each price?",
                    prices=[1.0, 2.0, 3.0],
                ),
            ]
        )
        humanize_schema = {"questions": {"demand_q": {"optional": True}}}
        with pytest.raises(HumanizeSchemaValidationError) as exc_info:
            validate_humanize_schema(survey, humanize_schema)
        assert "optional" in str(exc_info.value).lower()

    def test_dict_accepts_its_settings(self):
        """A dict question takes a comment, time limit, submitting indicator and
        script."""
        survey = Survey(
            [
                QuestionDict(
                    question_name="dict_q",
                    question_text="Tell us about yourself.",
                    answer_keys=["name", "age"],
                    value_types=["str", "int"],
                ),
            ]
        )
        humanize_schema = {
            "questions": {
                "dict_q": {
                    "comment": {"label": "Anything to add?"},
                    "time_limit": {"duration": {"type": "fixed", "seconds": 300}},
                    "submitting_indicator": {"type": "callout"},
                }
            }
        }
        validate_humanize_schema(survey, humanize_schema)

    def test_dict_rejects_optional(self):
        """Dict has no `optional` field."""
        survey = Survey(
            [
                QuestionDict(
                    question_name="dict_q",
                    question_text="Tell us about yourself.",
                    answer_keys=["name", "age"],
                    value_types=["str", "int"],
                ),
            ]
        )
        humanize_schema = {"questions": {"dict_q": {"optional": True}}}
        with pytest.raises(HumanizeSchemaValidationError) as exc_info:
            validate_humanize_schema(survey, humanize_schema)
        assert "optional" in str(exc_info.value).lower()

    @staticmethod
    def _pydantic_survey() -> Survey:
        from pydantic import BaseModel

        class Study(BaseModel):
            title: str

        return Survey(
            [
                QuestionPydantic(
                    question_name="study",
                    question_text="Describe the study.",
                    pydantic_model=Study,
                ),
            ]
        )

    def test_pydantic_accepts_its_settings(self):
        """A Pydantic question takes a comment, submitting indicator and script."""
        settings = {
            "comment": {"label": "Anything to add?"},
            "submitting_indicator": {"type": "callout"},
            "javascript": {"hooks": {"question.ready": "return 1;"}},
        }
        validate_humanize_schema(
            self._pydantic_survey(), {"questions": {"study": settings}}
        )

    @pytest.mark.parametrize(
        "field, value",
        [
            ("optional", True),
            ("time_limit", {"duration": {"type": "fixed", "seconds": 300}}),
        ],
    )
    def test_pydantic_rejects_unsupported_settings(self, field, value):
        """Pydantic has no `optional` or `time_limit` field."""
        with pytest.raises(HumanizeSchemaValidationError) as exc_info:
            validate_humanize_schema(
                self._pydantic_survey(), {"questions": {"study": {field: value}}}
            )
        assert field in str(exc_info.value).lower()

    def test_edit_accepts_its_settings(self):
        """An edit question takes optional, a comment, time limit, submitting
        indicator and script."""
        survey = Survey(
            [
                QuestionEdit(
                    question_name="edit_q",
                    question_text="Tighten this sentence.",
                    text_to_edit="The report was made by the team and it has many details.",
                ),
            ]
        )
        humanize_schema = {
            "questions": {
                "edit_q": {
                    "optional": True,
                    "comment": {"label": "Anything to add?"},
                    "time_limit": {"duration": {"type": "fixed", "seconds": 300}},
                    "submitting_indicator": {"type": "callout"},
                }
            }
        }
        validate_humanize_schema(survey, humanize_schema)

    def test_email_accepts_its_settings(self):
        """An email question takes optional, a comment, time limit, submitting
        indicator and script."""
        survey = Survey(
            [
                QuestionEmail(
                    question_name="email_q",
                    question_text="What's your email address?",
                ),
            ]
        )
        humanize_schema = {
            "questions": {
                "email_q": {
                    "optional": True,
                    "comment": {"label": "Anything to add?"},
                    "time_limit": {"duration": {"type": "fixed", "seconds": 300}},
                    "submitting_indicator": {"type": "callout"},
                }
            }
        }
        validate_humanize_schema(survey, humanize_schema)

    def test_url_accepts_its_settings(self):
        """A URL question takes optional, a comment, time limit, submitting
        indicator and script."""
        survey = Survey(
            [
                QuestionURL(
                    question_name="url_q",
                    question_text="What's your website?",
                ),
            ]
        )
        humanize_schema = {
            "questions": {
                "url_q": {
                    "optional": True,
                    "comment": {"label": "Anything to add?"},
                    "time_limit": {"duration": {"type": "fixed", "seconds": 300}},
                    "submitting_indicator": {"type": "callout"},
                }
            }
        }
        validate_humanize_schema(survey, humanize_schema)

    @pytest.mark.parametrize(
        "question",
        [
            QuestionDate(
                question_name="start_date",
                question_text="When should the project begin?",
                min_date="2026-01-01",
            ),
            QuestionDateTime(
                question_name="appointment_time",
                question_text="When should the appointment begin?",
                max_datetime="2026-12-31T17:00:00-05:00",
            ),
            QuestionNumericalRange(
                question_name="price_range",
                question_text="What price range would you consider?",
                min_value=0,
            ),
        ],
        ids=lambda q: q.question_type,
    )
    def test_date_datetime_and_range_accept_their_settings(self, question):
        """Each takes optional, a comment, time limit, submitting indicator and
        script."""
        humanize_schema = {
            "questions": {
                question.question_name: {
                    "optional": True,
                    "comment": {"label": "Anything to add?"},
                    "time_limit": {"duration": {"type": "fixed", "seconds": 300}},
                    "submitting_indicator": {"type": "callout"},
                    "javascript": {"hooks": {}},
                }
            }
        }
        validate_humanize_schema(Survey([question]), humanize_schema)

    def test_numerical_range_format_is_input_only(self):
        """Input is the default and the only format; a slider is refused."""
        model = QUESTION_TYPE_TO_HUMANIZE_CLASS["numerical_range"]
        assert model.model_validate({}).format.type == "input"
        assert model.model_validate({"format": {"type": "input"}}).format.type == (
            "input"
        )
        with pytest.raises(ValidationError):
            model.model_validate({"format": {"type": "slider"}})

    @pytest.mark.parametrize("question_type", ["date", "date_time"])
    def test_date_types_have_no_format(self, question_type):
        model = QUESTION_TYPE_TO_HUMANIZE_CLASS[question_type]
        with pytest.raises(ValidationError):
            model.model_validate({"format": {"type": "input"}})

    def test_checkbox_matrix_accepts_its_settings(self):
        """It takes optional, a comment, time limit, submitting indicator and
        script."""
        question = QuestionCheckboxMatrix(
            question_name="weekly_activities",
            question_text="Which activities do you do on each day?",
            question_items=["Monday", "Tuesday"],
            question_options=["Exercise", "Cooking", "Reading"],
            min_selections=1,
        )
        humanize_schema = {
            "questions": {
                "weekly_activities": {
                    "optional": True,
                    "comment": {"label": "Anything to add?"},
                    "time_limit": {"duration": {"type": "fixed", "seconds": 300}},
                    "submitting_indicator": {"type": "callout"},
                    "javascript": {"hooks": {}},
                }
            }
        }
        validate_humanize_schema(Survey([question]), humanize_schema)

    @pytest.mark.parametrize(
        "setting",
        [
            {"format": {"type": "table"}},
            {"format": {"type": "carousel"}},
            {"format": {"type": "drag_and_drop"}},
            {"format": {"type": "bipolar"}},
            # A preselection matrix accepts, so this fails only if checkbox
            # matrix gains the field.
            {
                "preselection": {
                    "rules": [
                        {
                            "match": {"type": "all"},
                            "option": {"type": "text", "value": "Exercise"},
                        }
                    ]
                }
            },
        ],
        ids=["table", "carousel", "drag_and_drop", "bipolar", "preselection"],
    )
    def test_checkbox_matrix_has_none_of_matrixs_display_settings(self, setting):
        """A table only for now, with nothing checked to start."""
        with pytest.raises(ValidationError):
            QUESTION_TYPE_TO_HUMANIZE_CLASS["checkbox_matrix"].model_validate(setting)

    @staticmethod
    def _validate_matrix_format(matrix_format, **labels):
        question = QuestionMatrix(
            question_name="service",
            question_text="Rate each one",
            question_items=["speed", "care"],
            question_options=["1", "2"],
            **labels,
        )
        validate_humanize_schema(
            Survey([question]), {"questions": {"service": {"format": matrix_format}}}
        )

    def test_matrix_accepts_drag_and_drop_with_labels(self):
        self._validate_matrix_format({"type": "drag_and_drop"})
        self._validate_matrix_format(
            {"type": "drag_and_drop", "one_by_one": True},
            item_labels={"speed": "How fast?", "care": "How careful?"},
            column_labels={"1": "Poor", "2": "Good"},
        )

    @pytest.mark.parametrize(
        "matrix_format",
        [
            {"type": "drag_and_drop", "one_by_one": "some"},
            {"type": "drag_drop", "columns": 5},
            {"type": "drag_and_drop", "columns": 2},
            {"type": "drag_and_drop", "stack": True},
            {"type": "table", "one_by_one": True},
            {"type": "bipolar", "one_by_one": True},
        ],
    )
    def test_matrix_refuses_unknown_format_settings(self, matrix_format):
        with pytest.raises(HumanizeSchemaValidationError):
            self._validate_matrix_format(matrix_format)

    def test_drag_and_drop_refuses_cell_labels(self):
        """It has no cells to show them in."""
        cell_labels = {
            "speed": {"1": "Slow", "2": "Fast"},
            "care": {"1": "", "2": "Careful"},
        }
        with pytest.raises(
            HumanizeSchemaValidationError, match="'service' has cell labels"
        ):
            self._validate_matrix_format(
                {"type": "drag_and_drop"}, cell_labels=cell_labels
            )
        for other in ("table", "carousel"):
            self._validate_matrix_format({"type": other}, cell_labels=cell_labels)

    @staticmethod
    def _validate_bipolar(cell_labels, shuffled=(), **settings):
        question = QuestionMatrix(
            **{
                "question_name": "service",
                "question_text": "Rate each one",
                "question_items": ["speed", "care"],
                "question_options": ["1", "2", "3"],
                "cell_labels": cell_labels,
                **settings,
            }
        )
        validate_humanize_schema(
            Survey([question], questions_to_randomize=list(shuffled)),
            {"questions": {"service": {"format": {"type": "bipolar"}}}},
        )

    BIPOLAR_ENDS = {
        "speed": {"1": "Slow", "3": "Fast"},
        "care": {"1": "Careless", "3": "Careful"},
    }

    def test_bipolar_accepts_ends_with_shuffled_rows(self):
        self._validate_bipolar(self.BIPOLAR_ENDS)
        self._validate_bipolar(
            self.BIPOLAR_ENDS,
            randomize_items=True,
            item_labels={"speed": "Speed", "care": "Care"},
        )

    @pytest.mark.parametrize(
        "cell_labels, settings, message",
        [
            (None, {}, "needs cell_labels for the bipolar format"),
            ({"speed": {"1": "Slow"}, "care": {}}, {}, "'1' and '3' of row 'speed'"),
            (
                {"speed": BIPOLAR_ENDS["speed"], "care": {"1": " ", "3": "Careful"}},
                {},
                "of row 'care'",
            ),
            (
                {**BIPOLAR_ENDS, "speed": {"1": "Slow", "2": "OK", "3": "Fast"}},
                {},
                "between the ends of row 'speed'",
            ),
            (BIPOLAR_ENDS, {"shuffled": ["service"]}, "shuffles its columns"),
        ],
    )
    def test_bipolar_refuses_what_it_cannot_show(self, cell_labels, settings, message):
        with pytest.raises(HumanizeSchemaValidationError, match=message):
            self._validate_bipolar(cell_labels, **settings)

    def test_matrix_format_defaults(self):
        model = QUESTION_TYPE_TO_HUMANIZE_CLASS["matrix"]
        for matrix_format, stored in [
            (None, {"type": "table"}),
            ({"type": "carousel"}, {"type": "carousel", "advance_on_select": True}),
            ({"type": "drag_and_drop"}, {"type": "drag_and_drop", "one_by_one": False}),
            ({"type": "bipolar"}, {"type": "bipolar"}),
        ]:
            config = {} if matrix_format is None else {"format": matrix_format}
            assert model.model_validate(config).format.model_dump() == stored

    def test_side_by_side_accepts_its_settings(self):
        humanize_schema = {
            "questions": {
                "activities": {
                    "time_limit": {"duration": {"type": "fixed", "seconds": 300}},
                    "comment": {"label": "Anything to add?"},
                    "submitting_indicator": {"type": "callout"},
                    "javascript": {"hooks": {}},
                }
            }
        }
        validate_humanize_schema(
            Survey([QuestionSideBySide.example()]), humanize_schema
        )

    def test_side_by_side_refuses_other_settings(self):
        with pytest.raises(ValidationError):
            QUESTION_TYPE_TO_HUMANIZE_CLASS["side_by_side"].model_validate(
                {"format": {"type": "table"}}
            )

    def test_side_by_side_is_optional_only_without_required_columns(self):
        # The example has a required column, which already decides for each row.
        with pytest.raises(HumanizeSchemaValidationError, match="required columns"):
            validate_humanize_schema(
                Survey([QuestionSideBySide.example()]),
                {"questions": {"activities": {"optional": True}}},
            )
        table = QuestionSideBySide(
            question_name="trips",
            question_text="Tell us about each trip.",
            question_items=["Bus", "Train"],
            question_columns=[
                {"key": "often", "label": "How often?", "kind": "radio",
                 "options": ["Daily", "Weekly"]},
            ],
        )
        validate_humanize_schema(
            Survey([table]), {"questions": {"trips": {"optional": True}}}
        )

    def test_survey_message_accepts_only_empty_display_configuration(self):
        survey = Survey(
            [SurveyMessage(question_name="thanks", question_text="Thank you.")]
        )

        validate_humanize_schema(survey, {"questions": {"thanks": {}}})

        with pytest.raises(HumanizeSchemaValidationError):
            validate_humanize_schema(
                survey, {"questions": {"thanks": {"optional": True}}}
            )

    def test_invalid_schema_structure_raises(self):
        """Invalid top-level schema structure raises HumanizeSchemaValidationError."""
        survey = Survey(
            [
                QuestionFreeText(
                    question_name="q1",
                    question_text="How are you?",
                ),
            ]
        )
        humanize_schema = {"questions": {"q1": "not_a_dict"}}
        with pytest.raises(HumanizeSchemaValidationError):
            validate_humanize_schema(survey, humanize_schema)

    def test_invalid_question_entry_type_raises(self):
        """Invalid type for a question's schema entry raises."""
        survey = Survey(
            [
                QuestionFreeText(
                    question_name="q1",
                    question_text="How are you?",
                ),
            ]
        )
        humanize_schema = {"questions": {"q1": {"optional": "not_a_bool"}}}
        with pytest.raises(HumanizeSchemaValidationError):
            validate_humanize_schema(survey, humanize_schema)

    def test_multiple_questions_valid(self):
        """Schema with multiple questions of different supported types passes."""
        survey = Survey(
            [
                QuestionFreeText(
                    question_name="text_q",
                    question_text="Free text?",
                ),
                QuestionFreeText(
                    question_name="another",
                    question_text="Another?",
                ),
            ]
        )
        humanize_schema = {
            "questions": {
                "text_q": {"optional": True},
                "another": {"optional": False},
            }
        }
        validate_humanize_schema(survey, humanize_schema)

    def test_extra_field_in_question_entry_raises(self):
        """Question entry with an extra (forbidden) field raises."""
        survey = Survey(
            [
                QuestionFreeText(
                    question_name="q1",
                    question_text="How are you?",
                ),
            ]
        )
        humanize_schema = {"questions": {"q1": {"optional": True, "unknown_key": 1}}}
        with pytest.raises(HumanizeSchemaValidationError):
            validate_humanize_schema(survey, humanize_schema)

    def test_extra_field_in_survey_entry_raises(self):
        """Survey-level entry with an extra (forbidden) field raises."""
        survey = Survey(
            [
                QuestionFreeText(
                    question_name="q1",
                    question_text="How are you?",
                ),
            ]
        )
        humanize_schema = {
            "questions": {"q1": {"optional": False}},
            "survey": {"custom_css": None, "unknown_key": "x"},
        }
        with pytest.raises(HumanizeSchemaValidationError):
            validate_humanize_schema(survey, humanize_schema)

    def test_extra_field_at_top_level_raises(self):
        """Top-level humanize schema with an extra (forbidden) field raises."""
        survey = Survey(
            [
                QuestionFreeText(
                    question_name="q1",
                    question_text="How are you?",
                ),
            ]
        )
        humanize_schema = {
            "questions": {"q1": {"optional": False}},
            "survey": None,
            "unknown_top_level": True,
        }
        with pytest.raises(HumanizeSchemaValidationError):
            validate_humanize_schema(survey, humanize_schema)


class TestValidateHumanizeSchemaNumerical:
    """Numerical-specific validate_humanize_schema behavior."""

    @pytest.mark.parametrize(
        "slider_config, expected_error_snippet",
        [
            (
                {"type": "slider", "min": 5, "max": 5, "step": 1},
                "minimum must be less than maximum",
            ),
            (
                {"type": "slider", "min": 0, "max": 10, "step": 0},
                "step must be positive",
            ),
            (
                {"type": "slider", "min": 0, "max": 10, "step": 11},
                "step must not exceed (max - min)",
            ),
        ],
    )
    def test_numerical_slider_invalid_bounds_raise(
        self, slider_config, expected_error_snippet
    ):
        """Numerical slider rejects invalid min/max/step combinations."""
        survey = Survey(
            [
                QuestionNumerical(
                    question_name="num_q",
                    question_text="How many units?",
                ),
            ]
        )
        humanize_schema = {
            "questions": {
                "num_q": {
                    "optional": False,
                    "format": slider_config,
                }
            }
        }
        with pytest.raises(HumanizeSchemaValidationError) as exc_info:
            validate_humanize_schema(survey, humanize_schema)
        assert expected_error_snippet in str(exc_info.value)

    @pytest.mark.parametrize("format_type", ["thermometer", "gauge"])
    def test_scale_formats_share_the_slider_rules(self, format_type):
        survey = Survey(
            [QuestionNumerical(question_name="q", question_text="?", max_value=45)]
        )

        def check(**bounds):
            warnings = []
            validate_humanize_schema(
                survey,
                {"questions": {"q": {"format": {"type": format_type, **bounds}}}},
                warnings=warnings,
            )
            return warnings

        assert check(max=45, step=5) == []
        (warning,) = check(max=52, step=5)
        assert f"the {format_type} offers 50" in warning
        with pytest.raises(HumanizeSchemaValidationError) as exc_info:
            check(min=5, max=5)
        assert f"{format_type.capitalize()} minimum must be less" in str(exc_info.value)


def _validate_stars(options, reverse=False, **labels):
    survey = Survey(
        [
            QuestionLinearScale(
                question_name="visit",
                question_text="How was your visit?",
                question_options=options,
                **labels,
            )
        ]
    )
    if reverse:
        survey = survey.randomize_scale_direction("visit")
    validate_humanize_schema(
        survey, {"questions": {"visit": {"format": {"type": "stars"}}}}
    )


@pytest.mark.parametrize("options", [[1, 2, 3, 4, 5], [0, 1, 2, 3], list(range(11))])
def test_stars_accept_a_scale_that_counts_up(options):
    _validate_stars(options, option_labels={options[0]: "Bad", options[-1]: "Good"})


@pytest.mark.parametrize(
    "options",
    [
        [5, 4, 3, 2, 1],
        [2, 3, 4],
        [1, 3, 5],
        [-1, 0, 1],
        list(range(1, 12)),
        "{{ scenario.options }}",
    ],
)
def test_stars_refuse_other_scales(options):
    with pytest.raises(HumanizeSchemaValidationError, match="can't be shown as stars"):
        _validate_stars(options)


def test_stars_refuse_a_reversed_scale():
    with pytest.raises(HumanizeSchemaValidationError, match="scale direction"):
        _validate_stars([1, 2, 3], reverse=True)


def test_stars_are_only_for_linear_scales():
    question = QuestionMultipleChoice(
        question_name="visit", question_text="?", question_options=["1", "2"]
    )
    with pytest.raises(HumanizeSchemaValidationError):
        validate_humanize_schema(
            Survey([question]), {"questions": {"visit": {"format": {"type": "stars"}}}}
        )


class TestValidateHumanizeSchemaInterview:
    """Interview-specific validate_humanize_schema behavior."""

    def test_interview_mode_default_passes(self):
        """interview_mode defaults to 'text' when omitted."""
        survey = Survey(
            [
                QuestionInterview(
                    question_name="q1",
                    question_text="Tell me about your experience.",
                    interview_guide="Ask follow-up questions about details.",
                ),
            ]
        )
        humanize_schema = {"questions": {"q1": {"optional": False}}}
        validate_humanize_schema(survey, humanize_schema)

    @pytest.mark.parametrize(
        "settings",
        [
            {"interview_role": "other"},
            {
                "interview_role": "interviewee",
                "text_interview_config": {"structured_questions": {}},
            },
            {
                "interview_role": "interviewee",
                "text_interview_config": {
                    "end_policy": {"control": "interviewer_gated"}
                },
            },
        ],
    )
    def test_invalid_interview_role_settings(self, settings):
        survey = Survey(
            [
                QuestionInterview(
                    question_name="q1",
                    question_text="You are the COO.",
                    interview_guide="Answer in character.",
                )
            ]
        )
        with pytest.raises(HumanizeSchemaValidationError):
            validate_humanize_schema(survey, {"questions": {"q1": settings}})

    def test_interview_mode_invalid_value_raises(self):
        """interview_mode with an unsupported value raises."""
        survey = Survey(
            [
                QuestionInterview(
                    question_name="q1",
                    question_text="Tell me about your experience.",
                    interview_guide="Ask follow-up questions about details.",
                ),
            ]
        )
        humanize_schema = {
            "questions": {"q1": {"optional": False, "interview_mode": "video"}}
        }
        with pytest.raises(HumanizeSchemaValidationError):
            validate_humanize_schema(survey, humanize_schema)

    def test_checklist_unique_ids_passes(self):
        """Text interview checklist with unique item ids passes."""
        survey = Survey(
            [
                QuestionInterview(
                    question_name="q1",
                    question_text="Tell me about your experience.",
                    interview_guide="Ask follow-up questions about details.",
                ),
            ]
        )
        humanize_schema = {
            "questions": {
                "q1": {
                    "optional": False,
                    "text_interview_config": {
                        "checklist": {
                            "initial": {
                                "items": [
                                    {
                                        "id": "role",
                                        "label": "Asked about their role",
                                        "instructions": "Check once their job title is known.",
                                    },
                                    {
                                        "id": "tenure",
                                        "label": "Asked how long they've been there",
                                        "instructions": "Check once tenure is known.",
                                    },
                                ]
                            }
                        }
                    },
                }
            }
        }
        validate_humanize_schema(survey, humanize_schema)

    def test_checklist_duplicate_ids_raises(self):
        """Text interview checklist with duplicate item ids raises."""
        survey = Survey(
            [
                QuestionInterview(
                    question_name="q1",
                    question_text="Tell me about your experience.",
                    interview_guide="Ask follow-up questions about details.",
                ),
            ]
        )
        humanize_schema = {
            "questions": {
                "q1": {
                    "optional": False,
                    "text_interview_config": {
                        "checklist": {
                            "initial": {
                                "items": [
                                    {
                                        "id": "dup",
                                        "label": "Asked about their role",
                                        "instructions": "Check once their job title is known.",
                                    },
                                    {
                                        "id": "dup",
                                        "label": "Asked how long they've been there",
                                        "instructions": "Check once tenure is known.",
                                    },
                                ]
                            }
                        }
                    },
                }
            }
        }
        with pytest.raises(HumanizeSchemaValidationError) as exc_info:
            validate_humanize_schema(survey, humanize_schema)
        assert "unique" in str(exc_info.value).lower()


class TestValidateHumanizeSchemaVoice:
    """Voice-interview-specific validate_humanize_schema behavior."""

    @staticmethod
    def _survey():
        return Survey(
            [
                QuestionInterview(
                    question_name="q1",
                    question_text="Tell me about your experience.",
                    interview_guide="Ask follow-up questions about details.",
                ),
            ]
        )

    def test_voice_config_default_language(self):
        """voice_interview_config defaults language to the default when omitted."""
        from edsl.coop.coop_humanize_schema import (
            InterviewHumanizeSchema,
        )
        from edsl.coop.voice_interview_languages import (
            DEFAULT_VOICE_INTERVIEW_LANGUAGE,
        )

        parsed = InterviewHumanizeSchema.model_validate(
            {"interview_mode": "voice", "voice_interview_config": {}}
        )
        assert (
            parsed.voice_interview_config.language == DEFAULT_VOICE_INTERVIEW_LANGUAGE
        )

    def test_voice_config_supported_language_passes(self):
        """A supported language validates through validate_humanize_schema."""
        humanize_schema = {
            "questions": {
                "q1": {
                    "interview_mode": "voice",
                    "voice_interview_config": {"language": "french"},
                }
            }
        }
        validate_humanize_schema(self._survey(), humanize_schema)

    def test_voice_config_language_normalized(self):
        """The before-validator normalizes case and surrounding whitespace."""
        from edsl.coop.coop_humanize_schema import InterviewHumanizeSchema

        parsed = InterviewHumanizeSchema.model_validate(
            {"voice_interview_config": {"language": "  French "}}
        )
        assert parsed.voice_interview_config.language == "french"

    def test_voice_config_language_none_uses_default(self):
        """A null language falls back to the default rather than failing."""
        from edsl.coop.coop_humanize_schema import InterviewHumanizeSchema
        from edsl.coop.voice_interview_languages import (
            DEFAULT_VOICE_INTERVIEW_LANGUAGE,
        )

        parsed = InterviewHumanizeSchema.model_validate(
            {"voice_interview_config": {"language": None}}
        )
        assert (
            parsed.voice_interview_config.language == DEFAULT_VOICE_INTERVIEW_LANGUAGE
        )

    def test_voice_config_unsupported_language_raises(self):
        """An unsupported language raises HumanizeSchemaValidationError."""
        humanize_schema = {
            "questions": {
                "q1": {
                    "interview_mode": "voice",
                    "voice_interview_config": {"language": "klingon"},
                }
            }
        }
        with pytest.raises(HumanizeSchemaValidationError) as exc_info:
            validate_humanize_schema(self._survey(), humanize_schema)
        assert "klingon" in str(exc_info.value).lower()

    def test_voice_config_supported_voice_passes(self):
        """A supported built-in voice validates through the public schema."""
        humanize_schema = {
            "questions": {
                "q1": {
                    "interview_mode": "voice",
                    "voice_interview_config": {"voice_option": "marin"},
                }
            }
        }
        validate_humanize_schema(self._survey(), humanize_schema)

    def test_voice_config_gpt_live_voice_passes(self):
        """A GPT-Live only voice validates too."""
        humanize_schema = {
            "questions": {
                "q1": {
                    "interview_mode": "voice",
                    "voice_interview_config": {"voice_option": "Quartz"},
                }
            }
        }
        validate_humanize_schema(self._survey(), humanize_schema)

    def test_voice_config_voice_option_is_normalized(self):
        """Case and surrounding whitespace are normalized."""
        from edsl.coop.coop_humanize_schema import InterviewHumanizeSchema

        parsed = InterviewHumanizeSchema.model_validate(
            {"voice_interview_config": {"voice_option": "  Cedar "}}
        )
        assert parsed.voice_interview_config.voice_option == "cedar"

    def test_voice_config_unsupported_voice_raises(self):
        """A voice outside the built-in choices is rejected."""
        humanize_schema = {
            "questions": {
                "q1": {
                    "interview_mode": "voice",
                    "voice_interview_config": {"voice_option": "not-a-voice"},
                }
            }
        }
        with pytest.raises(HumanizeSchemaValidationError) as exc_info:
            validate_humanize_schema(self._survey(), humanize_schema)
        assert "not-a-voice" in str(exc_info.value).lower()

    def test_voice_config_voice_omitted_or_none_uses_default(self):
        """Omitting the voice, or setting it to null or blank, keeps the default."""
        from edsl.coop.coop_humanize_schema import InterviewHumanizeSchema

        for config in ({}, {"voice_option": None}, {"voice_option": "  "}):
            parsed = InterviewHumanizeSchema.model_validate(
                {"voice_interview_config": config}
            )
            assert parsed.voice_interview_config.voice_option is None


class TestValidateHumanizeSchemaComments:
    """Comment-related validate_humanize_schema behavior."""

    def test_valid_schema_with_comment_supported_type_passes(self):
        """Comment config validates for a supported question type."""
        survey = Survey(
            [
                QuestionFreeText(
                    question_name="q1",
                    question_text="How are you?",
                ),
            ]
        )
        humanize_schema = {
            "questions": {
                "q1": {
                    "optional": True,
                    "comment": {"label": "Anything else you'd like to share?"},
                }
            }
        }
        validate_humanize_schema(survey, humanize_schema)

    def test_comment_label_required_raises(self):
        """Comment config without required label raises."""
        survey = Survey(
            [
                QuestionFreeText(
                    question_name="q1",
                    question_text="How are you?",
                ),
            ]
        )
        humanize_schema = {
            "questions": {
                "q1": {
                    "optional": True,
                    "comment": {},
                }
            }
        }
        with pytest.raises(HumanizeSchemaValidationError) as exc_info:
            validate_humanize_schema(survey, humanize_schema)
        assert "label" in str(exc_info.value).lower()

    def test_comment_unsupported_question_type_raises(self):
        """Comment config on unsupported-for-comment type raises."""
        survey = Survey(
            [
                QuestionInterview(
                    question_name="q1",
                    question_text="Tell me about your experience.",
                    interview_guide="Ask follow-up questions about details.",
                ),
            ]
        )
        humanize_schema = {
            "questions": {
                "q1": {
                    "optional": True,
                    "comment": {"label": "Extra context"},
                }
            }
        }
        with pytest.raises(HumanizeSchemaValidationError) as exc_info:
            validate_humanize_schema(survey, humanize_schema)
        assert "comment" in str(exc_info.value).lower()


class TestValidateHumanizeSchemaSelectAll:
    """The Select all box on a checkbox question."""

    @staticmethod
    def _checkbox_survey() -> Survey:
        return Survey(
            [
                QuestionCheckBox(
                    question_name="q1",
                    question_text="Which did you order?",
                    question_options=["Starters", "Dessert"],
                ),
            ]
        )

    def test_default_keeps_the_box(self):
        """An entry that says nothing leaves the box a checkbox already shows.

        Read off the checkbox model rather than a parsed schema: an entry as
        sparse as ``{}`` fits every question type, so the union would land on
        whichever comes first rather than on the one under test.
        """
        from edsl.coop.coop_humanize_schema import CheckboxHumanizeSchema

        parsed = CheckboxHumanizeSchema.model_validate({})
        assert parsed.select_all is not None
        assert parsed.select_all.label is None

    def test_null_removes_the_box(self):
        """Explicit null is how an author takes the box away."""
        humanize_schema = {"questions": {"q1": {"select_all": None}}}
        validate_humanize_schema(self._checkbox_survey(), humanize_schema)

    def test_default_label_passes(self):
        """Naming today's wording is accepted, and says no more than omitting it."""
        humanize_schema = {"questions": {"q1": {"select_all": {"label": "Select all"}}}}
        validate_humanize_schema(self._checkbox_survey(), humanize_schema)

    @pytest.mark.parametrize("label", ["Pick every one", "select all", " Select all "])
    def test_other_label_raises(self, label):
        """No other wording is accepted yet, whitespace and case included."""
        humanize_schema = {"questions": {"q1": {"select_all": {"label": label}}}}
        with pytest.raises(HumanizeSchemaValidationError) as exc_info:
            validate_humanize_schema(self._checkbox_survey(), humanize_schema)
        assert "label" in str(exc_info.value).lower()

    def test_checkbox_with_other_raises(self):
        """checkbox_with_other has no Select all box, so it has no field for one."""
        survey = Survey(
            [
                QuestionCheckBoxWithOther(
                    question_name="q1",
                    question_text="Any dietary requirements?",
                    question_options=["Vegetarian", "Vegan"],
                ),
            ]
        )
        humanize_schema = {"questions": {"q1": {"select_all": None}}}
        with pytest.raises(HumanizeSchemaValidationError) as exc_info:
            validate_humanize_schema(survey, humanize_schema)
        assert "select_all" in str(exc_info.value).lower()


class TestValidateHumanizeSchemaFileUpload:
    """Per-question limits on a file upload question."""

    @staticmethod
    def _validate(config):
        question = QuestionFileUpload(question_name="q1", question_text="Upload a CV.")
        validate_humanize_schema(Survey([question]), {"questions": {"q1": config}})

    @pytest.mark.parametrize(
        "config",
        [
            {"max_files": 1},
            {"max_files": 10, "max_file_size_bytes": 1024**3},
            {"blocked_extensions": ["exe", "7z"]},
        ],
    )
    def test_limits_pass(self, config):
        self._validate(config)

    @pytest.mark.parametrize(
        "config",
        [
            {"max_files": 0},
            {"max_files": 11},
            {"max_files": "2"},
            {"max_file_size_bytes": 0},
            {"max_file_size_bytes": 1024**3 + 1},
            {"blocked_extensions": [".exe"]},
            {"blocked_extensions": ["EXE"]},
        ],
    )
    def test_invalid_limits_raise(self, config):
        with pytest.raises(HumanizeSchemaValidationError):
            self._validate(config)

    def test_other_question_types_have_no_upload_limits(self):
        question = QuestionFreeText(question_name="q1", question_text="Hi?")
        with pytest.raises(HumanizeSchemaValidationError):
            validate_humanize_schema(
                Survey([question]), {"questions": {"q1": {"max_files": 1}}}
            )


class TestValidateHumanizeSchemaTimeLimit:
    """The per-question time limit."""

    SUPPORTED_TYPES = [
        "free_text",
        "budget",
        "checkbox",
        "checkbox_matrix",
        "checkbox_with_other",
        "date",
        "date_time",
        "demand",
        "dict",
        "dropdown",
        "edit",
        "email",
        "file_upload",
        "image_click",
        "likert_five",
        "linear_scale",
        "list",
        "matrix",
        "multiple_choice",
        "multiple_choice_with_other",
        "numerical",
        "numerical_range",
        "rank",
        "side_by_side",
        "top_k",
        "url",
        "yes_no",
    ]

    @staticmethod
    def _survey() -> Survey:
        return Survey(
            [
                QuestionFreeText(
                    question_name="q1",
                    question_text="How are you?",
                ),
            ]
        )

    @staticmethod
    def _schema(time_limit) -> dict:
        return {"questions": {"q1": {"time_limit": time_limit}}}

    @pytest.mark.parametrize("seconds", [30, 300, 7200])
    def test_fixed_duration_within_bounds_passes(self, seconds):
        """Both bounds are inclusive."""
        time_limit = {"duration": {"type": "fixed", "seconds": seconds}}
        validate_humanize_schema(self._survey(), self._schema(time_limit))

    @pytest.mark.parametrize("seconds", [0, 29, 7201])
    def test_fixed_duration_out_of_bounds_raises(self, seconds):
        time_limit = {"duration": {"type": "fixed", "seconds": seconds}}
        with pytest.raises(HumanizeSchemaValidationError) as exc_info:
            validate_humanize_schema(self._survey(), self._schema(time_limit))
        assert "seconds" in str(exc_info.value).lower()

    def test_null_time_limit_passes(self):
        """Null is how an author says there is no limit."""
        validate_humanize_schema(self._survey(), self._schema(None))

    def test_untagged_duration_raises(self):
        """The type tag is required, even though "fixed" is its only value."""
        time_limit = {"duration": {"seconds": 300}}
        with pytest.raises(HumanizeSchemaValidationError) as exc_info:
            validate_humanize_schema(self._survey(), self._schema(time_limit))
        assert "type" in str(exc_info.value).lower()

    def test_unknown_duration_type_raises(self):
        time_limit = {"duration": {"type": "per_respondent", "seconds": 300}}
        with pytest.raises(HumanizeSchemaValidationError):
            validate_humanize_schema(self._survey(), self._schema(time_limit))

    def test_duration_without_seconds_raises(self):
        """A limit whose duration was never chosen is not a limit."""
        time_limit = {"duration": {"type": "fixed"}}
        with pytest.raises(HumanizeSchemaValidationError) as exc_info:
            validate_humanize_schema(self._survey(), self._schema(time_limit))
        assert "seconds" in str(exc_info.value).lower()

    def test_time_limit_without_duration_raises(self):
        with pytest.raises(HumanizeSchemaValidationError) as exc_info:
            validate_humanize_schema(self._survey(), self._schema({}))
        assert "duration" in str(exc_info.value).lower()

    def test_flat_seconds_raises(self):
        """Seconds belong inside ``duration``, not directly on the time limit."""
        time_limit = {"seconds": 300}
        with pytest.raises(HumanizeSchemaValidationError):
            validate_humanize_schema(self._survey(), self._schema(time_limit))

    @pytest.mark.parametrize("question_type", SUPPORTED_TYPES)
    def test_supported_question_types_accept_a_time_limit(self, question_type):
        """Read off each type's model rather than a parsed schema: the union would
        accept the entry for whichever type fits first, not the one under test.
        """
        model_class = QUESTION_TYPE_TO_HUMANIZE_CLASS[question_type]
        parsed = model_class.model_validate(
            {"time_limit": {"duration": {"type": "fixed", "seconds": 300}}}
        )
        assert parsed.time_limit.duration.seconds == 300

    @pytest.mark.parametrize(
        "question_type",
        sorted(set(QUESTION_TYPE_TO_HUMANIZE_CLASS) - set(SUPPORTED_TYPES)),
    )
    def test_other_question_types_reject_a_time_limit(self, question_type):
        """Interviews, background questions and survey messages have no field for one."""
        model_class = QUESTION_TYPE_TO_HUMANIZE_CLASS[question_type]
        with pytest.raises(ValidationError):
            model_class.model_validate(
                {"time_limit": {"duration": {"type": "fixed", "seconds": 300}}}
            )

    def test_interview_raises(self):
        """The same rejection, through validate_humanize_schema."""
        survey = Survey(
            [
                QuestionInterview(
                    question_name="q1",
                    question_text="Tell me about your experience.",
                    interview_guide="Ask follow-up questions about details.",
                ),
            ]
        )
        time_limit = {"duration": {"type": "fixed", "seconds": 300}}
        with pytest.raises(HumanizeSchemaValidationError) as exc_info:
            validate_humanize_schema(survey, self._schema(time_limit))
        assert "time_limit" in str(exc_info.value).lower()

    def test_group_presentation_accepts_a_time_limit(self):
        """Under group presentation a question's limit is ignored, not rejected."""
        survey = self._survey()
        survey.add_question_group("q1", "q1", "page_0")
        humanize_schema = {
            **self._schema({"duration": {"type": "fixed", "seconds": 300}}),
            "survey": {"presentation": "group"},
        }
        validate_humanize_schema(survey, humanize_schema)


class TestHumanizeSchemaModel:
    """Test HumanizeSchema Pydantic model."""

    def test_parse_valid_schema(self):
        """HumanizeSchema.model_validate accepts valid dict."""
        data = {"questions": {"q1": {"optional": True}}, "survey": None}
        parsed = HumanizeSchema.model_validate(data)
        assert "q1" in parsed.questions
        assert parsed.questions["q1"].optional is True
        assert parsed.survey is None

    def test_parse_empty_questions(self):
        """HumanizeSchema accepts empty questions."""
        data = {"questions": {}}
        parsed = HumanizeSchema.model_validate(data)
        assert parsed.questions == {}

    def test_extra_fields_forbidden_top_level(self):
        """HumanizeSchema forbids extra top-level fields."""
        from pydantic import ValidationError

        data = {"questions": {}, "survey": None, "extra_key": True}
        with pytest.raises(ValidationError):
            HumanizeSchema.model_validate(data)

    def test_extra_fields_forbidden_question_entry(self):
        """Question schema models forbid extra fields."""
        from edsl.coop.coop_humanize_schema import FreeTextHumanizeSchema
        from pydantic import ValidationError

        with pytest.raises(ValidationError):
            FreeTextHumanizeSchema.model_validate({"optional": True, "extra": 1})

    def test_extra_fields_forbidden_survey_entry(self):
        """SurveyHumanizeSchema forbids extra fields."""
        from edsl.coop.coop_humanize_schema import SurveyHumanizeSchema
        from pydantic import ValidationError

        with pytest.raises(ValidationError):
            SurveyHumanizeSchema.model_validate({"custom_css": None, "extra": "x"})


class TestStepsProgress:
    """Test the stepped progress indicator's boundaries."""

    def test_named_boundaries_pass(self):
        """Steps naming distinct items, with the last running to the end, parse."""
        from edsl.coop.coop_humanize_schema import StepsProgress

        parsed = StepsProgress.model_validate(
            {
                "steps": [
                    {"label": "Background", "complete_after": "q1"},
                    {"label": "Wrap-up"},
                ]
            }
        )
        assert parsed.steps[0].complete_after == "q1"
        assert parsed.steps[1].complete_after is None

    def test_boundary_is_stripped(self):
        """Surrounding whitespace is trimmed so the name matches the survey item."""
        from edsl.coop.coop_humanize_schema import StepsProgress

        parsed = StepsProgress.model_validate(
            {"steps": [{"complete_after": "  q1  "}, {}]}
        )
        assert parsed.steps[0].complete_after == "q1"

    @pytest.mark.parametrize("boundary", ["", "   "])
    def test_blank_boundary_raises(self, boundary):
        """A blank complete_after is rejected rather than taken as a boundary."""
        from edsl.coop.coop_humanize_schema import StepsProgress
        from pydantic import ValidationError

        with pytest.raises(ValidationError):
            StepsProgress.model_validate({"steps": [{"complete_after": boundary}, {}]})

    def test_blank_boundary_is_not_an_omission(self):
        """A blank name on a non-final step raises on its own, not as a repeat."""
        from edsl.coop.coop_humanize_schema import StepsProgress
        from pydantic import ValidationError

        with pytest.raises(ValidationError):
            StepsProgress.model_validate(
                {"steps": [{"complete_after": ""}, {"complete_after": ""}, {}]}
            )

    def test_earlier_step_must_name_a_boundary(self):
        """Only the final step may omit complete_after."""
        from edsl.coop.coop_humanize_schema import StepsProgress
        from pydantic import ValidationError

        with pytest.raises(ValidationError):
            StepsProgress.model_validate({"steps": [{}, {"complete_after": "q2"}]})

    def test_repeated_boundary_raises(self):
        """Two steps may not end after the same survey item."""
        from edsl.coop.coop_humanize_schema import StepsProgress
        from pydantic import ValidationError

        with pytest.raises(ValidationError):
            StepsProgress.model_validate(
                {"steps": [{"complete_after": "q1"}, {"complete_after": "q1"}, {}]}
            )


class TestValidateGroupPresentation:
    """Checks that only apply under ``presentation: "group"``.

    Each guards a failure that is silent at render time: a question that is never
    served, an instruction nobody reads, or a page that cannot be submitted. They
    exist so the author hears about it here, with the survey still unpublished,
    rather than a respondent meeting it later.
    """

    GROUP = {"survey": {"presentation": "group"}}

    @staticmethod
    def _survey(names):
        return Survey(
            [QuestionFreeText(question_name=n, question_text=n) for n in names]
        )

    def test_well_formed_groups_pass(self):
        survey = self._survey(["a", "b", "c", "d"])
        survey.question_groups = {"g0": (0, 1), "g1": (2, 3)}
        validate_humanize_schema(survey, self.GROUP)

    def test_group_presentation_without_groups_raises(self):
        """The one case with no legitimate reading: nothing to page by."""
        survey = self._survey(["a", "b"])
        with pytest.raises(HumanizeSchemaValidationError, match="no question groups"):
            validate_humanize_schema(survey, self.GROUP)

    def test_groups_are_ignored_when_presentation_is_not_group(self):
        """Malformed groups are inert unless the schema asks to page by them."""
        survey = self._survey(["a", "b", "c"])
        survey.question_groups = {"g0": (0, 0)}  # b and c in no group
        validate_humanize_schema(survey, {"questions": {}})

    def test_uncovered_question_raises(self):
        """A question in no group is never served and is recorded as skipped."""
        survey = self._survey(["a", "b", "c", "d"])
        survey.question_groups = {"g0": (0, 0), "g1": (3, 3)}
        with pytest.raises(HumanizeSchemaValidationError, match="'b', 'c'"):
            validate_humanize_schema(survey, self.GROUP)

    def test_overlapping_groups_raise(self):
        """Which page a shared question lands on would be settled by ordering."""
        survey = self._survey(["a", "b", "c"])
        survey.question_groups = {"g0": (0, 1), "g1": (1, 2)}
        with pytest.raises(HumanizeSchemaValidationError, match="more than one"):
            validate_humanize_schema(survey, self.GROUP)

    def test_interview_sharing_a_page_raises(self):
        """An interview fills the screen and ends itself; Next cannot submit it."""
        survey = Survey(
            [
                QuestionFreeText(question_name="a", question_text="a"),
                QuestionInterview(
                    question_name="iv", question_text="t", interview_guide="g"
                ),
            ]
        )
        survey.question_groups = {"g0": (0, 1)}
        with pytest.raises(HumanizeSchemaValidationError, match="page of its own"):
            validate_humanize_schema(survey, self.GROUP)

    def test_interview_alone_in_its_group_passes(self):
        survey = Survey(
            [
                QuestionFreeText(question_name="a", question_text="a"),
                QuestionInterview(
                    question_name="iv", question_text="t", interview_guide="g"
                ),
            ]
        )
        survey.question_groups = {"g0": (0, 0), "g1": (1, 1)}
        validate_humanize_schema(survey, self.GROUP)

    def test_trailing_instruction_raises(self):
        """An instruction past the last group has no page to appear on."""
        survey = Survey(
            [
                QuestionFreeText(question_name="a", question_text="a"),
                Instruction(name="outro", text="Thanks!"),
            ]
        )
        survey.question_groups = {"g0": (0, 0)}
        with pytest.raises(HumanizeSchemaValidationError, match="after the last"):
            validate_humanize_schema(survey, self.GROUP)

    def test_group_range_may_extend_to_catch_a_trailing_instruction(self):
        """Instructions attach by pseudo-index, so a range past the last question
        legitimately pulls a trailing one onto the final page."""
        survey = Survey(
            [
                QuestionFreeText(question_name="a", question_text="a"),
                Instruction(name="outro", text="Thanks!"),
            ]
        )
        survey.question_groups = {"g0": (0, 1)}
        validate_humanize_schema(survey, self.GROUP)

    def test_leading_and_mid_survey_instructions_pass(self):
        survey = Survey(
            [
                Instruction(name="intro", text="Welcome"),
                QuestionFreeText(question_name="a", question_text="a"),
                Instruction(name="mid", text="Part two"),
                QuestionFreeText(question_name="b", question_text="b"),
            ]
        )
        survey.question_groups = {"g0": (0, 0), "g1": (1, 1)}
        validate_humanize_schema(survey, self.GROUP)

    @pytest.mark.parametrize("background_type", ["compute", "detect_ai", "random"])
    def test_instruction_on_a_background_only_group_raises(self, background_type):
        """That group is run and passed over, taking the instruction with it."""
        from edsl.questions import QuestionCompute, QuestionDetectAI, QuestionRandom

        background = {
            "random": QuestionRandom(question_name="c0"),
            "compute": QuestionCompute(question_name="c0", question_text="{{ 1 + 1 }}"),
            "detect_ai": QuestionDetectAI(
                question_name="c0", question_text="{{ a.answer }}"
            ),
        }[background_type]
        survey = Survey(
            [
                QuestionFreeText(question_name="a", question_text="a"),
                Instruction(name="mid", text="Part two"),
                background,
                QuestionFreeText(question_name="b", question_text="b"),
            ]
        )
        survey.question_groups = {"g0": (0, 0), "g1": (1, 1), "g2": (2, 2)}
        with pytest.raises(HumanizeSchemaValidationError, match="never be read"):
            validate_humanize_schema(survey, self.GROUP)


class TestSurveyBranding:
    """The logo a survey draws in its banner, under survey.branding.

    Only the shape is checked here. Whether the asset exists and this author may
    use it needs the server, which checks it when the schema is written.
    """

    ASSET_UUID = "3f8b1c2e-0000-4a0b-8c1d-2e3f4a5b6c7d"

    def survey(self):
        return Survey(
            [QuestionFreeText(question_name="q1", question_text="How are you?")]
        )

    def schema(self, **logo):
        return {
            "questions": {},
            "survey": {
                "branding": {
                    "logo": {
                        "source": {"type": "asset", "asset_uuid": self.ASSET_UUID},
                        "alt": "Lab name",
                        **logo,
                    }
                }
            },
        }

    def test_a_logo_passes(self):
        validate_humanize_schema(self.survey(), self.schema())

    def test_each_position_passes(self):
        for position in ("left", "center", "right"):
            validate_humanize_schema(self.survey(), self.schema(position=position))

    def test_position_defaults_to_left(self):
        """Omitting position is not an error; the frontend default applies."""
        validated = HumanizeSchema.model_validate(self.schema())
        assert validated.survey.branding.logo.position == "left"

    def test_a_decorative_logo_passes(self):
        """An empty alt is how a logo is marked decorative."""
        validate_humanize_schema(self.survey(), self.schema(alt=""))

    def test_branding_without_a_logo_passes(self):
        schema = {"questions": {}, "survey": {"branding": {"logo": None}}}
        validate_humanize_schema(self.survey(), schema)

    def test_branding_is_optional(self):
        """Every schema written before branding existed stays valid."""
        validated = HumanizeSchema.model_validate({"questions": {}, "survey": {}})
        assert validated.survey.branding is None

    def test_a_logo_without_alt_raises(self):
        """alt is required, so leaving it out is a decision rather than an accident."""
        schema = self.schema()
        del schema["survey"]["branding"]["logo"]["alt"]
        with pytest.raises(HumanizeSchemaValidationError):
            validate_humanize_schema(self.survey(), schema)

    def test_a_logo_without_a_source_raises(self):
        schema = self.schema()
        del schema["survey"]["branding"]["logo"]["source"]
        with pytest.raises(HumanizeSchemaValidationError):
            validate_humanize_schema(self.survey(), schema)

    def test_an_unknown_source_type_raises(self):
        """An asset in the author's library is the only source today."""
        schema = self.schema()
        schema["survey"]["branding"]["logo"]["source"] = {
            "type": "url",
            "url": "https://example.com/logo.png",
        }
        with pytest.raises(HumanizeSchemaValidationError):
            validate_humanize_schema(self.survey(), schema)

    def test_a_malformed_asset_uuid_raises(self):
        """Caught here rather than by the server."""
        schema = self.schema()
        schema["survey"]["branding"]["logo"]["source"]["asset_uuid"] = "not-a-uuid"
        with pytest.raises(HumanizeSchemaValidationError):
            validate_humanize_schema(self.survey(), schema)

    def test_an_invalid_position_raises(self):
        with pytest.raises(HumanizeSchemaValidationError):
            validate_humanize_schema(self.survey(), self.schema(position="middle"))

    def test_an_extra_field_in_the_logo_raises(self):
        """Sizing is done in custom_css, not by a field the server would ignore."""
        with pytest.raises(HumanizeSchemaValidationError):
            validate_humanize_schema(self.survey(), self.schema(width=200))

    def test_alt_is_stripped(self):
        validated = HumanizeSchema.model_validate(self.schema(alt="  Lab name  "))
        assert validated.survey.branding.logo.alt == "Lab name"

    def test_an_overlong_alt_raises(self):
        with pytest.raises(HumanizeSchemaValidationError):
            validate_humanize_schema(self.survey(), self.schema(alt="x" * 201))


class TestQuestionJavaScript:
    """Author JavaScript under questions[name].javascript.hooks.

    Only the shape is checked here. Whether the account may ship it, and whether the
    script itself is allowed, is decided by the server when the schema is saved.
    """

    def survey(self):
        return Survey(
            [QuestionFreeText(question_name="q1", question_text="How are you?")]
        )

    def schema(self, hooks):
        return {"questions": {"q1": {"javascript": {"hooks": hooks}}}}

    def test_a_question_ready_hook_validates(self):
        validate_humanize_schema(
            self.survey(), self.schema({"question.ready": "ep.log('shown');"})
        )

    @pytest.mark.parametrize("javascript", [None, {}, {"hooks": {}}])
    def test_no_script_validates(self, javascript):
        validate_humanize_schema(
            self.survey(), {"questions": {"q1": {"javascript": javascript}}}
        )

    def test_an_unknown_event_raises(self):
        """Stored, it would never run, which looks to the author like a bug of theirs."""
        with pytest.raises(HumanizeSchemaValidationError, match="Unknown hook"):
            validate_humanize_schema(
                self.survey(), self.schema({"question.submit": "ep.log('x');"})
            )

    def test_an_extra_field_raises(self):
        with pytest.raises(HumanizeSchemaValidationError):
            validate_humanize_schema(
                self.survey(),
                {"questions": {"q1": {"javascript": {"hooks": {}, "src": "x.js"}}}},
            )

    def test_a_hook_at_the_size_limit_validates(self):
        from edsl.coop.coop_humanize_schema import MAX_HOOK_SOURCE_CHARS

        validate_humanize_schema(
            self.survey(), self.schema({"question.ready": "x" * MAX_HOOK_SOURCE_CHARS})
        )

    def test_a_hook_over_the_size_limit_raises(self):
        from edsl.coop.coop_humanize_schema import MAX_HOOK_SOURCE_CHARS

        with pytest.raises(HumanizeSchemaValidationError, match="the limit is"):
            validate_humanize_schema(
                self.survey(),
                self.schema({"question.ready": "x" * (MAX_HOOK_SOURCE_CHARS + 1)}),
            )

    def test_hooks_over_the_total_limit_raise(self, monkeypatch):
        """With one event the per-hook cap is reached first, so it is lifted here to
        reach the total."""
        from edsl.coop import coop_humanize_schema
        from edsl.coop.coop_humanize_schema import MAX_TOTAL_HOOK_CHARS

        monkeypatch.setattr(
            coop_humanize_schema, "MAX_HOOK_SOURCE_CHARS", MAX_TOTAL_HOOK_CHARS + 1
        )
        with pytest.raises(HumanizeSchemaValidationError, match="Hooks total"):
            validate_humanize_schema(
                self.survey(),
                self.schema({"question.ready": "x" * (MAX_TOTAL_HOOK_CHARS + 1)}),
            )

    @pytest.mark.parametrize(
        "question_type", ["compute", "detect_ai", "image_generation"]
    )
    def test_background_question_types_reject_javascript(self, question_type):
        """They never reach the page, so there is nothing for a hook to run on."""
        model = QUESTION_TYPE_TO_HUMANIZE_CLASS[question_type]
        with pytest.raises(ValidationError):
            model.model_validate({"javascript": {"hooks": {}}})

    def test_a_distribution_question_accepts_javascript(self):
        question = QuestionDistribution(
            question_name="forecast",
            question_text="Predict.",
            question_options=["a", "b"],
        )
        validate_humanize_schema(
            Survey([question]),
            {
                "questions": {
                    "forecast": {
                        "javascript": {"hooks": {"question.ready": "ep.log('shown');"}}
                    }
                }
            },
        )

    def test_a_survey_message_accepts_javascript(self):
        survey = Survey([SurveyMessage(question_name="intro", question_text="Hello")])
        validate_humanize_schema(
            survey,
            {
                "questions": {
                    "intro": {
                        "javascript": {"hooks": {"question.ready": "ep.log('read');"}}
                    }
                }
            },
        )


def test_native_question_defaults_for_preview_and_create():
    from unittest.mock import Mock
    from edsl import QuestionCheckBox, QuestionMatrix, QuestionRank, Survey
    from edsl.coop.coop import Coop
    from edsl.coop.exceptions import HumanizeSchemaValidationError

    c = Mock(spec=Coop)
    c.url = "https://example.org"
    c.push.return_value = {"uuid": "survey"}
    c._send_server_request.return_value.json.return_value = {"uuid": "preview"}
    survey = Survey(
        [
            QuestionCheckBox(
                "diet", "Which apply?", ["A", "None"], exclusive_options=["None"]
            ),
            QuestionMatrix(
                "m", "Rate the rows.", ["X", "Y"], ["Low", "High"], allow_partial=True
            ),
        ]
    )
    explicit = {"questions": {"m": {"optional": False}}}
    Coop.get_survey_preview_url(c, survey, explicit)
    assert c._send_server_request.call_args.kwargs["payload"]["humanize_schema"] == {
        "questions": {"diet": {"exclusive_options": ["None"]}, "m": {"optional": False}}
    }
    assert explicit == {"questions": {"m": {"optional": False}}}
    Coop.create_human_survey(c, survey)
    assert c._send_server_request.call_args.kwargs["payload"]["humanize_schema"][
        "questions"
    ]["m"] == {"optional": True}
    rank = Survey(
        [
            QuestionRank(
                "r", "Rank both.", ["X", "Y"], choice_fields={"X": {"type": "text"}}
            )
        ]
    )
    for call in (Coop.create_human_survey, Coop.get_survey_preview_url):
        c.reset_mock()
        with pytest.raises(HumanizeSchemaValidationError, match="rank values"):
            call(c, rank)
        c.push.assert_not_called()
        c._send_server_request.assert_not_called()


def test_option_sampling_is_allowed_for_humanize():
    from edsl import QuestionMultipleChoice
    from edsl.coop.coop_humanize_schema import with_native_question_defaults

    survey = Survey(
        [
            QuestionMultipleChoice(
                "pick", "Which one?", ["A", "B", "C", "D"], option_sample_size=2
            )
        ]
    )

    assert with_native_question_defaults(survey, None) is None


def test_an_attention_check_cannot_sit_on_a_sampled_question():
    attention_check = {"custom_validation": {"select_exact_answer": "B"}}
    sampled = QuestionMultipleChoice(
        "pick", "Which one?", ["A", "B", "C", "D"], option_sample_size=2
    )
    with pytest.raises(HumanizeSchemaValidationError, match="may leave out"):
        validate_humanize_schema(
            Survey([sampled]), {"questions": {"pick": attention_check}}
        )

    # Either one alone is fine.
    validate_humanize_schema(Survey([sampled]), {"questions": {"pick": {}}})
    whole = QuestionMultipleChoice("pick", "Which one?", ["A", "B", "C", "D"])
    validate_humanize_schema(Survey([whole]), {"questions": {"pick": attention_check}})


def test_describe_assistant_page_permissions_and_stale_override_names():
    from edsl import QuestionFreeText, QuestionInterview, Survey
    from edsl.instructions import Instruction
    from edsl.coop.coop_humanize_schema import (
        describe_humanize_layout,
        validate_humanize_schema,
    )

    survey = Survey(
        [
            Instruction(name="directions", text="Read the sign."),
            QuestionFreeText(
                question_name="meaning", question_text="What does it mean?"
            ),
            QuestionFreeText(
                question_name="confidence", question_text="How sure are you?"
            ),
            QuestionInterview(
                question_name="followup",
                question_text="How was the trip?",
                interview_guide="Ask about the trip.",
            ),
            QuestionFreeText(question_name="comments", question_text="Anything else?"),
        ]
    )
    survey.add_question_group("meaning", "confidence", "check")
    survey.add_question_group("followup", "followup", "follow_up")
    survey.add_question_group("comments", "comments", "end")
    overrides = {
        "directions": {"chat": False},
        "confidence": {"context": False},
        "confidence_old": {"context": False, "instructions": "private rubric"},
        "comments": {"fillable": False},
    }
    settings = {
        "enabled": True,
        "presentation": {"type": "sidebar"},
        "question_overrides": overrides,
    }
    schema = {"survey": {"presentation": "group", "assistant": settings}}
    warnings = []
    validate_humanize_schema(survey, schema, warnings=warnings)
    assert len(warnings) == 1
    assert "confidence_old" in warnings[0] and "'confidence'" in warnings[0]
    assert "private rubric" not in warnings[0]
    layout = describe_humanize_layout(survey, schema)
    assert "private rubric" not in str(layout)
    first, interview, last = [p["assistant"] for p in layout["pages"]]
    assert first == {
        "chat": False,
        "context": False,
        "chat_disabled_by": ["directions"],
        "context_excluded_by": ["confidence"],
        "interview_questions": [],
    }
    assert interview["chat"] is False and interview["context"] is True
    assert interview["interview_questions"] == ["followup"]
    assert last["chat"] is True and last["context"] is True
    schema["survey"]["presentation"] = "question"
    records = [
        p["assistant"] for p in describe_humanize_layout(survey, schema)["pages"]
    ]
    assert [(p["chat"], p["context"]) for p in records] == [
        (False, True),
        (True, True),
        (True, False),
        (False, True),
        (True, True),
    ]
    settings["enabled"] = False
    assert all(
        "assistant" not in p for p in describe_humanize_layout(survey, schema)["pages"]
    )


def test_request_response_requires_optional():
    survey = Survey(
        [QuestionNumerical(question_name="amount", question_text="How much?")]
    )

    def validate(settings):
        validate_humanize_schema(survey, {"questions": {"amount": settings}})

    validate({"optional": True, "request_response": True})
    for settings in (
        {"request_response": True},
        {"optional": False, "request_response": True},
    ):
        with pytest.raises(HumanizeSchemaValidationError):
            validate(settings)


def test_request_response_is_on_every_type_with_optional():
    models = set(QUESTION_TYPE_TO_HUMANIZE_CLASS.values())
    with_optional = {m for m in models if "optional" in m.model_fields}
    assert with_optional
    assert with_optional == {m for m in models if "request_response" in m.model_fields}


def test_cli_required_removes_request_response(tmp_path):
    import json

    from click.testing import CliRunner

    from edsl.__main__ import app

    survey = Survey(
        [QuestionNumerical(question_name="amount", question_text="How much?")]
    )
    survey_path, base, out = (
        tmp_path / name for name in ("survey.json", "base.json", "out.json")
    )
    survey_path.write_text(json.dumps(survey.to_dict()))
    base.write_text(
        json.dumps(
            {"questions": {"amount": {"optional": True, "request_response": True}}}
        )
    )
    result = CliRunner().invoke(
        app,
        ["humanize", "schema", "create", "--survey", str(survey_path)]
        + ["--base-schema", str(base), "--required", "amount", "--output", str(out)],
    )
    assert result.exit_code == 0, result.output
    assert json.loads(out.read_text())["questions"]["amount"] == {"optional": False}


@pytest.mark.parametrize(
    "patch, args, sent",
    [
        # The stored request_response has to be turned off, not left out
        ({}, ["--required", "amount"], {"optional": False, "request_response": False}),
        ({"optional": False}, [], {"optional": False, "request_response": False}),
        # The stored question may already be optional
        ({"request_response": True}, [], {"request_response": True}),
        # Invalid whatever is stored
        ({"optional": False, "request_response": True}, [], None),
    ],
)
def test_cli_set_patches_request_response(tmp_path, monkeypatch, patch, args, sent):
    import json

    import edsl.coop
    from click.testing import CliRunner

    from edsl.__main__ import app

    patches = []

    class FakeCoop:
        def patch_human_survey_humanize_schema(self, human_survey_uuid, partial):
            patches.append(partial)
            return {"humanize_schema": partial}

    monkeypatch.setattr(edsl.coop, "Coop", FakeCoop)
    survey = Survey(
        [QuestionNumerical(question_name="amount", question_text="How much?")]
    )
    survey_path, schema_path = tmp_path / "survey.json", tmp_path / "patch.json"
    survey_path.write_text(json.dumps(survey.to_dict()))
    schema_path.write_text(json.dumps({"questions": {"amount": patch}}))
    result = CliRunner().invoke(
        app,
        ["humanize", "schema", "set", "survey-uuid", "--survey", str(survey_path)]
        + ["--schema", str(schema_path), *args],
    )
    if sent is None:
        assert result.exit_code != 0
        assert patches == []
    else:
        assert result.exit_code == 0, result.output
        assert patches == [{"questions": {"amount": sent}}]
