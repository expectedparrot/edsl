# Show labels and store numeric slider values

Use a numerical question for a grade, proficiency level or rating that needs a numeric code in the data. Put the labels in ascending code order. For example, a five-point grading scale runs from F (1) to A (5).

```sh
ep surveys create --question-type numerical --question-name grade --question-text "What grade do you expect?" --min-value 1 --max-value 5 --param max_decimal_places=0 --param 'scale_labels=["F","D","C","B","A"]' --output grade.ep
```

Save this Humanize configuration as `grade.json`.

```json
{"questions":{"grade":{"optional":true,"format":{"type":"slider","min":1,"max":5,"step":1,"use_value_labels":true,"labels":["F","D","C","B","A"]}}}}
```

```sh
ep humanize schema validate --survey grade.ep --schema grade.json
```

Each integer needs a distinct plain text label. The endpoints, selected value and screen reader use those labels. The stored answer remains a number. Keep the same ordered labels in `scale_labels` for model interviews.

Check that an untouched control stays blank. Select F with Home, then move right to D. Reopen the response and check that D corresponds to 2. After importing a QSF, check `data.slider_value_labels` against the study codebook. For plus and minus grades the importer assumes F followed by minus, plain and plus for D through A.
