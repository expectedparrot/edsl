# Randomization and exposure

Choose what varies, who shares a draw and whether counts must balance. Independent draws can produce uneven groups. Restricting the set of allowed orders does not equalize their frequencies.

| Design | Setting | Evidence in Results |
| --- | --- | --- |
| Shuffle choices | `questions_to_randomize`, `options_to_pin` | `question_options.<name>` for models, `randomization.option_orders` when recorded |
| Sample multiple-choice options | `option_sample_size` | `randomization.option_orders` |
| Shuffle matrix rows | `randomize_items`, `items_to_pin` | `randomization.matrix_row_orders` |
| Reverse a linear scale at random | `randomize_scale_direction()` | `randomization.scale_directions` and `randomization.option_orders` |
| Ask a subset of questions | `sample_questions()` | `randomization.sampled_questions`, `randomization.unselected_questions` |
| Shuffle questions in a section | `randomize_question_order()` | `randomization.planned_question_order` |
| Move intact sections | `randomize_block_order()` | `randomization.planned_block_order` |
| Take a random path | One `QuestionRandom` and routing rules | `answer.<draw>` and the branch answers |
| Assign a scheduled model treatment | `Jobs.set_treatment_assignment()` | `randomization.treatment_assignment` and `randomization.treatment_exposure` |

## Choose where to run

- **Model interviews.** Use `ep run jobs.ep --local --output results.ep` for option sampling, scale direction, whole-block order or shared state. Full remote execution refuses these. Check provider access before running locally. For matched model comparisons, compare draws for the same agent, scenario and iteration.
- **Online human surveys.** Use the deployed `preview_url` to inspect actual draws. Runway shows the authored layout. Use ordered scenarios to rotate a stimulus or `edsl:edsl-shared-state` for quotas and balanced assignment. A human survey with shared state cannot also contain a `QuestionRandom`.
- **Offline collection.** Check `edsl:edsl-offline-surveys` before choosing a design. Only a subset of shuffles works offline.

## Keep dependencies intact

Ask a core outcome and one of two follow-ups in each interview. Questions outside the pool stay in place.

```python
from edsl import QuestionFreeText, Survey

survey = Survey([
    QuestionFreeText(question_name=name, question_text=text)
    for name, text in [
        ("overall", "How was your order?"),
        ("food", "How was the food?"),
        ("service", "How was the service?"),
        ("closing", "What would you change?"),
    ]
])
survey.sample_questions(
    ["overall", "food", "service"], sample_size=2, required_questions=["overall"]
)
```

Keep prerequisites outside the sample or make them required. Shuffle independent questions together. For a rating and its follow-up, move the pair as a block. Branch after a shuffled section with `add_block_exit_rule` so the decision runs after all its questions. For linked random branches, draw once and reuse the saved answer. See [construction and editing](construction-and-editing.md) and [counterbalancing](counterbalancing.md).

## Check order and exposure

Confirm saved settings with `ep surveys show survey.ep`. Use [question path cases](question-path-cases.md) to check branches with different draws. For each interview, inspect `randomization.planned_question_order` for the draw. Check `randomization.exposure_order_basis` before interpreting `randomization.exposure_order`.

- **Model interviews** record saved answers in completion order (`answer_completion_time`). Parallel questions can finish out of order, and failed questions can be absent.
- **Online Humanize surveys** order presented questions by recorded start time (`question_start_time`). Questions without usable start times are absent. Check `randomization.exposure_order_ties` for simultaneous starts.
- **Offline surveys** use `offline_question_order` for the recorded sequence.

1. Check `randomization.exposure_events[name].presented` to see whether a question was shown. Treat a missing or null flag as unknown. Use `ep results exposure results.ep` to inspect the evidence.
2. Separate questions omitted by design from skipped questions and unanswered items. Report the number shown each question and how many answered. For example, if 40 people saw an item and 36 answered, the response rate among those exposed is 90%.
3. For sampled menus, use `ep results exposure results.ep --question NAME --options`. If 12 people chose an option among 30 who saw it, its selection rate among those exposed is 40%, even if 100 people took the survey. Flag missing display evidence as unknown.
4. Reversing display order preserves scale values and labels. Keep seeds as text to avoid rounding in spreadsheets. Report assignment, exposure and completion counts separately.
