# Evidence, revision and reporting

For a multi-round study keep a versioned study record. Use one row per intended claim, evidence source, issue and decision in separate linked tables. Preserve old records when the questionnaire changes.

| Record | Fields to preserve |
| --- | --- |
| Claim | ID, construct, item IDs, population, score meaning, use, stakes, required evidence, criteria |
| Source | ID, survey digest from the audit, job, file hash, human or simulated origin, sample and exclusions, collection mode, date |
| Issue | ID, revision, claim, question or route, category, severity, source and row locator, observation, possible effect |
| Decision | Issue ID, keep, edit, drop or defer, reason, reviewer, date, new revision, retest outcome |

For example, two respondents might interpret “how often” as either trips or commuting days. Record both readings. A revision to “On how many of the past seven days did you travel to work?” changes the unit. Confirm it fits the intended measure and recheck zero-day routing.

Use the brief's `source_digest` in proposals. See `ep skills show edsl-surveys --reference references/questionnaire-review.md` for the findings format. Consolidate issues into one proposed patch per item while retaining the decision history. Keep unresolved routing changes separate.

```bash
ep surveys audit survey.ep --proposals proposals.json -o review.json
ep surveys apply-review survey.ep review.json --accept commute -o revised.ep
ep validate --file revised.ep
ep surveys diff survey.ep revised.ep
ep surveys pretest revised.ep
ep surveys check-paths revised.ep --cases paths.json
```

Rebuild affected jobs from the new revision. For durable gates use `edsl:edsl-workflow-gates` with file receipts for evidence and command checks for the exact revision. Run `ep workflow audit-files` to detect changed inputs. On resumption check the current digest, decisions and stale evidence before choosing the next test.

Report separately for each claim. Include scope, source and revision, observed results, criteria met or missed, outstanding material issues, limitations and the next human check. Mark unsupported cases as unevaluated, inconclusive or challenged as appropriate. Keep simulated findings provisional. Consequential uses require suitable human evidence on the relevant population and revision. Never transfer a passing criterion across scales or revisions or certify an instrument globally.

## Continuing an older project

Keep the original project, revision mapping and evidence history intact. Reopen native Survey, Jobs and Results packages with `ep validate --file`. Use the corresponding survey for each source. For exported tables use exact CSV headers. An older scale definition may carry `instrument_revision`, `missing: require_complete` and `expected_dimensions: 1`. Match the revision label to the archived questionnaire yourself and verify the saved Results with `--against`. Recompute checks for that scale only. Reassess prior decisions if the sample, scoring convention or instrument changed.
