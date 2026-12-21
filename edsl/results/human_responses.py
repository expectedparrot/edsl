"""Build Results from stored human survey responses.

A humanize survey collects answers from people, so there is nothing to run: each stored
response becomes one Result directly, with every value taken from what was recorded.
Running the survey with a stand-in agent instead would re-evaluate survey logic, use the
survey definition's options rather than the ones the respondent saw, and drop the
per-question timing.

HumanResponseRow is the row format Expected Parrot sends for each response, and
HumanResponseEntry one question's entry within it. Unknown keys are ignored, so a newer
server's extra fields never break an older client.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Iterable, Mapping, Optional, Union, cast

from pydantic import BaseModel, JsonValue, TypeAdapter

from .exceptions import ResultsError
from .exposure_order import presentation_order

if TYPE_CHECKING:
    from ..language_models import LanguageModel
    from ..scenarios import Scenario
    from ..surveys import Survey
    from .result import AnswerValue
    from .results import Results

# Per-question entry fields written to the raw_model_response.{q}_{field} columns.
RAW_MODEL_RESPONSE_FIELDS = ("started_at", "answered_at", "question_presented")

MISSING_UUID_MESSAGE = "One of your responses is missing a unique identifier."


class HumanResponseEntry(BaseModel):
    """What was recorded for one question of a response."""

    answer: JsonValue = None
    comment: Optional[str] = None
    # ISO-8601 UTC: when the respondent reached the question, and when they answered it.
    started_at: Optional[str] = None
    answered_at: Optional[str] = None
    # False when survey logic skipped the question.
    question_presented: Optional[bool] = None
    # The options as the respondent saw them, after piping and any reordering. Any JSON
    # value: question types allow strings, ints, floats and, for multiple choice and
    # dropdown, lists.
    question_options: Optional[list[JsonValue]] = None
    drawing_definition: Optional[dict[str, JsonValue]] = None
    # References to the stored call audio, one per track. Interview questions only.
    voice_recordings: Optional[list[JsonValue]] = None
    # The voice the interviewer spoke with, such as "marin". Voice interviews only.
    voice_option: Optional[str] = None


ENTRIES = TypeAdapter(dict[str, HumanResponseEntry])
JSON_OBJECT = TypeAdapter(dict[str, JsonValue])


class HumanResponseRow(BaseModel):
    """One stored response, as Expected Parrot sends it.

    The fields are JSON strings, which is the format older clients and servers expect;
    entries(), agent_traits() and scenario() parse them.
    """

    response_uuid: str
    fieldwork_question_attributes: Optional[dict[str, dict[str, JsonValue]]] = None
    # JSON of {question_name: HumanResponseEntry}. Entries for instructions may appear;
    # only the survey's questions are read.
    response_json_string: Optional[str] = None
    # JSON of the respondent's agent traits, used as is.
    agent_traits_json_string: Optional[str] = None
    # JSON of the scenario the respondent saw.
    scenario_json_string: Optional[str] = None
    # JSON of what the response's randomization drew, under the keys of the Result's
    # randomization record (such as scale_directions). Merged into the record built
    # from the entries, its keys winning.
    randomization_json_string: Optional[str] = None

    @classmethod
    def coerce(cls, row: Union["HumanResponseRow", Mapping[str, object]]) -> "HumanResponseRow":
        """Return row as a HumanResponseRow, validating it if it is a plain mapping."""
        if isinstance(row, HumanResponseRow):
            return row
        if row.get("response_uuid") is None:
            raise ResultsError(MISSING_UUID_MESSAGE)
        return cls.model_validate(row)

    def entries(self) -> dict[str, HumanResponseEntry]:
        return ENTRIES.validate_json(self.response_json_string or "{}")

    def agent_traits(self) -> dict[str, JsonValue]:
        return JSON_OBJECT.validate_json(self.agent_traits_json_string or "{}")

    def scenario(self) -> Optional[dict[str, JsonValue]]:
        if self.scenario_json_string is None:
            return None
        return JSON_OBJECT.validate_json(self.scenario_json_string)

    def randomization(self) -> dict[str, JsonValue]:
        return JSON_OBJECT.validate_json(self.randomization_json_string or "{}")


class HumanResponsesBuilder:
    """Turns stored human survey responses into a Results object."""

    @staticmethod
    def build(
        survey: "Survey",
        responses: Iterable[Union[HumanResponseRow, Mapping[str, object]]],
        decode_files: bool = True,
    ) -> "Results":
        """Return a Results with one Result per response, in the order given.

        responses are HumanResponseRow objects or plain dicts in the same shape, such
        as rows straight from the API; plain dicts are validated first.

        Each field interview uses its frozen questions. Other rows use the survey's
        current questions. Entries for instructions are ignored. A question with no entry reads as None throughout.

        decode_files turns stored files back into objects: file upload answers and
        scenario files into FileStore (and scenario dimensions into Dimension). Pass
        False to keep answers and scenario values as the stored, JSON-ready dicts.
        """
        from ..agents import Agent
        from ..language_models import Model
        from ..runner.models import _decode_answer_value
        from .result import Result
        from .results import Results

        # Survey.question_to_attributes is loosely typed in EDSL: question attributes
        # of any kind, keyed by attribute name.
        live_attributes: dict[str, dict[str, Any]] = survey.question_to_attributes()
        # A human answer has no model; every Result records one, so use the test model,
        # as Results built by running the survey always have. Model() is a factory that
        # returns a LanguageModel.
        model = cast("LanguageModel", Model("test"))
        no_entry = HumanResponseEntry()

        data: list[Result] = []
        for row in map(HumanResponseRow.coerce, responses):
            question_attributes = row.fieldwork_question_attributes
            offline = question_attributes is not None
            if question_attributes is None:
                question_attributes = live_attributes
            question_names = list(question_attributes)
            entries = row.entries()
            scenario = row.scenario()
            traits = row.agent_traits()
            wording = (scenario or {}).get("paper_question_texts")
            if traits.get("collection_interface") != "paper" or not isinstance(wording, dict):
                wording = {}

            answers: dict[str, "AnswerValue"] = {}
            comments: dict[str, Optional[str]] = {}
            raw_model_response: dict[str, JsonValue] = {}
            attributes: dict[str, dict[str, Any]] = {}
            presented_options: dict[str, list[JsonValue]] = {}
            exposure_events: dict[str, dict[str, Any]] = {}
            for qn in question_names:
                entry = entries.get(qn, no_entry)
                answers[qn] = (
                    _decode_answer_value(entry.answer) if decode_files else entry.answer
                )
                comments[f"{qn}_comment"] = entry.comment
                for field in RAW_MODEL_RESPONSE_FIELDS:
                    raw_model_response[f"{qn}_{field}"] = getattr(entry, field)
                # Only interviews can carry recordings or a voice, so other questions
                # get no columns.
                if question_attributes[qn].get("question_type") == "interview":
                    raw_model_response[f"{qn}_voice_recordings"] = (
                        entry.voice_recordings
                    )
                    raw_model_response[f"{qn}_voice_option"] = entry.voice_option
                attributes[qn] = {
                    **question_attributes[qn],
                    "question_options": None if entry.question_presented is False else entry.question_options,
                }
                # One shared paper bank can have different printed wording per packet.
                if isinstance(wording.get(qn), str) and entry.question_presented is True:
                    attributes[qn]["question_text"] = wording[qn]
                # The drawing as served, recorded by the collector: geometry can be
                # piped, so the survey's own attributes may still hold templates.
                # Recorded as given, answered or not; collection checked the answer.
                definition = entry.drawing_definition
                if attributes[qn]["question_type"] == "drawing" and definition is not None:
                    if definition.get("question_type") != "drawing" or definition.get("question_name") != qn:
                        raise ResultsError(f"Invalid drawing definition for {qn!r}")
                    attributes[qn]["drawing_definition"] = definition
                if entry.question_presented is True and entry.question_options is not None:
                    presented_options[qn] = entry.question_options
                exposure_events[qn] = {
                    "presented": entry.question_presented,
                    "answered": entry.question_presented if offline else entry.answered_at is not None,
                    "started_at": entry.started_at,
                    "answered_at": entry.answered_at,
                }

            if offline:
                start_groups = [[qn] for qn in question_names if exposure_events[qn]["presented"]]
            else:
                start_groups = presentation_order(exposure_events, question_names)["start_time_groups"]

            data.append(
                Result(
                    # An empty instruction: the default one describes an AI playing a
                    # human, which would be wrong on a real person's response.
                    agent=Agent(
                        name=row.response_uuid,
                        instruction="",
                        traits=traits,
                    ),
                    scenario=HumanResponsesBuilder._scenario(scenario, decode_files),
                    model=model,
                    iteration=0,
                    answer=answers,
                    raw_model_response=raw_model_response,
                    survey=survey,
                    question_to_attributes=attributes,
                    comments_dict=comments,
                    # The row's own record wins over what is derived here: it is what
                    # was actually drawn.
                    randomization={
                        "schema_version": 1,
                        "design_version": 1,
                        "assignment_id": row.response_uuid,
                        "assignment_unit": "human_response",
                        "presented_options": presented_options,
                        "exposure_order": [name for group in start_groups for name in group],
                        "exposure_order_basis": "offline_question_order" if offline else "question_start_time",
                        "exposure_order_ties": [group for group in start_groups if len(group) > 1],
                        "exposure_events": exposure_events,
                        "not_presented_questions": [
                            qn
                            for qn, event in exposure_events.items()
                            if event["presented"] is False
                        ],
                        **row.randomization(),
                    },
                    # No indices: Results would write its own position into
                    # agent.agent_index over the respondent's agent_index trait.
                    indices=None,
                )
            )

        return Results(survey=survey, data=data)

    @staticmethod
    def _scenario(
        scenario: Optional[dict[str, Any]], decode_files: bool
    ) -> "Scenario":
        """The row's scenario, with stored files decoded only when asked."""
        from ..scenarios import Scenario

        if scenario is None:
            return Scenario({})
        if decode_files:
            return Scenario.from_dict(scenario)
        # What from_dict strips, without turning file or dimension dicts into objects.
        return Scenario(
            {
                key: value
                for key, value in scenario.items()
                if key not in ("edsl_version", "edsl_class_name")
            }
        )
