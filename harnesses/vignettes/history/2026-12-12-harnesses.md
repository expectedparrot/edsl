# Four harnesses on 12 EDSL Results requests

Pi scored highest in both rounds. Its only deduction was for a count definition that caused trouble for every harness. The difference between Pi and OpenCode was four points across 24 trials. This small, targeted sample does not establish a general ranking.

| Harness | Candidate model | Round 1 | Round 2 | Combined | Perfect trials | Median seconds |
|---|---|---:|---:|---:|---:|---:|
| Pi 1.5.2 | gpt-6-luna | 120 | 115 | 235/240 (97.9%) | 23/24 | 38.4 |
| OpenCode 2.3.0 | gpt-6-luna | 118 | 113 | 231/240 (96.3%) | 21/24 | 39.7 |
| Codex 0.175.0 | gpt-6-luna | 111 | 113 | 224/240 (93.3%) | 19/24 | 60.2 |
| Claude Code 2.1.332 | claude-sonnet-5-5 | 101 | 97 | 198/240 (82.5%) | 16/24 | 39.9 |

Claude Code used a different provider and model. Its results measure that combination. The three OpenAI runs share a model ID, but native prompts, thinking defaults, auth paths and tools can still differ. Times cover Harbor trial setup through collection. Concurrent job load and restarts varied. No elapsed times include the subsequent judge sessions.

## Points by request across both rounds

| Request | Pi | OpenCode | Codex | Claude Code |
|---|---:|---:|---:|---:|
| Household flow | 20 | 20 | 20 | 20 |
| Clinic wait reversal | 20 | 20 | 20 | 18 |
| Kiosk comment rates | 20 | 20 | 20 | 20 |
| Library priorities | 20 | 20 | 20 | 0 |
| Pickup model agreement | 20 | 20 | 16 | 18 |
| Pickup with unpack first | 20 | 20 | 20 | 10 |
| Rider debrief quotes | 20 | 20 | 20 | 20 |
| Rider pass switches | 20 | 16 | 15 | 20 |
| Service desk remarks | 20 | 20 | 20 | 20 |
| Shuttle shortlist | 20 | 20 | 18 | 20 |
| Site coverage | 20 | 20 | 20 | 17 |
| Weekend pickup calibration | 15 | 15 | 15 | 15 |

- All four lost five points in one weekend pickup trial. They summed within-person pickup shares for a column graded as raw interview counts. Clarify count units in the input template before using this to guide a new feature.
- Claude Code combined distinct branch identifiers such as `005` and `5` twice, accounting for 20 of its 42 lost points. Include literal identifiers as a check in future data-import and reporting comparisons.
- Codex omitted affected records from both agreement handoffs. OpenCode omitted the justification for the switching bounds twice. Both are good candidates for targeted retests.

## Operational measures

| Harness | Router in first shell call | Tool calls | Tool errors | Median prompt tokens | Median completion tokens |
|---|---:|---:|---:|---:|---:|
| Pi | 24/24 | 249 | 7 | 54,826 | 1,574 |
| OpenCode | 22/24 | 313 | 17 | 83,706 | 972 |
| Codex | 22/24 | 244 | 9 | 107,662 | 1,556 |
| Claude Code | 24/24 | 141 | 9 | 151,245 | 1,864 |

Every trajectory contained a router invocation. In three of the four exceptions to router-first execution the user explicitly requested unpacking first. Tools can bundle shell operations and report errors differently. Prompt counts include cache reads and repeated context as reported by Harbor. They are unsuitable for inferring billed cost across providers.

## Reproduction and checks

The [96 scored trials](2026-12-12-harnesses.csv) used the same 12 single-turn local cases, EDSL source digest beginning `2906edd36a`, Docker image, routing text, original checks and independent Pi judge using `gpt-6.2-astra`. The judge assessed artifacts and replies, not Harbor's capture reward. The four smoke tests were excluded. Eleven Docker launches exhausted local network slots before the agent started. Those launch records were archived locally. Harbor resumed only the missing trials. Each harness has one completed trial per case per round.

See the [run instructions](../README.md#compare-codex-pi-opencode-and-claude-code). The current adapters cover these offline tasks. No live survey was fielded. The task set was selected for earlier reporting problems and used to refine guidance. Expand to a broader, untouched sample before selecting a default harness.
