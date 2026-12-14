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
