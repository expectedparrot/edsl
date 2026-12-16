# Allocate five days in each of two weeks

Each week has its own five-day budget. Someone who allocates four days
this week and six last week has entered ten days overall and still needs
to correct both weeks. Start in a fresh directory.

```sh
ep surveys create --question-type budget --question-name current --question-text "This week, where did you work?" --option Office --option Home --budget-sum 5 --output weeks.ep
ep surveys add-question weeks.ep --question-type budget --question-name previous --question-text "Last week, where did you work?" --option Office --option Home --budget-sum 5
ep surveys set-groups weeks.ep --groups '{"weeks":["current","previous"]}'
ep humanize schema create --survey weeks.ep --presentation group --output web.json
ep humanize schema validate --survey weeks.ep --schema web.json --expect-page current,previous
```

This example requires both answers and accepts fractional days. For optional
weeks, add `--optional current --optional previous` to the schema creation
command. Try a blank week, then enter a partial allocation and check its
total. In a model rehearsal, use `{"Office":3,"Home":2}` as the reply for
`current` and expect `[{"Office":3},{"Home":2}]` after decoding.

For an imported constant-sum matrix, check `data.budget_cells` in
`ep surveys import-qsf`. For each budget question, match the option
label to its `choice_id` (original row) and `answer_id` (original column).
With a total per row, each budget covers the columns in that row.
With a total per column, each budget covers the rows in that column.
The browser presents the allocations as grouped budgets. Keep the
source IDs even if you rename options later.

If the brief asks only to display a running total, use independent
[numeric rows](numeric-rows.md). A budget enforces the sum.

## Enter each amount independently

For a brief that asks how many days someone worked in each location,
allowing any total, create one numerical field per cell. Group each
week's fields under one heading. Set the range on each field and use
`show_total` only when the respondent should see the running sum.
A description of the last row can be a separate optional free-text
field immediately after the numbers.

After a QSF import, inspect `data.numeric_cells` and the Humanize
`optional` flags. If only the first week is required, check that
zero is accepted, a blank first week blocks submission and a blank
second week stays empty. For a shuffled single-column allocation,
look up each `data.budget_cells` option key in `option_labels` before
interpreting the amount. Never infer row identity from display order.

## Split a total with sliders

For a human survey with whole units, add the following option to the
schema creation command above. Use each original option key once.

```sh
--budget-sliders 'current={"Office":2,"Home":2}'
```

Both handles start at two days. Moving either to three records the
full five-day allocation. Reset and check that the field is unanswered.
On import, compare `data.budget_sliders` to `budget_slider_positions`
in the saved Humanize schema. The initial values may sum to less than
the required total. Preserve the starting amounts without redistributing
the difference.
