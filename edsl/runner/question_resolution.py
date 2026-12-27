"""Resolve a stored question the way its prompt resolved it.

An answer must be validated against the question the model actually saw: piped
options, matrix rows and prices filled in from prior answers or the scenario,
and options and rows in the order this interview shuffled them. Both the local
executor and Coop's worker validate through ``resolve_question_for_validation``
so the two cannot drift apart.
"""

from typing import Any, Optional

from .presentation import served_option_content
from .service import JobService


def _is_template(value: Any) -> bool:
    if isinstance(value, str):
        return "{{" in value
    if isinstance(value, list):
        return any(isinstance(item, str) and "{{" in item for item in value)
    return isinstance(value, dict) and "from" in value


def _has_piped_headings(data):
    # Legacy matrix rows can already contain literal respondent text.
    if data.get("question_type") != "side_by_side" and not (
        data.get("question_type") == "matrix" and data.get("column_labels")
    ):
        return False
    return any(
        token in text
        for text in [
            *(c["label"] for c in data.get("question_columns", ())),
            *(data.get("item_labels") or {}).values(),
            *(data.get("column_labels") or {}).values(),
        ]
        for token in ("{{", "{%", "{#")
    )


def _has_templates(data):
    numbers = any(
        isinstance(part, dict) and "numeric_answer" in part
        for parts in (data.get("option_content") or {}).values() for part in parts
    )
    return numbers or _has_piped_headings(data) or any(_is_template(value) for value in data.values())


def _table_renderer(answers, scenario):
    """Render the display labels as text, preserving the column IDs and scales."""
    from ..questions.question_base_gen_mixin import TemplateRenderer

    row = dict(scenario or {})
    context = {
        **row,
        **{key: {"answer": value} for key, value in answers.items()},
        "scenario": {k: v for k, v in row.items() if not str(k).startswith("_")},
    }
    renderer = TemplateRenderer()
    return lambda text: renderer.render_string(text, context)


def resolve_table_labels(labels, answers, scenario):
    render = _table_renderer(answers, scenario)
    return {key: render(value) for key, value in labels.items()}


def resolve_table_headings(columns, answers, scenario):
    render = _table_renderer(answers, scenario)
    return [
        {**column, "label": render(column["label"])}
        for column in columns
    ]


def _as_prices(prices: Any) -> list:
    """Coerce resolved QuestionDemand prices to floats, as the prompt does."""
    if isinstance(prices, tuple):
        prices = list(prices)
    if not isinstance(prices, list):
        raise ValueError("QuestionDemand prices must resolve to a list of numbers.")
    try:
        return [float(price) for price in prices]
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "QuestionDemand prices must resolve to a list of numbers."
        ) from exc


def resolve_question_data(
    question_data: dict,
    answer_dict: dict,
    scenario: Any,
    option_permutation: Optional[list] = None,
    item_randomization_seed: Optional[int] = None,
) -> dict:
    """Return question_data with templates resolved and per-interview order applied.

    Returns question_data itself when nothing needs resolving, else a copy.
    """
    resolved = dict(question_data)
    if resolved.get("option_content"):
        from ..questions.option_content import resolve_numeric_parts

        resolved["option_content"] = resolve_numeric_parts(resolved["option_content"], answer_dict)
    if option_permutation is not None:
        resolved["question_options"] = option_permutation

    if _is_template(resolved.get("question_options")):
        resolved["question_options"] = JobService._resolve_question_options(
            resolved["question_options"], answer_dict, scenario
        )

    if resolved.get("question_type") == "matrix" and resolved.get("column_labels"):
        from ..questions.question_matrix import visible_column_labels

        resolved["column_labels"] = visible_column_labels(
            resolved["question_options"], resolved["column_labels"]
        )

    if resolved.get("question_type") == "checkbox_matrix" and resolved.get("column_labels"):
        from ..questions.question_checkbox_matrix import resolve_column_bank

        resolve_column_bank(resolved)

    # Matrix rows are shuffled per interview whether piped or static.
    if "question_items" in resolved and (
        _is_template(resolved["question_items"]) or resolved.get("randomize_items")
    ):
        resolved["question_items"] = JobService._resolve_question_items(
            resolved, answer_dict, scenario, item_randomization_seed
        )

    if resolved.get("question_type") in ("matrix", "checkbox_matrix"):
        from ..questions.matrix_labels import keep_visible_labels

        keep_visible_labels(resolved)

    if _has_piped_headings(resolved):
        if resolved.get("item_labels"):
            resolved["item_labels"] = resolve_table_labels(
                resolved["item_labels"], answer_dict, scenario
            )
        if resolved.get("column_labels"):
            resolved["column_labels"] = resolve_table_labels(
                resolved["column_labels"], answer_dict, scenario
            )
        if resolved.get("question_columns"):
            resolved["question_columns"] = resolve_table_headings(
                resolved["question_columns"], answer_dict, scenario
            )

    if _is_template(resolved.get("prices")):
        resolved["prices"] = _as_prices(
            JobService._resolve_question_options(
                resolved["prices"], answer_dict, scenario
            )
        )

    # min_value, max_value and any other templated string field.
    for key, value in question_data.items():
        if key in ("question_options", "question_items", "prices"):
            continue
        if isinstance(value, str) and "{{" in value:
            resolved[key] = JobService._resolve_template_string(
                value, answer_dict, scenario
            )

    return resolved if resolved != question_data else question_data


def _interview_order(interview_def: Any, question_name: str) -> tuple:
    """This interview's option permutation and row seed for the question."""
    permutations = getattr(interview_def, "question_option_permutations", None) or {}
    seeds = getattr(interview_def, "question_item_randomization_seeds", None) or {}
    return permutations.get(question_name), seeds.get(question_name)


def _needs_resolution(question_data: dict, option_permutation: Any) -> bool:
    if option_permutation is not None:
        return True
    if question_data.get("randomize_items") and "question_items" in question_data:
        return True
    return _has_templates(question_data)


def resolve_question_for_validation(
    job_service: JobService, job_id: str, interview_id: str, question_data: dict
) -> dict:
    """Resolve a stored question for one interview before validating its answer."""
    interview_def = job_service._interviews.get_definition(job_id, interview_id)
    option_permutation, item_seed = _interview_order(
        interview_def, question_data.get("question_name")
    )
    option_randomizations = (
        getattr(interview_def, "question_option_randomizations", None) or {}
        if interview_def
        else {}
    )
    question_name = question_data.get("question_name")
    has_deferred_draw = question_name in option_randomizations
    if not _needs_resolution(question_data, option_permutation) and not has_deferred_draw:
        return question_data

    answer_dict: dict = {}
    scenario = None
    if has_deferred_draw or _is_template(option_permutation) or _has_templates(question_data):
        answers = job_service._answers.get_all_for_interview(job_id, interview_id)
        answer_dict = {a.question_name: a.answer for a in answers}
        if interview_def:
            scenario = job_service._jobs.get_scenario(job_id, interview_def.scenario_id)

    resolved = resolve_question_data(
        question_data,
        answer_dict,
        scenario,
        option_permutation=option_permutation,
        item_randomization_seed=item_seed,
    )
    if has_deferred_draw:
        resolved = dict(resolved)
        resolved["question_options"] = job_service._resolve_interview_options(
            question_data, interview_def, answer_dict, scenario
        )
        if resolved.get("question_type") in ("matrix", "checkbox_matrix"):
            from ..questions.matrix_labels import keep_visible_labels

            keep_visible_labels(resolved)
    return served_option_content(resolved)
