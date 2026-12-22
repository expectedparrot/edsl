---
name: edsl-survey-pretesting
description: Pretest a survey or questionnaire before fielding. Use for instrument validation, cognitive interviewing, simulated pilots, respondent burden, psychometrics, scale reliability and evidence across revisions.
---

# Survey pretesting

Start with the decision the instrument will inform. Record the population, construct, intended score interpretation, administration mode, and which items measure each construct. For a wording review, begin with the draft. Before judging a decision rule, establish its intended use, required evidence and acceptance criteria with the researcher. A successful file validation establishes readability only.

## Inspect the instrument offline

For text drafts use `ep surveys review-draft DRAFT`. For a saved survey run the relevant checks.

```bash
ep validate --file survey.ep
ep surveys audit survey.ep -o brief.json
ep surveys pretest survey.ep
ep surveys pretest survey.ep --routes '{"declines":{"consent":"No"},"continues":{"consent":"Yes"}}'
```

Adapt the named routes to actual routing inputs. Supply a typical respondent, a boundary case and an early exit. Review untested questions. Confirm expected paths independently with `ep surveys check-paths survey.ep --cases paths.json`, including randomized or context-dependent paths. See `edsl:edsl-surveys` for case files and rendered prompt checks.

Treat text flags as leads. Check recall period, units, double questions, leading language, jargon, sensitivity, ordering, skipped eligibility and mutually exclusive and exhaustive options. Examine the displayed labels and both endpoints. Estimate respondent burden for each route. The screen counts written words at 200 per minute, 3.5 seconds per item plus 0.6 per option, 1 or 3 for recall and 1 or 20 for response entry. Adjust `--words-per-minute` and `--text-seconds` for sensitivity. Verify duration with timed human pilots.

## Choose evidence for the claim

- For a cognitive pretest, probe how the item is understood. For a behavioral pretest, administer the actual questionnaire. [Build and check both pilots](references/pilots.md).
- For survey validation, item distributions, missingness, reverse scoring, Cronbach's alpha, McDonald's omega or dimensionality, [analyze one response source](references/diagnostics.md).
- For a revision, [record evidence and decisions](references/revisions.md), preserve the original, and retest the changed paths and items.

Keep desk review, scripted rehearsal, simulated responses, benchmarks and human evidence separate. Describe simulations as diagnostic hypotheses. Never infer human validity from a simulated pilot. Report limitations and unresolved issues for the specified use.
