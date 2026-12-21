"""Rehearse a branching employment survey with a simulated respondent."""

from edsl import (
    QuestionFreeText,
    QuestionLinearScale,
    QuestionNumerical,
    QuestionYesNo,
    Survey,
)


def employment_survey():
    survey = Survey(
        [
            QuestionYesNo(
                question_name="employed",
                question_text="Do you currently have a paid job?",
            ),
            QuestionFreeText(
                question_name="employer", question_text="Who do you work for?"
            ),
            QuestionNumerical(
                question_name="hours",
                question_text="How many hours do you usually work each week?",
                min_value=0,
                max_value=168,
            ),
            QuestionYesNo(
                question_name="looking",
                question_text="Are you currently looking for paid work?",
            ),
            QuestionLinearScale(
                question_name="satisfaction",
                question_text="How satisfied are you with your life overall?",
                question_options=[1, 2, 3, 4, 5],
                option_labels={1: "Very dissatisfied", 5: "Very satisfied"},
            ),
        ]
    )
    survey.add_rule("employed", "{{ employed.answer }} == 'No'", "looking")
    survey.add_rule("hours", "{{ employed.answer }} == 'Yes'", "satisfaction")
    survey.add_question_group("employer", "hours", "job_details")
    return survey


def simulate(model, respondent, max_turns=8):
    """The respondent sees only spoken questions, never the interviewer's guide."""
    session = employment_survey().conversational_session(model=model)
    for _ in range(max_turns):
        question = session.next_question()
        if question is None:
            break
        reply = respondent(question)
        session.process_utterance(reply, interviewer_text=question)
    return session


def replay():
    """Offline demonstration. Each proposal stands in for one extractor decision."""
    session = employment_survey().conversational_session()
    for reply, proposals in [
        (
            "Yes, I work for North Star.",
            {"employed": ("Yes", "Yes"), "employer": ("North Star", "North Star")},
        ),
        (
            "Actually I no longer have a paid job.",
            {"employed": ("No", "I no longer have a paid job")},
        ),
        ("I'm not looking.", {"looking": ("No", "not looking")}),
        ("Four out of five.", {"satisfaction": (4, "Four")}),
    ]:
        print("Interviewer:", session.next_question())
        print("Respondent:", reply)
        turn = session.process_utterance(
            reply,
            proposals={
                name: {"value": value, "quote": quote}
                for name, (value, quote) in proposals.items()
            },
        )
        if turn.invalidated:
            print("Cleared:", ", ".join(turn.invalidated))
        print("Current answers:", session.answers)
    return session.to_results()


if __name__ == "__main__":
    replay()
