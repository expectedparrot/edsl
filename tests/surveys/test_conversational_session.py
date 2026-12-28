"""Offline regressions. The model proposes answers. EDSL decides what counts."""

import json

import pytest

from edsl import (
    QuestionCheckBox,
    QuestionFreeText,
    QuestionMultipleChoice,
    QuestionNumerical,
    QuestionYesNo,
    Survey,
)
from examples.conversational_survey import employment_survey


def proposal(value, quote=None):
    return {"value": value, "quote": str(value) if quote is None else quote}


def test_multiple_answers_one_turn_then_results():
    session = employment_survey().conversational_session()
    assert "Who do you work for" not in session.next_instructions()
    t = session.process_utterance(
        "Yes, 32 hours for Harbor Press.",
        proposals={
            "hours": proposal(32),
            "employer": proposal("Harbor Press"),
            "employed": proposal("Yes"),
        },
    )
    assert t.accepted == ["employed", "employer", "hours"]
    assert session.current_name == "satisfaction"
    assert "looking for paid work" not in session.next_instructions()
    assert "Very satisfied" in session.next_instructions()
    session.process_utterance("Four", proposals={"satisfaction": proposal(4, "Four")})
    assert session.complete and session.next_instructions() is None
    assert session.next_question() is None
    result = session.to_results()[0]
    assert result.answer == {**session.answers, "looking": None}
    assert result["comments_dict"]["satisfaction_comment"] == "Four"
    with pytest.raises(ValueError, match="complete"):
        session.process_utterance("Again", proposals={})


def test_later_mention_waits_for_gate_and_is_pruned_on_jump():
    s = employment_survey().conversational_session()
    s.process_utterance(
        "I worked 12 hours last year.", proposals={"hours": proposal(12)}
    )
    assert s.answers == {}
    t = s.process_utterance("No job.", proposals={"employed": proposal("No")})
    assert t.rejected == {"hours": "off_route"}
    assert s.current_name == "looking" and s.answers == {"employed": "No"}


def test_out_of_order_evidence_keeps_original_turn():
    s = employment_survey().conversational_session()
    s.process_utterance(
        "Yes, 32 hours", proposals={"employed": proposal("Yes"), "hours": proposal(32)}
    )
    assert s.answers == {"employed": "Yes"}
    s.process_utterance(
        "Harbor Press", proposals={"employer": proposal("Harbor Press")}
    )
    assert s.current_name == "satisfaction"
    assert s.evidence["hours"].turn == 1


def test_corrected_root_discards_stale_branch_and_pending_claims():
    s = employment_survey().conversational_session()
    s.process_utterance(
        "Yes, Acme, my rating is 4",
        proposals={
            "employed": proposal("Yes"),
            "employer": proposal("Acme"),
            "satisfaction": proposal(4),
        },
    )
    t = s.process_utterance(
        "Correction. No job. 12 hours was last year.",
        proposals={"employed": proposal("No"), "hours": proposal(12)},
    )
    assert t.invalidated == ["employed", "employer"]
    assert t.rejected == {"hours": "off_route"}
    assert s.current_name == "looking"
    assert s.answers == {"employed": "No"}
    s.process_utterance("Yes", proposals={"looking": proposal("Yes")})
    assert s.current_name == "satisfaction"
    assert s.transcript[0].respondent.startswith("Yes")


def test_skip_stop_and_verbatim():
    gate = QuestionYesNo(question_name="gate", question_text="Continue?")
    consent = QuestionYesNo(
        question_name="consent", question_text="May we continue with this section?"
    )
    last = QuestionFreeText(question_name="why", question_text="Why?")
    survey = Survey([gate, consent, last])
    survey.add_skip_rule("consent", "{{ gate.answer }} == 'No'")
    survey.add_stop_rule("consent", "{{ consent.answer }} == 'No'")
    s = survey.conversational_session(verbatim=["consent"])
    t = s.process_utterance(
        "Yes and No", proposals={"gate": proposal("Yes"), "consent": proposal("No")}
    )
    assert t.rejected["consent"] == "outside_window"
    assert s.next_question() == consent.question_text
    with pytest.raises(ValueError, match="verbatim"):
        s.process_utterance(
            "No", interviewer_text="OK?", proposals={"consent": proposal("No")}
        )
    s.process_utterance("No", proposals={"consent": proposal("No")})
    assert s.complete
    other = survey.conversational_session()
    other.process_utterance("No", proposals={"gate": proposal("No")})
    assert other.current_name == "why"


@pytest.mark.parametrize(
    "proposal_data",
    [
        proposal(200),
        proposal(-1),
        proposal(True, "true"),
        proposal("20"),
        proposal(20, "unspoken"),
        proposal(None, "None"),
        {},
        None,
    ],
)
def test_invalid_unsupported_or_fabricated_answers_cannot_advance(proposal_data):
    s = Survey(
        [
            QuestionNumerical(
                question_name="age", question_text="Age?", min_value=0, max_value=120
            )
        ]
    ).conversational_session()
    t = s.process_utterance("200 -1 true None", proposals={"age": proposal_data})
    assert t.rejected and not s.answers and s.current_name == "age"
    assert '"clarify": true' in s.next_instructions()
    with pytest.raises(ValueError, match="incomplete"):
        s.to_results()


def test_choices_use_labels_and_piped_text_must_be_supported():
    survey = Survey(
        [
            QuestionMultipleChoice(
                question_name="color",
                question_text="Color?",
                question_options=["Blue", "Red"],
                use_code=True,
            ),
            QuestionFreeText(
                question_name="why", question_text="Why {{ color.answer }}?"
            ),
        ]
    )
    s = survey.conversational_session()
    s.process_utterance(
        "Red", proposals={"color": proposal("Red"), "why": proposal("Warm", "Red")}
    )
    assert s.next_question() == "Why Red?"
    assert s.answers == {"color": "Red"}


def test_checkbox_constraints_and_copies():
    survey = Survey(
        [
            QuestionCheckBox(
                question_name="fruit",
                question_text="Pick two",
                question_options=["Apple", "Plum", "Berry"],
                min_selections=2,
                max_selections=2,
            )
        ]
    )
    s = survey.conversational_session()
    for invalid in [["Apple"], ["Apple", "Apple"], ["Apple", "Other"]]:
        s.process_utterance(
            "Apple or other fruit", proposals={"fruit": proposal(invalid, "Apple")}
        )
        assert not s.complete
    s.process_utterance(
        "Apple and Plum",
        proposals={"fruit": proposal(["Apple", "Plum"], "Apple and Plum")},
    )
    s.answers["fruit"].clear()
    assert s.answers["fruit"] == ["Apple", "Plum"]


def test_long_survey_private_window_and_guide_are_bounded():
    survey = Survey(
        [
            QuestionFreeText(
                question_name=f"item_{i}", question_text=f"Prompt number {i}?"
            )
            for i in range(200)
        ]
    )
    seen = []

    def extractor(system, user):
        payload = json.loads(user)
        seen.append(payload)
        return json.dumps({payload["current"]: proposal("OK")})

    s = survey.conversational_session(model=extractor, window_size=4)
    for i in range(200):
        guide = s.next_instructions()
        assert f"Prompt number {i}?" in guide and len(guide) < 800
        assert f"Prompt number {i+1}?" not in guide
        s.process_utterance("OK")
    assert s.complete
    assert max(len(p["candidates"]) for p in seen) == 8


def test_provider_failure_leaves_state_unchanged():
    s = employment_survey().conversational_session(
        model=lambda system, prompt: "invalid json"
    )
    with pytest.raises(ValueError):
        s.process_utterance("Yes")
    assert not s.transcript and s.current_name == "employed"


def test_limits_refuse_unsupported_survey_features():
    with pytest.raises(ValueError, match="window_size"):
        employment_survey().conversational_session(window_size=0)
    with pytest.raises(ValueError, match="Unsupported"):
        from edsl import QuestionMatrix

        Survey([QuestionMatrix.example()]).conversational_session()


def test_groups_can_invite_an_account_but_never_leak_across_routing():
    survey = employment_survey()
    session = survey.conversational_session()
    assert "Who do you work for" not in session.next_instructions()
    session.process_utterance("Yes", proposals={"employed": proposal("Yes")})
    guide = session.next_instructions()
    assert "Who do you work for" in guide and "how many hours" in guide.lower()
    assert "looking for paid work" not in guide


def test_rejected_correction_does_not_erase_prior_answers():
    s = employment_survey().conversational_session()
    s.process_utterance(
        "Yes, Acme",
        proposals={"employed": proposal("Yes"), "employer": proposal("Acme")},
    )
    t = s.process_utterance("Maybe", proposals={"employed": proposal("Maybe")})
    assert t.rejected == {"employed": "invalid_answer"}
    assert s.answers == {"employed": "Yes", "employer": "Acme"}


def test_native_edsl_model():
    from edsl import Model

    m = Model("test", canned_response=json.dumps({"employed": proposal("No")}))
    session = employment_survey().conversational_session(model=m)
    session.process_utterance("No")
    assert session.current_name == "looking"


def test_generated_wording_and_evidence_survive_results_round_trip():
    from edsl import Results

    survey = Survey([QuestionYesNo(question_name="job", question_text="Employed?")])

    def respond(system, user):
        if "current" in json.loads(user) and "candidates" in json.loads(user):
            assert json.loads(user)["interviewer"] == "Do you have a job?"
            return json.dumps({"job": proposal("Yes")})
        return "Do you have a job?"

    s = survey.conversational_session(model=respond)
    assert s.next_question() == "Do you have a job?"
    s.process_utterance("Yes")
    result = Results.from_dict(s.to_results().to_dict())[0]
    assert (
        result.metadata["conversation"]["turns"][0]["interviewer"]
        == "Do you have a job?"
    )
    assert result.metadata["conversation"]["evidence_turns"] == {"job": 1}


def test_matching_quote_and_in_range_value_are_insufficient_for_a_score():
    s = employment_survey().conversational_session()
    s.process_utterance(
        "No job, not looking",
        proposals={
            "employed": proposal("No"),
            "looking": proposal("No", "not looking"),
        },
    )
    for quote in ("Life is pretty good.", "three", "4 or 5"):
        t = s.process_utterance(quote, proposals={"satisfaction": proposal(4, quote)})
        assert t.rejected == {"satisfaction": "invalid_answer"}
        assert s.current_name == "satisfaction"
    s.process_utterance(
        "I'd say four out of five.", proposals={"satisfaction": proposal(4, "four")}
    )
    assert s.complete and s.evidence["satisfaction"].turn == 5


def test_explicit_scale_anchor_and_spoken_number():
    s = employment_survey().conversational_session()
    s.process_utterance(
        "Yes, City Books, twenty-four hours.",
        proposals={
            "employed": proposal("Yes"),
            "employer": proposal("City Books"),
            "hours": proposal(24, "twenty-four"),
        },
    )
    assert s.current_name == "satisfaction"
    s.process_utterance(
        "Very satisfied", proposals={"satisfaction": proposal(5, "Very satisfied")}
    )
    assert s.complete


@pytest.mark.parametrize(
    "quote, rating, accepted",
    [
        ("four out of five", 4, True),
        ("four out of five", 5, False),
        ("between three and five", 4, False),
        ("4 or 5", 4, False),
        ("I give it a 4", 4, True),
        ("40", 4, False),
    ],
)
def test_scale_evidence(quote, rating, accepted):
    from edsl import QuestionLinearScale

    survey = Survey(
        [
            QuestionLinearScale(
                question_name="rating",
                question_text="Score?",
                question_options=[1, 2, 3, 4, 5],
            )
        ]
    )
    session = survey.conversational_session()
    session.process_utterance(quote, proposals={"rating": proposal(rating, quote)})
    assert session.complete is accepted


def test_cannot_quote_part_of_a_larger_number():
    survey = Survey([QuestionNumerical(question_name="n", question_text="How many?")])
    session = survey.conversational_session()
    for text in ["14", "4.5", "-4", "40"]:
        t = session.process_utterance(text, proposals={"n": proposal(4)})
        assert t.rejected == {"n": "missing_evidence"}
        assert not session.complete


def test_verbatim_is_a_barrier_even_when_earlier_reply_mentions_a_number():
    days = "Count only the last seven complete calendar days. Include paid overtime. How many days did you work at home?"
    survey = Survey(
        [
            QuestionYesNo(
                question_name="remote", question_text="Do you ever work from home?"
            ),
            QuestionNumerical(
                question_name="days", question_text=days, min_value=0, max_value=7
            ),
        ]
    )
    s = survey.conversational_session(verbatim=["days"])
    s.process_utterance(
        "Yes, usually five days",
        proposals={"remote": proposal("Yes"), "days": proposal(5, "five")},
    )
    assert s.next_question() == days
    s.process_utterance(
        "Only three last week", proposals={"days": proposal(3, "three")}
    )
    assert s.complete and s.answers["days"] == 3


def test_correction_reopens_branch_and_recovers_volunteered_answers():
    calls = []

    def extract(system, prompt):
        payload = json.loads(prompt)
        calls.append(payload)
        if len(calls) == 1:
            return json.dumps({"employed": proposal("Yes")})
        return json.dumps(
            {
                "employer": proposal("Bright Labs"),
                "hours": proposal(12),
                "satisfaction": proposal(5),
            }
        )

    s = employment_survey().conversational_session(model=extract)
    s.process_utterance(
        "No. I'm not looking.",
        proposals={"employed": proposal("No"), "looking": proposal("No")},
    )
    text = "Yes, I do have a job at Bright Labs, 12 hours last week."
    t = s.process_utterance(text)
    assert len(calls) == 2 and calls[1]["respondent"] == text
    assert set(calls[1]["candidates"]) == {"employer", "hours"}
    assert set(t.invalidated) == {"employed", "looking"}
    assert t.rejected["satisfaction"] == "outside_window"
    assert s.answers == {"employed": "Yes", "employer": "Bright Labs", "hours": 12}
    assert s.current_name == "satisfaction"


def test_failure_rechecking_branch_is_atomic():
    outputs = iter([json.dumps({"employed": proposal("Yes")}), "bad data", "bad data"])
    s = employment_survey().conversational_session(model=lambda *_: next(outputs))
    s.process_utterance("No", proposals={"employed": proposal("No")})
    with pytest.raises(ValueError):
        s.process_utterance("Yes, actually I have a job.")
    assert s.answers == {"employed": "No"} and len(s.transcript) == 1
    assert s.current_name == "looking"


def test_correction_never_bypasses_protected_question():
    s = employment_survey().conversational_session(verbatim=["employer"])
    s.process_utterance("No", proposals={"employed": proposal("No")})
    s.process_utterance(
        "Yes, at City, 28 hours",
        proposals={
            "employed": proposal("Yes"),
            "employer": proposal("City"),
            "hours": proposal(28),
        },
    )
    assert s.current_name == "employer"
    assert s.answers == {"employed": "Yes"}


@pytest.mark.parametrize(
    "text,number,ok",
    [
        ("a hundred and five", 105, True),
        ("one hundred and five", 5, False),
        ("seventeen and a half", 17.5, True),
        ("seventeen and a half", 17, False),
        ("one hundred thirty-two hours", 132, True),
        ("24 or 25", 24, False),
    ],
)
def test_spoken_quantities(text, number, ok):
    s = Survey(
        [QuestionNumerical(question_name="duration", question_text="Hours?")]
    ).conversational_session()
    s.process_utterance(text, proposals={"duration": proposal(number, text)})
    assert s.complete is ok


@pytest.mark.parametrize(
    "raw", ["{}\n\nAn explanation.", "```json\n{}\n```\nNo clear evidence."]
)
def test_malformed_output_retried_once(raw):
    responses = iter([raw, "{}"])
    s = employment_survey().conversational_session(model=lambda *_: next(responses))
    s.process_utterance("Could you clarify?")
    assert next(responses, None) is None
    assert not s.answers and s.current_name == "employed"


@pytest.mark.parametrize("second_quote", ["25", "35", "22", ""])
def test_numeric_correction_with_competing_values(second_quote):
    text = "I meant 25 hours, not 35. My score is 4."
    raw = json.dumps(
        {"hours": proposal(25, "25 hours, not 35"), "satisfaction": proposal(4)}
    )
    responses = iter([raw, second_quote])
    session = employment_survey().conversational_session(
        model=lambda *_: next(responses)
    )
    session.process_utterance(
        "Yes at Acme for 35 hours",
        proposals={
            "employed": proposal("Yes"),
            "employer": proposal("Acme"),
            "hours": proposal(35),
        },
    )
    if second_quote == "25":
        session.process_utterance(text)
        assert session.complete and session.answers["hours"] == 25
        assert session.evidence["hours"].quote == "25"
    else:
        with pytest.raises(ValueError, match="Cannot verify correction"):
            session.process_utterance(text)
        assert session.current_name == "satisfaction"
        assert session.answers["hours"] == 35 and len(session.transcript) == 1


def test_separate_interviewer_and_extractor():
    from edsl import Model

    interviewer = Model("test", canned_response="Do you have a paid job?")
    replies = iter(["invalid", json.dumps({"employed": proposal("No")})])

    def extract(system, prompt):
        assert json.loads(prompt)["interviewer"] == "Do you have a paid job?"
        return next(replies)

    session = employment_survey().conversational_session(
        model=extract, interviewer_model=interviewer
    )
    assert session.next_question() == "Do you have a paid job?"
    session.process_utterance("No")
    assert session.answers == {"employed": "No"}
    assert next(replies, None) is None


def test_interviewer_only_respects_verbatim_and_explicit_proposals():
    s = employment_survey().conversational_session(
        interviewer_model=lambda *_: "Where do you work?", verbatim=["employed"]
    )
    assert s.next_question() == employment_survey().questions[0].question_text
    s.process_utterance("Yes", proposals={"employed": proposal("Yes")})
    assert s.next_question() == "Where do you work?"
    with pytest.raises(ValueError, match="explicit proposals"):
        s.process_utterance("Acme")


@pytest.mark.parametrize("infer", [True, False])
def test_corrections_use_revised_bounds_in_route_order(infer):
    survey = Survey(
        [
            QuestionNumerical(
                question_name="budget", question_text="Budget?", min_value=0
            ),
            QuestionNumerical(
                question_name="spend",
                question_text="Spent?",
                max_value="{{ budget.answer }}",
            ),
            QuestionFreeText(question_name="note", question_text="Anything else?"),
        ]
    )
    changes = {"spend": proposal(15), "budget": proposal(20)}
    replies = iter([json.dumps(changes)])
    s = survey.conversational_session(model=lambda *_: next(replies))
    s.process_utterance(
        "10 and 8", proposals={"budget": proposal(10), "spend": proposal(8)}
    )
    turn = s.process_utterance(
        "Actually 20 and 15", proposals=None if infer else changes
    )
    assert turn.rejected == {}
    assert s.answers == {"budget": 20, "spend": 15}
    assert s.current_name == "note"
    turn = s.process_utterance(
        "Actually 10 and 12", proposals={"budget": proposal(10), "spend": proposal(12)}
    )
    assert turn.rejected == {"spend": "invalid_answer"}
    assert s.answers == {"budget": 10}
    assert s.current_name == "spend"


def test_piped_choices_and_results_retain_displayed_options():
    survey = Survey(
        [
            QuestionCheckBox(
                question_name="colors",
                question_text="Which colors?",
                question_options=["Red", "Blue", "Green"],
            ),
            QuestionMultipleChoice(
                question_name="best",
                question_text="Which one?",
                question_options={
                    "from": "{{ colors.answer }}",
                    "add": ["Blue", "Other"],
                },
            ),
        ]
    )
    s = survey.conversational_session()
    s.process_utterance(
        "Red and Blue", proposals={"colors": proposal(["Red", "Blue"], "Red and Blue")}
    )
    assert '"question_options": ["Red", "Blue", "Other"]' in s.next_instructions()
    turn = s.process_utterance("Green", proposals={"best": proposal("Green")})
    assert turn.rejected == {"best": "invalid_answer"}
    s.process_utterance("Other", proposals={"best": proposal("Other")})
    row = s.to_results()[0]
    assert row.get_question_options("colors") == ["Red", "Blue", "Green"]
    assert row.get_question_options("best") == ["Red", "Blue", "Other"]
    assert isinstance(survey.questions[1].question_options, dict)


def test_correction_that_rules_out_a_later_number_asks_for_it_again():
    survey = Survey(
        [
            QuestionNumerical(
                question_name="budget",
                question_text="What is your budget?",
                min_value=0,
                max_value=100,
            ),
            QuestionNumerical(
                question_name="spend",
                question_text="How much do you spend?",
                min_value=0,
                max_value="{{ budget.answer }}",
            ),
            QuestionYesNo(question_name="happy", question_text="Are you happy?"),
        ]
    )
    replies = iter(
        [
            json.dumps({"budget": proposal(10, "10"), "spend": proposal(15, "15")}),
            json.dumps({"spend": proposal(9, "9")}),
        ]
    )
    session = survey.conversational_session(model=lambda *_: next(replies))
    session.process_utterance("20", proposals={"budget": proposal(20, "20")})
    session.process_utterance("8", proposals={"spend": proposal(8, "8")})

    # Only one model call: a second would use up the next reply.
    turn = session.process_utterance("Actually my budget is 10 and I spend 15.")
    assert turn.rejected == {"spend": "invalid_answer"}
    assert session.answers == {"budget": 10}
    assert session.current_name == "spend"

    session.process_utterance("Sorry, 9.")
    assert session.answers == {"budget": 10, "spend": 9}
    assert session.current_name == "happy"
