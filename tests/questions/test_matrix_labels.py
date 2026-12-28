"""Row, column and cell labels on matrix and checkbox matrix questions."""

import json

import pytest

from edsl import Agent, Model, QuestionCheckBox, QuestionFreeText, Scenario, ScenarioList, Survey
from edsl.questions import QuestionBase, QuestionCheckboxMatrix, QuestionMatrix
from edsl.questions.exceptions import QuestionCreationValidationError
from edsl.runner.question_resolution import resolve_question_data

ROWS = {"speed": "How fast?", "care": "How careful?"}
COLUMNS = {"1": "Poor", "2": "Good"}
CELLS = {
    "speed": {"1": "Slow", "2": "Fast"},
    "care": {"1": "Careless", "2": "Careful"},
}
BOTH = pytest.mark.parametrize("cls", [QuestionMatrix, QuestionCheckboxMatrix])


def make(cls=QuestionMatrix, **settings):
    return cls(
        **{
            "question_name": "service",
            "question_text": "Rate each one",
            "question_items": ["speed", "care"],
            "question_options": ["1", "2"],
            **settings,
        }
    )


def run(survey, answers, scenario=None):
    jobs = survey.by(Model("test", canned_response=answers))
    if scenario:
        jobs = jobs.by(scenario)
    return jobs.run(
        disable_remote_cache=True,
        disable_remote_inference=True,
        cache=False,
        progress_bar=False,
        stop_on_exceptions=True,
    )[0]


@BOTH
def test_markdown_does_not_relabel_a_heading_that_matches_another_key(cls):
    q = make(cls, column_labels={"1": "2", "2": "Excellent"})
    rendered = q.to_survey().to_markdown(style="questionnaire")
    assert "2 — Excellent" not in rendered
    assert rendered.count("Excellent") == 1


@BOTH
def test_labels_round_trip(cls):
    q = make(cls, item_labels=ROWS, column_labels=COLUMNS)
    restored = QuestionBase.from_dict(q.to_dict())
    assert restored.item_labels == ROWS
    assert restored.column_labels == COLUMNS
    assert restored.to_dict() == q.to_dict()


def test_existing_positional_label_arguments_keep_their_meaning():
    common = ("service", "Rate each one", list(ROWS), list(COLUMNS), None)
    settings = (True, None, None, False, False, None)
    matrix = QuestionMatrix(*common, *settings, ROWS, COLUMNS, None)
    checkbox = QuestionCheckboxMatrix(*common, None, None, *settings, ROWS, COLUMNS)
    for question in (matrix, checkbox):
        assert question.item_labels == ROWS
        assert question.column_labels == COLUMNS
    cells = QuestionMatrix(*common, *settings, None, None, CELLS)
    assert cells.cell_labels == CELLS


def test_cell_labels_round_trip():
    q = make(cell_labels=CELLS)
    assert QuestionBase.from_dict(q.to_dict()).cell_labels == CELLS


@BOTH
def test_unset_settings_are_not_serialized(cls):
    assert not {
        "item_labels", "column_labels", "cell_labels", "randomize_items", "items_to_pin",
    } & set(make(cls).to_dict())


@BOTH
@pytest.mark.parametrize("setting", ["item_labels", "column_labels"])
@pytest.mark.parametrize(
    "labels", [{}, {"other": "x"}, {"speed": "a", "1": "b"}, ["a", "b"], "{{ x }}"]
)
def test_labels_must_match_the_keys(cls, setting, labels):
    with pytest.raises(QuestionCreationValidationError, match=setting):
        make(cls, **{setting: labels})


@BOTH
def test_labels_must_be_text(cls):
    with pytest.raises(QuestionCreationValidationError, match="item_labels"):
        make(cls, item_labels={"speed": 1, "care": "x"})


@BOTH
def test_keys_cannot_be_numbers_or_templates(cls):
    with pytest.raises(QuestionCreationValidationError, match="column_labels"):
        make(cls, question_options=[1, 2], column_labels={1: "Poor", 2: "Good"})
    with pytest.raises(QuestionCreationValidationError, match="item_labels"):
        make(
            cls,
            question_items=["{{ x }}", "care"],
            item_labels={"{{ x }}": "a", "care": "b"},
        )


@BOTH
def test_column_labels_and_option_labels_conflict(cls):
    with pytest.raises(QuestionCreationValidationError, match="not both"):
        make(
            cls,
            question_options=[1, 2],
            option_labels={1: "a", 2: "b"},
            column_labels=COLUMNS,
        )


@pytest.mark.parametrize(
    "cells",
    [
        {},
        {"speed": ["Slow", "Fast"], "care": ["Careless", "Careful"]},
        {"speed": CELLS["speed"]},
        {"speed": {"1": "Slow", "3": "Fast"}, "care": CELLS["care"]},
        {"speed": {"1": "Slow", "2": None}, "care": CELLS["care"]},
    ],
)
def test_cell_labels_must_name_every_row_and_only_known_columns(cells):
    with pytest.raises(QuestionCreationValidationError, match="cell_labels"):
        make(cell_labels=cells)


def test_cell_labels_left_out_of_a_row_are_blank():
    """Stored as if they had been typed, so nothing downstream sees a gap."""
    short = {"speed": {"2": "Fast"}, "care": {}}
    q = make(cell_labels=short)
    assert q.cell_labels == {"speed": {"1": "", "2": "Fast"}, "care": {"1": "", "2": ""}}
    assert short == {"speed": {"2": "Fast"}, "care": {}}
    assert q.to_dict() == make(cell_labels=q.cell_labels).to_dict()


def test_cell_labels_need_a_fixed_grid():
    with pytest.raises(QuestionCreationValidationError, match="fixed"):
        make(question_items="{{ q0.answer }}", cell_labels=CELLS)
    with pytest.raises(QuestionCreationValidationError, match="text keys"):
        make(
            question_options=[1, 2],
            cell_labels={row: {1: "a", 2: "b"} for row in ("speed", "care")},
        )


def test_checkbox_pins_must_be_rows():
    with pytest.raises(QuestionCreationValidationError, match="items_to_pin"):
        make(QuestionCheckboxMatrix, randomize_items=True, items_to_pin=["other"])


def test_ai_answers_map_codes_to_number_like_keys():
    q = make(item_labels=ROWS, column_labels=COLUMNS, cell_labels=CELLS)
    result = run(Survey([q]), {"service": '{"0": 1, "1": 0}'})
    assert result.answer["service"] == {"speed": "2", "care": "1"}
    prompt = result["prompt"]["service_user_prompt"].text
    for shown in ("0: How fast?", "1: Good", "Column 1: Fast"):
        assert shown in prompt
    assert "speed" not in prompt


def test_checkbox_prompt_pairs_keys_with_labels():
    q = make(QuestionCheckboxMatrix, item_labels=ROWS, column_labels=COLUMNS)
    result = run(Survey([q]), {"service": '{"speed": ["1", "2"], "care": []}'})
    assert result.answer["service"] == {"speed": ["1", "2"], "care": []}
    prompt = result["prompt"]["service_user_prompt"].text
    assert "- speed: How fast?" in prompt
    assert "- 2: Good" in prompt
    assert "only the part before the colon" in prompt


def test_repeated_and_piped_labels_keep_separate_answers():
    q = make(
        item_labels={"speed": "{{ scenario.shop }}", "care": "Joe's"},
        cell_labels={
            "speed": {"1": "Worse than {{ scenario.shop }}", "2": ""},
            "care": {"1": "", "2": ""},
        },
    )
    result = run(
        Survey([q]), {"service": '{"0": 0, "1": 1}'}, Scenario({"shop": "Joe's"})
    )
    prompt = result["prompt"]["service_user_prompt"].text
    assert "0: Joe's" in prompt and "1: Joe's" in prompt
    assert "Column 0: Worse than Joe's" in prompt
    assert "Column 1:" not in prompt  # Blank cells are left out.
    assert result.answer["service"] == {"speed": "1", "care": "2"}


@BOTH
@pytest.mark.parametrize("extra", [False, True])
def test_piped_axes_show_only_their_own_labels(cls, extra):
    piped = "{{ q0.answer }}"
    axis = {"from": piped, "add": ["b"]} if extra else piped
    bank = {"a": "A", "b": "B", "c": "C"}
    if cls is QuestionMatrix:
        q = make(cls, question_items=axis, item_labels=bank)
        kept, axis_name = "item_labels", "question_items"
    else:
        q = make(cls, question_options=axis, column_labels=bank)
        assert q.max_selections == 3
        kept, axis_name = "column_labels", "question_options"
    data = q.to_dict()
    resolved = resolve_question_data(data, {"q0": ["c", "a"]}, {})
    keys = ["c", "a", "b"] if extra else ["c", "a"]
    assert resolved[axis_name] == keys
    assert list(resolved[kept]) == keys
    assert list(data[kept]) == ["a", "b", "c"]
    if cls is QuestionCheckboxMatrix:
        assert resolved["max_selections"] == len(keys)
    QuestionBase.from_dict(resolved)


def test_an_unlabeled_piped_key_is_an_error():
    q = make(question_items="{{ q0.answer }}", item_labels={"a": "A", "b": "B"})
    with pytest.raises(QuestionCreationValidationError, match="missing a label"):
        resolve_question_data(q.to_dict(), {"q0": ["a", "z"]}, {})


def test_checkbox_columns_from_an_earlier_answer_run():
    first = QuestionCheckBox(
        question_name="q0", question_text="Which?", question_options=["a", "b", "c"]
    )
    grid = make(
        QuestionCheckboxMatrix,
        question_options="{{ q0.answer }}",
        column_labels={"a": "Apples", "b": "Bread", "c": "Cheese"},
    )
    result = run(
        Survey([first, grid]),
        {"q0": '["a", "c"]', "service": '{"speed": ["a", "c"], "care": ["c"]}'},
    )
    assert result.answer["service"] == {"speed": ["a", "c"], "care": ["c"]}
    prompt = result["prompt"]["service_user_prompt"].text
    assert "Cheese" in prompt and "Bread" not in prompt
    assert "between 0 and 2 selections" in prompt


def test_labels_follow_shuffled_rows_and_columns():
    q = make(
        item_labels=ROWS, column_labels=COLUMNS, cell_labels=CELLS, randomize_items=True
    )
    orders = set()
    for seed in range(10):
        shown = resolve_question_data(
            q.to_dict(), {}, {}, option_permutation=["2", "1"], item_randomization_seed=seed
        )
        orders.add(tuple(shown["question_items"]))
        assert list(shown["column_labels"]) == ["2", "1"]
        assert shown["cell_labels"]["speed"] == {"2": "Fast", "1": "Slow"}
        text = QuestionBase.from_dict(shown).to_survey().to_markdown(style="questionnaire")
        assert text.index("Good") < text.index("Poor")
        assert text.index("Fast") < text.index("Slow")
    assert len(orders) == 2


def test_checkbox_rows_shuffle_around_pins():
    rows = ["a", "b", "c", "d"]
    q = make(
        QuestionCheckboxMatrix, question_items=rows, randomize_items=True, items_to_pin=["b"]
    )
    orders = {
        tuple(
            resolve_question_data(q.to_dict(), {}, {}, item_randomization_seed=seed)[
                "question_items"
            ]
        )
        for seed in range(20)
    }
    assert len(orders) > 1
    assert all(order[1] == "b" and set(order) == set(rows) for order in orders)


def test_direct_answers_see_the_labels_shown():
    seen = {}

    def answer_question_directly(self, question, scenario):
        seen[question.question_name] = question
        return ["c"] if question.question_name == "q0" else {"speed": ["c"], "care": []}

    agent = Agent()
    agent.add_direct_question_answering_method(answer_question_directly)
    first = QuestionCheckBox(
        question_name="q0", question_text="Which?", question_options=["a", "b", "c"]
    )
    grid = make(
        QuestionCheckboxMatrix,
        question_options="{{ q0.answer }}",
        item_labels=ROWS,
        column_labels={"a": "A", "b": "B", "c": "C"},
    )
    result = Survey([first, grid]).by(agent).run(
        disable_remote_cache=True, disable_remote_inference=True, cache=False,
        progress_bar=False, stop_on_exceptions=True,
    )[0]
    assert result.answer["service"] == {"speed": ["c"], "care": []}
    assert seen["service"].column_labels == {"c": "C"}
    assert seen["service"].max_selections == 1
    assert grid.column_labels == {"a": "A", "b": "B", "c": "C"}


def test_loop_fills_in_every_label():
    q = make(
        question_name="service_{{ scenario.n }}",
        item_labels={"speed": "{{ scenario.shop }} speed", "care": "Care"},
        cell_labels={
            "speed": {"1": "Slower than {{ scenario.shop }}", "2": ""},
            "care": {"1": "", "2": ""},
        },
    )
    looped = q.loop(ScenarioList([Scenario({"n": 1, "shop": "Joe's"})]))[0]
    assert looped.item_labels["speed"] == "Joe's speed"
    assert looped.cell_labels["speed"]["1"] == "Slower than Joe's"


def test_apply_function_changes_labels_and_not_keys():
    q = make(item_labels=ROWS, column_labels=COLUMNS, cell_labels=CELLS)
    loud = q.apply_function(lambda v: v.upper() if isinstance(v, str) else v)
    assert loud.question_items == ["speed", "care"]
    assert loud.item_labels["speed"] == "HOW FAST?"
    assert loud.cell_labels["speed"]["2"] == "FAST"


@BOTH
def test_html_shows_escaped_labels(cls):
    q = make(
        cls, item_labels={**ROWS, "speed": "<b>Fast</b>"}, column_labels={**COLUMNS, "1": "P&Q"}
    )
    html = q.question_html_content
    assert "&lt;b&gt;Fast" in html and "<b>" not in html
    assert "P&amp;Q" in html


@BOTH
def test_prompts_preview_before_the_piped_answer_exists(cls):
    first = QuestionCheckBox(
        question_name="q0", question_text="Which?", question_options=["a", "b"]
    )
    bank = {"a": "A", "b": "B"}
    if cls is QuestionMatrix:
        q = make(cls, question_items="{{ q0.answer }}", item_labels=bank)
    else:
        q = make(cls, question_options="{{ q0.answer }}", column_labels=bank)
    prompts = Survey([first, q]).by(Model("test")).prompts()
    assert "Placeholder" in str(prompts.to_dicts() if hasattr(prompts, "to_dicts") else prompts)


def test_an_unlabeled_piped_key_fails_the_interview():
    first = QuestionCheckBox(
        question_name="q0", question_text="Which?", question_options=["a", "z"]
    )
    q = make(question_items="{{ q0.answer }}", item_labels={"a": "A"})
    with pytest.raises(Exception, match="missing a label"):
        run(Survey([first, q]), {"q0": '["a", "z"]', "service": '{"0": 0, "1": 1}'})


@BOTH
@pytest.mark.parametrize("labels", [{"item_labels": ROWS}, {"column_labels": COLUMNS}])
def test_paper_surveys_ask_labeled_matrices_online(cls, labels):
    from edsl.surveys.paper import paper_split

    assert paper_split(Survey([make(cls)]), {}) == []
    survey = Survey([make(cls, **labels)])
    assert paper_split(survey, {}) == ["service"]
    with pytest.raises(ValueError, match="cannot be printed"):
        paper_split(survey, {"survey": {"paper": {"modes": {"service": "paper"}}}})


@BOTH
@pytest.mark.parametrize("blank", ["", "  "])
def test_column_labels_cannot_be_blank(cls, blank):
    with pytest.raises(QuestionCreationValidationError, match="cannot be blank"):
        make(cls, column_labels={"1": blank, "2": "Good"})
    make(cls, item_labels={"speed": blank, "care": "Care"})


def test_direct_answers_see_piped_labels_filled_in():
    seen = {}

    def answer_question_directly(self, question, scenario):
        seen[question.question_name] = question
        if question.question_name == "q0":
            return ["a"]
        return {"speed": "1", "care": "2"}

    agent = Agent(traits={"town": "Leeds"})
    agent.add_direct_question_answering_method(answer_question_directly)
    first = QuestionCheckBox(
        question_name="q0", question_text="Which?", question_options=["a", "b"]
    )
    q = make(
        item_labels={"speed": "{{ scenario.shop }} speed", "care": "Care in {{ agent.town }}"},
        column_labels={"1": "Not {{ q0.answer[0] }}", "2": "Good"},
        cell_labels={
            "speed": {"1": "{{ scenario.shop }} was slow", "2": ""},
            "care": {"1": "", "2": ""},
        },
    )
    result = Survey([first, q]).by(agent).by(Scenario({"shop": "Joe's"})).run(
        disable_remote_cache=True, disable_remote_inference=True, cache=False,
        progress_bar=False, stop_on_exceptions=True,
    )[0]
    shown = seen["service"]
    assert shown.item_labels == {"speed": "Joe's speed", "care": "Care in Leeds"}
    assert shown.column_labels == {"1": "Not a", "2": "Good"}
    assert shown.cell_labels["speed"] == {"1": "Joe's was slow", "2": ""}
    assert result.answer["service"] == {"speed": "1", "care": "2"}
    assert q.item_labels["speed"] == "{{ scenario.shop }} speed"


@pytest.mark.parametrize(
    "labels",
    [
        {"item_labels": {"speed": "Speed at {{ q0.answer }}", "care": "Care"}},
        {"column_labels": {"1": "Poor for {{ q0.answer }}", "2": "Good"}},
        {
            "cell_labels": {
                "speed": {"1": "Slow for {{ q0.answer }}", "2": "Fast"},
                "care": {"1": "", "2": ""},
            }
        },
    ],
    ids=lambda labels: next(iter(labels)),
)
def test_a_label_can_be_the_only_use_of_an_earlier_answer(labels):
    first = QuestionFreeText(question_name="q0", question_text="Which shop?")
    survey = Survey([first, make(**labels)])
    assert survey.dag() == {1: {0}}
    with pytest.raises(Exception, match="internal dependencies"):
        survey.add_question_group("q0", "service", "page")

    result = run(survey, {"q0": "Joe's", "service": '{"0": 0, "1": 1}'})
    assert "for Joe's" in result["prompt"]["service_user_prompt"].text or (
        "Speed at Joe's" in result["prompt"]["service_user_prompt"].text
    )


@pytest.mark.parametrize("shuffled", [False, True])
@pytest.mark.parametrize(
    "columns, shown",
    [
        ("{{ q0.answer }}", {"a": "Apples"}),
        ({"from": "{{ q0.answer }}", "add": ["c"]}, {"a": "Apples", "c": "Cheese"}),
    ],
)
@BOTH
def test_columns_resolved_late_keep_only_their_own_labels(cls, columns, shown, shuffled):
    if cls is QuestionMatrix and len(shown) == 1:
        pytest.skip("a matrix needs two columns")
    first = QuestionCheckBox(
        question_name="q0", question_text="Which?", question_options=["a", "b"]
    )
    grid = make(
        cls,
        question_options=columns,
        column_labels={"a": "Apples", "b": "Bread", "c": "Cheese"},
    )
    survey = Survey([first, grid], questions_to_randomize=["service"] if shuffled else [])
    checkbox = cls is QuestionCheckboxMatrix
    answer = {"speed": ["a"], "care": []} if checkbox else {"0": 0, "1": 1}
    result = run(survey, {"q0": '["a"]', "service": json.dumps(answer)})

    prompt = result["prompt"]["service_user_prompt"].text
    assert all(label in prompt for label in shown.values())
    assert "Bread" not in prompt
    if checkbox:
        assert result.answer["service"] == answer
        assert f"between 0 and {len(shown)} selections" in prompt
    else:
        assert set(result.answer["service"].values()) == set(shown)
    assert set(grid.column_labels) == {"a", "b", "c"}
