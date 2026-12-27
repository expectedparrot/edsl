# Qualtrics survey migration and QSF import

## When you have a working test URL

Read the migration package's workflow with `ep skills guide Zugunruhe`. After installation, start a capture with `zugunruhe inspect '<test-url>' --output captures/pilot`, then use `zugunruhe next -C captures/pilot` to inspect the recommended next step. Use a disposable test link because navigating a hosted survey can record responses. Check the capture's traversal status and review inferred branches against the original questionnaire.

## When you have an exported .qsf file

Work from the local JSON export. Zugunruhe's browser capture requires a working URL. A QSF contains the survey specification and can be read even after the original site closes.

Start with `ep surveys import-qsf study.qsf --output draft.ep --report import-report.json`. Add `--strict` to save only the report and return exit code 5 when findings need review. Inspect the report’s `questions` and `diagnostics` for active source IDs, partial mappings, and native question limitations. The Python equivalent is `report = import_qsf(path)` followed by `report.as_survey(strict=True)`. For outstanding source features:

1. Inventory the questions, blocks and survey flow in `SurveyElements`. Follow the block and flow references for presentation order. For each question, record its `QuestionID`, `DataExportTag`, wording and selector. Use `ChoiceOrder` for display order. Resolve each skip condition’s `ChoiceLocator` ID to its saved answer label. Retain recodes separately for reporting.
2. Map the items into an EDSL survey using `ep surveys create` and `ep surveys add-question`. Match single versus multiple selection. Translate display logic and piped text explicitly. For example, an EDSL follow-up referring to a question named `location` can use `{{ location.answer }}`.
For a block element with `SkipToDestination: ENDOFSURVEY`, attach a post-answer stop to its source, e.g. `ep surveys add-stop-rule survey.ep --question consent --expression "{{ consent.answer }} == 'No'"`.
3. Save a table of expected paths from the QSF. For a question shown only to locker users, list a locker answer that should show it and a home-delivery answer that should skip it. Exercise those answers in the saved EDSL survey, check the actual question sequence and rendered follow-up wording, and compare them to the table. If the source is a live test link, traverse those paths there too.

Record any differences in routing, validation, randomization, embedded data or browser behavior. Distinguish checks made against an export from behavior witnessed in the original survey.

The importer maps full flow-block shuffles (including nested static blocks) to
native block orders. Advanced question layouts with a single whole-block random
pool and one question per page can map to question shuffling and exact-count
sampling. Inspect `assignments` for the successful mappings and `diagnostics`
for unsupported settings. Unconfigured balanced allocation, mixed layouts, multiple sampling
pools, and unsafe dependencies still require review. Rehearse imported native
policies locally and inspect `randomization.planned_question_order` and
`randomization.exposure_events`. Check [execution support and exposure](randomization.md) before fielding.

Check for choices that must be selected alone and matrices with optional rows.
For human respondents, review `exclusive_options` and `optional` in the Humanize
schema before accepting the migration. These settings have no effect on model runs.

For a supported balanced one-of-N block randomizer, explicitly opt into
the EDSL reservation-count policy with `--allocation-scope STUDY_ID`. Supply
stable, nonempty text `respondent_id` agent traits. The machine allocates at entry,
counts each respondent once, and retains the choice across retries. It starts
with zero counts and does not import historical Qualtrics counts. Preserve the
saved Survey and its backend to resume; a fresh import creates a new ledger.
Inspect the receipt's `allocations`, the report's `assignments`, and
`ep results state --file results.ep`. Keep assignment, exposure, and completion
distinct. Translated conditional branches, including nested strata, retain
independent ledgers. Only reached branches allocate; the report records their
`eligibility`. The source predicates define the strata, and overlapping branches
may both allocate. Preserve original blocking answers on resume when strata
must be immutable: retry identity is per randomizer, so changed answers can
enter a different ledger. Unsupported predicates, balanced subsets, and
randomizers with branch/randomizer alternatives remain review findings.
