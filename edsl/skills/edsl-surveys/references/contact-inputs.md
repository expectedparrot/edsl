# Contact list fields in routing and prompts

After QSF import, check `data.recipient_inputs` for the incoming column and
`data.recipient_copies` for a second field that copies it. Attach the
original column. Each copy reads the earlier computed answer. For example,
try a panel ID of `0012` and confirm the displayed copy retains both zeros.
Check an absent ID too. If a branch tests a panel value before a later
literal replaces it, use the first answer for that branch.

## Build from a brief

Ask everyone for feedback. East participants also describe the east office.
Save this synthetic list as `sites.csv` in a fresh directory.

```csv
site
east
west
```

```sh
ep surveys create --question-type compute --question-name site_code --question-text '{{ scenario["site"] | default("") | verbatim }}' --param result_type=text --output offices.ep
ep surveys add-question offices.ep --question-type free_text --question-name feedback --question-text 'How was your visit to {{ site_code.answer | verbatim }}?'
ep surveys add-question offices.ep --question-type free_text --question-name detail --question-text 'What could the east office improve?'
ep surveys add-skip-rule offices.ep --question detail --expression "{{ site_code.answer }} != 'east'"
ep scenarios create --from-csv sites.csv --output sites.ep
ep jobs build --survey offices.ep --scenarios sites.ep --output visits.ep
```

Reopen the job and rehearse both sites. East should get the extra question
and west should skip it. Check a missing value separately. The code should
be empty and the follow-up skipped. Verify the respondent-to-row mapping
before serving a study. Avoid crossing each person with every contact row.

## Verify an imported QSF

A contact field can appear in text or routing without a declaration in
Survey Flow. Check `data.contact_inputs` after `ep surveys import-qsf`. Each
key is the exact scenario column and each value names the saved reader.
Review these fields with the researcher. A misspelling may look like a new
column. Do not copy a similar field automatically.

Supply only values appropriate for the respondent. An absent or null column
becomes empty text. For sensitive screening, supply a precomputed eligibility
flag instead of a list of other people's identifiers. Keep treatment and
graphic columns from the import report when adding study inputs.

A conditional draw can also feed another draw under the same condition.
Check the second draw's `field_inputs` against the first draw's `fields`.
Verify that skipped branches reserve neither draw and that the previous
value survives. For shuffled choices, compare the saved answer keys and
the rendered labels independently.
