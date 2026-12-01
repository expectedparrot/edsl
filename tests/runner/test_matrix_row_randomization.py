import pytest

from edsl import Agent, Model, QuestionMatrix, Scenario, ScenarioList, Survey


@pytest.mark.parametrize(
    "items,scenario",
    [
        (["First", "Second", "Other"], {}),
        (["{{ scenario.first }}", "Second", "Other"], {"first": "First"}),
        ("{{ scenario.rows }}", {"rows": ["First", "Second", "Other"]}),
    ],
    ids=["static", "templated-caption", "scenario-list"],
)
def test_model_answer_and_recorded_matrix_rows_follow_the_prompt(
    monkeypatch, items, scenario
):
    # Seed zero swaps the two movable rows and leaves Other pinned.
    monkeypatch.setattr("edsl.runner.service.random.getrandbits", lambda bits: 0)
    question = QuestionMatrix(
        question_name="ratings",
        question_text="Rate each item.",
        question_items=items,
        question_options=["Top", "Middle", "Bottom"],
        randomize_items=True,
        items_to_pin=["Other"],
    )
    model = Model("test", canned_response={"ratings": '{"0": 0, "1": 1, "2": 2}'})

    (result,) = (
        Survey([question])
        .by(Scenario(scenario))
        .by(model)
        .run(
            cache=False,
            disable_remote_cache=True,
            disable_remote_inference=True,
            stop_on_exception=True,
        )
    )

    prompt = result.data["prompt"]["ratings_user_prompt"].text
    rows = prompt.split("Rows:")[1].split("Columns:")[0].splitlines()
    expected_order = ["Second", "First", "Other"]
    assert [row.strip() for row in rows if row.strip()] == [
        f"{index}: {item}" for index, item in enumerate(expected_order)
    ]
    assert result.answer["ratings"] == {
        "Second": "Top",
        "First": "Middle",
        "Other": "Bottom",
    }
    attributes = result.data["question_to_attributes"]["ratings"]
    assert attributes["question_items"] == expected_order
    assert result["randomization"]["matrix_row_orders"]["ratings"] == expected_order


def test_dynamic_matrix_rows_are_isolated_recorded_and_used_by_direct_answers():
    """Each interview uses and records its own reproducible resolved row order."""
    seen_rows = []

    def answer_question_directly(self, question, scenario):
        seen_rows.append((scenario["respondent"], list(question.question_items)))
        return {item: "Never" for item in question.question_items}

    agent = Agent()
    agent.add_direct_question_answering_method(answer_question_directly)
    question = QuestionMatrix(
        question_name="ratings",
        question_text="Rate each item.",
        question_items="{{ scenario.rows }}",
        question_options=["Never", "Often"],
        randomize_items=True,
        items_to_pin=["Other"],
    )
    scenarios = ScenarioList.from_list(
        "rows",
        [["A", "B", "Other"], ["X", "Y", "Other"]],
    )
    scenarios[0]["respondent"] = "first"
    scenarios[1]["respondent"] = "second"

    results = (
        Survey([question])
        .by(scenarios)
        .by(agent)
        .run(
            disable_remote_inference=True,
            disable_remote_cache=True,
        )
    )

    recorded_rows = dict(
        results.select(
            "scenario.respondent", "question_items.ratings_question_items"
        ).to_list()
    )
    direct_rows = dict(seen_rows)

    assert recorded_rows == direct_rows
    assert {frozenset(rows) for rows in recorded_rows.values()} == {
        frozenset(["A", "B", "Other"]),
        frozenset(["X", "Y", "Other"]),
    }
    assert all(rows[-1] == "Other" for rows in recorded_rows.values())
    assert results.select("question_options.ratings_question_options").to_list() == [
        ["Never", "Often"],
        ["Never", "Often"],
    ]
