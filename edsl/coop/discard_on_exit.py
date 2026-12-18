"""Only a dedicated, literal server-computed stop may discard a human attempt."""


def discard_markers(survey, settings):
    """Return validated marker names and their expected submitted values."""
    from ..questions import QuestionCompute
    from ..surveys import EndOfSurvey

    questions = survey.question_names_to_questions()
    markers = {}
    for name in settings.discard_on_exit:
        question = questions.get(name)
        if (
            not isinstance(question, QuestionCompute)
            or question.result_type != "text"
            or question.question_text not in ("QuotaMet", "Screened")
            or name in markers
        ):
            raise ValueError(f"Expected a distinct literal Screened or QuotaMet compute marker for {name!r}.")
        value = question.question_text
        index = survey.question_names.index(name)
        # A default next question at the end of the survey is not a stop rule.
        rules = [r for r in survey.rule_collection.applicable_rules(index) if r.priority >= 0]
        if (
            len(rules) != 1 or rules[0].next_q != EndOfSurvey
            or rules[0].expression not in ("True", "{{ " + name + ".answer }} == " + repr(value))
            or any(start <= index <= end and start != end for start, end in survey.question_groups.values())
        ):
            raise ValueError(f"Discard marker {name!r} requires its own page and an explicit matching stop rule.")
        messages = settings.completion_messages
        # Only an explicit, marker-specific notice can accompany a discard.
        # The browser receives it with the final request, without a saved row.
        if messages and name not in messages.by_question and messages.default_text is not None:
            raise ValueError("A discarded attempt cannot inherit a completion message.")
        markers[name] = value
    return markers
