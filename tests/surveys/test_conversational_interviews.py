"""Handoffs between structured survey questions and qualitative interviews."""

import json

import pytest

from edsl import QuestionInterview, QuestionNumerical, QuestionYesNo, Results, Survey


def interview(name="why", limit=2, guide="Explore the reasons."):
    return QuestionInterview(
        question_name=name,
        question_text="Understand the decision.",
        interview_guide=guide,
        max_turns=limit,
    )


def survey():
    s = Survey(
        [
            QuestionYesNo(question_name="train", question_text="Took the train?"),
            interview(guide="Explore the reasons for {{ train.answer }}."),
            QuestionNumerical(question_name="score", question_text="Your rating?"),
        ]
    )
    s.add_rule("train", "{{ train.answer }} == 'No'", "score")
    return s


def answer(value):
    return {"value": value, "quote": str(value)}


def utterance(role, text):
    return {"role": role, "content": [{"type": "text", "text": text}]}


def test_model_interview_pauses_extraction_and_resumes_without_leaking_transcript():
    asks = iter(
        [
            "Took the train?",
            '{"done":false,"question":"Why?"}',
            '{"done":false,"question":"Anything else?"}',
            "Your rating?",
        ]
    )
    guides = []
    extractions = []

    def ask(system, prompt):
        guides.append(json.loads(prompt))
        return next(asks)

    def extract(system, prompt):
        data = json.loads(prompt)
        extractions.append(data)
        assert "why" not in data["candidates"]
        assert "secret" not in prompt
        if data["current"] == "train":
            assert "score" not in data["candidates"]
            return json.dumps({"train": answer("Yes"), "score": answer(4)})
        return json.dumps({"score": answer(5)})

    s = survey().conversational_session(model=extract, interviewer_model=ask)
    assert s.next_question() == "Took the train?"
    turn = s.process_utterance("Yes, 4")
    assert turn.rejected["score"] == "outside_window"
    assert s.active_interview.interview_guide == "Explore the reasons for Yes."
    assert s.next_question() == "Why?"
    assert guides[-1]["remaining_turns"] == 2
    assert guides[-1]["guide"] == "Explore the reasons for Yes."
    assert s.process_utterance("A secret.").accepted == []
    assert s.answers == {"train": "Yes"}
    assert s.next_question() == s.next_question() == "Anything else?"
    assert guides[-1]["remaining_turns"] == 1
    assert len(guides) == 3 and len(extractions) == 1
    assert s.process_utterance("My secret rating is 4").accepted == ["why"]
    assert s.interview_transcript == [] and s.active_interview is None
    assert len(guides) == 3 and len(extractions) == 1
    assert "secret" not in s.next_instructions()
    assert s.next_question() == "Your rating?"
    assert "previous_exchange" not in guides[-1]
    s.process_utterance("5")
    assert s.complete and len(extractions) == 2
    expected = [
        utterance("interviewer", "Why?"),
        utterance("respondent", "A secret."),
        utterance("interviewer", "Anything else?"),
        utterance("respondent", "My secret rating is 4"),
    ]
    assert s.answers == {"train": "Yes", "why": expected, "score": 5}
    result = Results.from_dict(s.to_results().to_dict())[0]
    assert result.answer == s.answers


def test_skipped_interview_and_reopened_boundary():
    s = survey().conversational_session()
    s.process_utterance("No", proposals={"train": answer("No")})
    assert s.current_name == "score"
    turn = s.process_utterance(
        "Yes, 4", proposals={"train": answer("Yes"), "score": answer(4)}
    )
    assert s.current_name == "why"
    assert turn.rejected == {"score": "requires_separate_turn"}
    s.process_utterance("Cheap", interviewer_text="Why?", end_interview=True)
    assert s.current_name == "score"
    assert "score" not in s.answers
    turn = s.process_utterance("No", proposals={"train": answer("No")})
    assert turn.invalidated == ["train", "why"]
    s.process_utterance("5", proposals={"score": answer(5)})
    assert s.to_results()[0].answer == {"train": "No", "score": 5, "why": None}


def test_external_interviewer_controls_early_end_and_cannot_inject_answers():
    def unused(*_):
        pytest.fail("No model should be called during an external interview")

    s = Survey([interview(), interview("other", 1)]).conversational_session(
        model=unused
    )
    assert "Explore the reasons" in s.next_instructions()
    with pytest.raises(ValueError, match="proposals"):
        s.process_utterance(
            "Yes", interviewer_text="Why?", proposals={"why": answer("Yes")}
        )
    with pytest.raises(ValueError, match="interviewer_text"):
        s.process_utterance("Yes")
    s.process_utterance("Private", interviewer_text="Why?", end_interview=True)
    assert "Private" not in s.next_instructions()
    s.process_utterance("Different", interviewer_text="And you?")
    assert s.complete and len(s.answers["why"]) == len(s.answers["other"]) == 2


def test_confirmed_correction_interrupts_the_guide_and_reroutes():
    s = survey().conversational_session()
    s.process_utterance("Yes", proposals={"train": answer("Yes")})
    s.process_utterance("Actually I drove.", interviewer_text="Why?")
    partial = s.interview_transcript
    partial.clear()
    assert len(s.interview_transcript) == 2
    with pytest.raises(ValueError, match="replacement"):
        s.correct_during_interview(
            "train", "No", interviewer_text="Did you ride?", text="Maybe", quote="No"
        )
    assert s.current_name == "why" and len(s.interview_transcript) == 2
    turn = s.correct_during_interview(
        "train", "No", interviewer_text="Did you ride?", text="No", quote="No"
    )
    assert turn.invalidated == ["train"]
    assert s.current_name == "score" and s.answers == {"train": "No"}
    assert (
        s.interview_transcript == []
        and s.transcript[1].respondent == "Actually I drove."
    )


@pytest.mark.parametrize(
    "bad", ["not JSON", '{"done":"true"}', '{"done":false,"question":""}']
)
def test_failed_follow_up_is_atomic_and_retry_can_finish_early(bad):
    replies = iter(['{"done":false,"question":"Why?"}', bad, '{"done":true}'])
    s = Survey([interview()]).conversational_session(model=lambda *_: next(replies))
    assert s.next_question() == "Why?"
    with pytest.raises(ValueError):
        s.process_utterance("Cost")
    assert not s.transcript and not s.interview_transcript and not s.answers
    assert s.next_question() == "Why?"
    s.process_utterance("Cost")
    assert s.complete and len(s.answers["why"]) == 2


def test_no_reading_the_interview_goal_or_finishing_before_first_reply():
    with pytest.raises(ValueError, match="verbatim"):
        survey().conversational_session(verbatim=["why"])
    with pytest.raises(ValueError, match="max_turns"):
        Survey([interview(limit=0)]).conversational_session()
    with pytest.raises(ValueError, match="interviewer_text"):
        Survey([interview()]).conversational_session().next_question()
    with pytest.raises(ValueError, match="decision"):
        Survey([interview()]).conversational_session(
            model=lambda *_: '{"done":true}'
        ).next_question()
    with pytest.raises(ValueError, match="No active"):
        survey().conversational_session().process_utterance("Yes", end_interview=True)
