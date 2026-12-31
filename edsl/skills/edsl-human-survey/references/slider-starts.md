# Compare slider starting positions and default responses

On a 1–5 scale, a starting position can suggest a value without
selecting it. Check both the first keyboard action and a blank submission.

| Question | Thumb | First Right Arrow | Untouched answer |
| --- | ---: | ---: | --- |
| ordinary | 1 | 2 | blank |
| centered | 3 | 4 | blank |
| partial | 1 | 4 | blank |
| selected | 3 | 4 | 3 |

In a fresh directory create four numerical questions.

```sh
ep surveys create --question-type numerical --question-name ordinary --question-text "Ordinary" --min-value 1 --max-value 5 --output ratings.ep
ep surveys add-question ratings.ep --question-type numerical --question-name centered --question-text "Center the handle" --min-value 1 --max-value 5
ep surveys add-question ratings.ep --question-type numerical --question-name partial --question-text "Start keyboard input in the middle" --min-value 1 --max-value 5
ep surveys add-question ratings.ep --question-type numerical --question-name selected --question-text "Preselect the middle" --min-value 1 --max-value 5
```

Save the following as `starts.json`.

```json
{"questions":{
  "ordinary":{"format":{"type":"slider","min":1,"max":5,"step":1}},
  "centered":{"format":{"type":"slider","min":1,"max":5,"step":1,"initial_position":3}},
  "partial":{"format":{"type":"slider","min":1,"max":5,"step":1,"keyboard_start":"midpoint"}},
  "selected":{"format":{"type":"slider","min":1,"max":5,"step":1,"default_value":3}}
}}
```

```sh
ep humanize schema validate --survey ratings.ep --schema starts.json
```

In a browser, try advancing without touching each control. Only the last
has an answer. In a fresh attempt, focus each slider and press Right Arrow.
Check the table, then return to a previous answer and confirm that its
saved value controls the handle. For a bar, add `"appearance":"bar"`.

The partial case reproduces an imported slider with a missing row in
a custom position table. Use the ordinary setting when the entire table
is absent. A midpoint keyboard start requires an exact step at the center
and cannot be combined with a custom position or a preselected response.
