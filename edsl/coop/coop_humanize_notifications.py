"""Pydantic models and handler for human survey notification delivery settings."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING, Annotated, List, Literal, Optional, Union
from uuid import UUID

CallbackType = Literal[
    "human_survey_respondent.started",
    "human_survey_respondent.completed",
    "human_survey_respondent.response_submitted",
    "human_survey.response_submitted",
    "human_survey.answer_matched",
]

from pydantic import BaseModel, ConfigDict, Discriminator, Field, Tag, TypeAdapter

if TYPE_CHECKING:
    from ..dataset import Dataset
    from .coop import Coop


# ---------------------------------------------------------------------------
# Delivery templates
# ---------------------------------------------------------------------------

RespondentTemplateName = Literal["respondent_invitation", "respondent_transcript"]
OwnerTemplateName = Literal[
    "owner_response_received",
    "owner_transcript",
    "owner_response_summary",
    "owner_answer_matched",
]
NotificationTemplateName = Literal[
    "respondent_invitation",
    "respondent_transcript",
    "owner_response_received",
    "owner_transcript",
    "owner_response_summary",
    "owner_answer_matched",
]


class AnswerCondition(BaseModel):
    """Match a scalar answer, or a member of a list answer, to one question."""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    question_name: str = Field(min_length=1)
    operator: Literal["equals", "contains"] = "equals"
    value: str | int | float | bool


class InlineDeliveryTemplate(BaseModel):
    """Custom HTML email body supplied inline by the caller."""

    source: Literal["inline"] = "inline"
    html: str


class ExpectedParrotTemplate(BaseModel):
    """Built-in server-side email template identified by name."""

    source: Literal["expected_parrot"] = "expected_parrot"
    name: NotificationTemplateName


DeliveryTemplateInput = Annotated[
    Union[
        Annotated[InlineDeliveryTemplate, Tag("inline")],
        Annotated[ExpectedParrotTemplate, Tag("expected_parrot")],
    ],
    Field(discriminator="source"),
]


# ---------------------------------------------------------------------------
# Delivery map (survey creation)
# ---------------------------------------------------------------------------


class ChannelConfig(BaseModel):
    """Trait column mapping for a delivery channel."""

    model_config = ConfigDict(extra="forbid")

    col_name: str


class DeliveryMap(BaseModel):
    """Mapping of delivery channels to their source trait keys."""

    model_config = ConfigDict(extra="forbid")

    email: Optional[ChannelConfig] = None


# ---------------------------------------------------------------------------
# Status enums (used in respondent filters)
# ---------------------------------------------------------------------------


class DispatchStatus(str, Enum):
    pending = "pending"
    dispatched = "dispatched"
    failed = "failed"


class DeliveryStatus(str, Enum):
    pending = "pending"
    sent = "sent"
    delivered = "delivered"
    bounced = "bounced"
    failed = "failed"


class ResponseStatus(str, Enum):
    not_started = "not_started"
    in_progress = "in_progress"
    completed = "completed"


class FilterOperator(str, Enum):
    and_ = "and"
    or_ = "or"


# ---------------------------------------------------------------------------
# Respondent filter (who receives a delivery)
# ---------------------------------------------------------------------------


class RespondentCondition(BaseModel):
    """One clause in a respondent filter."""

    type: Literal["condition"] = "condition"
    respondent_uuids: Optional[List[str]] = None
    response_status: Optional[List[ResponseStatus]] = None
    never_contacted: Optional[bool] = None
    any_dispatch_status: Optional[List[DispatchStatus]] = None
    any_delivery_status: Optional[List[DeliveryStatus]] = None
    most_recent_dispatch_status: Optional[List[DispatchStatus]] = None
    most_recent_delivery_status: Optional[List[DeliveryStatus]] = None


class HumanizeRespondentFilter(BaseModel):
    """Filter that controls which respondents receive a delivery.

    ``conditions`` accepts both leaf ``RespondentCondition`` nodes and nested
    ``HumanizeRespondentFilter`` groups, allowing arbitrarily deep filter trees.
    """

    type: Literal["group"] = "group"
    operator: FilterOperator = FilterOperator.and_
    conditions: List["RespondentFilterNode"] = []


RespondentFilterNode = Annotated[
    Union[
        Annotated[HumanizeRespondentFilter, Tag("group")],
        Annotated[RespondentCondition, Tag("condition")],
    ],
    Field(discriminator="type"),
]

HumanizeRespondentFilter.model_rebuild()


# ---------------------------------------------------------------------------
# Route configs (what channel/subtype each delivery leg uses)
# ---------------------------------------------------------------------------


class RespondentEmailRouteConfig(BaseModel):
    """Email sent to each survey respondent."""

    channel: Literal["email"] = "email"
    subtype: Literal["respondent"] = "respondent"
    delivery_template: DeliveryTemplateInput = Field(
        default_factory=lambda: ExpectedParrotTemplate(name="respondent_invitation")
    )
    respondent_filter: Optional[HumanizeRespondentFilter] = None
    subject: Optional[str] = Field(default=None, min_length=1, max_length=200)


class TranscriptSummaryConfig(BaseModel):
    """Whether an owner email includes an AI summary of the response."""

    model_config = ConfigDict(extra="forbid")
    enabled: bool


class OwnerEmailRouteConfig(BaseModel):
    """Email sent to the survey owner.

    ``summary`` adds an AI summary of the response, off unless enabled. Each one uses
    the owner's credits. It is only for callbacks that fire on submission, and the template must show it: a built-in
    one other than ``owner_answer_matched``, or HTML with ``{{ transcript_summary }}``.
    """

    channel: Literal["email"] = "email"
    subtype: Literal["owner"] = "owner"
    delivery_template: DeliveryTemplateInput
    subject: Optional[str] = Field(default=None, min_length=1, max_length=200)
    summary: Optional[TranscriptSummaryConfig] = None


def _route_discriminator(v: "dict | object") -> str:
    if isinstance(v, dict):
        return f"{v.get('channel')}.{v.get('subtype')}"
    return f"{v.channel}.{v.subtype}"


RouteConfig = Annotated[
    Union[
        Annotated[RespondentEmailRouteConfig, Tag("email.respondent")],
        Annotated[OwnerEmailRouteConfig, Tag("email.owner")],
    ],
    Discriminator(_route_discriminator),
]


class WebhookRouteConfig(BaseModel):
    """Send the callback event to this HTTPS endpoint."""

    model_config = ConfigDict(extra="forbid")
    channel: Literal["webhook"] = "webhook"
    subtype: Literal["endpoint"] = "endpoint"
    url: str = Field(min_length=1, max_length=8192, repr=False)


CallbackRouteConfig = Union[RouteConfig, WebhookRouteConfig]


def serialize_routes(routes: List, *, callback: bool = False) -> list[dict]:
    """Serialize route configs to JSON-compatible dicts for Coop API requests.

    Each item may be a ``RouteConfig`` model instance or a dict matching the
    server's route schema.  Values are validated before serialization.
    """
    adapter = TypeAdapter(List[CallbackRouteConfig] if callback else List[RouteConfig])
    validated = adapter.validate_python(routes)
    return [route.model_dump(mode="json", exclude_none=True) for route in validated]


# ---------------------------------------------------------------------------
# HumanSurveyNotificationHandler
# ---------------------------------------------------------------------------


class HumanSurveyNotificationHandler:
    """Convenience wrapper for human survey notification and delivery methods.

    Binds a ``human_survey_uuid`` so callers don't have to pass it to every
    method.  Instantiates a ``Coop`` client automatically when one is not
    provided.

    Parameters
    ----------
    human_survey_uuid:
        UUID (or UUID string) of the human survey to manage.
    coop:
        Optional pre-configured ``Coop`` instance.  A default instance is
        created when omitted.
    """

    def __init__(
        self,
        human_survey_uuid: Union[str, UUID],
        coop: Optional[Coop] = None,
    ) -> None:
        self.human_survey_uuid = str(human_survey_uuid)
        if coop is None:
            from .coop import Coop as _Coop

            coop = _Coop()
        self._coop = coop

    # ------------------------------------------------------------------
    # Immediate delivery
    # ------------------------------------------------------------------

    def send_respondent_email(
        self,
        name: str,
        delivery_template: Optional[str] = None,
        respondent_filter: Optional[HumanizeRespondentFilter] = None,
        subject: Optional[str] = None,
    ) -> dict:
        """Trigger a respondent email delivery job for this human survey.

        Builds a ``RespondentEmailRouteConfig`` from the supplied options and
        sends it immediately.  ``delivery_template`` accepts an HTML string;
        when omitted, the default invitation template is used.

        Returns:
            dict: ``{"delivery_uuid": "<uuid>", "routes": [...]}``
        """
        resolved_template = (
            InlineDeliveryTemplate(html=delivery_template)
            if delivery_template is not None
            else ExpectedParrotTemplate(name="respondent_invitation")
        )
        route = RespondentEmailRouteConfig(
            delivery_template=resolved_template,
            respondent_filter=respondent_filter,
            subject=subject,
        )
        return self._coop.create_human_survey_delivery(
            human_survey_uuid=self.human_survey_uuid,
            name=name,
            routes=[route],
        )

    # ------------------------------------------------------------------
    # One-time schedules
    # ------------------------------------------------------------------

    def create_one_time_schedule(
        self,
        name: str,
        run_at: Union[str, datetime],
        routes: Optional[List[RouteConfig]] = None,
    ) -> dict:
        """Create a one-time delivery schedule.

        ``run_at`` may be an ISO 8601 string or a timezone-aware ``datetime``.
        ``routes`` customises which channels are used; defaults to ``respondent_email``.
        """
        return self._coop.create_human_survey_one_time_schedule(
            human_survey_uuid=self.human_survey_uuid,
            name=name,
            run_at=run_at,
            routes=routes,
        )

    def update_one_time_schedule(
        self,
        schedule_uuid: Union[str, UUID],
        run_at: Union[str, datetime],
    ) -> dict:
        """Update the ``run_at`` time of a one-time delivery schedule."""
        return self._coop.update_human_survey_one_time_schedule(
            human_survey_uuid=self.human_survey_uuid,
            schedule_uuid=schedule_uuid,
            run_at=run_at,
        )

    # ------------------------------------------------------------------
    # Recurring schedules
    # ------------------------------------------------------------------

    def create_cron_schedule(
        self,
        name: str,
        cron_expression: str,
        timezone: str,
        *,
        max_jobs: Optional[int] = None,
        deadline: Optional[datetime] = None,
        start_at: Optional[Union[str, datetime]] = None,
        routes: Optional[List[RouteConfig]] = None,
    ) -> dict:
        """Create a cron delivery schedule.

        ``cron_expression`` uses standard cron syntax (e.g. ``"0 9 * * MON"``).
        ``timezone`` is an IANA timezone name.  Provide exactly one of
        ``max_jobs`` or ``deadline`` as the termination condition.
        ``routes`` customises which channels are used; defaults to ``respondent_email``.
        """
        return self._coop.create_human_survey_cron_schedule(
            human_survey_uuid=self.human_survey_uuid,
            name=name,
            cron_expression=cron_expression,
            timezone=timezone,
            max_jobs=max_jobs,
            deadline=deadline,
            start_at=start_at,
            routes=routes,
        )

    def update_cron_schedule(
        self,
        schedule_uuid: Union[str, UUID],
        *,
        cron_expression: Optional[str] = None,
        timezone: Optional[str] = None,
        max_jobs: Optional[int] = None,
        deadline: Optional[datetime] = None,
        start_at: Optional[Union[str, datetime]] = None,
    ) -> dict:
        """Update a cron delivery schedule.

        At most one of ``max_jobs`` or ``deadline`` may be set per call; omit
        both to leave the termination condition unchanged.
        """
        return self._coop.update_human_survey_cron_schedule(
            human_survey_uuid=self.human_survey_uuid,
            schedule_uuid=schedule_uuid,
            cron_expression=cron_expression,
            timezone=timezone,
            max_jobs=max_jobs,
            deadline=deadline,
            start_at=start_at,
        )

    # ------------------------------------------------------------------
    # Schedule management
    # ------------------------------------------------------------------

    def get_schedule(self, schedule_uuid: Union[str, UUID]) -> dict:
        """Fetch a delivery schedule by UUID."""
        return self._coop.get_human_survey_schedule(
            human_survey_uuid=self.human_survey_uuid,
            schedule_uuid=schedule_uuid,
        )

    def list_schedules(
        self,
        *,
        page: int = 1,
        page_size: int = 50,
    ) -> dict:
        """List all delivery schedules for this human survey.

        Returns:
            dict: ``{"schedules": [...], "total", "page", "page_size", "total_pages"}``
        """
        return self._coop.list_human_survey_schedules(
            human_survey_uuid=self.human_survey_uuid,
            page=page,
            page_size=page_size,
        )

    def delete_schedule(self, schedule_uuid: Union[str, UUID]) -> dict:
        """Delete a delivery schedule and all its routes.

        Returns:
            dict: ``{"deleted": "<schedule_uuid>"}``
        """
        return self._coop.delete_human_survey_schedule(
            human_survey_uuid=self.human_survey_uuid,
            schedule_uuid=schedule_uuid,
        )

    def activate_schedule(self, schedule_uuid: Union[str, UUID]) -> dict:
        """Activate a delivery schedule."""
        return self._coop.set_human_survey_schedule_active(
            human_survey_uuid=self.human_survey_uuid,
            schedule_uuid=schedule_uuid,
            is_active=True,
        )

    def deactivate_schedule(self, schedule_uuid: Union[str, UUID]) -> dict:
        """Deactivate a delivery schedule."""
        return self._coop.set_human_survey_schedule_active(
            human_survey_uuid=self.human_survey_uuid,
            schedule_uuid=schedule_uuid,
            is_active=False,
        )

    # ------------------------------------------------------------------
    # Route management
    # ------------------------------------------------------------------

    def patch_schedule_respondent_email_route(
        self,
        schedule_uuid: Union[str, UUID],
        route_uuid: Union[str, UUID],
        *,
        delivery_template: Optional[str] = None,
        respondent_filter: Optional[HumanizeRespondentFilter] = None,
        subject: Optional[str] = None,
    ) -> dict:
        """Update the template, respondent filter, and/or subject on a respondent route.

        Fields omitted are left unchanged on the server.
        """
        return self._coop.patch_human_survey_schedule_respondent_email_route(
            human_survey_uuid=self.human_survey_uuid,
            schedule_uuid=schedule_uuid,
            route_uuid=route_uuid,
            delivery_template=delivery_template,
            respondent_filter=respondent_filter,
            subject=subject,
        )

    def add_schedule_route(
        self,
        schedule_uuid: Union[str, UUID],
        route_config: RouteConfig,
    ) -> dict:
        """Add a new route to an existing schedule.

        Returns:
            dict: ``{"route_uuid": "<uuid>", "channel": "...", "subtype": "..."}``
        """
        return self._coop.add_human_survey_schedule_route(
            human_survey_uuid=self.human_survey_uuid,
            schedule_uuid=schedule_uuid,
            route_config=route_config,
        )

    def delete_schedule_route(
        self,
        schedule_uuid: Union[str, UUID],
        route_uuid: Union[str, UUID],
    ) -> dict:
        """Delete a route from a schedule.

        The schedule itself is not affected.

        Returns:
            dict: ``{"deleted": "<route_uuid>"}``
        """
        return self._coop.delete_human_survey_schedule_route(
            human_survey_uuid=self.human_survey_uuid,
            schedule_uuid=schedule_uuid,
            route_uuid=route_uuid,
        )

    # ------------------------------------------------------------------
    # Agent list
    # ------------------------------------------------------------------

    def get_agent_list(self) -> dict:
        """Get the agent list config for this human survey.

        Returns:
            dict: ``{"agent_list_config": {"uuid", "description", "delivery_map",
            "anonymous", "allow_resubmit"}}`` — ``agent_list_config`` is ``None``
            when no agent list has been attached.
        """
        return self._coop.get_human_survey_agent_list(
            human_survey_uuid=self.human_survey_uuid,
        )

    def patch_agent_list(
        self,
        *,
        delivery_map: Optional["DeliveryMap"] = None,
        anonymous: Optional[bool] = None,
        allow_resubmit: Optional[bool] = None,
    ) -> dict:
        """Update the agent list config for this human survey.

        Fields omitted are left unchanged on the server.

        Returns:
            dict: ``{"uuid", "description", "delivery_map", "anonymous",
            "allow_resubmit"}``
        """
        return self._coop.patch_human_survey_agent_list(
            human_survey_uuid=self.human_survey_uuid,
            delivery_map=delivery_map,
            anonymous=anonymous,
            allow_resubmit=allow_resubmit,
        )

    # ------------------------------------------------------------------
    # Respondents
    # ------------------------------------------------------------------

    def get_respondents(
        self,
        *,
        page: int = 1,
        page_size: int = 50,
        status: Optional[Union[str, List[str]]] = None,
        updated_since: Optional[Union[str, datetime]] = None,
        link_expired: Optional[bool] = None,
    ) -> dict:
        """Get the paginated respondent list for this human survey.

        ``status``, ``updated_since`` and ``link_expired`` filter the list; see
        :meth:`Coop.get_human_survey_respondents`.

        Returns:
            dict: ``{"respondents": [{"agent_index", "respondent_uuid", "url",
            "response_status", "started_at", "completed_at",
            "last_activity_at", "link_expired_at"}, ...], "total", "page",
            "page_size", "total_pages"}``
        """
        return self._coop.get_human_survey_respondents(
            human_survey_uuid=self.human_survey_uuid,
            page=page,
            page_size=page_size,
            status=status,
            updated_since=updated_since,
            link_expired=link_expired,
        )

    def expire_respondent_links(
        self,
        *,
        respondent_uuids: Optional[List[str]] = None,
        agent_indexes: Optional[List[int]] = None,
    ) -> dict:
        """Expire these respondents' personal links; see
        :meth:`Coop.expire_human_survey_respondent_links`."""
        return self._coop.expire_human_survey_respondent_links(
            self.human_survey_uuid,
            respondent_uuids=respondent_uuids,
            agent_indexes=agent_indexes,
        )

    def reopen_respondent_links(
        self,
        *,
        respondent_uuids: Optional[List[str]] = None,
        agent_indexes: Optional[List[int]] = None,
    ) -> dict:
        """Reopen these respondents' expired links; see
        :meth:`Coop.reopen_human_survey_respondent_links`."""
        return self._coop.reopen_human_survey_respondent_links(
            self.human_survey_uuid,
            respondent_uuids=respondent_uuids,
            agent_indexes=agent_indexes,
        )

    def get_respondent_links(
        self,
        *,
        save_path: Optional[str] = None,
        include_preview_urls: bool = False,
        strict: bool = True,
    ) -> "Dataset":
        """Merge this survey's agent list with its respondent links.

        Gives one row per agent - the agent's traits alongside their personal
        survey link - joined on ``agent_index``.  Pass ``save_path`` to write the
        table to disk as CSV.

        ``include_preview_urls`` adds a link that opens the survey without saving
        a response.  ``strict=False`` keeps rows that don't line up (an agent with
        no respondent, or a respondent with no agent) instead of raising.

        Returns:
            Dataset: ``agent_index``, optionally ``agent_name``, then
            ``respondent_uuid``, ``url``, ``response_status``, and the agent traits.
        """
        return self._coop.get_human_survey_respondent_links(
            human_survey_uuid=self.human_survey_uuid,
            save_path=save_path,
            include_preview_urls=include_preview_urls,
            strict=strict,
        )

    # ------------------------------------------------------------------
    # Delivery status
    # ------------------------------------------------------------------

    def list_deliveries(
        self,
        *,
        page: int = 1,
        page_size: int = 50,
    ) -> dict:
        """List all delivery jobs for this human survey, newest first.

        Returns:
            dict: ``{"deliveries": [...], "total", "page", "page_size", "total_pages"}``
        """
        return self._coop.list_human_survey_deliveries(
            human_survey_uuid=self.human_survey_uuid,
            page=page,
            page_size=page_size,
        )

    def get_delivery(self, delivery_uuid: Union[str, UUID]) -> dict:
        """Fetch a delivery job by UUID.

        Returns:
            dict: ``{"delivery_uuid", "status", "total_respondents",
            "processed_respondents", "sent_count", "failed_count",
            "started_at", "completed_at"}``
        """
        return self._coop.get_human_survey_delivery(
            human_survey_uuid=self.human_survey_uuid,
            delivery_uuid=delivery_uuid,
        )

    def list_delivery_tasks(
        self,
        delivery_uuid: Union[str, UUID],
        *,
        page: int = 1,
        page_size: int = 50,
    ) -> dict:
        """List all delivery tasks for a specific delivery job.

        Returns:
            dict: ``{"tasks": [...], "total", "page", "page_size", "total_pages"}``
        """
        return self._coop.list_human_survey_delivery_tasks(
            human_survey_uuid=self.human_survey_uuid,
            delivery_uuid=delivery_uuid,
            page=page,
            page_size=page_size,
        )

    def get_delivery_task(self, task_uuid: Union[str, UUID]) -> dict:
        """Get a single delivery task by UUID, including its full event log.

        Returns:
            dict: ``{"task_uuid", "job_uuid", "notification_subtype", "channel",
            "identifier", "dispatch_status", "delivery_status", "created_at",
            optional "respondent": {"respondent_uuid", "agent_index",
            "response_status"}}``
        """
        return self._coop.get_human_survey_delivery_task(
            human_survey_uuid=self.human_survey_uuid,
            task_uuid=task_uuid,
        )

    # ------------------------------------------------------------------
    # Callbacks
    # ------------------------------------------------------------------

    def list_callbacks(
        self,
        *,
        page: int = 1,
        page_size: int = 50,
    ) -> dict:
        """List all event-triggered callbacks for this human survey.

        Returns:
            dict: ``{"callbacks": [...], "total", "page", "page_size", "total_pages"}``
        """
        return self._coop.list_human_survey_callbacks(
            human_survey_uuid=self.human_survey_uuid,
            page=page,
            page_size=page_size,
        )

    def create_callback(
        self,
        name: str,
        callback_type: CallbackType,
        routes: Optional[List[CallbackRouteConfig]] = None,
        max_fires: Optional[int] = None,
        answer_condition: AnswerCondition | None = None,
        *,
        callback_url: str | None = None,
    ) -> dict:
        """Create an event-triggered callback for this human survey.

        Supported event types:

        - ``"human_survey_respondent.started"`` — fires once when a respondent
          first opens their personal link.
        - ``"human_survey_respondent.completed"`` — fires once when a
          respondent's status is set to completed.
        - ``"human_survey_respondent.response_submitted"`` — fires each time a
          respondent submits a response.
        - ``"human_survey.response_submitted"`` — fires on any submission,
          including anonymous responses. With an ``answer_condition``, fires
          only when the submitted final answer matches.
        - ``"human_survey.answer_matched"`` — fires once per response, the
          first time an answer to the question matches ``answer_condition``
          (required). Later changes don't repeat or retract it.

        A webhook route (``callback_url``) receives a signed JSON body with
        ``event_id``, ``event_type``, ``callback_uuid``, ``survey_uuid`` and, where
        they apply, ``response_uuid`` and ``respondent_uuid``. Check the signature
        with :func:`edsl.coop.verify_webhook`.

        Returns:
            dict: ``{"callback_uuid", "name", "callback_type", "event_config",
            "is_active", "fired_count", "max_fires", "routes": [...]}``
        """
        if callback_url is not None:
            routes = [*(routes or []), WebhookRouteConfig(url=callback_url)]
        return self._coop.create_human_survey_callback(
            human_survey_uuid=self.human_survey_uuid,
            name=name,
            callback_type=callback_type,
            routes=routes,
            max_fires=max_fires,
            answer_condition=answer_condition,
        )

    def create_answer_callback(
        self,
        name: str,
        question_name: str,
        value: str | int | float | bool,
        *,
        operator: Literal["equals", "contains"] = "equals",
        callback_url: str | None = None,
        routes: Optional[List[CallbackRouteConfig]] = None,
        max_fires: Optional[int] = None,
    ) -> dict:
        """Notify once per response, the first time an answer matches. Defaults to owner email.

        To check the final answer at submission instead, use ``create_callback``
        with ``"human_survey.response_submitted"`` and an ``answer_condition``.
        """
        return self.create_callback(
            name=name,
            callback_type="human_survey.answer_matched",
            callback_url=callback_url,
            routes=routes,
            answer_condition=AnswerCondition(
                question_name=question_name, value=value, operator=operator,
            ),
            max_fires=max_fires,
        )

    def create_transcript_callback(
        self,
        name: str,
        max_fires: Optional[int] = None,
        *,
        recipient: Literal["respondent", "owner"] = "respondent",
        summary: bool = False,
    ) -> dict:
        """Create a callback that emails a transcript after each response submission.

        ``recipient="respondent"`` emails each respondent their own transcript;
        fires on ``human_survey_respondent.response_submitted``.
        ``recipient="owner"`` emails the survey owner a transcript on every
        submission (including anonymous); fires on
        ``human_survey.response_submitted``.

        ``summary=True`` adds an AI summary of the response above the transcript.
        Owner emails only. Each summary uses the owner's credits.

        Returns:
            dict: ``{"callback_uuid", "name", "callback_type", "event_config",
            "is_active", "fired_count", "max_fires", "routes": [...]}``
        """
        if summary and recipient != "owner":
            raise ValueError("summary is only available with recipient='owner'")
        if recipient == "owner":
            route: RouteConfig = OwnerEmailRouteConfig(
                delivery_template=ExpectedParrotTemplate(name="owner_transcript"),
                summary=TranscriptSummaryConfig(enabled=True) if summary else None,
            )
            callback_type: CallbackType = "human_survey.response_submitted"
        elif recipient == "respondent":
            route = RespondentEmailRouteConfig(
                delivery_template=ExpectedParrotTemplate(name="respondent_transcript"),
            )
            callback_type = "human_survey_respondent.response_submitted"
        else:
            raise ValueError(f"recipient must be 'respondent' or 'owner', got {recipient!r}")
        return self.create_callback(
            name=name,
            callback_type=callback_type,
            routes=[route],
            max_fires=max_fires,
        )

    def create_owner_response_callback(
        self,
        name: str,
        max_fires: Optional[int] = None,
        *,
        summary: bool = False,
    ) -> dict:
        """Create a callback that emails the survey owner on every new response.

        Fires on ``human_survey.response_submitted``, which triggers for any
        response including anonymous submissions (not just respondents in the
        agent list). ``summary=True`` adds an AI summary of the response,
        which uses the owner's credits.

        Returns:
            dict: ``{"callback_uuid", "name", "callback_type", "event_config",
            "is_active", "fired_count", "max_fires", "routes": [...]}``
        """
        route = OwnerEmailRouteConfig(
            delivery_template=ExpectedParrotTemplate(name="owner_response_received"),
            summary=TranscriptSummaryConfig(enabled=True) if summary else None,
        )
        return self.create_callback(
            name=name,
            callback_type="human_survey.response_submitted",
            routes=[route],
            max_fires=max_fires,
        )

    def get_callback(self, callback_uuid: Union[str, UUID]) -> dict:
        """Fetch a callback by UUID.

        Returns:
            dict: ``{"callback_uuid", "name", "callback_type", "event_config",
            "is_active", "fired_count", "max_fires"}``
        """
        return self._coop.get_human_survey_callback(
            human_survey_uuid=self.human_survey_uuid,
            callback_uuid=callback_uuid,
        )

    def activate_callback(self, callback_uuid: Union[str, UUID]) -> dict:
        """Activate a callback."""
        return self._coop.set_human_survey_callback_active(
            human_survey_uuid=self.human_survey_uuid,
            callback_uuid=callback_uuid,
            is_active=True,
        )

    def deactivate_callback(self, callback_uuid: Union[str, UUID]) -> dict:
        """Deactivate a callback."""
        return self._coop.set_human_survey_callback_active(
            human_survey_uuid=self.human_survey_uuid,
            callback_uuid=callback_uuid,
            is_active=False,
        )

    def patch_callback(
        self,
        callback_uuid: Union[str, UUID],
        *,
        name: Optional[str] = None,
    ) -> dict:
        """Update patchable fields on a callback. Currently supports ``name``.

        Returns:
            dict: ``{"callback_uuid", "name"}``
        """
        return self._coop.patch_human_survey_callback(
            human_survey_uuid=self.human_survey_uuid,
            callback_uuid=callback_uuid,
            name=name,
        )

    def add_callback_route(
        self,
        callback_uuid: Union[str, UUID],
        route_config: CallbackRouteConfig,
    ) -> dict:
        """Add a new route to an existing callback.

        Returns:
            dict: ``{"route_uuid", "channel", "subtype"}``
        """
        return self._coop.add_human_survey_callback_route(
            human_survey_uuid=self.human_survey_uuid,
            callback_uuid=callback_uuid,
            route_config=route_config,
        )

    def delete_callback_route(
        self,
        callback_uuid: Union[str, UUID],
        route_uuid: Union[str, UUID],
    ) -> dict:
        """Delete a route from a callback. The callback itself is not affected.

        Returns:
            dict: ``{"deleted": "<route_uuid>"}``
        """
        return self._coop.delete_human_survey_callback_route(
            human_survey_uuid=self.human_survey_uuid,
            callback_uuid=callback_uuid,
            route_uuid=route_uuid,
        )

    def patch_callback_respondent_email_route(
        self,
        callback_uuid: Union[str, UUID],
        route_uuid: Union[str, UUID],
        *,
        delivery_template: Optional[str] = None,
        respondent_filter: Optional[HumanizeRespondentFilter] = None,
        subject: Optional[str] = None,
    ) -> dict:
        """Update the template, respondent filter, and/or subject on a respondent_email route on a callback.

        Fields omitted are left unchanged on the server.

        Returns:
            dict: ``{"route_uuid", "delivery_template", "respondent_filter", "subject"}``
        """
        return self._coop.patch_human_survey_callback_respondent_email_route(
            human_survey_uuid=self.human_survey_uuid,
            callback_uuid=callback_uuid,
            route_uuid=route_uuid,
            delivery_template=delivery_template,
            respondent_filter=respondent_filter,
            subject=subject,
        )

    def delete_callback(self, callback_uuid: Union[str, UUID]) -> dict:
        """Delete a callback (and its routes).

        Returns:
            dict: ``{"deleted": "<callback_uuid>"}``
        """
        return self._coop.delete_human_survey_callback(
            human_survey_uuid=self.human_survey_uuid,
            callback_uuid=callback_uuid,
        )
