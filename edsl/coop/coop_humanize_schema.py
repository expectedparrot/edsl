"""Pydantic models for humanize survey question schemas."""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import TYPE_CHECKING, Annotated, Any, Dict, Literal, Optional, Type, Union
from uuid import UUID

from edsl.coop.location_map import CountryNameCheck, LocationMap
from edsl.coop.response_quality import ResponseQualityField

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    StrictBool,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)

from edsl.surveys.in_page_conditions import ChoiceCondition, validate_in_page_conditions
from ..questions import (
    QuestionBase,
    QuestionCompute,
    QuestionDetectAI,
    QuestionImageGeneration,
    QuestionRandom,
)

from .exceptions import HumanizeSchemaValidationError
from .voice_interview_languages import (
    DEFAULT_VOICE_INTERVIEW_LANGUAGE,
    normalize_voice_interview_language,
)

if TYPE_CHECKING:
    from ..surveys import Survey
    from ..surveys.survey import QuestionType


from .browser_metadata import BrowserMetadataCapture, validate_capture_names


from .completion_messages import CompletionMessages
from .entry_quota import EntryQuota
from .start_date import StartDate
from .completion_redirects import CompletionRedirects, StaticHttpsUrl


class HumanizeSchemaBase(BaseModel):
    """Base for humanize schema models; forbids extra fields."""

    model_config = ConfigDict(extra="forbid")


class SurveyNavigationConfig(HumanizeSchemaBase):
    """Human respondent navigation controls for a survey."""

    back_button: StrictBool = False


class QuestionNavigationConfig(HumanizeSchemaBase):
    """Human respondent navigation controls for a question."""

    allow_back_past: StrictBool = True


class QuestionHumanizeSchemaBase(HumanizeSchemaBase):
    """Common controls supported by every humanized question type."""

    navigation: Optional[QuestionNavigationConfig] = None


class OptionalQuestionHumanizeSchema(QuestionHumanizeSchemaBase):
    """Base for question types that can be left unanswered."""

    optional: bool = False
    # Ask the respondent to confirm before leaving the question unanswered.
    request_response: bool = False

    @model_validator(mode="after")
    def check_request_response(self):
        if self.request_response and not self.optional:
            raise ValueError("request_response requires optional to be true.")
        return self


class CalloutSubmittingIndicator(HumanizeSchemaBase):
    """Submitting indicator rendered as a callout box while the next (thinking)
    question runs after the respondent clicks Next.

    ``title`` is optional; when None the frontend supplies a sensible default
    label per ``type`` (so the default can evolve without a data migration).
    """

    type: Literal["callout"] = "callout"
    title: Annotated[
        Optional[str],
        StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
    ] = None


# Discriminated on ``type`` so other renderings (e.g. "spinner", "overlay",
# "progress") can join as sibling variants without reshaping stored configs.
# "callout" is the only variant today, and the discriminator default, so a config
# that only enables the indicator lands on callout.
SubmittingIndicator = Annotated[
    Union[CalloutSubmittingIndicator],
    Field(discriminator="type"),
]


class FixedDuration(HumanizeSchemaBase):
    """A literal number of seconds, the same for every respondent."""

    type: Literal["fixed"] = "fixed"
    # Required, with no default: a limit whose duration was never chosen is not a
    # limit. The floor is a duration no respondent could beat; past the ceiling a
    # per-question clock has stopped measuring anything.
    seconds: int = Field(ge=30, le=7200)


# How long the respondent has. Discriminated on ``type``, and the tag is required:
# pydantic rejects an untagged payload against a discriminated union even while it
# has a single member.
Duration = Annotated[
    Union[FixedDuration],
    Field(discriminator="type"),
]


class TimeLimit(HumanizeSchemaBase):
    """A wall-clock budget for answering one question.

    When it runs out the answer locks, and the respondent clicks Next to go on
    with whatever they had entered. Applies only while the question is alone on
    its page: under ``presentation: "group"`` the page is the group rather than
    the question, so every question's limit is ignored.
    """

    duration: Duration


class MCSubclassFormatSchema(HumanizeSchemaBase):
    """Display format for MC-style questions: radio list or dropdown."""

    type: Literal["radio", "dropdown"] = "radio"


class LinearScaleFormatSchema(HumanizeSchemaBase):
    """Display format for linear scales: radio list, dropdown or a row of stars."""

    type: Literal["radio", "dropdown", "stars"] = "radio"


class PercentBarLabel(HumanizeSchemaBase):
    """The share of the survey completed, e.g. "33%"."""

    type: Literal["percent"] = "percent"


# Discriminated on ``type`` so other label kinds (a "3 of 9" fraction, a static
# caption, a percentage with wording around it) can join as sibling variants
# without reshaping stored configs. "percent" is the only variant today, and the
# discriminator default, so a config that only asks for a label lands on percent.
BarLabel = Annotated[
    Union[PercentBarLabel],
    Field(discriminator="type"),
]


class BarProgress(HumanizeSchemaBase):
    """A filled bar with an optional label beneath it."""

    type: Literal["bar"] = "bar"
    # None keeps the bar and drops the label; the default is today's "33%".
    label: Optional[BarLabel] = Field(default_factory=PercentBarLabel)


class HiddenProgress(HumanizeSchemaBase):
    """No progress indicator anywhere in the survey.

    A variant rather than ``progress: None``, because None already means
    "unconfigured" — and unconfigured has to keep meaning ``bar``, or every
    survey stored before this field existed would silently lose the bar it
    renders today.
    """

    type: Literal["hidden"] = "hidden"


class ProgressStep(HumanizeSchemaBase):
    """One step of a stepped progress indicator.

    A step is a *boundary*, not a bucket: it covers every survey item from the
    end of the previous step through ``complete_after``, so questions can be
    added or removed inside a step without touching this config, and the items
    a respondent skips past inside a step don't move the marker.
    """

    # The word under the marker. None renders the marker alone.
    label: Annotated[
        Optional[str],
        StringConstraints(strip_whitespace=True, min_length=1, max_length=60),
    ] = None
    # The survey item (question or instruction) after which this step is
    # complete. None means the step runs to the end of the survey, which only
    # the final step can do. A blank name is rejected rather than read as None:
    # it would satisfy every check here as a named boundary and then match no
    # item at all, leaving the marker with nothing to advance on.
    complete_after: Annotated[
        Optional[str],
        StringConstraints(strip_whitespace=True, min_length=1),
    ] = None


class StepsProgress(HumanizeSchemaBase):
    """Markers joined by a connector, one per step, the current one highlighted."""

    type: Literal["steps"] = "steps"
    # Whether a marker carries its step number or is a bare dot.
    marker: Literal["number", "dot"] = "number"
    steps: Annotated[list[ProgressStep], Field(min_length=2)]

    @model_validator(mode="after")
    def _boundaries_well_formed(self) -> "StepsProgress":
        if any(step.complete_after is None for step in self.steps[:-1]):
            raise ValueError(
                "Only the final step may omit complete_after; every earlier step "
                "must name the survey item it ends after."
            )
        boundaries = [
            s.complete_after for s in self.steps if s.complete_after is not None
        ]
        if len(boundaries) != len(set(boundaries)):
            raise ValueError("complete_after must not repeat across steps.")
        return self


# Discriminated on ``type`` so a rendering with its own options (a chevron bar,
# say) joins as a sibling without reshaping stored configs.
SurveyProgress = Annotated[
    Union[BarProgress, HiddenProgress, StepsProgress],
    Field(discriminator="type"),
]


class AssetImageSource(HumanizeSchemaBase):
    """An image from the author's asset library, named by uuid.

    Only the shape is checked here. Whether the asset exists and this author may
    use it is decided when the schema is written: a uuid the caller cannot reach
    is rejected with "Asset <uuid> not found", and a uuid belonging to someone
    else's survey is copied into the caller's library and rewritten, with the
    response's ``asset_substitutions`` reporting the new uuid.

    Upload an image with ``Coop().upload_human_survey_asset`` to get a uuid.
    """

    type: Literal["asset"] = "asset"
    # Dumped as a string so a validated schema stays JSON-serializable. Typing it
    # as a UUID means a malformed uuid is caught here rather than by the server.
    asset_uuid: Annotated[UUID, PlainSerializer(str, return_type=str)]


# Discriminated on ``type`` so other sources (a per-scenario image for branding as
# a manipulation, an opted-in external URL) can join as siblings without
# reshaping stored configs. "asset" is the only variant today.
ImageSource = Annotated[
    Union[AssetImageSource],
    Field(discriminator="type"),
]


class SurveyLogo(HumanizeSchemaBase):
    """A logo in the survey's banner."""

    source: ImageSource
    # Required so leaving it out is a decision rather than an accident. An empty
    # string marks the image decorative (rendered with alt="").
    alt: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
    position: Literal["left", "center", "right"] = "left"
    # No size field: the frontend picks a default height, and authors who want
    # another size style `.edsl-logo` in custom_css.


class SurveyBranding(HumanizeSchemaBase):
    """The author's brand on the respondent page."""

    # None: no logo.
    logo: Optional[SurveyLogo] = None


# Caps on the assistant's private text, which the model reads on every turn.
MAX_ASSISTANT_SYSTEM_PROMPT_CHARS = 20_000
MAX_ASSISTANT_INSTRUCTIONS_CHARS = 4_000
# Caps on what the chat displays, so a long line can't take over the panel.
MAX_ASSISTANT_NAME_CHARS = 60
MAX_ASSISTANT_EMPTY_STATE_CHARS = 120

AssistantName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=MAX_ASSISTANT_NAME_CHARS
    ),
]
AssistantEmptyStateText = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=MAX_ASSISTANT_EMPTY_STATE_CHARS
    ),
]
AssistantSystemPrompt = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=MAX_ASSISTANT_SYSTEM_PROMPT_CHARS,
    ),
]
AssistantInstructions = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=MAX_ASSISTANT_INSTRUCTIONS_CHARS,
    ),
]


class AssistantEmptyState(HumanizeSchemaBase):
    """What the chat shows before the respondent writes. The assistant never speaks
    first."""

    # None: the built-in line for the assistant's role.
    heading: Optional[AssistantEmptyStateText] = None
    # None: the built-in placeholder.
    placeholder: Optional[AssistantEmptyStateText] = None


class SidebarPresentation(HumanizeSchemaBase):
    """The chat in a resizable panel beside the form."""

    type: Literal["sidebar"]
    empty_state: AssistantEmptyState = Field(default_factory=AssistantEmptyState)
    # The composer's placeholder once the chat has started. None: "Reply".
    reply_placeholder: Optional[AssistantEmptyStateText] = None


class ModalPresentation(HumanizeSchemaBase):
    """A button in the corner that opens the chat over the page."""

    type: Literal["modal"]
    empty_state: AssistantEmptyState = Field(default_factory=AssistantEmptyState)
    # The composer's placeholder once the chat has started. None: "Reply".
    reply_placeholder: Optional[AssistantEmptyStateText] = None


# How the chat appears, chosen by ``type``. A drawer on phones whatever the type.
AssistantPresentation = Annotated[
    Union[SidebarPresentation, ModalPresentation], Field(discriminator="type")
]


class AssistantQuestionOverride(HumanizeSchemaBase):
    """One question's exceptions to the survey's assistant settings.

    The switches default to on, so only ``false`` needs writing. ``chat`` and
    ``context`` apply to the whole page holding the question: when pages are
    groups, one question's ``false`` covers its group.
    """

    # False: the chat stays, but can't fill this question (a consent item, say).
    fillable: bool = True
    # False: no chat on the page holding this question.
    chat: bool = True
    # False: on later pages the assistant doesn't know about the page holding this
    # question: not its answers, nor what was said there.
    context: bool = True
    # Extra guidance for the assistant while the question is on screen. Never shown
    # to respondents.
    instructions: Optional[AssistantInstructions] = None


class AssistantModelConfig(HumanizeSchemaBase):
    """The model the assistant's replies come from. Only OpenAI's gpt-5.5 for now."""

    service: str = "openai"
    name: str = "gpt-5.5"


class SurveyAssistantSchema(HumanizeSchemaBase):
    """The survey assistant: a chat beside the form that helps the respondent answer.

    One block for the whole survey, since the conversation follows the respondent
    from page to page; exceptions per question go in ``question_overrides``.
    """

    # Off unless set, so a block saved ahead of time doesn't switch it on.
    enabled: bool = False
    # None: the default name.
    name: Optional[AssistantName] = None
    # "express_intent" helps the respondent say what they think and doesn't
    # recommend; "advise" may recommend answers.
    role: Literal["express_intent", "advise"] = "express_intent"
    # How the chat appears. Required: there is no default.
    presentation: AssistantPresentation
    # A persona and survey-wide instructions for the assistant. Never shown to
    # respondents.
    system_prompt: Optional[AssistantSystemPrompt] = None
    # False: the assistant can talk but never fills an answer.
    can_fill_answers: bool = True
    # A change applies from the assistant's next reply.
    model: AssistantModelConfig = Field(default_factory=AssistantModelConfig)
    # Keyed by question name. A survey message may appear too, setting only ``chat``.
    question_overrides: Dict[str, AssistantQuestionOverride] = {}


class TimingModel(HumanizeSchemaBase):
    model_config = ConfigDict(allow_inf_nan=False)


TimingMetric = Literal["first_click", "last_click", "page_submit", "click_count"]
PAGE_TIMING_METRICS = ("first_click", "last_click", "page_submit", "click_count")
TimingSeconds = Annotated[float, Field(ge=0, strict=True)]
TimingName = Annotated[str, Field(min_length=1)]
TimerKey = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$", max_length=80)]


class QuestionPage(TimingModel):
    question: TimingName


class GroupPage(TimingModel):
    group: TimingName


class TimerSource(TimingModel):
    qid: TimingName
    placement: TimingName | None = None
    loop_row: TimingName | None = None
    export_tag: str
    choice_ids: dict[TimingMetric, str] = Field(default_factory=dict)

    @property
    def import_id(self) -> str:
        """A Loop & Merge row identifies a distinct source measurement."""
        return f"{self.loop_row}_{self.qid}" if self.loop_row is not None else self.qid

    @model_validator(mode="after")
    def validate_loop_tag(self):
        if self.loop_row is not None and not self.export_tag.startswith(self.loop_row + "_"):
            raise ValueError("The timer export tag must start with its loop row.")
        return self


class ElapsedClock(TimingModel):
    direction: Literal["up"]


class CountdownClock(TimingModel):
    direction: Literal["down"]
    start_seconds: TimingSeconds


class PageTimer(TimingModel):
    key: TimerKey
    page: QuestionPage | GroupPage
    slot_question: TimingName | None = None
    when_served: TimingName | None = None
    when_none_served: list[TimingName] | None = Field(default=None, min_length=1)
    metrics: list[TimingMetric] = Field(
        default_factory=lambda: list(PAGE_TIMING_METRICS)
    )
    min_seconds: TimingSeconds = 0
    auto_advance_seconds: TimingSeconds | None = None
    end_if_submit_before_seconds: TimingSeconds | None = None
    show_timer: bool | ElapsedClock | CountdownClock = False
    source: TimerSource | None = None
    # Optional rule input in seconds, populated only on page submission.
    page_submit_field: TimerKey | None = None

    @model_validator(mode="after")
    def valid_controls(self):
        if self.when_none_served and (
            self.when_served or len(set(self.when_none_served)) != len(self.when_none_served)
        ):
            raise ValueError("Use one timer condition with distinct page members.")
        if (self.when_served or self.when_none_served) and (
            not isinstance(self.page, GroupPage) or self.slot_question or self.page_submit_field
        ):
            raise ValueError("A conditional timer requires a fixed group and no submit field.")
        if self.slot_question and (
            not isinstance(self.page, GroupPage) or self.page_submit_field
            or self.min_seconds or self.auto_advance_seconds
            or self.end_if_submit_before_seconds is not None or self.show_timer
        ):
            raise ValueError("A timer following a shuffled slot must be passive and grouped.")
        if len(set(self.metrics)) != len(self.metrics):
            raise ValueError("Each timing metric can be declared once.")
        if self.page_submit_field and "page_submit" not in self.metrics:
            raise ValueError("page_submit_field requires the page_submit metric.")
        if self.auto_advance_seconds == 0:
            self.auto_advance_seconds = None
        return self


def validate_page_bindings(timers: list[PageTimer]) -> None:
    """One visit may supply several distinct source records with compatible controls."""
    if len({t.key for t in timers}) != len(timers):
        raise ValueError("Page timer keys must be unique.")
    pages = defaultdict(list)
    for timer in timers:
        pages[tuple(timer.page.model_dump().items())].append(timer)
    for group in pages.values():
        if len(group) == 1:
            continue
        if len({t.source.qid for t in group if t.source}) != len(group):
            raise ValueError("Shared page bindings require unique source QIDs.")
        # Manual submission must satisfy every minimum, so the largest wins.
        for field in ("auto_advance_seconds", "end_if_submit_before_seconds"):
            if len({getattr(t, field) for t in group if getattr(t, field)}) > 1:
                raise ValueError(f"Conflicting page timer settings for {field}.")
        # A legacy True uses its own deadline, or an elapsed clock without one.
        clocks = set()
        for timer in group:
            clock = timer.show_timer
            if clock is True:
                clocks.add(timer.auto_advance_seconds)
            elif clock:
                clocks.add(getattr(clock, "start_seconds", None))
        if len(clocks) > 1:
            raise ValueError("Conflicting page timer displays.")


def timers_with_repeated_tags(timers: list[PageTimer]) -> set[str]:
    """Validate placements and find the timer keys that need a QID-qualified export."""
    by_source = defaultdict(list)
    for timer in timers:
        if timer.source:
            by_source[(timer.source.export_tag, timer.source.qid)].append(timer)
    tag_counts = Counter(tag for tag, _ in by_source)
    qualified_qids = set()
    qualified = set()
    for (tag, qid), placements in by_source.items():
        if len(placements) > 1:
            if len({t.source.loop_row for t in placements}) != 1:
                raise ValueError("Repeated placements must use the same loop row.")
            ids = {t.source.placement for t in placements}
            if None in ids or len(ids) != len(placements):
                raise ValueError("Repeated source QIDs require unique placement IDs.")
            first = placements[0]
            if any(
                set(t.metrics) != set(first.metrics) or t.source.choice_ids != first.source.choice_ids
                for t in placements[1:]
            ):
                raise ValueError("Repeated placements must use the same source metrics and choice IDs.")
        # A blank Qualtrics tag cannot identify a result column, even when
        # this is the only timer in the survey. Keep its original QID.
        if not tag.strip() or tag_counts[tag] > 1:
            import_id = placements[0].source.import_id
            if import_id in qualified_qids:
                raise ValueError("QIDs used for distinct repeated export tags must be unique.")
            qualified_qids.add(import_id)
            qualified.update(t.key for t in placements)
    return qualified
PaperCollectionMode = Literal["proctor", "self_upload", "either"]
PaperPageSize = Literal["letter", "a4", "4x6", "5x7", "half-letter", "a5"]


class PaperCardSettings(HumanizeSchemaBase):
    """How cards look: every page size except Letter and A4."""

    label: str = Field(default="Feedback", max_length=42)
    note: Optional[
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
    ] = None
    accent: str = Field(default="#006D70", pattern=r"^#[0-9A-Fa-f]{6}$")
    font: Literal["serif", "sans"] = "serif"
    # An image from the author's asset library, like the survey's logo. None: no logo.
    logo: Optional[ImageSource] = None


class PaperStyleSettings(HumanizeSchemaBase):
    """How the printed sheets look. It can't be changed for one print run."""

    # Prints a write-in line in the header of every page, such as "Student name".
    name_label: Optional[
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)]
    ] = None
    card: PaperCardSettings = Field(default_factory=PaperCardSettings)


class PaperPrintDefaults(HumanizeSchemaBase):
    """What a new print run starts with. Each can be changed when printing."""

    # Numbered packets, one per person. 0 prints one reusable sheet.
    packets: int = Field(default=0, ge=0, le=500, strict=True)
    page_size: PaperPageSize = "letter"
    collection_mode: PaperCollectionMode = "proctor"
    # A print run that leaves this out, or sends None, uses the survey's. "" prints none.
    collection_instructions: Optional[
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]
    ] = None
    transcribe_handwriting: bool = Field(default=False, strict=True)


class PaperSurveySettings(HumanizeSchemaBase):
    """The survey on paper. Printing a form is a separate, explicit action."""

    # Which questions are on paper, by question name.
    modes: dict[str, Literal["auto", "paper", "online"]] = Field(default_factory=dict)
    allow_online_first: bool = Field(default=False, strict=True)
    style: PaperStyleSettings = Field(default_factory=PaperStyleSettings)
    print_defaults: PaperPrintDefaults = Field(default_factory=PaperPrintDefaults)


class PaperNumberSettings(HumanizeSchemaBase):
    """Optional fixed-width, unsigned integer grid in place of a write-in."""
    digits: int = Field(ge=1, le=12, strict=True)


class PaperScaleSettings(HumanizeSchemaBase):
    layout: Literal["x", "bubbles"]


class PaperNumberLayoutSettings(HumanizeSchemaBase):
    layout: Literal["lines", "x", "bubbles"]


class PaperWritingSettings(HumanizeSchemaBase):
    writing_lines: int = Field(default=3, ge=1, le=20, strict=True)


class PaperFreeTextSettings(PaperWritingSettings):
    layout: Literal["lines", "grid", "boxes", "phone"] = "lines"


class PaperCharacterSettings(HumanizeSchemaBase):
    layout: Literal["boxes", "lines"] = "boxes"
    writing_lines: int = Field(default=2, ge=1, le=20, strict=True)


class PaperRankSettings(HumanizeSchemaBase):
    layout: Literal["bubbles", "boxes"] = "bubbles"


class PaperDistributionSettings(HumanizeSchemaBase):
    layout: Literal["lines", "histogram"] = "lines"


class SurveyHumanizeSchema(HumanizeSchemaBase):
    """Humanize options for the survey (e.g. custom styling)."""

    in_page_conditions: dict[str, ChoiceCondition] = Field(default_factory=dict)
    discard_on_exit: list[str] = Field(default_factory=list)
    completion_redirects: Optional[CompletionRedirects] = None
    completion_messages: Optional[CompletionMessages] = None
    show_response_summary: StrictBool = False
    response_summary_on_exit: list[str] = Field(default_factory=list)
    response_reviews: dict[str, StrictBool] = Field(default_factory=dict)
    entry_quota: Optional[EntryQuota] = None
    device_types_field: Optional[str] = Field(default=None, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    response_quality_fields: list[ResponseQualityField] = Field(default_factory=list)
    entry_selection_fields: list[
        Annotated[str, Field(pattern=r"^entry_[A-Za-z][A-Za-z0-9_]{0,95}$")]
    ] = Field(default_factory=list)
    start_date: Optional[StartDate] = None
    country_code_field: Optional[str] = Field(default=None, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    location_maps: list[LocationMap] = Field(default_factory=list)
    country_name_checks: list[CountryNameCheck] = Field(default_factory=list)
    # Whole seconds since the server created the attempt, including time away.
    elapsed_seconds_field: Optional[str] = Field(default=None, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")

    @model_validator(mode="after")
    def distinct_routing_fields(self):
        if self.country_code_field and self.country_code_field in (
            self.device_types_field, self.elapsed_seconds_field
        ):
            raise ValueError("Country routing needs its own scenario field")
        reserved = {self.device_types_field, self.country_code_field, self.elapsed_seconds_field}
        for area in (*self.location_maps, *self.country_name_checks):
            if area.field in reserved:
                raise ValueError("Each location map needs its own scenario field")
            reserved.add(area.field)
        if self.start_date:
            if self.start_date.field in reserved:
                raise ValueError("Start date needs its own scenario field")
            reserved.add(self.start_date.field)
        for key in self.entry_selection_fields:
            if key in reserved:
                raise ValueError("Each entry selection needs its own scenario field")
            reserved.add(key)
        for key in self.response_quality_fields:
            if key in reserved:
                raise ValueError("Each response-quality input needs its own scenario field")
            reserved.add(key)
        for capture in self.browser_metadata:
            if capture.user_agent_field:
                if capture.user_agent_field in reserved:
                    raise ValueError("Each browser capture needs its own routing field.")
                reserved.add(capture.user_agent_field)
        for timer in self.page_timers:
            name = timer.page_submit_field
            if name:
                if name in reserved:
                    raise ValueError("Each page timer needs its own routing field.")
                reserved.add(name)
        return self

    browser_metadata: list[BrowserMetadataCapture] = Field(default_factory=list)

    @field_validator("browser_metadata")
    @classmethod
    def distinct_browser_captures(cls, captures):
        return validate_capture_names(captures)
    # Always there: a survey without paper settings prints with the defaults.
    paper: PaperSurveySettings = Field(default_factory=PaperSurveySettings)

    custom_css: Optional[str] = None
    # Require an Expected Parrot account for browser respondents.
    login_required: bool = False

    # Anonymous public browser links cannot also require attribution to an account.
    anonymous_link_only: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def check_anonymous_link(self):
        if self.anonymous_link_only and self.login_required:
            raise ValueError("Anonymous links cannot require sign-in.")
        return self

    presentation: Literal["question", "group"] = "question"
    page_timers: list[PageTimer] = Field(default_factory=list)
    navigation: Optional[SurveyNavigationConfig] = None
    # How the respondent is shown their position in the survey. Defaults to the
    # bar that shipped before this field existed, so stored configs render
    # identically.
    progress: SurveyProgress = Field(default_factory=BarProgress)
    # None: no banner, which is how every survey stored before this field existed
    # renders. Assets it names are checked when the schema is written.
    branding: Optional[SurveyBranding] = None
    # None: no assistant.
    assistant: Optional[SurveyAssistantSchema] = None

    @field_validator("page_timers")
    @classmethod
    def distinct_timers(cls, timers: list[PageTimer]) -> list[PageTimer]:
        validate_page_bindings(timers)
        timers_with_repeated_tags(timers)
        return timers


class CommentConfig(HumanizeSchemaBase):
    """Configuration for the optional comment field on a question."""

    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class AllSelector(HumanizeSchemaBase):
    """Every member of a list.

    The catch-all, and the only selector that reaches a list piped from a prior
    answer without the author knowing what arrives there.
    """

    type: Literal["all"] = "all"


# Which members of a list something applies to. Discriminated on ``type`` so
# predicates over the members — an exact text, a prefix, a position — join as
# siblings without reshaping stored configs. "all" is the only variant today, and
# the discriminator default.
#
# Deliberately separate from ``OptionTarget`` below, and split by *arity* rather
# than by axis: a selector picks a set (a predicate matching three rows fills
# three cells), a target picks exactly one (a cell holds one answer, so a target
# matching two options would be undefined). A matrix's rows take selectors and its
# column takes a target; a checkbox's options would take selectors, for the same
# reason its answer is a set.
Selector = Annotated[
    Union[AllSelector],
    Field(discriminator="type"),
]


class TextOptionTarget(HumanizeSchemaBase):
    """An option named by its exact text, matched against the list as served.

    Compared stringified, because an option list may be numbers carrying
    ``option_labels`` — the same comparison the grid itself makes when deciding
    which radio is checked. Not stripped, because the text has to match an entry
    of ``question_options`` and those are never stripped either.
    """

    type: Literal["text"] = "text"
    value: Annotated[str, StringConstraints(min_length=1)]


# Which single option something names. Discriminated on ``type`` so a target that
# names an option by position, by a scale's midpoint, or by a template resolved
# from a prior answer can join as a sibling without reshaping stored configs.
# "text" is the only variant today, and the discriminator default.
OptionTarget = Annotated[
    Union[TextOptionTarget],
    Field(discriminator="type"),
]


# A hook body is a whole script, so the cap is generous. It is here to stop a runaway
# paste from bloating every page load, not to express a style.
MAX_HOOK_SOURCE_CHARS = 64_000
MAX_TOTAL_HOOK_CHARS = 256_000

# The lifecycle events the respond page knows how to fire. An event it cannot fire is
# rejected here rather than stored and ignored: to an author, a hook that never runs
# and a hook with a bug in it look exactly alike, and only one of those is theirs to
# fix. A name joins this set in the same change that teaches the runtime to fire it.
QUESTION_HOOK_EVENTS = frozenset({"question.ready"})


class QuestionJavaScript(HumanizeSchemaBase):
    """Author-supplied JavaScript for one question, keyed by the event that runs it.

    Deliberately not validated or sanitized, unlike ``custom_css``. CSS is a small
    closed grammar, so a validator can genuinely enumerate what is unsafe; JavaScript
    cannot be filtered that way, and a check that looked like it worked would be worse
    than none, because it would be trusted. What contains it is the access check the
    server makes when the schema is pushed, and the origin the survey is served from
    later.

    Declared on each question schema that a respondent actually sees, rather than on a
    shared base. A base would reach the compute and image-generation schemas too, and
    those questions are run by the navigator and dropped from the page, so there is no
    rendered question for a hook to attach to and no honest way to run one.
    """

    hooks: dict[str, str] = Field(default_factory=dict)

    @field_validator("hooks")
    @classmethod
    def _check_hooks(cls, hooks: dict[str, str]) -> dict[str, str]:
        for event, source in hooks.items():
            if event not in QUESTION_HOOK_EVENTS:
                raise ValueError(
                    f"Unknown hook {event!r}; expected one of "
                    f"{sorted(QUESTION_HOOK_EVENTS)}."
                )
            if len(source) > MAX_HOOK_SOURCE_CHARS:
                raise ValueError(
                    f"Hook {event!r} is {len(source)} characters; "
                    f"the limit is {MAX_HOOK_SOURCE_CHARS}."
                )
        total = sum(len(source) for source in hooks.values())
        if total > MAX_TOTAL_HOOK_CHARS:
            raise ValueError(
                f"Hooks total {total} characters; the limit is {MAX_TOTAL_HOOK_CHARS}."
            )
        return hooks


class TextPrefill(HumanizeSchemaBase):
    """An editable start, read literally or looked up by exact key."""

    source: Literal["literal", "answer", "scenario"]
    value: Annotated[str, StringConstraints(min_length=1)]


class FreeTextHumanizeSchema(OptionalQuestionHumanizeSchema):
    """Humanize options for the free text question type."""

    initial_text: Optional[TextPrefill] = None
    prompt_content: Optional[list[Union[str, PromptElement]]] = None
    paper: Optional[PaperFreeTextSettings] = None
    time_limit: Optional[TimeLimit] = None
    comment: Optional[CommentConfig] = None
    submitting_indicator: Optional[SubmittingIndicator] = None
    javascript: Optional[QuestionJavaScript] = None


class DropdownHumanizeSchema(OptionalQuestionHumanizeSchema):
    """Humanize options for searchable EDSL dropdown questions."""

    time_limit: Optional[TimeLimit] = None
    comment: Optional[CommentConfig] = None
    submitting_indicator: Optional[SubmittingIndicator] = None
    javascript: Optional[QuestionJavaScript] = None


class DemandHumanizeSchema(QuestionHumanizeSchemaBase):
    """Humanize options for the demand question type (no optionality)."""

    time_limit: Optional[TimeLimit] = None
    comment: Optional[CommentConfig] = None
    submitting_indicator: Optional[SubmittingIndicator] = None
    javascript: Optional[QuestionJavaScript] = None


class DictHumanizeSchema(QuestionHumanizeSchemaBase):
    """Humanize options for the dict question type (no optionality)."""

    time_limit: Optional[TimeLimit] = None
    comment: Optional[CommentConfig] = None
    submitting_indicator: Optional[SubmittingIndicator] = None
    javascript: Optional[QuestionJavaScript] = None


class DateHumanizeSchema(OptionalQuestionHumanizeSchema):
    """Humanize options for the date question type."""

    paper: Optional[PaperCharacterSettings] = None
    time_limit: Optional[TimeLimit] = None
    comment: Optional[CommentConfig] = None
    submitting_indicator: Optional[SubmittingIndicator] = None
    javascript: Optional[QuestionJavaScript] = None


class DateTimeHumanizeSchema(OptionalQuestionHumanizeSchema):
    """Humanize options for the date and time question type."""

    time_limit: Optional[TimeLimit] = None
    comment: Optional[CommentConfig] = None
    submitting_indicator: Optional[SubmittingIndicator] = None
    javascript: Optional[QuestionJavaScript] = None


class EditHumanizeSchema(OptionalQuestionHumanizeSchema):
    """Humanize options for the edit question type."""

    paper: Optional[PaperWritingSettings] = None
    time_limit: Optional[TimeLimit] = None
    comment: Optional[CommentConfig] = None
    submitting_indicator: Optional[SubmittingIndicator] = None
    javascript: Optional[QuestionJavaScript] = None


class EmailHumanizeSchema(OptionalQuestionHumanizeSchema):
    """Humanize options for the email question type."""

    paper: Optional[PaperCharacterSettings] = None
    time_limit: Optional[TimeLimit] = None
    comment: Optional[CommentConfig] = None
    submitting_indicator: Optional[SubmittingIndicator] = None
    javascript: Optional[QuestionJavaScript] = None


class BudgetHumanizeSchema(OptionalQuestionHumanizeSchema):
    """Humanize options for the budget question type."""

    # Starting thumb values, in whole allocation units, keyed by option.
    # They are display state until the respondent makes an allocation.
    budget_slider_positions: Optional[dict[str, Annotated[int, Field(strict=True, ge=0)]]] = None
    row_text_questions: Optional[dict[str, str]] = None

    paper: Optional[PaperCharacterSettings] = None
    time_limit: Optional[TimeLimit] = None
    comment: Optional[CommentConfig] = None
    submitting_indicator: Optional[SubmittingIndicator] = None
    javascript: Optional[QuestionJavaScript] = None


class UniformInitialDistribution(HumanizeSchemaBase):
    """Equal probability per outcome or bin, including unequal-width intervals.

    It is the answer's starting value, so a respondent can submit it untouched.
    """

    type: Literal["uniform"] = "uniform"


class EmptyInitialDistribution(HumanizeSchemaBase):
    """Nothing allocated; the respondent must paint before submitting.

    A variant rather than ``initial_distribution: None``, because None already means
    "unconfigured", which has to keep meaning uniform.
    """

    type: Literal["empty"] = "empty"


# What the painter shows before the respondent touches it. Discriminated on
# ``type`` so starting states with parameters of their own (author-set weights, a
# peak at a chosen bin, the respondent's answer to an earlier question) can join
# as siblings without reshaping stored configs. A saved answer always takes
# precedence over it.
InitialDistribution = Annotated[
    Union[UniformInitialDistribution, EmptyInitialDistribution],
    Field(discriminator="type"),
]


class MeanStatistic(HumanizeSchemaBase):
    """The implied mean: each bin's midpoint weighted by its probability."""

    type: Literal["mean"] = "mean"


class VarianceStatistic(HumanizeSchemaBase):
    """The implied variance, including each bin's own spread (width² / 12)."""

    type: Literal["variance"] = "variance"


# One statistic in a distribution's summary. Discriminated on ``type`` because
# statistics differ in shape — a central interval needs its coverage, a mean
# needs nothing — so each can carry only the options it acts on.
SummaryStatistic = Annotated[
    Union[MeanStatistic, VarianceStatistic],
    Field(discriminator="type"),
]


class DistributionSummary(HumanizeSchemaBase):
    """Statistics implied by the painted distribution, shown beneath the chart.

    Computed assuming probability is spread uniformly within each bin, and shown
    only for finite numeric bins: categories have no values to average, and an
    open-ended bin has no midpoint.
    """

    # Rendered in list order.
    statistics: Annotated[list[SummaryStatistic], Field(min_length=1)] = Field(
        default_factory=lambda: [MeanStatistic(), VarianceStatistic()]
    )

    @model_validator(mode="after")
    def _unique_statistics(self) -> "DistributionSummary":
        types = [statistic.type for statistic in self.statistics]
        if len(types) != len(set(types)):
            raise ValueError("statistics must not repeat a type.")
        return self


class DrawingHumanizeSchema(OptionalQuestionHumanizeSchema):
    """Drawing geometry and limits belong to the question itself.

    No ``time_limit``: on expiry the page submits what's there, and a half-finished
    drawing (a required line missing) is refused, so the respondent would have to
    finish it after time is up.
    """

    drawing_size: Literal["small", "medium", "large"] = "large"
    show_background_text: bool = Field(default=False, strict=True)
    comment: Optional[CommentConfig] = None
    submitting_indicator: Optional[SubmittingIndicator] = None
    javascript: Optional[QuestionJavaScript] = None


class DistributionHumanizeSchema(QuestionHumanizeSchemaBase):
    """Humanize options for the distribution question type."""

    paper: Optional[PaperDistributionSettings] = None

    initial_distribution: InitialDistribution = Field(
        default_factory=UniformInitialDistribution
    )
    # None: no summary.
    distribution_summary: Optional[DistributionSummary] = None
    javascript: Optional[QuestionJavaScript] = None


class SelectAllControl(HumanizeSchemaBase):
    """The Select all box beneath a checkbox question's options.

    Ticking it selects every option the respondent could have ticked one at a
    time, and unticking it clears them again. Exclusive options are left out of
    "all": checking one clears every other selection, so counting them would
    leave the box unable to settle.

    ``label`` is optional; when None the frontend supplies its own wording (so it
    can be reworded, or translated, without a data migration).
    """

    # Today's wording is the only one accepted. The field exists so other
    # wordings can join this literal — or it can widen to a free string — without
    # reshaping stored configs, not because there is a choice to make yet. Naming
    # it says no more than leaving it None does.
    label: Optional[Literal["Select all"]] = None


class PromptElement(HumanizeSchemaBase):
    """A passive prompt element. Numbered styles are defined in survey custom_css."""

    tag: Literal["p", "div", "span", "br", "strong", "b", "em", "i", "u", "s", "ul", "li", "img", "a"]
    href: Optional[str] = None
    field: Optional[str] = Field(default=None, pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    width: Optional[int] = Field(default=None, gt=0, strict=True)
    height: Optional[int] = Field(default=None, gt=0, strict=True)
    alt: Optional[str] = None
    children: list[Union[str, "PromptElement"]] = Field(default_factory=list)
    lang: Optional[str] = Field(default=None, pattern=r"^[A-Za-z]{1,8}(-[A-Za-z0-9]{1,8})*$")
    style_id: Optional[int] = Field(default=None, gt=0)

    @model_validator(mode="after")
    def check_content(self):
        from edsl.coop.prompt_links import check_link_element

        check_link_element(self)
        if self.tag == "img":
            if self.children or not self.field:
                raise ValueError("A picture needs a scenario field and no children.")
        elif any(v is not None for v in (self.field, self.width, self.height, self.alt)):
            raise ValueError("Picture bindings require an img element.")
        if self.tag == "br" and self.children:
            raise ValueError("A line break cannot contain prompt content.")
        return self


class SideBySideHumanizeSchema(OptionalQuestionHumanizeSchema):
    """Display passive content above the table and on exact column keys.

    ``optional`` applies only to a table with no required column; each column
    otherwise says whether it is required (checked in validate_humanize_schema).
    """

    prompt_content: Optional[list[Union[str, PromptElement]]] = None
    column_content: Optional[dict[str, list[Union[str, PromptElement]]]] = None
    time_limit: Optional[TimeLimit] = None
    comment: Optional[CommentConfig] = None
    submitting_indicator: Optional[SubmittingIndicator] = None
    javascript: Optional[QuestionJavaScript] = None


class HotSpot(HumanizeSchemaBase):
    """Draw a polygon for each checkbox option or rating row on the final prompt image."""

    width: int = Field(gt=0, strict=True)
    height: int = Field(gt=0, strict=True)
    regions: dict[str, list[tuple[float, float]]] = Field(min_length=1)
    show_outlines: bool = False
    prompt_content: Optional[list[Union[str, PromptElement]]] = None

    @model_validator(mode="after")
    def check_polygons(self):
        for name, points in self.regions.items():
            if not name.strip() or len(set(points)) < 3:
                raise ValueError("Each hot spot needs a name and three distinct vertices.")
            if any(not (0 <= x <= self.width and 0 <= y <= self.height) for x, y in points):
                raise ValueError("Hot spot vertices must fall within the image.")
            if not sum(x * points[i - 1][1] - y * points[i - 1][0] for i, (x, y) in enumerate(points)):
                raise ValueError("A hot spot polygon must have nonzero area.")
        return self

    def validate_ratings(self, items, options, neutral, config):
        if (not isinstance(items, list) or len(items) != len(self.regions)
                or set(items) != set(self.regions) or options != ["Dislike", "Neutral", "Like"]
                or neutral != "Neutral"):
            raise ValueError("Hot spot ratings need matching rows and the Dislike, Neutral, Like scale.")
        if config.format.type != "table" or config.row_text_questions or config.preselection:
            raise ValueError("Hot spot ratings cannot use other matrix controls or preselection.")

    def validate_options(self, options):
        if not isinstance(options, list) or len(options) != len(self.regions) or set(options) != set(self.regions):
            raise ValueError("Hot spot regions must match the checkbox options exactly.")


class CheckboxHumanizeSchema(OptionalQuestionHumanizeSchema):
    """Humanize options for the checkbox question type."""

    hot_spot: Optional[HotSpot] = None
    # Static labels. Only options actually served to the respondent start checked.
    preselected_options: list[Annotated[str, StringConstraints(min_length=1)]] = []
    time_limit: Optional[TimeLimit] = None
    # The Select all box beneath the options; None removes it. Present by
    # default, because that is what every checkbox question rendered before this
    # field existed, so stored configs are unaffected. Deliberately not on
    # ``CheckboxWithOtherHumanizeSchema``: that type has never rendered the box,
    # and what "all" should mean where the respondent also has write-in entries
    # is a question of its own.
    select_all: Optional[SelectAllControl] = Field(default_factory=SelectAllControl)
    # Options that stand alone: checking one clears every other selection —
    # including any other exclusive option — and selecting anything else clears
    # it. Identified by their exact text in ``question_options``, i.e. a "None of
    # the above" the author already wrote, rather than a label this schema
    # injects, so the submitted answer stays an ordinary member of the option
    # list and needs no special encoding. Not stripped, because the text has to
    # match a ``question_options`` entry byte for byte and those are never
    # stripped either. Empty means no option is exclusive — today's behavior, and
    # the default, so stored configs are unaffected.
    exclusive_options: list[Annotated[str, StringConstraints(min_length=1)]] = []
    comment: Optional[CommentConfig] = None
    submitting_indicator: Optional[SubmittingIndicator] = None
    javascript: Optional[QuestionJavaScript] = None

    @model_validator(mode="after")
    def _unique_exclusive_options(self) -> "CheckboxHumanizeSchema":
        selected = self.preselected_options
        if len(selected) != len(set(selected)):
            raise ValueError("preselected_options must not contain duplicates.")
        if len(selected) > 1 and set(selected).intersection(self.exclusive_options):
            raise ValueError("An exclusive option must be preselected alone.")
        if len(self.exclusive_options) != len(set(self.exclusive_options)):
            raise ValueError("exclusive_options must not contain duplicates.")
        return self


class CheckboxMatrixHumanizeSchema(OptionalQuestionHumanizeSchema):
    """Humanize options for the checkbox matrix question type.

    A table only for now: matrix's one-row-at-a-time carousel moves on when a row
    is answered, and a checkbox row has no single click that finishes it.
    """

    # Exact matrix row key -> a free-text question on this page.
    row_text_questions: Optional[dict[str, str]] = None
    time_limit: Optional[TimeLimit] = None
    comment: Optional[CommentConfig] = None
    submitting_indicator: Optional[SubmittingIndicator] = None
    javascript: Optional[QuestionJavaScript] = None


class CheckboxWithOtherHumanizeSchema(OptionalQuestionHumanizeSchema):
    """Humanize options for the checkbox with other question type."""

    time_limit: Optional[TimeLimit] = None
    # Options that stand alone: checking one clears every other selection —
    # including the respondent's "other" entries and any other exclusive
    # option — and selecting anything else clears it. Identified by their exact
    # text in ``question_options``, i.e. a "None of the above" the author already
    # wrote, rather than a label this schema injects, so the submitted answer
    # stays an ordinary member of the option list and needs no special encoding.
    # Empty means no option is exclusive — today's behavior, and the default, so
    # stored configs are unaffected.
    exclusive_options: list[Annotated[str, StringConstraints(min_length=1)]] = []
    comment: Optional[CommentConfig] = None
    submitting_indicator: Optional[SubmittingIndicator] = None
    javascript: Optional[QuestionJavaScript] = None

    @model_validator(mode="after")
    def _unique_exclusive_options(self) -> "CheckboxWithOtherHumanizeSchema":
        if len(self.exclusive_options) != len(set(self.exclusive_options)):
            raise ValueError("exclusive_options must not contain duplicates.")
        return self


class ComputeHumanizeSchema(QuestionHumanizeSchemaBase):
    """Humanize options for the compute question type (no optionality).

    No ``submitting_indicator``: compute questions run locally (no LLM) and are
    auto-advanced, so they are never the question a respondent submits.
    """

    pass


class ImageClickHumanizeSchema(QuestionHumanizeSchemaBase):
    """Browser settings for selecting positions on a raster image."""

    prompt_content: Optional[list[Union[str, PromptElement]]] = None
    time_limit: Optional[TimeLimit] = None
    comment: Optional[CommentConfig] = None
    submitting_indicator: Optional[SubmittingIndicator] = None
    javascript: Optional[QuestionJavaScript] = None


class ImageGenerationHumanizeSchema(QuestionHumanizeSchemaBase):
    """Humanize options for the image generation question type (none).

    Like compute, image generation is a background/auto-advanced question the
    respondent never submits, so there are no per-question humanize options and
    no ``submitting_indicator``. Empty schema kept for parity/registration.
    """

    pass


class DetectAIHumanizeSchema(HumanizeSchemaBase):
    """Humanize options for the detect AI question type (none)."""
    pass


class FileUploadHumanizeSchema(OptionalQuestionHumanizeSchema):

    """Humanize options for the file upload question type."""

    max_files: int = Field(default=10, strict=True, ge=1, le=10)
    max_file_size_bytes: int = Field(default=1024**3, strict=True, ge=1, le=1024**3)
    # Lowercase, without the dot. Matched against the end of the filename.
    blocked_extensions: list[
        Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+$")]
    ] = Field(default_factory=list)
    time_limit: Optional[TimeLimit] = None
    submitting_indicator: Optional[SubmittingIndicator] = None
    javascript: Optional[QuestionJavaScript] = None


class ChecklistItemSchema(HumanizeSchemaBase):
    """One checklist item the interviewer can tick off during the interview."""

    # Opaque token (the human-readable text lives in `label`/`instructions`).
    # Restricted to an identifier charset so it stays safe to interpolate into the
    # quoted prompt line `- id "{id}": ...` — a stray `"` would malform it.
    id: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True,
            min_length=1,
            max_length=64,
            pattern=r"^[A-Za-z0-9_\-]+$",
        ),
    ]
    # Participant-facing — shown in the checklist UI.
    label: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ]
    # Model-facing — the condition under which the model should check this item off.
    instructions: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
    ]


class ManualChecklistItems(HumanizeSchemaBase):
    """Checklist items written by the survey author by hand.

    The starting set of a checklist (`ChecklistConfig.initial`),
    discriminated by ``type`` so a ``generated`` sibling (model-produced items)
    can join later as a ``Union[Manual, Generated]`` without reshaping stored
    configs — existing configs already carry ``type: "manual"``. ``manual`` is
    the only variant today.
    """

    type: Literal["manual"] = "manual"
    items: list[ChecklistItemSchema] = []  # may be empty

    @model_validator(mode="after")
    def _unique_item_ids(self) -> "ManualChecklistItems":
        ids = [item.id for item in self.items]
        if len(ids) != len(set(ids)):
            raise ValueError("Checklist item ids must be unique.")
        return self


class ChecklistConfig(HumanizeSchemaBase):
    """Checklist for a text interview.

    ``initial`` is the *starting* set — author-written (`manual`) today —
    kept as a discriminated union so a `generated` source can be added, and named
    "initial" (not "items") because runtime additions (model-added items) may
    later extend the list beyond this seed. Either evolution is additive: stored
    configs already carry the ``type`` discriminator, and the answer records
    additions as actions, so neither reshapes existing data.
    """

    initial: ManualChecklistItems = Field(default_factory=ManualChecklistItems)
    # Whether/when the participant sees the checklist. The model always sees it
    # (it's in the system prompt) and the author sees the folded final state in
    # results; this axis is only about the participant.
    # - "visible": the floating panel is shown during the interview (today's
    #   behavior, hence the default — keeps the ChecklistConfig wrap
    #   behavior-preserving).
    # - "hidden": the participant never sees it; a pure interviewer instrument
    #   (status is still folded internally, just not shown).
    participant_visibility: Literal["hidden", "visible"] = "visible"


class InterviewMarkedCompleteMessage(HumanizeSchemaBase):
    """A message to surface on the turn the interviewer first marks the interview
    complete (the ``interview_complete`` flag's false->true transition).

    When ``end_policy.interview_marked_complete_message`` is None, that turn keeps
    the model's own generated text. When set, ``method`` decides how this
    ``message`` relates to that text — today only ``replace`` (show this
    ``message`` instead of the model's text for that one turn).
    """

    message: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=2500),
    ]
    # How `message` relates to the model's text on the marking turn. Only
    # "replace" today; "prepend"/"append" can join this literal later.
    method: Literal["replace"] = "replace"


class RespondentEndPolicy(HumanizeSchemaBase):
    """The participant ends the interview themselves; the End Interview button is
    always available. The default, matching prior behavior."""

    control: Literal["respondent"] = "respondent"


class InterviewerGatedEndPolicy(HumanizeSchemaBase):
    """The participant can only end once the model signals (via the structured
    ``interview_complete`` flag) that its goals are met — the signal opens the
    gate to the End Interview button."""

    control: Literal["interviewer_gated"] = "interviewer_gated"

    # Optional message for the turn the interviewer first marks the interview
    # complete (the flag's false->true transition). None keeps the model's own
    # text for that turn. Lives only here because it's meaningless without the
    # gate.
    interview_marked_complete_message: Optional[InterviewMarkedCompleteMessage] = None

    # Whether the participant may keep sending messages once the interviewer has
    # marked the interview complete.
    # - "open": the composer stays live; the mark only unlocks the End Interview
    #   button (today's behavior, hence the default — keeps stored configs
    #   behavior-identical).
    # - "locked": the composer closes too, so the marking turn is the last thing
    #   the participant reads and ending is their only remaining action.
    # Named off the same event as `interview_marked_complete_message` because the
    # two are aspects of one moment: what that turn says, and what it leaves the
    # participant able to do.
    participant_chat_after_complete: Literal["open", "locked"] = "open"


# How a text interview is allowed to end, discriminated by ``control`` so each
# mode carries only the fields it can act on. New modes/guards (allow_withdraw /
# max_turns / min_turns) join as additional variants or additive fields without
# reshaping existing ones.
EndPolicy = Annotated[
    Union[RespondentEndPolicy, InterviewerGatedEndPolicy],
    Field(discriminator="control"),
]


class StructuredQuestionsConfig(HumanizeSchemaBase):
    """Lets the interviewer ask multiple-choice and numerical questions mid-interview,
    rendered as input widgets rather than prose.
    """

    allowed_types: list[Literal["multiple_choice", "numerical"]] = Field(
        default_factory=lambda: ["multiple_choice", "numerical"]
    )

    @model_validator(mode="after")
    def _allowed_types_nonempty_unique(self) -> "StructuredQuestionsConfig":
        if not self.allowed_types:
            raise ValueError(
                "allowed_types must not be empty; omit structured_questions instead."
            )
        if len(self.allowed_types) != len(set(self.allowed_types)):
            raise ValueError("allowed_types must not contain duplicates.")
        return self


class TextInterviewConfig(HumanizeSchemaBase):
    """Configuration specific to text-mode interviews."""

    language: str = DEFAULT_VOICE_INTERVIEW_LANGUAGE
    interviewer_name: Annotated[
        Optional[str],
        StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
    ] = None
    end_interview_message: Annotated[
        Optional[str],
        StringConstraints(strip_whitespace=True, min_length=1, max_length=2500),
    ] = None
    checklist: Optional[ChecklistConfig] = None
    structured_questions: Optional[StructuredQuestionsConfig] = None
    end_policy: EndPolicy = Field(default_factory=RespondentEndPolicy)

    # Whether the participant may type while the interviewer's reply is still
    # being generated.
    # - "open": the composer stays live, so they can compose ahead of a reply
    #   they have not read yet (today's behavior, hence the default — keeps
    #   stored configs behavior-identical).
    # - "locked": the composer closes for the duration of the run, so each reply
    #   is read before anything is written against it.
    # Unlike `end_policy.participant_chat_after_complete` this is a per-turn
    # lock that reopens, so it lives on the config rather than on a policy: it
    # applies to every turn under either end policy.
    participant_chat_during_reply: Literal["open", "locked"] = "open"

    @field_validator("language", mode="before")
    @classmethod
    def _validate_language(cls, v: object) -> str:
        return normalize_voice_interview_language(v)


# How long the voice interviewer waits after the respondent pauses before it
# speaks, from "fastest" (jumps in almost at once) to "slowest" (waits a long time).
VoiceTurnSpeed = Literal["fastest", "faster", "default", "slower", "slowest"]
# The first ten work in every voice interview. The rest are GPT-Live only:
# spoken in Voice only interviews; Voice + live transcript uses the default voice.
VoiceInterviewVoice = Literal[
    "alloy",
    "ash",
    "ballad",
    "coral",
    "echo",
    "sage",
    "shimmer",
    "verse",
    "marin",
    "cedar",
    "beacon",
    "bossa",
    "brise",
    "cinder",
    "delta",
    "flitz",
    "gleam",
    "harema",
    "juni",
    "meridian",
    "nira",
    "noeul",
    "nuri",
    "quartz",
    "ripple",
    "shida",
    "sillage",
    "stone",
    "tempo",
    "vesper",
    "willow",
]


class TurnTakingConfig(HumanizeSchemaBase):
    """How the voice interviewer decides the respondent has finished speaking."""

    # The speed the call starts at. "initial" because the respondent can still
    # change it from the interview screen, the same reading as
    # ``ChecklistConfig.initial``. "default" is the natural pause every voice
    # interview used before this setting existed.
    initial_speed: VoiceTurnSpeed = "default"


class VoiceInterviewConfig(HumanizeSchemaBase):
    """Configuration specific to voice-mode interviews."""

    # The spoken language for the voice interview. Stored as a lowercase id
    # (e.g. "english"); the before-validator normalizes case/whitespace, maps
    # None/blank to the default, and rejects unsupported languages.
    language: str = DEFAULT_VOICE_INTERVIEW_LANGUAGE
    # Built-in voice used by the live voice interviewer. Omit to use the
    # default voice; OpenAI recommends marin or cedar for best quality.
    voice_option: Optional[VoiceInterviewVoice] = None
    # Always present rather than Optional: every voice call has a starting speed,
    # so None would only mean "use the default" anyway.
    turn_taking: TurnTakingConfig = Field(default_factory=TurnTakingConfig)

    @field_validator("language", mode="before")
    @classmethod
    def _validate_language(cls, v: object) -> str:
        return normalize_voice_interview_language(v)

    @field_validator("voice_option", mode="before")
    @classmethod
    def _normalize_voice_option(cls, v: object) -> object:
        # Like the language: case and whitespace are normalized, and blank
        # means unset. The Literal then rejects unsupported voices.
        if isinstance(v, str):
            v = v.strip().lower()
            return v or None
        return v


class DefaultIntroScreen(HumanizeSchemaBase):
    """The default intro screen: a single instruction shown before the interview
    starts.

    Discriminated by ``type`` so alternative intro screens can join later as a
    ``Union`` without reshaping stored configs. ``default`` is the only variant
    today.
    """

    type: Literal["default"] = "default"
    instruction: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=2500),
    ]


class InterviewHumanizeSchema(OptionalQuestionHumanizeSchema):
    """Humanize options for the interview question type."""

    interview_mode: Literal["text", "voice", "both"] = "text"
    # The AI's conversational role. Transcript speaker IDs stay unchanged.
    interview_role: Literal["interviewer", "interviewee"] = "interviewer"
    # The intro screen shown before the interview starts. The intro screen is
    # always shown; None falls back to the default text ("This will be a
    # conversation with an AI agent."). When set, ``instruction`` supplies the
    # body text.
    intro_screen: Optional[DefaultIntroScreen] = None
    voice_interview_config: Optional[VoiceInterviewConfig] = None
    text_interview_config: Optional[TextInterviewConfig] = None
    javascript: Optional[QuestionJavaScript] = None

    @model_validator(mode="after")
    def _validate_interview_role(self) -> "InterviewHumanizeSchema":
        text = self.text_interview_config
        if (
            self.interview_role == "interviewee"
            and text
            and (
                (text.checklist and text.checklist.initial.items)
                or text.structured_questions
                or text.end_policy.control == "interviewer_gated"
            )
        ):
            raise ValueError(
                "An AI interviewee cannot lead a checklist, ask structured questions, "
                "or control when the participant may end the interview."
            )
        return self


class LikertHumanizeSchema(OptionalQuestionHumanizeSchema):
    """Humanize options for the likert question type."""

    paper: Optional[PaperScaleSettings] = None
    time_limit: Optional[TimeLimit] = None
    format: MCSubclassFormatSchema = Field(default_factory=MCSubclassFormatSchema)
    comment: Optional[CommentConfig] = None
    submitting_indicator: Optional[SubmittingIndicator] = None
    javascript: Optional[QuestionJavaScript] = None


class LinearScaleHumanizeSchema(OptionalQuestionHumanizeSchema):
    """Humanize options for the linear scale question type."""

    paper: Optional[PaperScaleSettings] = None
    time_limit: Optional[TimeLimit] = None
    format: LinearScaleFormatSchema = Field(default_factory=LinearScaleFormatSchema)
    comment: Optional[CommentConfig] = None
    submitting_indicator: Optional[SubmittingIndicator] = None
    javascript: Optional[QuestionJavaScript] = None


class ListHumanizeSchema(OptionalQuestionHumanizeSchema):
    """Humanize options for the list question type."""

    time_limit: Optional[TimeLimit] = None
    comment: Optional[CommentConfig] = None
    submitting_indicator: Optional[SubmittingIndicator] = None
    javascript: Optional[QuestionJavaScript] = None


class MatrixFormatTableSchema(HumanizeSchemaBase):
    """The whole grid at once: one row per item, one column per option."""

    type: Literal["table"] = "table"


class MatrixFormatSortSchema(HumanizeSchemaBase):
    """Sort statements into scale points while retaining one value per row."""

    type: Literal["drag_drop"] = "drag_drop"
    columns: int = Field(default=2, ge=1, le=4, strict=True)
    stack: bool = Field(default=False, strict=True)


class MatrixFormatCarouselSchema(HumanizeSchemaBase):
    """One item at a time, its options listed beneath it, the respondent moving
    between items with the carousel's own controls.

    The grid is the point of a matrix — every item on one screen, the shared
    option scale obvious at a glance — and that same shape is what breaks it on a
    narrow screen: five columns of prose headings are either scrolled sideways or
    squeezed until they cannot be read. The carousel spends the overview to buy
    the room, which is the trade worth making for long option labels or a survey
    answered mostly on phones.
    """

    type: Literal["carousel"] = "carousel"
    # Whether answering an item moves to the next one on its own. On by default:
    # the format exists to turn a long matrix into a run of small questions, and
    # reaching for Next after every answer undoes that. Every answer advances,
    # corrections included — the rule respondents have already met in Qualtrics,
    # and one with no exception to notice. Set False when they are expected to
    # revise as they go, since a correction costs the way back as well.
    advance_on_select: bool = True


class MatrixFormatDragDropSchema(HumanizeSchemaBase):
    """Each row a card, moved into a box for the option it gets. Answers are the
    same as the table's. There are no cells, so it can't show ``cell_labels``."""

    type: Literal["drag_and_drop"] = "drag_and_drop"
    # Whether to show only the next card to place, rather than every unplaced one.
    # Placed cards always show.
    one_by_one: bool = False


class MatrixFormatBipolarSchema(HumanizeSchemaBase):
    """Each row a scale between two opposites: the row's ``cell_labels`` for the
    first and last column. Answers are the same as the table's."""

    type: Literal["bipolar"] = "bipolar"


# Discriminated on ``type`` so each shape carries only the options it can act on,
# and so another rendering can join as a sibling without reshaping stored configs.
# "table" is the default, which is what every matrix rendered before this field
# existed, so stored configs are unaffected.
MatrixFormatSchema = Annotated[
    Union[
        MatrixFormatTableSchema,
        MatrixFormatCarouselSchema,
        MatrixFormatSortSchema,
        MatrixFormatDragDropSchema,
        MatrixFormatBipolarSchema,
    ],
    Field(discriminator="type"),
]


class MatrixPreselectionRule(HumanizeSchemaBase):
    """The column preselected for the rows a selector picks out."""

    # Required, with no default. "Every row" is a claim about the design, not a
    # fallback: an author who has not said which rows they mean has not finished
    # writing the rule, and a defaulted catch-all would silently swallow the case
    # where they meant to name only some. It also keeps stored configs
    # self-describing under any serializer, rather than relying on defaults being
    # emitted.
    match: Selector
    option: OptionTarget


class MatrixPreselection(HumanizeSchemaBase):
    """Cells checked before the respondent touches the grid.

    Rules are tried in order and the first match wins, so a config reads like a
    routing table: the specific rows first, the catch-all last. First-match rather
    than last-match because a row then belongs to exactly one rule, which is what
    makes a filled grid explainable after the fact — with piped rows, the cells
    two respondents were shown are not the same cells, and "which rule did this"
    is the only way to reconstruct either.

    A target naming no option fills nothing rather than raising: a matrix's
    columns can be piped, so the author cannot always know at authoring time that
    the text will be there, and a survey must not fail in front of a respondent
    over it. Where the columns are literal the same mistake is caught at save time
    instead, while the author can still fix it.

    A rule whose target misses leaves its cells empty rather than falling through
    to the next rule, or a row's exception would silently inherit the catch-all it
    was written to override.
    """

    rules: Annotated[list[MatrixPreselectionRule], Field(min_length=1)]

    @model_validator(mode="after")
    def _no_rules_after_catch_all(self) -> "MatrixPreselection":
        # An `all` selector matches every remaining row, so anything behind it can
        # never be reached — today that means exactly one rule, since `all` is the
        # only selector there is. Almost always a rule list written in the wrong
        # order, and silently dropping the author's exceptions is the worst way to
        # find out.
        for position, rule in enumerate(self.rules[:-1]):
            if rule.match.type == "all":
                raise ValueError(
                    f"Rule {position + 1} matches every item, leaving the rules "
                    "after it unreachable; put the catch-all last."
                )
        return self


class HighlightSpan(HumanizeSchemaBase):
    """One selectable word or phrase, identified by a stable matrix row."""
    row: str = Field(min_length=1)
    text: str = Field(min_length=1)


class HighlightColor(HumanizeSchemaBase):
    background: str = Field(pattern=r"^#[0-9A-Fa-f]{6}$")
    foreground: str = Field(pattern=r"^#[0-9A-Fa-f]{6}$")


class TextHighlight(HumanizeSchemaBase):
    """Keep literal separators and selectable spans in reading order."""
    parts: list[Union[str, HighlightSpan]] = Field(min_length=1)
    colors: dict[str, HighlightColor] = Field(min_length=1)
    prompt_content: Optional[list[Union[str, PromptElement]]] = None

    def validate_matrix(self, items, options, neutral, config):
        spans = [p for p in self.parts if isinstance(p, HighlightSpan)]
        if not spans or [s.row for s in spans] != items or len(items) != len(set(items)):
            raise ValueError("Highlight spans must match the matrix rows once each in order.")
        if any(not s.text.strip() or not s.row.strip() for s in spans):
            raise ValueError("Highlight labels and words cannot be blank.")
        if (not isinstance(neutral, str) or not isinstance(options, list)
                or not all(isinstance(o, str) and o.strip() for o in options)
                or len(options) != len(self.colors) + 1 or neutral in self.colors
                or set(options) != {*self.colors, neutral}):
            raise ValueError("Supply a highlight color for every option except the neutral option.")
        if (config.format.type != "table" or config.hot_spot or config.row_text_questions
                or config.preselection):
            raise ValueError("Text highlights cannot use other matrix controls or preselection.")


class MatrixHumanizeSchema(OptionalQuestionHumanizeSchema):
    """Humanize options for the matrix question type."""

    prompt_content: Optional[list[Union[str, PromptElement]]] = None
    text_highlight: Optional[TextHighlight] = None
    hot_spot: Optional[HotSpot] = None

    # Exact matrix row key -> a free-text question on this page.
    row_text_questions: Optional[dict[str, str]] = None
    time_limit: Optional[TimeLimit] = None
    format: MatrixFormatSchema = Field(default_factory=MatrixFormatTableSchema)
    # Cells filled in before the respondent arrives. None means an empty grid —
    # what every matrix rendered before this field existed, so stored configs are
    # unaffected.
    preselection: Optional[MatrixPreselection] = None
    comment: Optional[CommentConfig] = None
    submitting_indicator: Optional[SubmittingIndicator] = None
    javascript: Optional[QuestionJavaScript] = None


class MultipleChoiceCustomValidation(HumanizeSchemaBase):
    """Custom validation for multiple choice: require a specific answer (e.g. select_exact_answer)."""

    select_exact_answer: Optional[str] = None


class DrillDownSource(HumanizeSchemaBase):
    """Qualtrics export columns and the original answer ID for each path."""
    columns: list[str] = Field(min_length=1)
    codes: dict[str, str]


class DrillDownFormat(HumanizeSchemaBase):
    """Render paths separated by ' ~ ' as linked dropdowns on one page."""
    type: Literal["drill_down"]
    levels: list[str] = Field(min_length=1)
    source: Optional[DrillDownSource] = None

    @model_validator(mode="after")
    def check_levels(self):
        if any(not level.strip() for level in self.levels):
            raise ValueError("Drill-down levels need visible labels")
        if self.source is not None:
            columns = self.source.columns
            if len(columns) != len(self.levels) or len(set(columns)) != len(columns) or not all(columns):
                raise ValueError("Each drill-down level needs a distinct export column")
        return self

    def validate_options(self, options):
        if not isinstance(options, list) or not options:
            raise ValueError("Drill-down options must be literal paths")
        paths = set()
        for option in options:
            parts = option.split(" ~ ") if isinstance(option, str) else []
            if not parts or len(parts) > len(self.levels) or any(not part.strip() for part in parts):
                raise ValueError("Invalid drill-down option path")
            paths.update(" ~ ".join(parts[:i]) for i in range(1, len(parts) + 1))
        if self.source and (self.source.codes.keys() != paths or
                            len(set(self.source.codes.values())) != len(paths) or
                            not all(self.source.codes.values())):
            raise ValueError("Each selectable drill-down prefix needs its own source code")

    def export_values(self, answer):
        if self.source is None:
            return {}
        parts = answer.split(" ~ ") if isinstance(answer, str) and answer in self.source.codes else []
        return {
            column: self.source.codes.get(" ~ ".join(parts[:i])) if i <= len(parts) else None
            for i, column in enumerate(self.source.columns, start=1)
        }


class MediaPlayer(HumanizeSchemaBase):
    """Replace one exact audio or video reference in the served prompt."""

    kind: Literal["audio", "video"]
    src: StaticHttpsUrl
    autoplay: StrictBool = False
    controls: StrictBool = True
    disable_pointer: StrictBool = False
    responsive: StrictBool = False
    preload: Literal["none", "metadata", "auto"] = "metadata"
    width: Optional[int] = Field(default=None, strict=True, ge=1, le=8192)
    height: Optional[int] = Field(default=None, strict=True, ge=1, le=8192)

    @model_validator(mode="after")
    def require_playback(self):
        if self.responsive and (self.kind != "video" or self.width or self.height):
            raise ValueError("Responsive video requires automatic dimensions")
        if self.disable_pointer and (self.kind != "video" or not self.autoplay):
            raise ValueError("Disabling pointer input requires an autoplay video")
        if not self.controls and not self.autoplay:
            raise ValueError("Media needs controls or autoplay")
        return self


class MultipleChoiceHumanizeSchema(OptionalQuestionHumanizeSchema):
    """Humanize options for the multiple choice question type."""

    media_player: Optional[MediaPlayer] = None

    preselected_option: Optional[str] = Field(
        default=None, description="Answer label initially selected for the respondent."
    )
    preselect_from: Optional[list[str]] = Field(
        default=None, min_length=1,
        description="Earlier multiple-choice answers to offer for review, most recent first.",
    )
    prompt_content: Optional[list[Union[str, PromptElement]]] = None
    time_limit: Optional[TimeLimit] = None
    format: Union[MCSubclassFormatSchema, DrillDownFormat] = Field(default_factory=MCSubclassFormatSchema)
    custom_validation: Optional[MultipleChoiceCustomValidation] = None
    comment: Optional[CommentConfig] = None
    submitting_indicator: Optional[SubmittingIndicator] = None
    javascript: Optional[QuestionJavaScript] = None

    @model_validator(mode="after")
    def one_preselection_source(self):
        if self.preselect_from is not None and self.preselected_option is not None:
            raise ValueError("Choose preselect_from or preselected_option, not both")
        return self

class MultipleChoiceWithOtherHumanizeSchema(OptionalQuestionHumanizeSchema):
    """Humanize options for the multiple choice with other question type."""

    time_limit: Optional[TimeLimit] = None
    comment: Optional[CommentConfig] = None
    submitting_indicator: Optional[SubmittingIndicator] = None
    javascript: Optional[QuestionJavaScript] = None


class NumericalFormatInputSchema(HumanizeSchemaBase):
    """Display as a number input field."""

    type: Literal["input"] = "input"


class NumericalRowSchema(HumanizeSchemaBase):
    """One labeled number in a shared form. The total is informational."""

    type: Literal["numeric_row"]
    group: str = Field(min_length=1)
    label: str = Field(min_length=1)
    heading: str = ""
    prefix: str = ""
    suffix: str = ""
    layout: Literal["vertical", "horizontal"] = "vertical"
    show_total: bool = False
    at_least_one_min: Optional[float] = Field(default=None, strict=True, allow_inf_nan=False)


def validate_slider_ticks(slider):
    """Check the answer for each equally spaced thumb position."""
    from math import isfinite

    if slider.use_value_labels and (
        slider.appearance != "slider" or not slider.show_value or slider.center_labels
        or slider.tick_values is not None or slider.keyboard_start is not None
        or slider.step != 1 or not slider.min.is_integer() or not slider.max.is_integer()
        or max(abs(slider.min), abs(slider.max)) >= 2**53
        or (slider.initial_position is not None and not slider.initial_position.is_integer())
        or len(slider.labels) != slider.max - slider.min + 1
        or any(not isinstance(label, str) or not label.strip() for label in slider.labels)
        or len(set(slider.labels)) != len(slider.labels)
    ):
        raise ValueError("Value labels require a distinct text label per integer on a unit-step slider.")
    ticks = slider.tick_values
    if ticks is None:
        return
    if (
        slider.appearance != "slider" or slider.keyboard_start is not None
        or len(ticks) < 2 or len(ticks) != slider.grid_intervals + 1
        or ticks[0] != slider.min or ticks[-1] != slider.max
        or not all(isfinite(v) for v in ticks)
        or any(a > b for a, b in zip(ticks, ticks[1:]))
    ):
        raise ValueError("Slider tick_values must increase from min to max with one value per grid position. Ties are allowed.")
    if any(v is not None and v not in ticks for v in (slider.initial_position, slider.default_value)):
        raise ValueError("Slider start and default must be selectable tick values.")


def validate_slider_answers(slider, allowed_values):
    """A numerical scale and its renderer must offer the same choices."""
    ticks = slider.tick_values
    if ticks is not None or allowed_values is not None:
        if ticks is None or list(dict.fromkeys(ticks)) != allowed_values:
            raise ValueError("Distinct slider tick_values must match the numerical question's allowed_values.")


class NumericalScaleFormatSchema(HumanizeSchemaBase):
    """What the formats that pick a number from a scale share."""

    min: float = 0.0
    max: float = 100.0
    step: float = 1.0

    @model_validator(mode="after")
    def check_scale_bounds(self) -> "NumericalScaleFormatSchema":
        name = self.type.capitalize()
        if self.min >= self.max:
            raise ValueError(f"{name} minimum must be less than maximum.")
        if self.step <= 0:
            raise ValueError(f"{name} step must be positive.")
        if self.step > (self.max - self.min):
            raise ValueError(f"{name} step must not exceed (max - min).")
        return self


class NumericalFormatSliderSchema(NumericalScaleFormatSchema):
    """Display as a slider."""

    type: Literal["slider"] = "slider"
    appearance: Literal["slider", "bar", "vertical_bar", "stacked_bar", "thermometer", "gauge", "stars"] = "slider"
    initial_position: Optional[float] = None
    keyboard_start: Optional[Literal["midpoint"]] = None
    default_value: Optional[float] = Field(default=None, allow_inf_nan=False)
    show_value: bool = True
    show_prompt: bool = True
    grid_intervals: int = Field(default=0, ge=0)
    tick_values: Optional[list[float]] = None
    use_value_labels: bool = False
    center_labels: bool = False
    labels: list[Union[str, list[Union[str, PromptElement]]]] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_slider_settings(self) -> "NumericalFormatSliderSchema":
        validate_slider_ticks(self)
        if self.appearance in ("vertical_bar", "stacked_bar") and (
            not self.min.is_integer() or not self.max.is_integer()
            or not 1 <= self.max - self.min <= 12 or self.step != 1
            or self.grid_intervals not in (0, self.max - self.min)
            or self.initial_position is not None or self.labels
        ):
            raise ValueError(
                "Vertical bars require 2–13 integer ticks, unit steps, a matching "
                "or omitted grid and no custom labels or thumb position."
            )
        if self.appearance == "stars" and (
            self.min != 0 or not self.max.is_integer() or not 1 <= self.max <= 100
            or self.step != 1 or self.initial_position is not None or self.grid_intervals
        ):
            raise ValueError("Stars require a whole number of stars (1–100), a zero minimum, unit steps and no grid or thumb.")
        if self.initial_position is not None and not self.min <= self.initial_position <= self.max:
            raise ValueError("Slider starting position must lie within its bounds.")
        if self.keyboard_start == "midpoint":
            from fractions import Fraction

            if (
                self.appearance not in ("slider", "bar")
                or self.initial_position is not None or self.default_value is not None
            ):
                raise ValueError("A midpoint keyboard start requires an unanswered slider or bar without a custom position.")
            low, high, step = (Fraction(str(n)) for n in (self.min, self.max, self.step))
            if (high - low) % (2 * step):
                raise ValueError("The slider midpoint must be a selectable step.")
        if self.default_value is not None:
            from fractions import Fraction

            if not self.min <= self.default_value <= self.max:
                raise ValueError("Slider default value must lie within its bounds.")
            minimum, value, step = (Fraction(str(n)) for n in (self.min, self.default_value, self.step))
            if (value - minimum) % step:
                raise ValueError("Slider default value must be selectable at the configured step.")
        return self


class NumericalFormatThermometerSchema(NumericalScaleFormatSchema):
    """Display as a thermometer that fills up to the answer."""

    type: Literal["thermometer"] = "thermometer"


class NumericalFormatGaugeSchema(NumericalScaleFormatSchema):
    """Display as a half-circle dial with a needle."""

    type: Literal["gauge"] = "gauge"


NumericalFormatSchema = Union[
    NumericalFormatInputSchema,
    NumericalRowSchema,
    NumericalFormatSliderSchema,
    NumericalFormatThermometerSchema,
    NumericalFormatGaugeSchema,
]


class NumericalHumanizeSchema(OptionalQuestionHumanizeSchema):
    """Humanize options for the numerical question type."""

    initial_text: Optional[TextPrefill] = None
    prompt_content: Optional[list[Union[str, PromptElement]]] = None
    paper: Optional[Union[PaperNumberSettings, PaperNumberLayoutSettings]] = None
    time_limit: Optional[TimeLimit] = None
    format: NumericalFormatSchema = Field(default_factory=NumericalFormatInputSchema)
    comment: Optional[CommentConfig] = None
    submitting_indicator: Optional[SubmittingIndicator] = None
    javascript: Optional[QuestionJavaScript] = None

    @model_validator(mode="after")
    def validate_initial_text(self):
        if self.initial_text is not None:
            import re

            if (
                self.format.type != "input" or self.initial_text.source != "literal"
                or not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", self.initial_text.value)
            ):
                raise ValueError("Numerical initial_text requires a literal decimal in an input field")
        return self


# Input only for now. A union with a two-thumb slider can join later, as
# ``NumericalFormatSchema`` does for numerical.
NumericalRangeFormatSchema = NumericalFormatInputSchema


class PaperBracketSettings(HumanizeSchemaBase):
    """A single bracket on an axis. Omitted bounds come from the question."""

    layout: Literal["bracket"]
    min: Optional[float] = Field(default=None, allow_inf_nan=False)
    max: Optional[float] = Field(default=None, allow_inf_nan=False)
    step: float = Field(default=1, gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def check_bounds(self):
        if self.min is not None and self.max is not None and self.max-self.min<self.step:
            raise ValueError("The bracket scale needs at least one step between its bounds.")
        return self


class PaperRangeSettings(HumanizeSchemaBase):
    """A printed scale to mark the low and the high end on."""

    layout: Literal["x", "bubbles"] = "x"
    min: float = 0.0
    max: float = 100.0
    step: float = 1.0

    @model_validator(mode="after")
    def check_bounds(self) -> "PaperRangeSettings":
        if self.min >= self.max:
            raise ValueError("The scale's minimum must be less than its maximum.")
        if not 0 < self.step <= self.max - self.min:
            raise ValueError("The scale needs at least one step between its bounds.")
        return self


class NumericalRangeHumanizeSchema(OptionalQuestionHumanizeSchema):
    """Humanize options for the numerical range question type."""

    paper: Optional[Union[PaperRangeSettings, PaperBracketSettings]] = None
    time_limit: Optional[TimeLimit] = None
    format: NumericalRangeFormatSchema = Field(
        default_factory=NumericalFormatInputSchema
    )
    comment: Optional[CommentConfig] = None
    submitting_indicator: Optional[SubmittingIndicator] = None
    javascript: Optional[QuestionJavaScript] = None


class PydanticHumanizeSchema(QuestionHumanizeSchemaBase):
    """Humanize options for the Pydantic question type.

    No ``optional``: the model says which fields are required. No ``time_limit``
    yet: an answer left incomplete when time runs out fails the model's schema,
    which would leave the respondent unable to continue.
    """

    comment: Optional[CommentConfig] = None
    submitting_indicator: Optional[SubmittingIndicator] = None
    javascript: Optional[QuestionJavaScript] = None


class RandomHumanizeSchema(QuestionHumanizeSchemaBase):
    """Humanize options for the random question type (none).

    Like compute, a random question is answered by the server (a draw between 0
    and 1, no LLM) and never reaches a page, so it has no per-question options and
    no ``submitting_indicator``.
    """

    pass


class GroupRankHumanizeSchema(OptionalQuestionHumanizeSchema):
    """Presentation of the unassigned pool and named groups."""

    columns: Literal[1, 2] = 1
    prompt_content: Optional[list[Union[str, PromptElement]]] = None
    choice_content: Optional[dict[str, list[Union[str, PromptElement]]]] = None
    group_content: Optional[dict[str, list[Union[str, PromptElement]]]] = None


class RankHumanizeSchema(OptionalQuestionHumanizeSchema):
    """Humanize options for the rank question type."""

    initial_ranking: Literal["display_order", "empty"] = "display_order"
    paper: Optional[PaperRankSettings] = None
    time_limit: Optional[TimeLimit] = None
    comment: Optional[CommentConfig] = None
    submitting_indicator: Optional[SubmittingIndicator] = None
    javascript: Optional[QuestionJavaScript] = None


class TopKHumanizeSchema(OptionalQuestionHumanizeSchema):
    """Humanize options for the top k question type."""

    time_limit: Optional[TimeLimit] = None
    comment: Optional[CommentConfig] = None
    submitting_indicator: Optional[SubmittingIndicator] = None
    javascript: Optional[QuestionJavaScript] = None


class URLHumanizeSchema(OptionalQuestionHumanizeSchema):
    """Humanize options for the URL question type."""

    paper: Optional[PaperCharacterSettings] = None
    time_limit: Optional[TimeLimit] = None
    comment: Optional[CommentConfig] = None
    submitting_indicator: Optional[SubmittingIndicator] = None
    javascript: Optional[QuestionJavaScript] = None


class YesNoHumanizeSchema(OptionalQuestionHumanizeSchema):
    """Humanize options for the yes/no question type."""

    time_limit: Optional[TimeLimit] = None
    format: MCSubclassFormatSchema = Field(default_factory=MCSubclassFormatSchema)
    comment: Optional[CommentConfig] = None
    submitting_indicator: Optional[SubmittingIndicator] = None
    javascript: Optional[QuestionJavaScript] = None


class YouTubePlayer(HumanizeSchemaBase):
    """Render a single YouTube embed URL from the resolved message text."""

    autoplay: StrictBool = False
    controls: StrictBool = True
    rel: StrictBool = True
    allow_fullscreen: StrictBool = True
    disable_pointer: StrictBool = False
    disable_keyboard: StrictBool = False
    hide_annotations: StrictBool = False
    modest_branding: StrictBool = False


class SurveyMessageHumanizeSchema(QuestionHumanizeSchemaBase):
    """Humanize marker for a display-only SurveyMessage.

    A message asks nothing, so it exposes no input-oriented configuration: no
    ``optional``, no comment field, no submitting indicator. The client chooses
    Continue or Finish from the message's position in the survey.

    A message may run a JavaScript hook or require Turnstile verification
    before a human respondent can continue past its page.
    """

    prompt_content: Optional[list[Union[str, PromptElement]]] = None
    show_prompt_image: Optional[bool] = None
    completion_code_provider: Optional[Literal["turkprime"]] = None
    youtube_video: Optional[YouTubePlayer] = None
    media_player: Optional[MediaPlayer] = None
    human_verification: Optional[Literal["turnstile"]] = None
    javascript: Optional[QuestionJavaScript] = None


HumanizeQuestionSchema = Union[
    SideBySideHumanizeSchema,
    FreeTextHumanizeSchema,
    BudgetHumanizeSchema,
    DistributionHumanizeSchema,
    DrawingHumanizeSchema,
    DropdownHumanizeSchema,
    CheckboxHumanizeSchema,
    CheckboxMatrixHumanizeSchema,
    CheckboxWithOtherHumanizeSchema,
    ComputeHumanizeSchema,
    DateHumanizeSchema,
    DateTimeHumanizeSchema,
    DemandHumanizeSchema,
    DetectAIHumanizeSchema,
    DictHumanizeSchema,
    EditHumanizeSchema,
    EmailHumanizeSchema,
    FileUploadHumanizeSchema,
    ImageClickHumanizeSchema,
    ImageGenerationHumanizeSchema,
    InterviewHumanizeSchema,
    LikertHumanizeSchema,
    LinearScaleHumanizeSchema,
    ListHumanizeSchema,
    MatrixHumanizeSchema,
    MultipleChoiceHumanizeSchema,
    MultipleChoiceWithOtherHumanizeSchema,
    NumericalHumanizeSchema,
    NumericalRangeHumanizeSchema,
    PydanticHumanizeSchema,
    RandomHumanizeSchema,
    RankHumanizeSchema,
    GroupRankHumanizeSchema,
    TopKHumanizeSchema,
    URLHumanizeSchema,
    YesNoHumanizeSchema,
    SurveyMessageHumanizeSchema,
]


class HumanizeSchema(HumanizeSchemaBase):
    """Humanize options per question; maps question names to their schema."""

    questions: dict[str, HumanizeQuestionSchema] = {}
    survey: Optional[SurveyHumanizeSchema] = None

    @model_validator(mode="after")
    def unique_drill_down_export_columns(self):
        columns = set()
        for settings in self.questions.values():
            fmt = getattr(settings, "format", None)
            if isinstance(fmt, DrillDownFormat) and fmt.source:
                if columns.intersection(fmt.source.columns):
                    raise ValueError("Drill-down export columns must be distinct across questions")
                columns.update(fmt.source.columns)
        return self



# Map each EDSL question_type to the humanize schema class that must be used
# for that question. Validation uses this to model_validate each schema entry
# against the correct class.
QUESTION_TYPE_TO_HUMANIZE_CLASS: Dict[str, Type[BaseModel]] = {
    "free_text": FreeTextHumanizeSchema,
    "budget": BudgetHumanizeSchema,
    "distribution": DistributionHumanizeSchema,
    "drawing": DrawingHumanizeSchema,
    "dropdown": DropdownHumanizeSchema,
    "checkbox": CheckboxHumanizeSchema,
    "checkbox_matrix": CheckboxMatrixHumanizeSchema,
    "checkbox_with_other": CheckboxWithOtherHumanizeSchema,
    "compute": ComputeHumanizeSchema,
    "date": DateHumanizeSchema,
    "date_time": DateTimeHumanizeSchema,
    "demand": DemandHumanizeSchema,
    "detect_ai": DetectAIHumanizeSchema,
    "dict": DictHumanizeSchema,
    "edit": EditHumanizeSchema,
    "email": EmailHumanizeSchema,
    "file_upload": FileUploadHumanizeSchema,
    "image_click": ImageClickHumanizeSchema,
    "image_generation": ImageGenerationHumanizeSchema,
    "interview": InterviewHumanizeSchema,
    "likert_five": LikertHumanizeSchema,
    "linear_scale": LinearScaleHumanizeSchema,
    "list": ListHumanizeSchema,
    "matrix": MatrixHumanizeSchema,
    "side_by_side": SideBySideHumanizeSchema,
    "multiple_choice": MultipleChoiceHumanizeSchema,
    "multiple_choice_with_other": MultipleChoiceWithOtherHumanizeSchema,
    "numerical": NumericalHumanizeSchema,
    "numerical_range": NumericalRangeHumanizeSchema,
    "pydantic": PydanticHumanizeSchema,
    "random": RandomHumanizeSchema,
    "rank": RankHumanizeSchema,
    "group_rank": GroupRankHumanizeSchema,
    "top_k": TopKHumanizeSchema,
    "url": URLHumanizeSchema,
    "yes_no": YesNoHumanizeSchema,
    "survey_message": SurveyMessageHumanizeSchema,
}


def attention_check_sampling_error(question_name: str) -> str:
    """Why an attention check can't sit on a question that samples its options."""
    return (
        f"Question {question_name!r} has an attention check (select_exact_answer) and "
        "samples its options (option_sample_size). The sample may leave out the "
        "expected answer, so a respondent shown that sample could not answer it. "
        "Remove one of the two."
    )


def _validate_attention_check_sampling(
    question_name: str,
    question: "QuestionBase",
    question_schema: Any,
) -> None:
    """Refuse an attention check on a question that samples its options.

    Coop refuses the same combination when an attempt opens, so a survey that
    gains it after publishing stops taking respondents rather than trapping them.
    """
    custom_validation = getattr(question_schema, "custom_validation", None)
    if getattr(custom_validation, "select_exact_answer", None) and (
        getattr(question, "option_sample_size", None) is not None
    ):
        raise HumanizeSchemaValidationError(
            attention_check_sampling_error(question_name)
        )


def resolve_review_answer(sources, answers, options):
    """Find the most recent submitted answer, even if a later visit was skipped."""
    answer = next((answers[name] for name in sources if name in answers), None)
    if isinstance(answer, str) and isinstance(options, list) and options.count(answer) == 1:
        return answer
    return None


def validate_budget_sliders(questions, configs):
    """Every handle names one option, even if the served options shuffle."""
    for question in questions:
        if not isinstance(question, dict) or question.get("question_type") != "budget":
            continue
        name = question.get("question_name")
        entry = configs.get(name)
        if not isinstance(entry, dict) or entry.get("budget_slider_positions") is None:
            continue
        positions = entry["budget_slider_positions"]
        options = question.get("question_options")
        total = question.get("budget_sum")
        if (
            not isinstance(options, list) or not options
            or not all(isinstance(o, str) for o in options)
            or len(set(options)) != len(options) or not isinstance(positions, dict)
            or set(positions) != set(options)
        ):
            raise ValueError(f"Budget sliders for {name!r} need one position per option.")
        if (
            type(total) not in (int, float) or not 0 < total <= 2**53 - 1 or int(total) != total
            or any(type(v) is not int or not 0 <= v <= total for v in positions.values())
        ):
            raise ValueError(f"Budget sliders for {name!r} need whole values from zero to a positive whole total.")
        low = question.get("min_value") or 0
        high = question.get("max_value")
        if any(v < low or (high is not None and v > high) for v in positions.values()):
            raise ValueError(f"Budget sliders for {name!r} must start within the per-option limits.")


def validate_numeric_rows(questions, groups, configs, presentation):
    """Numerical inputs sharing a heading must be contiguous on one page."""
    rows = defaultdict(list)
    for name, config in configs.items():
        fmt = config.get("format") if isinstance(config, dict) else None
        if isinstance(fmt, dict) and fmt.get("type") == "numeric_row":
            row = NumericalRowSchema.model_validate(fmt)
            if not row.group.strip() or not row.label.strip():
                raise ValueError(f"Numeric row {name!r} needs a group and label.")
            rows[row.group].append((name, row))
    if not rows:
        return
    items = {q["question_name"]: (i, q) for i, q in enumerate(questions)
             if isinstance(q, dict) and q.get("question_name")}
    for group, members in rows.items():
        if presentation != "group":
            raise ValueError(f"Numeric rows in {group!r} need group presentation.")
        indices = []
        settings = set()
        for name, row in members:
            i, q = items.get(name, (-1, {}))
            if q.get("question_type") != "numerical":
                raise ValueError(f"Expected a numerical question for row {name!r}.")
            if q.get("not_applicable_label"):
                raise ValueError(f"Numeric row {name!r} cannot include a nonnumeric option.")
            indices.append(i)
            settings.add((row.heading, row.layout, row.show_total, row.at_least_one_min))
        if len(settings) != 1:
            raise ValueError(f"Numeric rows in {group!r} need the same heading, layout, total setting and minimum.")
        minimum = members[0][1].at_least_one_min
        if minimum is not None and (len(indices) < 2 or all(
            items[name][1].get("max_value") is not None and items[name][1]["max_value"] < minimum
            for name, _ in members
        )):
            raise ValueError(f"Numeric group {group!r} needs multiple rows and a reachable minimum.")
        first, last = min(indices), max(indices)
        if last - first + 1 != len(members) or not any(
            a <= first and last <= b for a, b in groups.values()
        ):
            raise ValueError(f"Numeric rows in {group!r} must be adjacent on one page.")


def validate_matrix_row_text_questions(questions, groups, configs, presentation):
    """Check paired questions against the complete survey in EDSL and Coopr."""
    items = {q["question_name"]: (i, q) for i, q in enumerate(questions)
             if isinstance(q, dict) and q.get("question_name")}
    paired = set()
    for name, config in configs.items():
        if not isinstance(config, dict) or config.get("row_text_questions") is None:
            continue
        rows = config["row_text_questions"]
        if name not in items or not rows or presentation != "group":
            raise ValueError(f"Question {name!r} needs row inputs and group presentation.")
        index, matrix = items[name]
        if (
            matrix.get("question_type") not in ("matrix", "checkbox_matrix", "budget")
            or (config.get("format") or {}).get("type", "table") != "table"
        ):
            raise ValueError(f"Question {name!r} needs a matrix table or budget for row text questions.")
        budget = matrix.get("question_type") == "budget"
        keys = matrix.get("question_options" if budget else "question_items")
        if isinstance(keys, str) and not budget:
            keys = matrix.get("item_labels")
        pages = [bounds for bounds in groups.values() if bounds[0] <= index <= bounds[1]]
        if len(pages) != 1 or not isinstance(keys, (list, dict)):
            raise ValueError(f"Question {name!r} needs a single page and stable row keys.")
        for key, target in rows.items():
            if key not in keys or isinstance(keys, list) and keys.count(key) != 1:
                raise ValueError(f"Unknown or ambiguous row {key!r} in question {name!r}.")
            other, question = items.get(target, (-1, {}))
            if (
                target in paired or question.get("question_type") != "free_text"
                or not index < other <= pages[0][1]
            ):
                raise ValueError(
                    f"Row {key!r} needs its own free_text question after {name!r} on the same page."
                )
            settings = configs.get(target) or {}
            if any(settings.get(k) for k in ("comment", "javascript", "time_limit", "submitting_indicator")):
                raise ValueError(f"Row text question {target!r} has standalone-only settings.")
            paired.add(target)


def validate_text_prefill(name, prefill, questions):
    """Only earlier free text or computed scalar values can supply an editable start."""
    if prefill.source != "answer":
        return
    for item in questions:
        if item.get("question_name") == name:
            break
        if item.get("question_name") == prefill.value and (
            item.get("question_type") == "free_text"
            or (item.get("question_type") == "compute" and item.get("result_type", "auto") in ("text", "auto"))
        ):
            return
    raise ValueError(f"{name}: initial_text requires an earlier free-text answer or scalar compute")


def validate_preselection_sources(name, sources, questions):
    """Check the declared order and choice inventories before enabling answer review."""
    if len(set(sources)) != len(sources):
        raise ValueError(f"{name}: preselect_from repeats a question")
    earlier = {}
    for question in questions:
        if question.get("question_name") == name:
            options = question.get("question_options")
            if (not isinstance(options, list) or not options
                    or not all(isinstance(key, str) and "{" not in key and "}" not in key
                               for key in options)
                    or question.get("option_sample_size")):
                raise ValueError(f"{name}: preselect_from requires fixed choices")
            for source in sources:
                prior = earlier.get(source, {})
                if (prior.get("question_type") != "multiple_choice"
                        or prior.get("question_options") != options
                        or prior.get("option_labels") != question.get("option_labels")
                        or prior.get("option_sample_size")):
                    raise ValueError(f"{name}: {source!r} must be an earlier multiple-choice question with matching options")
            return
        earlier[question.get("question_name")] = question
    raise ValueError(f"Missing preselection target {name!r}")


def validate_bipolar_matrix(question, config):
    """Check static row identities, endpoint captions and incompatible controls."""
    def get(key):
        return question.get(key) if isinstance(question, dict) else getattr(question, key, None)

    rows, options, cells = get("question_items"), get("question_options"), get("cell_labels")
    if (not isinstance(rows, list) or not rows or not isinstance(options, list) or len(options) < 2
            or not all(isinstance(r, str) and r.strip() for r in rows)
            or len(set(rows)) != len(rows) or not isinstance(cells, dict) or set(cells) != set(rows)):
        raise ValueError("A bipolar matrix needs static rows and cell_labels for every row.")
    if (get("item_content") or get("require_all_columns")
            or get("unique_columns") or get("neutral_option") is not None
            or config.hot_spot or config.text_highlight or config.row_text_questions):
        raise ValueError("Bipolar endpoints cannot replace other matrix controls or row media.")


def _validate_preselection_targets(
    question_name: str,
    question: QuestionBase,
    question_schema: BaseModel,
) -> None:
    """Reject a preselection naming a column the question does not have.

    Only checkable when ``question_options`` is a literal list. A matrix whose
    columns are a template string has nothing to compare against until a
    respondent has answered the question they pipe from, so the mismatch is left
    to the runtime miss policy — which fills nothing and raises nothing, because a
    survey must not fail in front of a respondent over it.

    That policy is exactly why this check earns its place: where the columns *are*
    literal, a typo would otherwise be a silent no-op that previews fine and
    preselects nothing in the field.
    """
    if isinstance(question_schema, MatrixHumanizeSchema) and question_schema.text_highlight is not None:
        try:
            question_schema.text_highlight.validate_matrix(
                getattr(question, "question_items", None), getattr(question, "question_options", None),
                getattr(question, "neutral_option", None), question_schema,
            )
        except ValueError as exc:
            raise HumanizeSchemaValidationError(f"{question_name}: {exc}") from exc
    if isinstance(question_schema, MatrixHumanizeSchema) and question_schema.hot_spot is not None:
        try:
            question_schema.hot_spot.validate_ratings(
                getattr(question, "question_items", None), getattr(question, "question_options", None),
                getattr(question, "neutral_option", None), question_schema,
            )
        except ValueError as exc:
            raise HumanizeSchemaValidationError(f"{question_name}: {exc}") from exc
    if isinstance(question_schema, CheckboxHumanizeSchema):
        options = question.question_options
        if question_schema.hot_spot is not None:
            try:
                question_schema.hot_spot.validate_options(options)
            except ValueError as exc:
                raise HumanizeSchemaValidationError(f"{question_name}: {exc}") from exc
        selected = question_schema.preselected_options
        if getattr(question, "option_sample_size", None) is not None and (selected or question_schema.hot_spot):
            raise HumanizeSchemaValidationError(
                f"{question_name}: checkbox sampling cannot guarantee preselected options or hot spot regions."
            )
        if selected:
            if not isinstance(options, list) or any(options.count(label) != 1 for label in selected):
                raise HumanizeSchemaValidationError(
                    f"{question_name}: preselected_options must match unique checkbox labels."
                )
            maximum = getattr(question, "max_selections", None)
            if isinstance(maximum, int) and len(selected) > maximum:
                raise HumanizeSchemaValidationError(
                    f"{question_name}: preselected_options exceeds max_selections."
                )
        return
    if isinstance(question_schema, MultipleChoiceHumanizeSchema):
        selected = question_schema.preselected_option
        options = getattr(question, "question_options", None)
        if isinstance(question_schema.format, DrillDownFormat):
            try:
                question_schema.format.validate_options(options)
            except ValueError as exc:
                raise HumanizeSchemaValidationError(f"{question_name}: {exc}") from exc
        if selected is not None and isinstance(options, list) and options.count(selected) != 1:
            raise HumanizeSchemaValidationError(
                f"Preselected option {selected!r} must match one option in question {question_name!r}."
            )
        return
    preselection = getattr(question_schema, "preselection", None)
    if preselection is None:
        return
    options = getattr(question, "question_options", None)
    if not isinstance(options, list):
        return
    option_texts = {str(option) for option in options}
    for position, rule in enumerate(preselection.rules):
        if rule.option.type == "text" and rule.option.value not in option_texts:
            raise HumanizeSchemaValidationError(
                f"Preselection rule {position + 1} for question {question_name!r} "
                f"names option {rule.option.value!r}, which is not one of that "
                "question's options."
            )


MAX_STARS = 10


def _validate_stars_format(
    question_name: str,
    question: QuestionBase,
    question_schema: BaseModel,
    *,
    reverses_scale: bool,
) -> None:
    """Refuse stars for a scale that a count of stars would misrepresent."""
    if not isinstance(question_schema, LinearScaleHumanizeSchema):
        return
    if question_schema.format.type != "stars":
        return
    options = question.question_options
    # The answer is the number of filled stars, so the options have to count up.
    if (
        not isinstance(options, list)
        or not options
        or options not in (list(range(len(options))), list(range(1, len(options) + 1)))
        or not 1 <= options[-1] <= MAX_STARS
    ):
        raise HumanizeSchemaValidationError(
            f"Question {question_name!r} can't be shown as stars. Its options must be "
            f"whole numbers that count up from 0 or 1 to at most {MAX_STARS}, written "
            "out in the question. Change question_options or use another format."
        )
    if reverses_scale:
        raise HumanizeSchemaValidationError(
            f"Question {question_name!r} has its scale direction randomized, which the "
            "stars format can't show. Remove it from randomize_scale_direction() or use "
            "another format."
        )


def _validate_matrix_format(
    question_name: str,
    question: QuestionBase,
    question_schema: BaseModel,
    *,
    shuffles_columns: bool,
) -> None:
    """Refuse a format that can't show this question as its author wrote it."""
    if not isinstance(question_schema, MatrixHumanizeSchema):
        return
    cell_labels = getattr(question, "cell_labels", None)
    if question_schema.format.type in ("drag_drop", "drag_and_drop") and cell_labels:
        # It has no cells, and dropping the text silently would change the question.
        raise HumanizeSchemaValidationError(
            f"Question {question_name!r} has cell labels, which the drag_and_drop "
            "format can't show. Remove cell_labels or use another format."
        )
    if question_schema.format.type == "bipolar":
        _validate_bipolar_matrix(
            question_name, question, cell_labels or {}, shuffles_columns
        )
        try:
            validate_bipolar_matrix(question, question_schema)
        except ValueError as exc:
            raise HumanizeSchemaValidationError(f"{question_name}: {exc}") from exc


def _validate_bipolar_matrix(
    question_name: str,
    question: QuestionBase,
    cell_labels: Dict[str, Dict[str, str]],
    shuffles_columns: bool,
) -> None:
    rows, columns = question.question_items, question.question_options
    if isinstance(columns, list) and len(columns) < 2:
        raise HumanizeSchemaValidationError(
            f"Question {question_name!r} needs at least two columns for the bipolar "
            "format."
        )
    if not cell_labels or not isinstance(rows, list) or not isinstance(columns, list):
        raise HumanizeSchemaValidationError(
            f"Question {question_name!r} needs cell_labels for the bipolar format, "
            "with text for the first and last column of every row."
        )
    first, *middle, last = columns
    for row in rows:
        labels = cell_labels.get(row, {})
        if not all(labels.get(end, "").strip() for end in (first, last)):
            raise HumanizeSchemaValidationError(
                f"Question {question_name!r} needs cell_labels for columns {first!r} "
                f"and {last!r} of row {row!r}. The bipolar format shows them as the "
                "ends of the scale."
            )
        if any(labels.get(column, "").strip() for column in middle):
            raise HumanizeSchemaValidationError(
                f"Question {question_name!r} has cell labels between the ends of row "
                f"{row!r}, which the bipolar format can't show. Label only columns "
                f"{first!r} and {last!r}, or use another format."
            )
    if shuffles_columns:
        # The columns only mean something in order: an answer picked for being near
        # "Fast" could be saved as one that means slow.
        raise HumanizeSchemaValidationError(
            f"Question {question_name!r} shuffles its columns, so the bipolar format "
            "can't show them as a scale. Remove it from questions_to_randomize or use "
            "another format."
        )


def _is_background_question(question: Any) -> bool:
    """Whether a question is answered by the server rather than the respondent.

    Thinking, compute, random, image generation and detect AI questions run without
    the respondent and are never rendered to one, so a group made up entirely of
    them is never shown as a page.
    """
    return isinstance(question, QuestionBase) and (
        getattr(question, "_is_thinking_question", False)
        or isinstance(
            question,
            (
                QuestionCompute,
                QuestionDetectAI,
                QuestionImageGeneration,
                QuestionRandom,
            ),
        )
    )


def timer_slot_pages(slot, group, order, pages, reserved):
    """Validate all possible bindings, including collisions after permutation.

    Called by EDSL and Coopr before a draw exists. Each slot timer owns its
    pool's pages exclusively. A visit on a skipped page records nothing.
    """
    pools = [
        block["questions"] for block in (order or {}).get("blocks", [])
        if block.get("fixed_page_slots") is True and block.get("method") == "permute"
        and slot in block.get("questions", [])
    ]
    if len(pools) != 1 or slot not in pages.get(group, ()):
        raise ValueError("A timer slot must belong to its declared group and one fixed-page shuffle.")
    pool = pools[0]
    targets = set()
    for name in pool:
        matches = [key for key, members in pages.items() if name in members]
        if len(matches) != 1:
            raise ValueError("Each possible timer slot must belong to one named group.")
        targets.add(matches[0])
    if targets & reserved:
        raise ValueError("Another timer can land on the same shuffled page.")
    reserved.update(targets)
    return targets


def _validate_page_timers(survey: Survey, schema: HumanizeSchema) -> None:
    settings = schema.survey
    if not settings or not settings.page_timers:
        return
    grouped = settings.presentation == "group"
    questions = survey.question_names_to_questions()
    item_names = {item.name for item in survey.recombined_questions_and_instructions()}
    reserved = {
        t.page.group for t in settings.page_timers
        if isinstance(t.page, GroupPage) and not t.slot_question
    }
    for timer in settings.page_timers:
        if isinstance(timer.page, GroupPage):
            if not grouped or timer.page.group not in survey.question_groups:
                raise HumanizeSchemaValidationError(
                    f"Timer {timer.key!r} requires a rendered group page named {timer.page.group!r}."
                )
            start, end = survey.question_groups[timer.page.group]
            members = survey.questions[start : end + 1]
            if timer.slot_question:
                pages = {
                    key: survey.question_names[a:b+1]
                    for key, (a, b) in survey.question_groups.items()
                }
                try:
                    targets = timer_slot_pages(
                        timer.slot_question, timer.page.group, survey.question_order, pages, reserved,
                    )
                except ValueError as exc:
                    raise HumanizeSchemaValidationError(str(exc)) from exc
                members = [questions[name] for key in targets for name in pages[key]]
        else:
            item = questions.get(timer.page.question)
            if grouped or not isinstance(item, QuestionBase):
                raise HumanizeSchemaValidationError(
                    f"Timer {timer.key!r} requires a rendered question page named {timer.page.question!r}."
                )
            members = [item]
        conditions = [timer.when_served] if timer.when_served else timer.when_none_served or []
        if any(
            name in settings.in_page_conditions
            or not any(q.question_name == name and not _is_background_question(q) for q in members)
            for name in conditions
        ):
            raise HumanizeSchemaValidationError(
                f"Timer {timer.key!r} requires a foreground member determined at page load."
            )
        if all(_is_background_question(q) for q in members):
            raise HumanizeSchemaValidationError(
                f"Timer {timer.key!r} requires a page shown to a respondent."
            )
        for question in members:
            config = schema.questions.get(question.question_name)
            if question.question_type == "interview" or getattr(
                config, "time_limit", None
            ):
                raise HumanizeSchemaValidationError(
                    f"Timer {timer.key!r} conflicts with an interview or a question time limit."
                )
        for metric in [*timer.metrics, "visit"]:
            field = f"timing_{timer.key}_{metric}"
            if field in item_names:
                raise HumanizeSchemaValidationError(
                    f"Timer {timer.key!r} would overwrite survey item {field!r}."
                )


def _validate_group_presentation(survey: Survey) -> None:
    """Check the survey can actually be presented one question group per page.

    Only meaningful under ``presentation: "group"``; by default each question is
    its own page and ``question_groups`` does not affect what is served.

    Every rule here guards a failure that is otherwise silent in front of a
    respondent — a question that never appears, an instruction nobody reads, a
    page that cannot be submitted. They are raised here, while the author is still
    at their keyboard and the survey has no responses, rather than left for the
    survey platform to absorb at render time.
    """
    groups = survey.question_groups
    if not groups:
        raise HumanizeSchemaValidationError(
            "Humanize schema sets presentation to 'group', but this survey has no "
            "question groups, so there is nothing to page by. Call "
            "survey.create_allowable_groups(...) or survey.add_question_group(...) "
            "first, or drop the presentation setting."
        )

    ordered = sorted(
        ((name, start, end) for name, (start, end) in groups.items()),
        key=lambda group: group[1],
    )
    question_count = len(survey.questions)

    def members_of(start: int, end: int) -> list:
        """The survey questions a group's range covers."""
        return [
            survey.questions[index]
            for index in range(max(start, 0), min(end, question_count - 1) + 1)
        ]

    # Which group owns each question. A range may deliberately run past the last
    # question to pull in a trailing instruction (see below), so an index beyond
    # the survey is not evidence of anything and is simply ignored.
    owners: Dict[int, list] = {index: [] for index in range(question_count)}
    for name, start, end in ordered:
        for index in range(max(start, 0), min(end, question_count - 1) + 1):
            owners[index].append(name)

    uncovered = [index for index, names in owners.items() if not names]
    if uncovered:
        shown = ", ".join(
            repr(survey.questions[index].question_name) for index in uncovered[:5]
        )
        more = "" if len(uncovered) <= 5 else f", and {len(uncovered) - 5} more"
        raise HumanizeSchemaValidationError(
            f"Question groups do not cover every question: {shown}{more} "
            f"belong{'s' if len(uncovered) == 1 else ''} to no group. A question "
            "outside every group is never served and is recorded as skipped, so it "
            "would drop out of the survey without anything being raised."
        )

    # Overlaps do not duplicate a question — a group's start is clamped to wherever
    # the respondent actually is, so a shared question is served once, with whichever
    # group starts earlier. What they do instead is repaginate the survey: the other
    # group can be left with nothing to serve and produce no page at all. Where two
    # starts tie, the groups are ordered by a stable sort on start index, so the
    # tie-break is the order they sit in the dict — the same two groups added the
    # other way round page the survey differently.
    for index, names in owners.items():
        if len(names) > 1:
            raise HumanizeSchemaValidationError(
                f"Question {survey.questions[index].question_name!r} belongs to more "
                f"than one question group "
                f"({', '.join(repr(name) for name in names)}). The question is not "
                "duplicated — it is served once, with the earlier-starting group — "
                "but the other group can be left serving nothing at all, so the "
                "survey is paged differently from the way these groups read. Give "
                "each question exactly one group."
            )

    # An interview fills the screen and ends itself, so the shared Next button on a
    # group page has no conversation to submit.
    for name, start, end in ordered:
        members = members_of(start, end)
        interviews = [
            question.question_name
            for question in members
            if getattr(question, "question_type", None) == "interview"
        ]
        if interviews and len(members) > 1:
            raise HumanizeSchemaValidationError(
                f"Question group {name!r} puts interview {interviews[0]!r} on a page "
                "with other questions. An interview needs a page of its own — it "
                "fills the screen and ends itself, so a shared Next button has no "
                "conversation to submit. Give it a group holding only that question."
            )

    # Instructions attach to a group by pseudo-index, so one sitting past the last
    # group has no page to land on and is never rendered. The same goes for one
    # attached to a group whose questions are all answered by the server: that group
    # is run and passed over, and the instruction goes with it.
    last_group_end = max(end for _, _, end in ordered)
    background_only_windows = []
    previous_end = -1
    for name, start, end in ordered:
        members = members_of(start, end)
        if members and all(_is_background_question(question) for question in members):
            # The window a group draws instructions from: before the first group, or
            # after the previous one, through to the group's own end.
            background_only_windows.append((name, previous_end, end))
        previous_end = end

    for instruction_name in survey._instruction_names_to_instructions:
        pseudo_index = survey._pseudo_indices.get(instruction_name)
        if pseudo_index is None:
            continue
        if pseudo_index > last_group_end:
            raise HumanizeSchemaValidationError(
                f"Instruction {instruction_name!r} falls after the last question "
                "group, so there is no page for it to appear on and it would never "
                "be shown. Move it inside a group, or use a SurveyMessage question "
                "if it should be the last thing the respondent reads."
            )
        for group_name, window_start, window_end in background_only_windows:
            if window_start < pseudo_index <= window_end:
                raise HumanizeSchemaValidationError(
                    f"Instruction {instruction_name!r} is attached to question group "
                    f"{group_name!r}, whose questions are all answered without the "
                    "respondent. That group is never shown as a page, so the "
                    "instruction would never be read. Move it to a group the "
                    "respondent sees."
                )


def describe_humanize_layout(survey: Survey, schema: Dict[str, Any]) -> dict:
    """Describe one pass through a validated survey before respondent-specific routing."""
    from bisect import bisect_left
    from ..instructions import ChangeInstruction, Instruction

    settings = SurveyHumanizeSchema.model_validate(schema.get("survey") or {})
    grouped = settings.presentation == "group"
    groups = survey._navigator._ordered_question_groups() if grouped else []
    ends = [end for _, _, end in groups]
    pages = []
    for item in survey.recombined_questions_and_instructions():
        if isinstance(item, ChangeInstruction) or _is_background_question(item):
            continue
        # Group bounds index questions. An instruction between two groups
        # belongs to the following group, as in the survey navigator.
        group = None
        if grouped:
            group = groups[bisect_left(ends, survey._pseudo_indices[item.name])][0]
        if not grouped or not pages or pages[-1]["group"] != group:
            pages.append({"group": group, "question_names": [], "instruction_names": []})
        if isinstance(item, Instruction):
            pages[-1]["instruction_names"].append(item.name)
        else:
            pages[-1]["question_names"].append(item.question_name)

    assistant = settings.assistant
    permissions = {"enabled": False, "can_fill_answers": False}
    if assistant is not None:
        permissions.update(
            enabled=assistant.enabled,
            role=assistant.role,
            presentation=assistant.presentation.type,
            can_fill_answers=assistant.enabled and assistant.can_fill_answers,
            question_overrides={
                name: override.model_dump(include={"chat", "context", "fillable"})
                for name, override in assistant.question_overrides.items()
            },
        )
        if assistant.question_overrides:
            permissions["question_override_scope"] = (
                "question_overrides includes defaults for omitted fields. A false chat or context "
                "on any item applies to its entire screen. Read pages[].assistant for the resolved "
                "settings. An item with fillable=true still requires survey-wide can_fill_answers."
            )
        if assistant.enabled:
            questions = survey.question_names_to_questions()
            overrides = assistant.question_overrides
            for page in pages:
                names = page["question_names"] + page["instruction_names"]
                chat_off = [n for n in names if n in overrides and not overrides[n].chat]
                context_off = [n for n in names if n in overrides and not overrides[n].context]
                interviews = [n for n in page["question_names"] if questions[n].question_type == "interview"]
                page["assistant"] = {
                    "chat": not (chat_off or interviews),
                    "context": not context_off,
                    "chat_disabled_by": chat_off,
                    "context_excluded_by": context_off,
                    "interview_questions": interviews,
                }
    return {
        "scope": "One pass before skip rules and scenario repetition.",
        "presentation": settings.presentation,
        "page_count": len(pages),
        "pages": pages,
        "assistant": permissions,
    }


def _slider_answer_warnings(question, slider: NumericalScaleFormatSchema) -> list[str]:
    """Report actual selectable values outside static, enforced numerical bounds."""
    from fractions import Fraction
    from math import isfinite

    if isinstance(slider, NumericalFormatSliderSchema) and slider.tick_values is not None:
        # Every value has already passed the numerical question's constraints.
        return []
    if question.permissive:
        return []
    if not all(isfinite(value) for value in (slider.min, slider.max, slider.step)):
        return [f"{question.question_name}: specify finite {slider.type} endpoints and step."]
    # The browser's range input starts its grid at min. A displayed maximum
    # between grid points is not an answer the respondent can select.
    first, limit, step = (Fraction(str(v)) for v in (slider.min, slider.max, slider.step))
    last = first + ((limit - first) // step) * step
    messages = []
    for endpoint, bound, side in (
        (first, question.min_value, "minimum"),
        (last, question.max_value, "maximum"),
    ):
        # Templated bounds depend on the respondent's scenario or earlier answers.
        if not isinstance(bound, (int, float)) or (isinstance(bound, float) and not isfinite(bound)):
            continue
        threshold = bound if isinstance(bound, int) else Fraction(str(bound))
        outside = endpoint < threshold if side == "minimum" else endpoint > threshold
        if outside:
            value = int(endpoint) if endpoint.denominator == 1 else float(endpoint)
            messages.append(
                f"{question.question_name}: the {slider.type} offers {value}, outside the "
                f"question's {side} of {bound}. Adjust the {slider.type} {side} or review "
                "the questionnaire's answer bounds."
            )
    return messages


def with_native_question_defaults(survey, schema):
    """Supply native settings that the human runner reads from its question config."""
    defaults = {}
    for question in survey.questions:
        if question.question_type == "rank" and question.choice_fields:
            raise HumanizeSchemaValidationError(
                f"{question.question_name}: Humanize cannot collect per-choice rank values"
            )
        if (
            question.question_type in ("checkbox", "checkbox_with_other")
            and question.exclusive_options
        ):
            defaults[question.question_name] = {
                "exclusive_options": question.exclusive_options
            }
        elif question.question_type == "matrix" and question.allow_partial and not question.require_all_columns:
            defaults[question.question_name] = {"optional": True}
    if not defaults:
        return schema
    schema = schema or {}
    questions = dict(schema.get("questions") or {})
    for name, fields in defaults.items():
        questions[name] = {**fields, **questions.get(name, {})}
    return {**schema, "questions": questions}


# Answered without the respondent. Compute questions are too, but support shared state.
_BACKGROUND_TYPES = {"detect_ai", "image_generation", "random"}


def refuse_unsupported_state(
    survey: Survey, humanize_schema: Optional[Dict[str, Any]] = None
) -> None:
    """Refuse a survey whose shared state Humanize can't run yet."""
    phases = (survey._state_reads, survey._state_before_writes, survey._state_writes)
    anchors = {name for phase in phases for name in phase}
    if not anchors:
        return
    schema = humanize_schema or {}

    def refuse(problem: str, names: list[str], advice: str = "") -> None:
        raise HumanizeSchemaValidationError(
            f"Humanize does not support shared state {problem} yet "
            f"({', '.join(names)}).{advice}"
        )

    if (schema.get("survey") or {}).get("presentation") == "group":
        questions = survey.questions
        compute_pages = {
            questions[start].question_name
            for start, end in survey.question_groups.values()
            if start == end and questions[start].question_type == "compute"
        }
        shared = anchors - compute_pages
        if survey.question_groups and shared:
            refuse(
                "on grouped pages",
                sorted(shared),
                " Set presentation to 'question', or put each state step on a compute "
                "question in a group of its own.",
            )
    interviews = [
        q.question_name for q in survey.questions if q.question_type == "interview"
    ]
    if interviews:
        refuse("in a survey with interview questions", interviews)
    background = [
        q.question_name
        for q in survey.questions
        if getattr(q, "_is_thinking_question", False)
        or q.question_type in _BACKGROUND_TYPES
    ]
    if background:
        refuse(
            "in a survey with thinking, image generation, AI detection or random "
            "questions",
            background,
        )
    timed = [
        name
        for name, entry in (schema.get("questions") or {}).items()
        if (entry or {}).get("time_limit")
    ]
    if timed:
        refuse("in a survey with question time limits", timed)

    steps = [step for phase in phases for anchor in phase.values() for step in anchor]
    definitions = {step.state_id: step.definition for step in steps}
    if len(definitions) > 1:
        refuse(
            "across more than one state map",
            [" + ".join(d.machines) for d in definitions.values()],
            " Put the machines in one SharedState.",
        )
    from ..sharedstate.dsl_runtime import default_runtime

    runtime = default_runtime()
    for definition in definitions.values():
        for machine in definition.machines.values():
            try:
                machine.validate()
                runtime.initial_state(machine)
            except (TypeError, ValueError) as exc:
                raise HumanizeSchemaValidationError(
                    f"Humanize cannot run shared-state machine {machine.name!r}: {exc}"
                ) from exc


def validate_humanize_schema(
    survey: Survey,
    humanize_schema: Dict[str, Any],
    *,
    warnings: Optional[list[str]] = None,
) -> None:
    """
    Validate a humanize schema against the survey.

    Pass a list to collect advisory diagnostics about slider answers and assistant overrides.

    Validates overall structure with HumanizeSchema, then for each question in
    the schema validates that entry with the humanize model class for that
    question's type (e.g. free_text -> FreeTextHumanizeSchema).     Raises HumanizeSchemaValidationError if the schema is invalid, references a
    question not in the survey, an instruction, or an unsupported question type,
    or if a question's entry does not validate against the correct model.
    """
    try:
        validated_schema = HumanizeSchema.model_validate(humanize_schema)
    except ValidationError as e:
        raise HumanizeSchemaValidationError(str(e)) from e

    questions: Dict[str, QuestionType] = survey.question_names_to_questions()
    if warnings is not None and any(
        getattr(q, "question_type", None) == "drawing" for q in questions.values()
    ):
        warnings.append(
            "Drawing questions require a Humanize deployment with the drawing "
            "widget. Preview before fielding."
        )
    # Only a schema with paper settings can make a survey unprintable.
    if (humanize_schema.get("survey") or {}).get("paper"):
        from ..surveys.paper import paper_split

        try:
            paper_split(survey, humanize_schema)
        except ValueError as exc:
            raise HumanizeSchemaValidationError(str(exc)) from exc
    assistant = validated_schema.survey.assistant if validated_schema.survey else None
    if warnings is not None and assistant and assistant.question_overrides:
        from difflib import get_close_matches
        from ..instructions import Instruction

        known = set(questions)
        known.update(item.name for item in survey.recombined_questions_and_instructions()
                     if isinstance(item, Instruction))
        for name in sorted(assistant.question_overrides.keys() - known):
            matches = get_close_matches(name, sorted(known), n=1)
            message = f"Assistant override {name!r} matches no survey question or instruction and has no effect."
            if matches:
                message += f" Did you mean {matches[0]!r}?"
            warnings.append(message)
    settings = validated_schema.survey
    if settings and (settings.response_reviews or settings.response_summary_on_exit):
        from .response_reviews import validate_response_reviews

        try:
            validate_response_reviews(survey, settings)
        except ValueError as exc:
            raise HumanizeSchemaValidationError(str(exc)) from exc
    if settings and settings.discard_on_exit:
        from .discard_on_exit import discard_markers

        try:
            discard_markers(survey, settings)
        except ValueError as exc:
            raise HumanizeSchemaValidationError(str(exc)) from exc
    if settings and settings.entry_quota:
        try:
            settings.entry_quota.read_steps(survey)
        except ValueError as exc:
            raise HumanizeSchemaValidationError(str(exc)) from exc
    if settings and settings.in_page_conditions:
        try:
            validate_in_page_conditions(survey, settings.in_page_conditions, settings.presentation)
        except ValueError as exc:
            raise HumanizeSchemaValidationError(str(exc)) from exc
    for policy in (settings.completion_messages, settings.completion_redirects) if settings else ():
        if policy is None:
            continue
        for marker in policy.by_question:
            if not isinstance(questions.get(marker), QuestionCompute):
                raise HumanizeSchemaValidationError(f"Completion marker {marker!r} must be a compute question.")
    for capture in settings.browser_metadata if settings else ():
        if settings.presentation == "group":
            window = survey.question_groups.get(capture.page)
            members = survey.questions[window[0] : window[1] + 1] if window else []
        else:
            members = [questions[capture.page]] if capture.page in questions else []
        if not any(isinstance(q, QuestionBase) and not _is_background_question(q) for q in members):
            raise HumanizeSchemaValidationError(f"Browser metadata needs a visible page: {capture.page!r}")
        if capture.storage_name in questions:
            raise HumanizeSchemaValidationError(f"Browser metadata collides with question {capture.storage_name!r}")
    raw_questions = humanize_schema.get("questions") or {}

    # For each question in the schema, validate the raw entry against the
    # humanize class for that question's type (e.g. free_text ->
    # FreeTextHumanizeSchema).
    for question_name in validated_schema.questions:
        if question_name not in questions:
            names = survey.question_names
            available = ", ".join(names[:12]) or "(none)"
            if len(names) > 12:
                available += f", … ({len(names)} total)"
            raise HumanizeSchemaValidationError(
                f"Humanize schema references question {question_name!r}, "
                f"which is not in the survey. Available question names: {available}."
            )
        q: QuestionType = questions[question_name]
        if not isinstance(q, QuestionBase):
            raise HumanizeSchemaValidationError(
                f"Humanize schema references {question_name!r}, which is an "
                "instruction, not a question. Humanize schema can only be "
                "applied to questions."
            )
        question_type: str = q.question_type
        model_class = QUESTION_TYPE_TO_HUMANIZE_CLASS.get(question_type)
        if model_class is None:
            raise HumanizeSchemaValidationError(
                f"Question {question_name!r} has type {question_type!r}, which "
                "is not supported for humanize schema."
            )
        raw_entry = raw_questions.get(question_name)
        try:
            validated_entry = model_class.model_validate(raw_entry)
        except ValidationError as e:
            raise HumanizeSchemaValidationError(str(e)) from e
        # Checked here rather than on the model, which sees the entry alone: whether
        # an option exists is a fact about the question, and only this function has
        # both halves.
        _validate_preselection_targets(question_name, q, validated_entry)
        if question_type == "side_by_side" and validated_entry.column_content:
            keys = {column["key"] for column in q.question_columns}
            if any(key not in keys or not nodes for key, nodes in validated_entry.column_content.items()):
                raise HumanizeSchemaValidationError(
                    f"Table {question_name!r} requires nonempty content on existing column keys."
                )
        if question_type == "side_by_side" and validated_entry.optional and any(
            column.get("required") for column in q.question_columns
        ):
            raise HumanizeSchemaValidationError(
                f"Table {question_name!r} has required columns and cannot be optional."
            )
        if isinstance(validated_entry, FreeTextHumanizeSchema) and validated_entry.initial_text:
            try:
                validate_text_prefill(
                    question_name, validated_entry.initial_text,
                    (item.to_dict() for item in survey.questions),
                )
            except ValueError as exc:
                raise HumanizeSchemaValidationError(str(exc)) from exc
        if isinstance(validated_entry, MultipleChoiceHumanizeSchema) and validated_entry.preselect_from:
            try:
                validate_preselection_sources(
                    question_name, validated_entry.preselect_from,
                    (item.to_dict() for item in survey.questions),
                )
            except ValueError as exc:
                raise HumanizeSchemaValidationError(str(exc)) from exc
        _validate_matrix_format(
            question_name,
            q,
            validated_entry,
            shuffles_columns=question_name in (survey.questions_to_randomize or []),
        )
        _validate_stars_format(
            question_name,
            q,
            validated_entry,
            reverses_scale=question_name
            in (survey.scale_direction_randomization or {}).get("questions", ()),
        )
        _validate_attention_check_sampling(question_name, q, validated_entry)
        if isinstance(validated_entry, NumericalHumanizeSchema) and isinstance(
            validated_entry.format, NumericalFormatSliderSchema
        ):
            try:
                validate_slider_answers(validated_entry.format, q.allowed_values)
            except ValueError as exc:
                raise HumanizeSchemaValidationError(f"{question_name}: {exc}") from exc
        if warnings is not None and isinstance(validated_entry, NumericalHumanizeSchema):
            if isinstance(validated_entry.format, NumericalScaleFormatSchema):
                warnings.extend(_slider_answer_warnings(q, validated_entry.format))

    try:
        validate_budget_sliders((q.to_dict() for q in survey.questions), raw_questions)
        validate_numeric_rows(
            (q.to_dict() for q in survey.questions), survey.question_groups, raw_questions,
            settings.presentation if settings else None,
        )
    except ValueError as exc:
        raise HumanizeSchemaValidationError(str(exc)) from exc

    if any(isinstance(v, dict) and v.get("row_text_questions") is not None for v in raw_questions.values()):
        try:
            validate_matrix_row_text_questions(
                (q.to_dict() for q in survey.questions), survey.question_groups, raw_questions,
                settings.presentation if settings else None,
            )
        except ValueError as exc:
            raise HumanizeSchemaValidationError(str(exc)) from exc

    # Paging by group is a claim about the survey's structure, not about any one
    # question, so it is checked once at the end with the whole survey in hand.
    if validated_schema.survey and validated_schema.survey.presentation == "group":
        _validate_group_presentation(survey)
    _validate_page_timers(survey, validated_schema)
