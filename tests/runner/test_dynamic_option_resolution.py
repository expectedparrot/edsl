"""Regression tests for dynamic question options in the current runner."""

import json

import pytest

from edsl.runner.service import JobService


def test_carried_options_with_static_choice_render_to_a_valid_runtime_question():
    from edsl import Model, QuestionMultipleChoice
    from edsl.runner.render import RenderService
    from edsl.runner.storage import InMemoryStorage

    question = QuestionMultipleChoice(
        question_name="pick",
        question_text="Which fruit first?",
        question_options={"from": "{{ donor.answer }}", "add": ["Other"]},
    )
    original = question.to_dict()
    rendered = RenderService(InMemoryStorage())._render_with_edsl(
        scenario_data={},
        agent_data={},
        model_data=Model("test").to_dict(),
        question_data=original,
        current_answers={"donor": ["Lemon", "Pear"]},
    )
    assert rendered["resolved_question"]["question_options"] == [
        "Lemon",
        "Pear",
        "Other",
    ]
    assert all(
        option in rendered["user_prompt"] for option in ["Lemon", "Pear", "Other"]
    )
    assert question.to_dict() == original


@pytest.mark.parametrize("use_code", [False, True])
@pytest.mark.parametrize("selected", ["Pear", "Other"])
def test_checkbox_carry_forward_after_package_round_trip(tmp_path, use_code, selected):
    from edsl import Model, QuestionCheckBox, QuestionMultipleChoice, Survey

    survey = Survey(
        [
            QuestionCheckBox(
                question_name="donor",
                question_text="Choose fruits.",
                question_options=["Apple", "Lemon", "Pear", "Plum"],
            ),
            QuestionMultipleChoice(
                question_name="pick",
                question_text="Which fruit first?",
                question_options={"from": "{{ donor.answer }}", "add": ["Other"]},
                use_code=use_code,
            ),
        ]
    )
    path = tmp_path / "fruits.ep"
    survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    expected_options = ["Lemon", "Pear", "Other"]
    prompts = []

    def reply(user_prompt, system_prompt, files_list):
        if "Which fruit first?" in user_prompt:
            prompts.append(user_prompt)
            return (
                str(expected_options.index(selected))
                if use_code
                else json.dumps(selected)
            )
        return json.dumps(["Lemon", "Pear"])

    results = survey.by(Model("test", func=reply)).run(
        cache=False,
        disable_remote_cache=True,
        disable_remote_inference=True,
        skip_retry=True,
        stop_on_exception=True,
    )
    assert results.select("answer.pick").to_list() == [selected]
    assert results.select("question_options.pick").to_list() == [expected_options]
    assert len(prompts) == 1
    assert [prompts[0].index(option) for option in expected_options] == sorted(
        prompts[0].index(option) for option in expected_options
    )
    assert survey.questions[1].question_options == {
        "from": "{{ donor.answer }}",
        "add": ["Other"],
    }


def test_resolves_prior_answer_inside_mixed_option_list():
    options = ["cherry", "blackberry", "{{ favorite.answer }}"]

    resolved = JobService._resolve_question_options(
        options,
        {"favorite": "Other: mango"},
        scenario=None,
    )

    assert resolved == ["cherry", "blackberry", "Other: mango"]


def test_resolves_prior_answer_inside_randomized_option_permutation():
    permutation = ["{{ favorite.answer }}", "blackberry", "cherry"]

    resolved = JobService._resolve_question_options(
        permutation,
        {"favorite": "Other: mango"},
        scenario=None,
    )

    assert resolved == ["Other: mango", "blackberry", "cherry"]


@pytest.mark.parametrize("use_code", [False, True])
@pytest.mark.parametrize("source", ["scenario", "prior"])
@pytest.mark.parametrize("selected_index", [0, 2])
def test_carried_nested_templates_match_prompt_and_saved_choices(
    use_code, source, selected_index
):
    from edsl import Model, QuestionCheckBox, QuestionMultipleChoice, Scenario, Survey

    base_options = ["{{ scenario.label }}", "Pear"]
    literal = "Keep {{ scenario.label }} literally"
    expected = ["Lemon", "Pear", literal, "Other"]
    option_spec = {
        "from": (
            "{{ scenario.options }}" if source == "scenario" else "{{ donor.answer }}"
        ),
        "add": ["{{ scenario.literal | verbatim }}", "{{ scenario.extra }}"],
    }
    question = QuestionMultipleChoice(
        question_name="pick",
        question_text="Pick one.",
        question_options=option_spec,
        use_code=use_code,
    )
    questions = (
        []
        if source == "scenario"
        else [
            QuestionCheckBox(
                question_name="donor",
                question_text="List the choices.",
                question_options=["{{ scenario.template | verbatim }}", "Pear"],
            )
        ]
    )
    survey = Survey([*questions, question])
    scenario = Scenario(
        {
            "options": base_options,
            "label": "Lemon",
            "literal": literal,
            "extra": "{{ scenario.other }}",
            "other": "Other",
            "template": "{{ scenario.label }}",
        }
    )
    prompts = []

    def respond(user_prompt, system_prompt, files_list):
        if user_prompt.startswith("List the choices."):
            return json.dumps(base_options)
        prompts.append(user_prompt)
        return str(selected_index) if use_code else json.dumps(expected[selected_index])

    results = (
        survey.by(scenario)
        .by(Model("test", func=respond))
        .run(
            cache=False,
            disable_remote_cache=True,
            disable_remote_inference=True,
            stop_on_exception=True,
        )
    )
    assert results.select("answer.pick").to_list() == [expected[selected_index]]
    assert results.select("question_options.pick").to_list() == [expected]
    assert all(option in prompts[0] for option in expected)
    assert "EDSL_QUOTE_" not in json.dumps(results.to_dict(), default=str)
    assert question.question_options == option_spec
    assert scenario["options"] == base_options
