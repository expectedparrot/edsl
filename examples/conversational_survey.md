# Rehearse a conversational survey

From this checkout, run `python -m examples.conversational_survey` to replay an employment interview offline. The example supplies scripted extractor proposals, so it works without a model or credentials. It shows what happens when someone names an employer and then explains they no longer have that job.

## Simulate with a model

The following example makes model calls. Use an EDSL model configured for direct inference, or supply a function that takes a system prompt and user prompt and returns plain text. The function can use whichever provider the application has chosen.

```python
from examples.conversational_survey import simulate

def rehearse(complete):
    script = iter([
        "Yes, I work at City Books about thirty hours a week.",
        "Four out of five.",
    ])
    session = simulate(complete, lambda question: next(script), max_turns=2)
    for turn in session.transcript:
        print(turn.interviewer, turn.respondent, turn.accepted, turn.rejected)
    if session.complete:
        return session.to_results()
    print("Next item", session.current_name)
```

A scripted respondent makes errors easy to reproduce. For a responsive simulation, replace the lambda with a function that answers the spoken question using a fictional profile. Keep the expected answers out of the interviewer and extractor prompts. Cap the number of turns and inspect the questions asked even if every final value matches.

## Use separate models

By default, `model` handles both roles. Supply `interviewer_model` to change who asks the questions. The extractor still receives the exact wording the respondent heard and handles retries and corrections.

```python
session = survey.conversational_session(
    model=extractor,
    interviewer_model=interviewer,
)
```

Both arguments accept EDSL models or two-argument functions. With only an interviewer model, supply explicit proposals for each reply.

## Use a different survey

```python
session = survey.conversational_session(model=complete, window_size=5, verbatim=["consent"])
for _ in range(20):
    if session.complete:
        break
    question = session.next_question()
    reply = respondent(question)
    session.process_utterance(reply, interviewer_text=question)
```

Use a verbatim question name from your survey. Its text must include any response options that need to be spoken. For an external interviewer, read `next_instructions()` after each turn and pass the actual wording back as `interviewer_text`. The caller is responsible for stopping on withdrawal and handling incomplete sessions.

## Include a qualitative interview

A `QuestionInterview` can sit between ordinary questions. The same interviewer follows its guide, then returns to the structured survey. EDSL handles skip rules before starting the interview. Lookahead stops at its boundary, and the extractor stays idle during its turns. The completed transcript is one answer in Results. The next guide omits the previous interview exchange and the extractor excludes the transcript from recent corrections. Explicit piping in survey templates still applies.

Here is an offline example using an external interviewer. The question text is a research goal. The host supplies the exact words heard by the respondent.

```python
from edsl import QuestionInterview, QuestionYesNo, Survey

survey = Survey([
    QuestionInterview(
        question_name="journey",
        question_text="Understand the commute.",
        interview_guide="Explore travel choices and constraints.",
        max_turns=3,
    ),
    QuestionYesNo(question_name="again", question_text="Will you ride tomorrow?"),
])
session = survey.conversational_session()
assert session.active_interview.question_name == "journey"
session.process_utterance("I took the train.", interviewer_text="How did you get here?")
assert len(session.interview_transcript) == 2
session.process_utterance(
    "Parking was too expensive.",
    interviewer_text="What led you to choose it?",
    end_interview=True,
)
assert session.next_question() == "Will you ride tomorrow?"
assert len(session.answers["journey"]) == 4
```

For generated wording, use the usual `next_question()` and `process_utterance(reply)` loop. The interviewer returns a JSON decision with `done` and `question`. After a reply, EDSL requests and caches the next decision unless the turn cap was reached or you passed `end_interview=True`. Reading the cached question costs no additional call. A failed decision leaves the exchange uncommitted.

For an external interview, use `active_interview`, `interview_transcript` and `next_instructions()` and supply `interviewer_text` directly without first calling `next_question()`. Set `end_interview=True` on the final exchange if finishing before the cap. A host can pause between turns by retaining the session. No partial transcript enters the answers.

If the respondent corrects a prior structured answer during the interview, ask for confirmation. Use `session.correct_during_interview(name, value, interviewer_text=confirmation, text=reply, quote=evidence)` for a confirmed replacement to a recent editable field. EDSL rechecks the evidence and route, discards the unfinished interview and retains the exchanges in the audit history. If the interview is still eligible, it starts fresh.

## How answers move through the survey

- The interviewer sees the active item, the previous exchange and any related questions in the same EDSL group up to a routing boundary. A verbatim item gets a separate turn.
- The extractor sees up to `window_size` current and upcoming questions and up to that many recent answers for corrections. It may recognize information volunteered before an item is reached. Pending claims stay out of the result until the route reaches them.
- EDSL checks that the quote occurs in the reply and validates the typed value. Numeric and scale answers require explicit evidence. This prototype recognizes digits, English whole numbers through 999, spoken half units and exact scale anchors. A matching quote alone does not prove the model interpreted it correctly.
- A correction clears the old answer and the following answers. EDSL walks the revised route. If the correction opens a previously skipped branch, the extractor can look for answers in the same utterance. The interviewer may have to ask some downstream questions again. Corrections outside the recent window and revisions to protected items need separate handling.
- `to_results()` returns one complete response, with evidence quotes in the comments and the conversation in the result metadata. Skipped items have empty answers. Partial sessions remain available through `answers`, `evidence` and `transcript`.

This experiment supports fixed-order multiple choice, yes/no, checkbox, numerical, linear scale, five-point Likert and free text questions, plus embedded text interviews. It supports deterministic branching and simple piping of prior answers. Resolve scenario values before starting. Randomized surveys, shared state, standalone instructions, permissive questions and background model questions are outside this prototype.

## Stress tests

Run `python -m pytest -q tests/surveys/test_conversational_session.py tests/surveys/test_conversational_routes.py` for the offline checks. The routing test compares the session with an independently written decision tree. It checks all 1,024 combinations of ten binary answers four ways, covering individual turns, a single batch, early answers held until routing is resolved and a reversed initial answer. It uses supplied proposals so no model calls are required.

A model-backed turn normally uses one call for interviewer wording and one for extraction. An invalid response format can trigger one retry. Reopened branches can require a separate extraction, and ambiguous numeric corrections can require a narrower quote. Handle model errors and requests for clarification before asking another question. A failed attempt leaves the last committed state intact.

Inspect the respondent's words alongside the coded fields. A real quote can still describe someone else, a different time period, or just part of a selection. Where those distinctions determine eligibility, validate the instrument with realistic responses before fielding it. Keep the transcript and supporting quotes under the same access controls as the survey answers.
