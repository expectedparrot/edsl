# Computing reports from saved Results

We selected 12 tasks covering prior errors without failed commands, plus related reporting tasks. Each variant ran twice per task with Codex and the original judge, 96 new trials in total. See the [trial scores](2026-12-12-computation.csv).

| Variant | Round 1 | Round 2 | Perfect | Literal CSV rows | Tool errors | Misses with no tool errors |
|---|---:|---:|---:|---:|---:|---:|
| Control | 105 | 93 | 15/24 | 10/24 | 5 | 6 |
| Direct instruction | 97 | 101 | 16/24 | 6/24 | 7 | 6 |
| Worked example | 91 | 113 | 17/24 | 9/24 | 7 | 6 |
| Complete JSON and revised instructions | 105 | 92 | 15/24 | 4/24 | 8 | 6 |

Each round has 120 possible points. The control used guidance from `641ec124a`. The direct instruction called for computing from source rows and checking the results. These batches ran in reverse order across rounds with the same image. The next two variants ran sequentially after reviewing prior failures. The worked example exported grouped counts and compared the saved CSV total to the source. The final revision also added `ep results sql --all-rows`, warned on truncated JSON and directed agents to read records from the source instead of writing observed data as literals. Source digests began with `335c315b21` for the shared image, `c32d2aa91e` for the example and `2906edd36a` for the final build.

The manually reviewed `literal_csv` flag counts a trial once if the agent supplied observed or calculated data rows as literals in a CSV, file edit or writer script. Headers, option definitions and test cases do not count. This is a process measure. An agent can type correct rows or compute wrong results. The final variant reduced this behavior without improving the aggregate score (197 versus 198). All four variants missed six tasks per 24 trials with no tool errors. Results are exploratory and the variants changed more than one thing.

A generated script read a 20-row preview as the full 28 interviews. Direct replay confirmed an explicit warning in preview mode and 28 rows with `--all-rows`. The final runs still confused raw counts with equal-person weighted rates in both pickup tasks, which accounted for 22 of 43 lost points. Clarify the requested count unit before interpreting those losses.

For a cross-harness test, use these same case digests, image, routing instructions, model and judge settings. Confirm actual model IDs and skill loads in the traces. Report differences in access or model defaults separately. Keep submissions and trajectories in private run directories.
