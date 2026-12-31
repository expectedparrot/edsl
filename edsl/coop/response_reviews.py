"""Bound browser receipts to literal stops and edits to independent responses."""
import re


def validate_response_reviews(survey, settings):
    from ..questions import SurveyMessage, QuestionCompute
    from ..surveys import EndOfSurvey

    questions = survey.question_names_to_questions()
    names = survey.question_names

    def standalone(name):
        position = names.index(name)
        return not any(a <= position <= b and a != b for a, b in survey.question_groups.values())

    if len(set(settings.response_summary_on_exit)) != len(settings.response_summary_on_exit):
        raise ValueError("Response receipt markers must be distinct.")
    for name in settings.response_summary_on_exit:
        marker = questions.get(name)
        if (not isinstance(marker, QuestionCompute) or marker.result_type != "text"
                or marker.question_text != "end" or not standalone(name)):
            raise ValueError(f"Expected a standalone literal end marker for {name!r}.")
        stops = [r for r in survey.rule_collection.applicable_rules(names.index(name)) if r.priority >= 0]
        if (len(stops) != 1 or stops[0].next_q != EndOfSurvey
                or stops[0].expression not in ("True", "{{ " + name + ".answer }} == 'end'")):
            raise ValueError(f"Response receipt marker {name!r} requires an explicit stop.")
    for name in settings.response_reviews:
        if not isinstance(questions.get(name), SurveyMessage) or not standalone(name):
            raise ValueError(f"Expected a standalone SurveyMessage for response review {name!r}.")
    if not any(settings.response_reviews.values()):
        return

    # A correction must never invalidate a page, a quota write or an assignment.
    # Allow pre-question allocation by respondent ID, with guards on compute outputs.
    inputs = {name for name, q in questions.items() if q.question_type in (
        "free_text", "multiple_choice", "numerical"
    )}
    dependencies = [rule.expression for rule in survey.rule_collection if rule.priority >= 0]
    for q in questions.values():
        if q.question_type not in ("survey_message", "compute") and q.question_name not in inputs:
            raise ValueError("Editable reviews support text, numerical and single choice inputs only.")
        for value in (q.question_text, *(getattr(q, "question_options", None) or [])):
            if isinstance(value, str) and ("{{" in value or "{%" in value):
                dependencies.append(value)
    if (settings.in_page_conditions or settings.page_timers or survey._state_writes
            or any(inputs.intersection(re.findall(r"\w+", expr)) for expr in dependencies)
            or any(step.get("inputs") != {"respondent_id": {"$current": ["agent", "respondent_id"]}}
                   or step.get("command") != "allocate"
                   for steps in survey.to_dict().get("state_steps", {}).get("before_writes", {}).values()
                   for step in steps)):
        raise ValueError("Editable reviews require independent answers without answer-dependent routing or writes.")
