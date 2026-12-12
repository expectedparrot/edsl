# Export verbatim turns for qualitative coding

A saved QuestionInterview answer contains ordered turns. Each turn has a speaker
role and an ordered list of content blocks. For a respondent quote sheet, select
the interview question the researcher requested and the identifier used by the
coding team. Inspect the saved Results for their field names.

Use the native exporter for a coding sheet:

```sh
ep results interview-turns interviews.ep --question debrief --role respondent --id agent.participant_id -o quotes.csv
```

Participant, Turn, and Quote are the default headings. Use `--id-heading Rider` for a rider roster. Report `turn_count`, `contributing_participants` and `total_participants` separately. If an identifier recurs across interviews, it counts as one participant in these totals.

For custom projections, this SQL example reads the interview called `debrief` and the identifier
`agent.participant_id`. Change those fields and the output labels as needed.
Save the SQL as `quotes.sql`.

```sql
WITH replies AS (
  SELECT pilot.rowid AS record_number,
         pilot.[agent.participant_id] AS participant,
         turn.key + 1 AS turn_number,
         (SELECT group_concat(paragraph, char(10))
            FROM (SELECT json_extract(block.value, '$.text') AS paragraph
                    FROM json_each(turn.value, '$.content') AS block
                   WHERE json_extract(block.value, '$.type') = 'text'
                   ORDER BY block.key)) AS quote
    FROM self AS pilot, json_each(pilot.[answer.debrief]) AS turn
   WHERE json_extract(turn.value, '$.role') = 'respondent'
)
SELECT participant AS Participant, turn_number AS Turn, quote AS Quote
  FROM replies
 WHERE quote IS NOT NULL
 ORDER BY record_number, turn_number
```

```bash
ep results sql interviews.ep --query-file quotes.sql --output quotes.csv
ep inspect quotes.csv --sample 0
```

The array position gives the original turn number, including interviewer turns.
Paragraphs from the same reply occupy one quoted CSV cell. An empty or missing
interview contributes no quotes. When reporting participation, count distinct
participant codes with a reply and compare with all eligible participants in the
source. The number of CSV rows counts replies, so a participant can contribute several.
