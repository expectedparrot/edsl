"""A Humanize meeting poll with organizer-proposed slots and shared availability."""

from edsl import QuestionMatrix, QuestionFreeText, Survey
from edsl.sharedstate import (
    Command,
    Machine,
    SharedStateAuthoringError,
    StateType,
    arg,
    constant,
    current,
    dashboard_table,
    decode_matrix,
    expr,
    field,
    let,
    local,
    map_sequence,
    put,
    record,
    reduce,
    state_field,
)

from . import study_board


DEFAULT_SLOTS = ("Tue 10 am ET", "Tue 2 pm ET", "Wed 10 am ET", "Wed 2 pm ET")
CHOICES = ("OK", "Possible", "No")
# A Markdown table cell containing one literal label. Keep user-provided names
# on one line, including names containing Markdown punctuation.
PRIOR_RESPONSES = r"""
{% macro label(s) -%}` {{ s | replace('\n', ' ') | replace('\r', ' ') | replace('`', '′') | replace('|', '¦') | forceescape }} `{%- endmacro %}
{% if shared_state.board.people %}
**Availability so far**

| Name |{% for slot in shared_state.board.slots %} {{ label(slot) }} |{% endfor %}
| --- |{% for slot in shared_state.board.slots %} --- |{% endfor %}
{% for person in shared_state.board.people %}| {{ label(person.name) }} |{% for slot in shared_state.board.slots %} {{ person.times[slot] }} |{% endfor %}
{% endfor %}
{% else %}
You are the first to respond.
{% endif %}

**Your availability**

Choose OK, Possible, or No for each proposed time.
""".strip()


def build_survey(slots=DEFAULT_SLOTS, *, state_id="when-to-meet"):
    """Build a flat meeting poll for arbitrary slot labels."""
    return _build_survey(slots, state_id=state_id, grid=None)


def build_grid_poll(
    days,
    times,
    *,
    live_results_slug=None,
    publish_respondents=False,
    state_id="when-to-meet",
):
    """Return the survey and matching Humanize schema for a days-by-times poll."""
    axes = []
    for labels in (days, times):
        if isinstance(labels, str):
            raise SharedStateAuthoringError("Pass separate axis labels.")
        labels = list(labels)
        if (
            not labels
            or not all(isinstance(v, str) and v.strip() for v in labels)
            or len(set(labels)) != len(labels)
        ):
            raise SharedStateAuthoringError(
                "Each axis needs distinct, nonempty labels."
            )
        axes.append(labels)
    days, times = axes
    items = [[f"{day} {time}" for day in days] for time in times]
    grid = {"rows": times, "columns": days, "items": items}
    survey, _ = _build_survey(
        [slot for row in items for slot in row],
        state_id=state_id,
        grid=grid,
        publish_respondents=publish_respondents,
    )
    schema = humanize_schema(grid)
    if live_results_slug is not None:
        schema["survey"] = {
            "show_live_results": True,
            "live_results_slug": live_results_slug,
        }
    return survey, schema


def _build_survey(slots, *, state_id, grid, publish_respondents=False):
    """Return the survey and state map for an ordered set of unique slot labels."""
    if isinstance(slots, str):
        raise SharedStateAuthoringError(
            "Pass the proposed meeting slots as a sequence."
        )
    slots = list(slots)
    if (
        not slots
        or not all(isinstance(s, str) and s.strip() for s in slots)
        or len(set(slots)) != len(slots)
    ):
        raise SharedStateAuthoringError(
            "Meeting slots must be distinct, nonempty labels."
        )

    name = QuestionFreeText(
        question_name="display_name",
        question_text=(
            "What display name should appear on the live results page? Anyone with the link can see your display name and availability."
            if publish_respondents
            else "What name should appear on the meeting poll? Other respondents will see "
            "this name and the times you select."
        ),
    )
    availability = QuestionMatrix(
        question_name="availability",
        question_text=PRIOR_RESPONSES,
        question_items=slots,
        question_options=list(CHOICES),
        include_comment=False,
    )
    times_type = StateType.record(dict.fromkeys(slots, StateType.choice(list(CHOICES))))
    person_type = StateType.record({"name": StateType.text(), "times": times_type})
    people = field("responses").values()
    person = local("person")

    def tally(slot):
        return reduce(
            "count_by",
            map_sequence(
                people, item="person", value_expr=person.get("times").get(slot)
            ),
        )

    if publish_respondents:
        # Keep each day’s proposed times together in the comparison table.
        ordered_slots = [slot for day in zip(*grid["items"]) for slot in day]
        fields = {f"slot_{i}": slot for i, slot in enumerate(ordered_slots)}
        columns = {"name": "Respondent", **fields}
        rows = map_sequence(
            people,
            item="person",
            value_expr=record(
                name=person.get("name"),
                **{key: person.get("times").get(slot) for key, slot in fields.items()},
            ),
        )
    elif grid:
        columns = {
            "time": "Time",
            **{f"day_{i}": day for i, day in enumerate(grid["columns"])},
        }
        counts = local("counts")
        summary = expr(
            "concat",
            counts.get("OK", 0),
            " OK · ",
            counts.get("Possible", 0),
            " Possible · ",
            counts.get("No", 0),
            " No",
        )
        rows = [
            record(
                time=time,
                **{
                    f"day_{i}": let("counts", tally(slot), summary)
                    for i, slot in enumerate(items)
                },
            )
            for time, items in zip(grid["rows"], grid["items"])
        ]
    else:
        columns = {"slot": "Time", **{choice: choice for choice in CHOICES}}
        rows = [
            let(
                "counts",
                tally(slot),
                record(
                    slot=slot,
                    **{choice: local("counts").get(choice, 0) for choice in CHOICES},
                ),
            )
            for slot in slots
        ]

    # Serialized constants can be tuples. Materialize the two lists expected by decode_matrix.
    def as_list(key):
        return map_sequence(constant(key), item="item", value_expr=local("item"))

    times = decode_matrix(
        arg("answer"), rows=as_list("slots"), options=as_list("choices")
    )
    machine = Machine(
        name="MeetingAvailability",
        constants={"slots": slots, "choices": list(CHOICES)},
        fields={
            "responses": state_field(StateType.map(StateType.text(), person_type), {})
        },
        commands={
            "respond": Command(
                inputs={
                    "who": StateType.text(),
                    "label": StateType.text(),
                    "answer": StateType.map(),
                },
                effects=(
                    put(
                        "responses",
                        arg("who"),
                        record(name=arg("label").stripped(), times=times),
                    ),
                ),
            )
        },
        view={
            "people": people,
            "slots": constant("slots"),
            "status": dashboard_table(
                "Meeting availability",
                columns=columns,
                rows=rows,
                metrics={"Respondents": people.length()},
                choice_matrix=(
                    {
                        "positive": "OK",
                        "tentative": "Possible",
                        "negative": "No",
                        "best_label": "Best meeting time",
                    }
                    if publish_respondents
                    else None
                ),
            ),
        },
    )
    states, board = study_board(machine, state_id)
    survey = Survey(
        [
            name,
            board.read(),
            availability,
            board.respond(
                who=current.agent.respondent_id,
                label=name.answer,
                answer=availability.answer,
            ),
        ]
    )
    return survey, states


def humanize_schema(grid=None):
    """Render the availability matrix using the standard Humanize paint format."""
    paint = {"type": "paint"}
    if grid is not None:
        paint["grid"] = grid
    return {"questions": {"availability": {"format": paint}}}
