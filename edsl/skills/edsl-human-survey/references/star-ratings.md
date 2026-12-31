# Build a whole-star rating

For a five-star product review, keep a numerical answer from 0 through 5.
Use one question per rated attribute. Run these commands in a new directory.

```sh
ep surveys create --question-type numerical --question-name quality --question-text "Rate the quality in whole stars." --min-value 0 --max-value 5 --param max_decimal_places=0 --output stars.ep
```

Save this companion as `stars.json`.

```json
{"questions":{"quality":{"optional":true,"format":{"type":"slider","appearance":"stars","min":0,"max":5,"step":1,"show_value":false}}}}
```

```sh
ep humanize schema validate --survey stars.ep --schema stars.json
```

Preview an untouched row, then choose zero and five. Use Home, End and
the arrow keys with the control focused. An unanswered optional row stays
blank. Zero is an answer. Set `show_value` to true for a number beside
the stars. Check the upper bound against `data.star_ratings` after a QSF
import. Leave fractional or continuous ratings for manual review.
