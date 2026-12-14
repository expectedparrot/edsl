# Shuffled field assignments

## Shuffle two assignments before deciding whether to draw an upgrade

Shuffle two assignments. A sets the offer to standard and disables the upgrade.
B enables the upgrade and leaves the offer alone. If upgrades are enabled,
draw between express and free delivery. Ask about the final offer.

Use one saved draw for the two possible orders. Keep separate names for the
initial and final offer. Only the upgrade draw can be skipped. The final
computation always runs so every later question can read the same field.

Run these commands in an empty directory.

```sh
ep surveys create --question-type random --question-name sequence_draw --question-text "Pick an order" --output offers.ep
ep surveys add-question offers.ep --question-type compute --question-name write_order --question-text '{{ "A|B" if sequence_draw.answer < 0.5 else "B|A" }}' --param result_type=text
ep surveys add-question offers.ep --question-type compute --question-name initial_offer --question-text 'standard' --param result_type=text
ep surveys add-question offers.ep --question-type random --question-name upgrade_draw --question-text "Pick an upgrade"
ep surveys add-question offers.ep --question-type compute --question-name final_offer --question-text '{{ ("express" if upgrade_draw.answer < 0.5 else "free") if write_order.answer == "A|B" else initial_offer.answer }}' --param result_type=text
ep surveys add-question offers.ep --question-type free_text --question-name opinion --question-text 'What do you think of {{ final_offer.answer }} delivery?'
ep surveys add-skip-rule offers.ep --question upgrade_draw --expression "{{ write_order.answer }} == 'B|A'"
ep surveys show offers.ep
```

Check the saved survey against these cases. Each row describes a possible interview.

| Order | Upgrade draw | Final offer | Probability |
| --- | --- | --- | --- |
| B then A | skipped | standard | 1/2 |
| A then B | below 0.5 | express | 1/4 |
| A then B | at least 0.5 | free | 1/4 |

These probabilities assume independent uniform draws. For balanced counts,
use the [shared-state recipe](../../edsl-shared-state/references/balanced-randomizers.md)
and check that only eligible respondents reserve an upgrade.

## Check an imported design

Run `ep surveys import-qsf study.qsf --allocation-scope delivery --output study.ep`
and inspect `data.requires_review` and the companion report. For each entry in
`data.field_shuffles`, read the result named by `write_order`. Split it on
`|` and compare the child IDs with `written_fields`. Find the last child
that wrote **each field**. In A then B, the offer still comes from A.
Compare the values with `writes` in the report's matching assignment and
the answers named by `fields`. For a shuffle supplied by a ScenarioList,
also check the row's `last_writer_field` against the last child ID.

Keep a group of literal assignments together. If each group sets a store
and a code, derive both from the same order draw. In a QSF import the group
ID appears once in `write_order` and maps to both keys in `written_fields`.
If a later shuffle assigns an offer and changes the code, create a new
answer for the second code. Check all combinations of the two orders. The
store page must use the first code and the offer page the new code. Both
must show the same store.

A later draw may read an earlier value in its own text. Check its
`field_inputs` before following subsequent assignments in report order.
Compare the values before and after each skipped or taken branch. Check
`data.allocations` separately for shared-state reservations. Flag missing
inputs, dependent writes within one permutation and ambiguous field names
for review.
