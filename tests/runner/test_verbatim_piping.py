import json

import pytest

from edsl import Model, QuestionFreeText, Results, Scenario, Survey
from edsl.prompts import Prompt


@pytest.mark.parametrize(
    "subject",
    [
        "Your order is ready",
        "Thanks from {{ shop }}!",
        "Hello {{",
        "A {# note #} B",
        "{% if shop %}sale{% endif %}",
        "  «{{shop}}», again  ",
    ],
)
def test_review_preserves_the_subject_in_prompt_and_saved_presentation(
    tmp_path, subject
):
    report = QuestionFreeText(
        question_name="reported", question_text="Copy the subject."
    )
    review = QuestionFreeText(
        question_name="review",
        question_text="At {{ opening }}, reported «{{ reported.answer | verbatim }}».",
    )
    survey = Survey([report, review])
    path = tmp_path / "pilot.ep"
    survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)

    def respond(user_prompt, system_prompt, files_list):
        return subject if user_prompt.startswith("Copy the subject.") else "Unclear."

    results = (
        survey.by(Scenario({"opening": "{{shop}}", "shop": "Pine"}))
        .by(Model("test", func=respond))
        .run(
            disable_remote_inference=True,
            disable_remote_cache=True,
            cache=False,
            stop_on_exception=True,
        )
    )
    path = tmp_path / "reviewed.ep"
    results.git.save(path)
    saved = Results.git.load(path, sync_coop=False)
    # The test model's ordinary free-text parsing strips surrounding whitespace.
    # The reviewer must see the exact answer EDSL recorded.
    answer = saved[0].answer["reported"]
    assert answer == subject.strip() or answer == subject
    expected = f"At Pine, reported «{answer}»."
    assert (
        str(saved.select("prompt.review_user_prompt").to_list()[0]).splitlines()[0]
        == expected
    )
    assert saved.select("question_text.review_question_text").to_list() == [expected]
    assert "EDSL_QUOTE_" not in json.dumps(saved.to_dict(), default=str)


def test_filter_runs_after_researcher_expressions_and_preserves_undefined_diagnostics():
    data = {"quote": {"subject": "{{shop}}"}, "nested": "{{shop}}", "shop": "Pine"}
    text = (
        "{% set s=quote.subject %}{% if s == nested %}{{ s|length }}:"
        "{{ s|upper|verbatim }} / {{ s|verbatim }}{% endif %} / {{ nested }} / {{ absent }}"
    )
    result = Prompt(text).render(data)
    assert str(result) == "8:{{SHOP}} / {{shop}} / Pine / {{ absent }}"
    assert result.undefined_template_variables({}) == ["absent"]
    assert (
        str(Prompt("{{ quote|verbatim }}").render({"quote": "  x {{  "})) == "  x {{  "
    )


def test_unfiltered_author_templates_still_expand():
    result = Prompt("{{ subject }}").render(
        {"subject": "Hi {{ shop }}", "shop": "Pine"}
    )
    assert str(result) == "Hi Pine"


def test_invalid_nested_text_has_actionable_error_and_clean_stdout(capsys):
    from jinja2 import TemplateSyntaxError

    with pytest.raises(TemplateSyntaxError, match="prior.answer .*verbatim"):
        Prompt("Quote: «{{ value }}».").render({"value": "Hi {{"})
    assert capsys.readouterr().out == ""
    # A syntax error already present in the author's template has a different cause.
    with pytest.raises(TemplateSyntaxError) as error:
        Prompt("Quote: {{").render({"value": "Hi"})
    assert "verbatim" not in str(error.value)


def test_repeated_filter_and_captured_values_never_expose_internal_fragments():
    text = '{{ vars.set("copied", [s|verbatim]) }}{{s|verbatim|verbatim}}'
    result = Prompt(text).render({"s": "{{shop}}!"})
    assert str(result) == "{{shop}}!"
    assert result.captured_variables == {"copied": ["{{shop}}!"]}
    assert str(Prompt("{{ '{{shop}}'|verbatim }}").render({})) == "{{shop}}"


@pytest.mark.parametrize("subject", ["Thanks from {{ shop }}!", "Unfinished {{"])
@pytest.mark.parametrize("use_code", [False, True])
def test_verbatim_choice_survives_preparation_and_prompt_render(tmp_path, subject, use_code):
    from edsl import QuestionMultipleChoice

    survey = Survey([
        QuestionFreeText(question_name="reported", question_text="Copy the subject."),
        QuestionMultipleChoice(
            question_name="review", question_text="At {{ shop }}, which subject did you see?",
            question_options=["{{ reported.answer | verbatim }}", "Other at {{ shop }}"],
            use_code=use_code,
        ),
    ])

    def respond(user_prompt, system_prompt, files_list):
        if user_prompt.startswith("Copy the subject."):
            return subject
        return "0" if use_code else json.dumps(subject)

    results = survey.by(Scenario({"shop": "Pine"})).by(Model("test", func=respond)).run(
        disable_remote_inference=True, disable_remote_cache=True, cache=False,
        stop_on_exception=True,
    )
    path = tmp_path / "choices.ep"
    results.git.save(path)
    saved = Results.git.load(path, sync_coop=False)
    prompt = str(saved.select("prompt.review_user_prompt").to_list()[0])
    assert subject in prompt and "Other at Pine" in prompt
    assert saved.select("answer.review").to_list() == [subject]
    assert saved.select("question_options.review_question_options").to_list() == [[subject, "Other at Pine"]]
    assert "EDSL_QUOTE_" not in json.dumps(saved.to_dict(), default=str)


def test_budget_prompt_preserves_repeated_verbatim_labels_and_stores_keys():
    from edsl import QuestionBudget

    literal = "{{ shop }} **literal**"
    survey = Survey([
        QuestionFreeText(question_name="name_it", question_text="Name it."),
        QuestionBudget("split", "Split 100 at {{ shop }}.", ["a", "b"], 100,
                       option_labels=dict.fromkeys(["a", "b"], "{{ name_it.answer | verbatim }}")),
    ])

    def respond(user_prompt, system_prompt, files_list):
        return literal if user_prompt.startswith("Name it.") else "[10,90]"

    results = survey.by(Scenario({"shop": "Pine"})).by(Model("test", func=respond)).run(
        disable_remote_inference=True, disable_remote_cache=True, cache=False, stop_on_exception=True,
    )
    prompt = str(results.select("prompt.split_user_prompt").to_list()[0])
    assert "0: " + literal in prompt and "1: " + literal in prompt
    assert results[0].answer["split"] == [{"a": 10}, {"b": 90}]
