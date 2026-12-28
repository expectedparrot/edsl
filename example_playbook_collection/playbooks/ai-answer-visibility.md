# Measure mentions in model answers

Measure AI answer visibility, brand mentions, recommendations and citations across a repeatable panel of prompts, models and dates.

## Define the panel

Specify the audience, questions, focal entity, aliases and comparable alternatives. Define mention, recommendation and citation separately. For a local museum, “Where can I take children on a rainy day?” tests unaided visibility. “Is the museum child-friendly?” names it in the question and measures something else. Keep those prompt families separate.

Freeze the prompts and their IDs, model versions and settings, search access, date and repetition count. Use EDSL scenarios for prompts and a model list for the panel. Preview a rendered prompt to check that the tracked names have not leaked into unaided questions. Check the planned number of calls and cost, including any extraction pass. For a planning request, stop at the design.

## Measure and compare

Run the panel through EDSL. Keep the raw Results and a record of each planned prompt, model and repetition. Label each successful answer against the definitions and retain a supporting passage or citation URL. Separate ambiguous matches from confirmed ones. For model-assisted extraction, save the rubric and judge settings. Audit positive and negative examples against the raw answers.

Count a brand at most once per answer for each rate. Show the numerator and eligible denominator by prompt family and model. Report failures, refusals and unresolved labels separately. State any exclusions. If four of ten planned calls mention the museum and two calls fail, the observed rate is 4 of 8 successful answers. Show competitors on the same basis. Compare like-for-like cells across waves and flag changes in models, search or prompts. The panel describes these API responses, with no claim about personalized consumer interfaces.

## Save and resume

Read any existing `ai-answer-visibility.json`. Save the panel definition, dated wave IDs, job and Results paths, extraction decisions and evidence references. Keep a unique key for each wave, prompt, model configuration and repetition. Retry only missing or failed cells, retaining the attempt history and counting one accepted answer per key. Recompute rates from the saved rows before adding a wave.
