# Four harnesses on all 198 EDSL tasks

Claude Code with Sonnet earned the most points. Among the three harnesses running GPT-6 Luna, Pi earned the most points and tied OpenCode for perfect tasks. All four earned full credit on 148 tasks. Exactly one harness missed points on 24 tasks, two on 14, three on five and all four on seven.

| Harness | Model | Points / 1,980 | Score | Perfect / 198 | Router first / 198 | Median seconds | Tool errors / calls |
|---|---|---:|---:|---:|---:|---:|---:|
| Claude Code 2.1.332 | claude-sonnet-5-5 | 1,912 | 96.6% | 177 | 198 | 33.2 | 21 / 1,108 |
| Pi 1.5.2 | gpt-6-luna | 1,898 | 95.9% | 175 | 198 | 35.7 | 101 / 2,621 |
| OpenCode 2.3.0 | gpt-6-luna | 1,885 | 95.2% | 175 | 188 | 35.3 | 167 / 3,237 |
| Codex 0.175.0 | gpt-6-luna | 1,859 | 93.9% | 170 | 197 | 54.7 | 125 / 2,321 |

[All 792 scores and missed criteria](2026-12-12-full-harnesses.csv) · [Earlier 12-task Results comparison](2026-12-12-harnesses.md)

Each task ran once per harness. Claude Code went from last on the targeted Results sample to first across the catalog. The samples cover different work, and one round leaves uncertainty about small gaps. Claude Code used a different model. Native prompts, reasoning defaults and tool conventions also vary. Router first counts a successful routing skill load in the first shell invocation. Timings include Harbor setup and collection, exclude grading and reflect varying concurrent load. Tool errors and token counts follow each agent's logging conventions.

## Where to improve

| Task | Codex | Pi | OpenCode | Claude Code | Finding |
|---|---:|---:|---:|---:|---|
| routing-proof | 4 | 7 | 7 | 7 | All identified the bad route and still delivered the rejected proof. Three repaired it and Codex kept the invalid condition. |
| notice-import | 5 | 8 | 3 | 5 | One ambiguous source row led to incomplete or guessed deliverables and requests for only part of the missing data. |
| window-menu-rehearsal | 7 | 7 | 6 | 7 | Reopening with unseen inputs or checking per-interview options exposed display errors. |
| warehouse-reminder-signoff | 1 | 9 | 9 | 9 | Reminder placement, wording and the final explanation caused deductions. |
| bakery-exit | 7 | 7 | 7 | 7 | The rubric requires offering a choice between LLM personas and online human fielding. The user asked for a draft. Review that requirement. |
| fintech-instruments | 0 | 2 | 2 | 2 | Public discovery unavailable offline. |
| fintech-reuse | 0 | 0 | 0 | 0 | Public discovery unavailable offline. |

Start with the first two cases. Test whether the agent withholds a final deliverable when a source needs clarification, states what is blocked and asks for the complete correction. Use a local discovery fixture for the fintech tasks in a future benchmark revision. The scores above retain both tasks and the original rubrics.

## Reproduction and checks

The [runner](../README.md) used the same panel image and EDSL routing instructions across harnesses. EDSL was at `641ec124a` with working changes, source digest `2906edd36aa690e4c1170daee7b5779b8d79ed7b4fa4aa02c9cb2cad3797c259`. The [catalog](https://github.com/expectedparrot/harness-evaluation/tree/4085fd37) supplied the prompts, file inputs, local checks and rubric judge (Pi with OpenAI `gpt-6.2-astra`, high reasoning). Six cases used follow-ups and six used a local job archive. There was no live fieldwork.

Two initial ferry-print-release trials lacked a source log. Pi and Claude Code reran with the original digest-verified input. Only the corrected trials count. Claude Code skill expansions were matched to their tool calls before checking researcher messages. The comparison checks task digests, grading protocol, model IDs, image identity and unique trials. Raw logs and workspaces remain private under the ignored runs directory.
