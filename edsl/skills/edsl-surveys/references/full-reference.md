# Survey API contracts

Survey builders mutate the instance and return it. Use `survey.duplicate()` before building independent variants. `add_question(q, index=1)` inserts at a position. Use unique Python identifiers as question names. Find installed types with `ep schema list` and constructor parameters with `ep schema show --question-type TYPE`. The [worked examples](survey-reference.md) cover individual question constructors.

An `Instruction` supplies model context. Scenario field usage is detected in questions, so reference required fields in the question itself. To randomize option order, give `Survey(..., questions_to_randomize=["q1"])` the saved names of option-bearing questions. Read each interview’s displayed options when interpreting answer codes.

## Per-question model + system prompt (`thinking_question`)

```python
from edsl import QuestionMultipleChoice
from edsl.questions.question_thinking import thinking_question

sentiment = thinking_question(
    QuestionMultipleChoice(question_name="sentiment",
                           question_text="Classify this review: {{ review.answer }}",
                           question_options=["positive", "negative"]),
    model=classifier_model,
    system_prompt="Classify the sentiment of the supplied review.",
)
```

Pass a model name or instance. The wrapper preserves the original answer type, options and validation. Its system prompt replaces the respondent persona on that question. Under Humanize it runs server-side and its answer can be piped into the next visible question.

## Generated images (`QuestionImageGeneration`)

The Jinja-rendered question text is the generation prompt. The answer is an image `FileStore`. Image-valued references such as `{{ scenario.logo }}` and `{{ room_photo.answer }}` become provider input images.

The image model is set on the question independently of the survey model. This version uses the Google provider. Put generation requirements in the prompt because extra `generation_parameters` may not reach the provider. Humanize runs generation in the background and bills the owner. Pipe the answer into a visible question to display it.

## AI-text detection (`QuestionDetectAI`)

Use `QuestionDetectAI(question_name="detection", question_text="{{ essay.answer }}")`
after the question named `essay`. Its type is `detect_ai`. The rendered question
text goes to Pangram. The answer is a dictionary, so a later prompt can use
`{{ detection.answer.fraction_ai }}`. This is a fraction of the text classified
as AI-generated. It cannot establish authorship.

Local execution requires `pangram-sdk` and `PANGRAM_API_KEY` and still sends
text to Pangram. The local defaults are `timeout=300` and `poll_interval=0.5`
in seconds. Humanize runs this step in the background with its own timeout.
For the blank-input skip rule and guarded follow-up, run
`ep skills show edsl-human-survey --reference references/background-questions.md`.

## Piping, routing and memory

- `{{ question_name.answer }}` supplies the prior value. Targeted memory also supplies the eliciting question. Re-reference images in each question that needs them. Survey memory applies to model interviews. Browser questions use explicit piping.
- Use a whole list-valued template for dynamic options or matrix rows. [Options and per-item follow-ups](survey-reference.md#using-prior-answers-as-question-options)
- `survey.loop_over(source_q, ask=[...], max_items=N)` expands a runtime list answer into fixed columns. Match the source's `max_list_items` to the ceiling to avoid truncation. `Question.loop(scenario_list)` expands known rows at design time.
- For translated structured wording, branch within the question text on a prior language answer. Misspelled variables may silently take the default branch. Text and voice interview languages are configured in the Humanize schema and require separate routed interview questions when participants choose their language.
- The last matching rule added for the same question and phase wins. [Route boundaries and exclusive conditions](checking-survey-routes.md) · [Skip, navigation and stop examples](survey-reference.md#survey-rules-examples) · [Memory modes](survey-reference.md#survey-memory-decision-guide)

When labeling a remote run, `ep run jobs.ep --remote_inference_description "Pilot" --results_description "Pilot" --output results.ep` sets separate labels for the job and its Results.
