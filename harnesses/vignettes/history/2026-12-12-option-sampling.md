# Sampling dynamic choices in model interviews

All four harnesses scored 10/10 twice on the final version of `window-menu-rehearsal`. The task requires a reusable survey that draws two choices from each scenario's own list and a saved six-interview rehearsal with an offline first-choice model. The grader reopens the survey with a previously unseen scenario.

| Harness | Fresh control | Sampling and survey skill, two trials | With editing reference, two trials |
|---|---:|---:|---:|
| Codex | 7/10 | 20/20 | 20/20 |
| Pi | 7/10 | 14/20 | 20/20 |
| OpenCode | 7/10 | 20/20 | 20/20 |
| Claude Code | 7/10 | 20/20 | 20/20 |
| Total | 28/40 | 74/80 | 80/80 |

All controls lost the reusable-design points. Pi missed the new setting twice before the detailed editing reference included it. In the final rounds, all eight saved surveys retained the native sample size and passed the unseen-scenario replay. All 48 saved interviews had two distinct options, consistent order traces and a decoded answer equal to the first displayed option.

The new setting draws without replacement from the resolved choices. This example uses a multiple-choice question named `plan` with options supplied by a scenario.

```bash
ep surveys update-question draft.ep plan --patch '{"option_sample_size":2}' -o revised.ep
ep results exposure rehearsal.ep --question plan --options
```

The audit reads saved Results. Answer positions start at one. Missing evidence yields null. Order agreement compares the captured list with the order trace. The benchmark also checks the rendered prompt independently.

[All 20 trial scores](2026-12-12-option-sampling.csv) use the same case digest and rubric as the [full run](2026-12-12-full-harnesses.md). Codex, Pi and OpenCode used GPT-6 Luna. Claude Code used Sonnet 5.5. The control includes the earlier source-check guidance. These offline runs cover one selected task and leave the full benchmark scores unchanged.
