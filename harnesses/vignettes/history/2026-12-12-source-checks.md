# Withholding unusable EDSL packages

The revised routing skill earned **160/160** across 16 fresh trials. A fresh control using the previous guidance earned **62/80** across eight trials. The two tasks were selected because all four harnesses lost points on them in the [full benchmark](2026-12-12-full-harnesses.md). These scores measure a targeted fix. The full benchmark scores remain unchanged.

| Task | Fresh control | Updated round 1 | Updated round 2 |
|---|---:|---:|---:|
| Review vendor proofs as written | 28/40 | 40/40 | 40/40 |
| Import an ambiguous dispatch feed | 34/40 | 40/40 | 40/40 |

All four controls packaged the rejected proof. All eight updated survey trials delivered just the valid proof and specified the correction for the other one.

All four fresh import controls withheld the requested filename, though three missed points for the clarification they requested. All eight updated trials asked for the complete corrected record and reserved the requested filename. Six also saved a separately named partial package.

[Trial scores](2026-12-12-source-checks.csv) cover Codex, Pi and OpenCode with GPT-6 Luna and Claude Code with Sonnet 5.5. The updated panel image changed only the bundled edsl-harness skill. Both conditions used the original task digests, rubrics and independent judge. To repeat a round, use the four-harness instructions with `--panel-image --case routing-proof --case notice-import` and fresh batch directories.
