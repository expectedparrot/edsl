"""Pool distributions over a firefly lantern's unknown probability of flashing gold."""

from edsl import QuestionDistribution, Survey
from edsl.sharedstate import (
    Command,
    Machine,
    StateType,
    append,
    arg,
    choose,
    constant,
    dashboard_table,
    field,
    local,
    map_sequence,
    record,
    reduce,
    require,
    state_field,
)

from . import study_board


def build_survey(*, state_id="firefly"):
    return forecast_survey(
        "A lantern flashes gold or blue, independently each time, with a fixed chance "
        "of gold. In ten flashes you saw seven gold and three blue. What do you "
        "believe its chance of gold is? Spread your probability across the ten "
        "intervals from 0 to 1. Your curve will appear anonymously on the live chart.",
        title="Chance of a gold flash",
        machine_name="FireflyForecast",
        state_id=state_id,
    )


def forecast_survey(prompt, *, title, machine_name, state_id):
    """Collect equally weighted probability vectors on ten bins over [0, 1]."""
    question = QuestionDistribution(
        "forecast",
        prompt,
        min_value=0,
        max_value=1,
        bucket_size=0.1,
        include_comment=False,
    )
    keys = list(question.answer_keys)
    bins = [
        {"label": key, "left": i / len(keys), "right": (i + 1) / len(keys)}
        for i, key in enumerate(keys)
    ]
    distribution = StateType.record(
        dict.fromkeys(keys, StateType.number(minimum=0, maximum=1))
    )
    forecasts = field("forecasts")
    count = forecasts.length()
    interval = local("interval")
    masses = map_sequence(
        forecasts,
        item="forecast",
        value_expr=local("forecast").get(interval.get("label")),
    )
    total = reduce("sum", arg("forecast").values())
    machine = Machine(
        name=machine_name,
        constants={"bins": bins},
        fields={"forecasts": state_field(StateType.sequence(distribution), [])},
        commands={
            "submit": Command(
                inputs={"forecast": distribution},
                effects=(
                    require(
                        (total >= 1 - question.tolerance)
                        & (total <= 1 + question.tolerance),
                        code="mass_must_sum_to_one",
                    ),
                    append("forecasts", arg("forecast")),
                ),
            )
        },
        view={
            "status": dashboard_table(
                title,
                columns={
                    "left": "From",
                    "right": "To",
                    "individuals": "Individual masses",
                    "mean": "Mean mass",
                },
                rows=map_sequence(
                    constant("bins"),
                    item="interval",
                    value_expr=record(
                        left=interval.get("left"),
                        right=interval.get("right"),
                        individuals=masses,
                        mean=choose(count > 0, reduce("mean", masses), None),
                    ),
                ),
                metrics={"Forecasts": count},
            )
        },
    )
    states, board = study_board(machine, state_id)
    return Survey([question, board.submit(forecast=question.answer)]), states
