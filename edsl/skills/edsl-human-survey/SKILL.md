---
name: edsl-human-survey
description: Configure web surveys for human respondents, including pages, Back navigation, access settings, styling and response collection.
tags: [edsl, reference]
---

# EDSL humanized surveys

For an optional side-by-side table, [request missing cells once](references/table-reminder.md). Test a blank table, a partly filled row and a complete table containing a zero.

For a printable copy of answers after submission, set
`survey.show_response_summary` with `ep humanize schema create --survey survey.ep --show-response-summary`.
Check [pre-submit reviews and receipts](references/response-summary.md) on normal and early exits.

For [anonymous public links](references/anonymous-links.md), use `survey.anonymous_link_only`. Check both saved responses and exported metadata before fielding.

For [US state and metro screening](references/location-maps.md), use `survey.location_maps` and verify the inside and outside routes on resume.

For [weekday routing](references/start-date.md), set `survey.start_date` and an explicit IANA time zone. Test interviews starting on opposite sides of local midnight and a resume on the following day.

To [restore an archived QSF timer](references/archived-timers.md), choose the new page explicitly. Restore the condition along with the controls, then test that a skipped page creates no timed visit.

`Survey.humanize()` configures an EDSL survey for browser-based respondents. EDSL's `ep humanize` commands create and manage deployed surveys, previews, schemas, responses, respondents, schedules, deliveries, and callbacks, and pause or resume response collection. Discover exact flags with `ep humanize --help` and the relevant subcommand help.

For [slider value labels](references/slider-values.md), set `use_value_labels` to show a grade or category for each numeric code. Test the blank state and the stored number.

For a [vertical rating scale](references/vertical-ratings.md), pair an integer numerical question with `vertical_bar` for a continuous fill or `stacked_bar` for separate blocks. The lowest value is at the bottom.

For [whole-star ratings](references/star-ratings.md), pair an integer numerical question with the stars control. Test a blank response separately from zero.

For [uneven slider answers](references/slider-ticks.md), pair numerical `allowed_values` with `tick_values` for every thumb position. Adjacent positions can submit the same number.

For an [unanswered slider](references/slider-starts.md), use `initial_position` to move the thumb or `keyboard_start="midpoint"` to leave the thumb at the minimum and start keyboard input at the midpoint. Use `default_value` only when the brief calls for a preselected answer.

To measure a group visit only on a route that shows a hint, set `when_served="hint"` on the group timer. Use a skip rule based on an earlier page. Check the routes with and without the hint, including a blank answer. The question must be present when Coopr serves the page. A follow-up revealed by typing on that page cannot control a timer.

To record a control visit on a page with treatment messages, set
`when_none_served=["message_a", "message_b"]` on the control timer. Keep
a question visible on every route. List only foreground members of the
same fixed group whose visibility is settled before the page opens.
Use one condition per timer. Check that the control visit is unrecorded
when either message appears, including after going back.

For a branch on whether a timed page was submitted, use `page_submit_field` and test for a numeric value. In QSF imports, check `data.timer_presence`. Replay a skipped page and a submission with zero clicks. Before publishing browser captures, review any `fields_outside_order` in `data.browser_metadata`.

For a passive timer assigned to a random page slot, run `ep skills show edsl-surveys --reference references/shuffled-timer-slots.md`. Pair `slot_question` with its original group. Test each possible destination.

To show several numerical inputs together with a running total, use group presentation with `format.type="numeric_row"`. Run `ep skills show edsl-surveys --reference references/numeric-rows.md` to shuffle the rows within a moving page. Check units and named answers in both row orders. The total is informational.

For an inline text box in a matrix or checkbox matrix, set `row_text_questions` on the table. Map each row key to a separate free-text question later on the same group page. Use `ep skills show edsl-surveys --reference references/matrix-write-ins.md` for a saved example and a follow-up rule.

For a same-page total, use bounded `QuestionNumerical` entries with
`max_decimal_places=0`. Group them before the follow-up in fixed order.
In Humanize group presentation, set `survey.in_page_conditions` to
`{"confirm":{"operator":"sum_not_equal","sources":["rent","food","other"],"total":100}}`.
Use `sum_equal` for the opposite test. Both wait for every amount.
Zero is a completed entry. Test 99, 100 and 101, then clear one field.
Use `custom_validation.select_exact_answer` on the confirmation if only
one choice permits submission.

To reveal a follow-up while someone types, put both questions on the same page in group presentation. Set `in_page_conditions` to `{"detail": {"source": "city", "operator": "text_not_empty"}}` for a free-text field named `city`. Test blank, filled and cleared values. Confirm the hidden detail is absent on submission. For comparisons with a particular string, submit the page first and use a routing rule.

When the brief offers a numerical rating or “No opinion”, create a numerical question with `--param 'not_applicable_label=No opinion'` and check `ep surveys show`. The checkbox saves `"NA"`. Give the question a slider format if requested. Allow a separate blank only if the brief makes the question optional.

To let a respondent retry a quiz or review an earlier multiple-choice answer, use `preselect_from`. The [answer review recipe](references/humanize-schema.md#review-an-earlier-answer) builds a conditional retry and checks the editable starting value with `ep humanize schema validate --answers`.

For [an exit with no saved response](references/discard-on-exit.md), require an explicit decision to discard the attempt. Check the submitted compute marker and test the retained route. For an import, inspect `data.discard_on_exit` and follow `data.discard_guide`.

For a heat map, use `ep skills show edsl-surveys --reference references/image-regions.md`. Test clicks in the gaps and on boundaries. Coopr checks region rules on the server and preserves the page for a retry.

For a scored screen or quota stop, check the saved route and the browser destination separately. Run `ep skills show edsl-surveys --reference references/score-based-exits.md`. Resolve any `data.redirects_to_review` entries from QSF import before inviting participants.

Before fielding, run `ep humanize schema validate --survey survey.ep --schema humanize.json`. Compare `data.layout.pages` with the page boundaries the researcher requested and inspect `data.layout.pages[].assistant` for page-wide chat and later context, and `data.layout.assistant` for survey-wide answer filling. If the brief specifies the questions on each screen, assert them with `--expect-page consent --expect-page flavor,texture --expect-page comments`. For a total alone, use `--expect-page-count 3`. A mismatch returns the observed layout and exits with code 5. Use `runway check survey.ep --schema humanize.json --json` for local preview coverage.

To revise a local web configuration, use `ep humanize schema create --survey survey.ep --base-schema current.json --output revised.json` with the desired controls. Use `ep surveys questions survey.ep` to match the question wording to its saved name.

Memory modes for simulated `.run()` jobs do not apply to humanized surveys. Pipe earlier answers into later question text with `{{ question_name.answer }}`. For API details, consult [schema](references/humanize-schema.md), [grouped pages](references/grouped-pages-and-messages.md), [background questions](references/background-questions.md), [interviews](references/question-interview.md), [in-progress responses](references/in-progress-responses.md), [live editing](references/editing-live-surveys.md), and [interview languages](references/interview-languages.md).

For an AI follow-up, create a question of type `interview`. Put `{{ rating.answer }}` directly in its interview guide when the interviewer needs the earlier rating. For wording that changes with a language selection, use a Jinja `{% if %}` in the structured question text so responses stay in one column. With `ep humanize schema validate --survey survey.ep --schema browser.json --answers '{"rating":2}'`, supply each example language and inspect `rendered_question_texts`, the rendered guide, and the language assigned to each active mode. When the participant chooses the language for the opening turn, route to an interview configured for that language and check both paths with `ep surveys check-paths`.

For one local wording check, use `ep surveys check-wording survey.ep --answers '{"channel":"Phone"}' --expect next "When should we call?"`. Repeat `--expect` for additional questions in that answer history. Supply `--schema` if checking specific browser settings.

For copy sign-off across answer histories, run `ep surveys check-wording survey.ep --schema web.json --cases approved.json --output wording-check.csv`. The examples file has a `cases` list. Each entry has a unique `name`, sample `answers`, and an `expected` object mapping question names to exact approved wording. A mismatch writes the comparison report and exits with code 5. Use the same command after editing the survey.

Related EDSL bundles: `edsl:edsl-human-survey-agent-access`, `edsl:edsl-human-survey-assistant`, `edsl:edsl-human-survey-css`, `edsl:edsl-human-survey-javascript`, `edsl:edsl-human-survey-notifications`, `edsl:edsl-human-survey-preview`, and `edsl:edsl-prolific`.
