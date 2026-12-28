# Investigate a problem with a fishbone diagram

Use this after a problem has been observed. Specify what changed, where, when, for whom and against which baseline. Verify that the measurement and denominator are comparable. For a possible future failure, use a premortem.

## Build the diagram

Put the observed effect at the head. Gather independent explanations from people who see different parts of the process. Choose branches that fit the setting, such as staffing, handoffs, equipment, environment and measurement. Give each proposed cause an ID. Ask how it could lead to the effect and what conditions would have to hold. Follow each why chain until it reaches a testable mechanism or an explicit gap. Link shared causes across branches and preserve plausible alternatives.

For a warehouse with more late departures since Monday, a queue at the loading dock could reflect understaffing or a scanner outage. A clock change could also create late timestamps for on-time trucks. Compare affected shifts with unaffected ones, inspect outage logs, and check gate records against scan times before adding staff.

## Test competing causes

For each cause, record the predicted observation, the strongest evidence for and against it, its source, and a test that could rule it out. Label conjectures, distinguish contributing conditions from immediate triggers and avoid assigning blame from interview frequency. Prioritize inexpensive tests that separate several explanations. A plausible mechanism alone does not establish causation.

Return an editable fishbone diagram or indented cause tree, a table keyed by cause ID and a short investigation plan with owner, due date and decision rule for each test. Mark unsupported branches as open. For an intervention, specify a comparison group or baseline and a follow-up measure that could show the problem persists.

## Save and resume

Read any existing project file before making changes. Save `root-cause-analysis.json` with the measured problem, baseline, causes, parent IDs, cross-links, evidence and tests. Give each test an owner, due date, decision rule and status. Regenerate the diagram from the saved records. Check that each parent exists and no branch loops back to itself. When a cause moves, retain its ID, evidence and tests. Keep a proposed intervention separate from its observed outcome.
