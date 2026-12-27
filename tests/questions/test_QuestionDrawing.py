import base64
import json
import math
import shutil
from xml.etree import ElementTree

import pytest
from click.testing import CliRunner

from edsl import (
    Model,
    Question,
    QuestionBase,
    QuestionDrawing,
    Results,
    Scenario,
    Survey,
)
from edsl.__main__ import app
from edsl.questions.exceptions import (
    QuestionAnswerValidationError,
    QuestionCreationValidationError,
)

MARKET = {
    "strokes": [
        {"line": "supply", "points": [[0, 10], [50, 50], [100, 90]]},
        {"line": "demand_before", "points": [[0, 90], [50, 50], [100, 10]]},
        {"line": "demand_after", "points": [[0, 100], [50, 60], [100, 20]]},
    ]
}


def make(**kwargs):
    return QuestionDrawing("sketch", "Draw a sketch", **kwargs)


def check(q, answer):
    return q._validate_answer({"answer": answer})["answer"]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"x_range": [0, 0]},
        {"y_range": [1, -1]},
        {"x_range": [0, math.inf]},
        {"x_range": [True, 2]},
        {"x_range": [0, "1"]},
        {"x_range": [0, 1, 2]},
        {"background": "image"},
        {"lines": []},
        {"lines": [{"name": " "}]},
        {"lines": [{"name": "a"}, {"name": "a"}]},
        {"lines": [{"name": "a", "required": 1}]},
        {"lines": [{"name": "a", "width": 0}]},
        {"lines": [{"name": "a", "style": "dots"}]},
        {"lines": [{"name": "a", "color": "url(a)"}]},
        {"max_strokes": 0},
        {"max_points": False},
        {"max_points": 100001},
        {"lines": [{"name": "a"}], "max_points": 1},
        {
            "initial_lines": [
                {"name": "a", "editable": True, "points": [[1, 2], [2, 3]]}
            ]
        },
        {
            "lines": [{"name": "a"}],
            "initial_lines": [{"name": "a", "points": [[1, 2], [2, 3]]}],
        },
    ],
)
def test_bad_definition(kwargs):
    with pytest.raises(QuestionCreationValidationError):
        make(**kwargs)


@pytest.mark.parametrize(
    "stroke",
    [
        {},
        {"points": []},
        {"points": [[True, 10]]},
        {"points": [["0", 1]]},
        {"points": [[0, -1]]},
        {"points": [[math.nan, 2]]},
        {"points": [[0, math.inf]]},
        {"points": [[1]]},
        {"points": [[1, 2, 3]]},
        {"points": [1, 2]},
        {"points": [(1, 2)]},
        {"points": [[1, 2]], "line": "a"},
        {"points": [[1, 2]], "style": "invalid"},
        {"points": [[1, 2]], "width": True},
        {"points": [[1, 2]], "width": 21},
        {"points": [[1, 2]], "color": "red"},
        {"points": [[1, 2]], "pressure": []},
    ],
)
def test_bad_freehand(stroke):
    with pytest.raises(QuestionAnswerValidationError):
        check(make(), {"strokes": [stroke]})


def test_named_and_limits():
    q = make(
        lines=[{"name": "a"}, {"name": "b", "required": False}],
        max_strokes=2,
        max_points=5,
    )
    valid = {"line": "a", "points": [[1.25, 2], [1.25, 4]]}
    answer = {"strokes": [valid, valid]}
    assert check(q, answer) == answer
    for strokes in [
        [],
        [dict(valid, line="b")],
        [dict(valid, line="c")],
        [dict(valid, style="solid")],
        [dict(valid, points=[[1, 2], [1, 2]])],
        [valid] * 3,
        [valid, dict(valid, points=[[1, 2], [2, 3], [3, 4], [4, 5]])],
    ]:
        with pytest.raises(QuestionAnswerValidationError):
            check(q, {"strokes": strokes})
    with pytest.raises(
        QuestionAnswerValidationError,
        match=r"strokes\[1\].points\[2\]\[1\] is 115, expected y in \[0, 100\]",
    ):
        check(q, {"strokes": [valid, dict(valid, points=[[1, 2], [2, 3], [3, 115]])]})
    with pytest.raises(QuestionAnswerValidationError):
        check(q, dict(answer, extra=True))


def test_freehand_copy_and_rendering():
    q = make(x_range=[-2, 2], y_range=[10, 20], background="grid")
    answer = {
        "strokes": [
            {
                "points": [[-2, 10], [2, 20], [-2, 20], [2, 10], [-2, 10]],
                "style": "dash-dot",
            },
            {"points": [[1, 12.5]], "width": 4, "color": "#345678"},
        ]
    }
    assert check(q, answer) == answer
    strokes = q.normalized_strokes(answer)
    assert strokes[0]["points"] == [[0, 0], [1, 1], [0, 1], [1, 0], [0, 0]]
    assert strokes[1]["points"] == [[0.75, 0.25]]
    strokes[0]["points"].clear()
    assert answer["strokes"][0]["points"][0] == [-2, 10]
    image = q.render_drawing(answer)
    assert image.base64_string == q.render_drawing(answer).base64_string
    root = ElementTree.fromstring(base64.b64decode(image.base64_string))
    assert (
        root.find("{*}polyline").get("points") == "12,492 492,12 12,12 492,492 12,492"
    )
    assert root.find("{*}circle").get("fill") == "#345678"
    assert root.find("{*}text") is None
    if shutil.which("rsvg-convert"):
        assert base64.b64decode(
            q.render_drawing(answer, "png").base64_string
        ).startswith(b"\x89PNG")


def test_locked_forecast_prompt_and_simulation():
    q = make(
        background="cartesian",
        x_range=[2022, 2030],
        initial_lines=[
            {
                "name": "history",
                "editable": False,
                "points": [[2022, 32], [2023, 43], [2024, 39], [2025, 46]],
            }
        ],
        lines=[
            {"name": "forecast"},
            {"name": "lower", "style": "dashed"},
            {"name": "upper", "style": "dotted"},
        ],
    )
    answer = q._simulate_answer()["answer"]
    assert answer == q._simulate_answer()["answer"] == check(q, answer)
    assert "history" not in json.dumps(answer)
    assert "[2025, 46]" in str(q.prompt_preview())
    assert "history (locked)" in q.html(answers={"sketch": answer})
    answer["strokes"][0]["line"] = "history"
    with pytest.raises(QuestionAnswerValidationError):
        check(q, answer)


def run(q, answer, scenario=None):
    model = Model(
        "test", canned_response=json.dumps(answer, indent=2) + "\nCOMMENT: Done."
    )
    return (
        q.by(scenario or Scenario({}))
        .by(model)
        .run(cache=False, disable_remote_cache=True, disable_remote_inference=True)
    )


def test_scenario_snapshot(tmp_path):
    q = make(
        x_range="{{ scenario.years }}",
        y_range=[-10, "{{ scenario.top }}"],
        initial_lines=[{"name": "past", "points": "{{ scenario.history }}"}],
    )
    scenario = Scenario(
        {"years": [2020, 2030], "top": 30, "history": [[2020, 20], [2021, 10]]}
    )
    answer = {"strokes": [{"points": [[2022, -5]]}]}
    row = run(q, answer, scenario)[0]
    assert row.answer["sketch"] == answer
    assert row["comments_dict"]["sketch_comment"] == "Done."
    assert (
        row["question_to_attributes"]["sketch"]["drawing_definition"]
        == q.render(scenario).to_dict()
    )
    assert "[2020, 2030]" in str(row["prompt"]["sketch_user_prompt"])


def intersection(first, second):
    # Solve each pair of line segments, using only successive data-space vertices.
    for (x, y), (a, b) in zip(first, first[1:]):
        for (u, v), (c, d) in zip(second, second[1:]):
            det = (a - x) * (d - v) - (b - y) * (c - u)
            if not det:
                continue
            t = ((u - x) * (d - v) - (v - y) * (c - u)) / det
            s = ((u - x) * (b - y) - (v - y) * (a - x)) / det
            if 0 <= t <= 1 and 0 <= s <= 1:
                return x + t * (a - x), y + t * (b - y)


def cli(*args):
    result = CliRunner().invoke(app, list(args))
    assert result.exit_code == 0, result.output
    response = json.loads(result.output)
    assert response["status"] == "ok" and not response.get("warnings")
    return response["data"]


def test_market_round_trip_and_cli(tmp_path):
    q = QuestionDrawing.example_named()
    assert isinstance(
        Question("drawing", question_name="x", question_text="X"), QuestionDrawing
    )
    assert QuestionBase.from_dict(q.to_dict()) == q
    assert Survey.from_dict(Survey([q]).to_dict()).questions == [q]
    path = str(tmp_path / "market.ep")
    q.save(path, sync_coop=False)
    assert QuestionDrawing.load(path) == q == Survey.load(path).questions[0]
    assert "lines" in cli("schema", "show", "drawing")["constructor_parameters"]
    schema = cli("surveys", "response-schema", path)["schemas"][q.question_name]
    stroke = schema["properties"]["answer"]["properties"]["strokes"]["items"]
    assert stroke["properties"]["line"]["enum"] == q.required_lines
    prompt = cli("surveys", "preview-prompt", path, q.question_name)["user_prompt"]
    assert "trail" in prompt and "demand_after" in prompt and "[50, 50]" not in prompt
    for value, expected in [(MARKET, "accept"), ({"strokes": []}, "reject")]:
        case = {"question": q.question_name, "answer": value, "expected": expected}
        assert cli("surveys", "check-answers", path, "--case", json.dumps(case))[
            "checks"
        ][0]["passed"]
    results = run(q, MARKET)
    assert Results.from_dict(results.to_dict())[0].answer[q.question_name] == MARKET
    saved = str(tmp_path / "responses.ep")
    results.save(saved, sync_coop=False)
    row = Results.load(saved)[0]
    answer = row.answer[q.question_name]
    assert answer == MARKET
    assert (
        QuestionBase.from_dict(
            row["question_to_attributes"][q.question_name]["drawing_definition"]
        )
        == q
    )
    target = tmp_path / "points.json"
    cli(
        "results",
        "export",
        saved,
        "--column",
        "answer.housing_market",
        "--output",
        str(target),
    )
    assert list(json.loads(target.read_text())[0].values()) == [MARKET]
    for style in ["dotted", "solid"]:
        q.lines[0]["style"] = style
        supply, before, after = [s["points"] for s in check(q, answer)["strokes"]]
        assert intersection(supply, before) == (50, 50)
        assert intersection(supply, after) == (56.25, 55)


def test_raw_reply_validation_and_comments():
    q = make(include_comment=False)
    assert "COMMENT:" not in str(q.prompt_preview())
    for raw in [
        '{"strokes":[],"strokes":[{"points":[[0,0]]}]}',
        '{"strokes":[{"points":[["0",0]]}]}',
        '{"strokes":[{"points":[[0,0]]}]} extra',
        '{"strokes":[',
    ]:
        with pytest.raises(QuestionAnswerValidationError):
            q._validate_answer(
                {"answer": q._simulate_answer()["answer"], "generated_tokens": raw}
            )


def test_preview_and_human_snapshot():
    q = make(
        x_range="{{ scenario.limits }}",
        initial_lines=[{"name": "history", "points": "{{ scenario.path }}"}],
    )
    scenario = {"limits": [-1, 1], "path": [[-1, 5], [0, 3]]}
    assert "[-1, 1]" in str(q.prompt_preview(scenario))
    definition = q.render(scenario).to_dict()
    survey = Survey([q])

    def imported(answer):
        row = {"sketch": {"answer": answer, "drawing_definition": definition}}
        return Results.from_human_responses(
            survey,
            [{"response_uuid": "person", "response_json_string": json.dumps(row)}],
        )[0]

    assert imported(None).answer["sketch"] is None
    assert (
        imported({"strokes": [{"points": [[-1, 50]]}]})["question_to_attributes"][
            "sketch"
        ]["drawing_definition"]
        == definition
    )
    # Recorded as collected: the collector validated it against the served drawing.
    assert imported({"strokes": []}).answer["sketch"] == {"strokes": []}


def test_humanize_support_advisory():
    from edsl.coop.coop_humanize_schema import validate_humanize_schema

    warnings = []
    validate_humanize_schema(
        Survey([make()]),
        {"questions": {"sketch": {"optional": True}}},
        warnings=warnings,
    )
    assert "drawing widget" in warnings[0]


def test_humanize_drawing_options():
    from edsl.coop.coop_humanize_schema import (
        DrawingHumanizeSchema,
        HumanizeSchemaValidationError,
        validate_humanize_schema,
    )

    default = DrawingHumanizeSchema()
    assert (default.drawing_size, default.show_background_text) == ("large", False)

    def check_options(options):
        validate_humanize_schema(Survey([make()]), {"questions": {"sketch": options}})

    for size in ("small", "medium", "large"):
        check_options({"drawing_size": size, "show_background_text": True})
    for bad in ({"drawing_size": "huge"}, {"show_background_text": "yes"}):
        with pytest.raises(HumanizeSchemaValidationError, match=next(iter(bad))):
            check_options(bad)


def test_humanize_takes_a_submitting_indicator_but_no_time_limit():
    from edsl.coop.coop_humanize_schema import (
        HumanizeSchemaValidationError,
        validate_humanize_schema,
    )

    validate_humanize_schema(
        Survey([make()]),
        {"questions": {"sketch": {"submitting_indicator": {"type": "callout", "title": "Thinking"}}}},
    )
    with pytest.raises(HumanizeSchemaValidationError, match="time_limit"):
        validate_humanize_schema(
            Survey([make()]),
            {
                "questions": {
                    "sketch": {
                        "time_limit": {"duration": {"type": "fixed", "seconds": 60}}
                    }
                }
            },
        )


def test_programmatic_agent_gets_resolved_definition_and_same_validation():
    import asyncio
    from types import SimpleNamespace
    from edsl.runner.direct_answer import DirectAnswerEntry, DirectAnswerRegistry

    q = make(x_range=[-5, "{{ scenario.end }}"])
    answer = {"strokes": [{"points": [[-2, 3]]}]}

    def draw(question, scenario):
        assert question.x_range == [-5, 5]
        return answer

    entry = DirectAnswerEntry(
        "task",
        "agent_direct",
        SimpleNamespace(answer_question_directly=draw),
        q,
        Scenario({"end": 5}),
    )
    registry = DirectAnswerRegistry()
    registry.register("task", entry)
    result = asyncio.run(registry.execute("task"))
    assert result["answer"] == answer
    assert result["question_presentation"]["attributes"]["drawing_definition"][
        "x_range"
    ] == [-5, 5]
    answer["strokes"][0]["points"][0][0] = 10
    with pytest.raises(QuestionAnswerValidationError):
        asyncio.run(registry.execute("task"))


def test_scenario_file_still_attaches_to_drawing_prompt():
    from edsl import Agent, FileStore
    from edsl.invigilators.invigilators import InvigilatorAI

    q = QuestionDrawing("sketch", "Draw the object in {{ scenario.picture }}")
    s = Scenario({"picture": FileStore.example("png")})
    survey = Survey([q])
    prompts = InvigilatorAI(
        agent=Agent(),
        question=q,
        scenario=s,
        model=Model("test"),
        survey=survey,
        current_answers={},
        memory_plan=survey.memory_plan,
    ).get_prompts()
    assert "<see file picture>" in str(prompts["user_prompt"])
    assert len(prompts["files_list"]) == 1


def test_direct_agent_resolves_agent_traits_and_earlier_answers():
    from edsl import Agent, QuestionNumerical

    drawn = {"strokes": [{"points": [[0, 0], [5, 5]]}]}
    agent = Agent(traits={"limit": 5})

    def answer(self, question, scenario):
        return 5 if question.question_name == "n" else drawn

    agent.add_direct_question_answering_method(answer)
    survey = Survey(
        [
            QuestionNumerical(question_name="n", question_text="Pick"),
            QuestionDrawing("by_trait", "Draw", x_range=[0, "{{ agent.limit }}"]),
            QuestionDrawing("by_answer", "Draw", x_range=[0, "{{ n.answer }}"]),
        ]
    )
    result = survey.by(agent).run(
        disable_remote_inference=True,
        disable_remote_cache=True,
        cache=False,
        print_exceptions=False,
    )[0]
    assert result.answer["by_trait"] == drawn
    assert result.answer["by_answer"] == drawn


def test_resolve_for_reads_agent_and_answers():
    from edsl import Agent

    q = make(x_range=["{{ agent.low }}", "{{ n.answer }}"])
    resolved = q.resolve_for(
        {}, Agent(traits={"low": -2}), {"n": 7, "n_comment": "seven", "n.answer": 7}
    )
    assert resolved.x_range == [-2, 7]
    assert q.x_range == ["{{ agent.low }}", "{{ n.answer }}"]


def test_import_keeps_definition_of_unanswered_drawing():
    q = make(x_range=[0, "{{ agent.limit }}"])
    survey = Survey([q])
    definition = q.resolve_for({}, {"limit": 3}).to_dict()

    def imported(entry):
        return Results.from_human_responses(
            survey,
            [
                {
                    "response_uuid": "person",
                    "response_json_string": json.dumps({"sketch": entry}),
                }
            ],
        )[0]

    skipped = imported({"answer": None, "drawing_definition": definition})
    assert skipped.answer["sketch"] is None
    assert (
        skipped["question_to_attributes"]["sketch"]["drawing_definition"]
        == definition
    )
    # Nothing recorded: nothing is rendered in its place.
    unrecorded = imported({"answer": {"strokes": [{"points": [[3, 1]]}]}})
    assert "drawing_definition" not in unrecorded["question_to_attributes"]["sketch"]
    with pytest.raises(Exception, match="Invalid drawing definition"):
        imported({"answer": None, "drawing_definition": {**definition, "question_name": "x"}})


def _recorded_definition(result):
    return result.to_dict()["question_to_attributes"]["sketch"]["drawing_definition"]


TEXT_TEMPLATED = dict(x_label="{{ scenario.unit }}", x_range=[0, "{{ scenario.end }}"])
SHOWN = Scenario({"thing": "demand", "unit": "Litres", "end": 5})
RUN = dict(
    disable_remote_inference=True,
    disable_remote_cache=True,
    cache=False,
    print_exceptions=False,
)


def test_model_answer_records_rendered_text_and_geometry():
    q = QuestionDrawing("sketch", "Sketch {{ scenario.thing }}", **TEXT_TEMPLATED)
    canned = json.dumps({"strokes": [{"points": [[0, 0], [5, 5]]}]})
    result = q.by(SHOWN).by(Model("test", canned_response=canned)).run(**RUN)[0]
    definition = _recorded_definition(result)
    assert definition["question_text"] == "Sketch demand"
    assert definition["x_label"] == "Litres"
    assert definition["x_range"] == [0, 5]


def test_direct_agent_sees_and_records_the_drawing_as_shown():
    from edsl import Agent

    q = QuestionDrawing("sketch", "Sketch {{ scenario.thing }}", **TEXT_TEMPLATED)
    seen = {}
    agent = Agent(traits={})

    def answer(self, question, scenario):
        seen.update(text=question.question_text, x_label=question.x_label)
        return {"strokes": [{"points": [[0, 0], [5, 5]]}]}

    agent.add_direct_question_answering_method(answer)
    result = q.by(SHOWN).by(agent).run(**RUN)[0]
    assert seen == {"text": "Sketch demand", "x_label": "Litres"}
    definition = _recorded_definition(result)
    assert definition["question_text"] == "Sketch demand"
    assert definition["x_label"] == "Litres"
