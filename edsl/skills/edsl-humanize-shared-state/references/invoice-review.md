# Route invoice discrepancies for investigation

An operations team cross-checks invoices against purchase orders and receiving records. Two distinct reviewers must independently mark a case **Matches records** to finish the check. A single **Flag discrepancy** sends it for investigation immediately. The dashboard shows the disposition and number of checks recorded for each invoice.

```python
from edsl.examples.shared_state.live_status.invoice_review import build_survey

survey, states = build_survey()
survey.save("invoice-review.ep")
```

The first read offers open invoices that this reviewer has not checked. The decision question displays the selected invoice’s evidence. The write stores one decision per invoice and reviewer ID and rechecks the case status at submission. Two browser pages can show the same open case; a late vote on a closed case leaves its decision intact. A read after the write drives the respondent’s receipt.

For a rehearsal, have one reviewer match **INV-101**, then use a different reviewer to match it again. Expect **Cross-checked**, two checks. For **INV-102**, the order lists eight cases while the receiving log lists six. One flag moves it to **Investigate**, one check. Someone arriving after all cases close should finish without seeing an empty selector.

Replace the three fictional evidence summaries with records appropriate to your study. Use stable authenticated participant identities if the two-person control matters. Anonymous attempts distinguish submissions, not people. This example routes cases for review and leaves payment authorization to the accounting system.
