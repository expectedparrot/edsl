# Build a vertical rating scale

For a ladder from 1 at the bottom to 9 at the top, create one numerical question.
Run these commands in a new directory.

```sh
ep surveys create --question-type numerical --question-name ladder --question-text "Where do you stand on the ladder from 1 (bottom) to 9 (top)?" --min-value 1 --max-value 9 --param max_decimal_places=0 --output ladder.ep
```

Save this companion as `ladder.json`.

```json
{"questions":{"ladder":{"optional":true,"format":{"type":"slider","appearance":"vertical_bar","min":1,"max":9,"step":1}}}}
```

```sh
ep humanize schema validate --survey ladder.ep --schema ladder.json
```

For separate blocks use `stacked_bar`. Both appearances accept 2 to 13 integer
ticks. Match the numerical question bounds and use unit steps. Omit the grid
or use one interval per step. In Coopr, check the unanswered state, select the
bottom value, drag to the top and try Home, End and arrow keys. On a scale
starting at zero, selecting zero must save an answer.

After QSF import, compare `data.vertical_ratings` and `data.archived_vertical_ratings`
with the source ticks. Inspect side prompts on a narrow screen. Review research
stimuli that depend on exact artwork or on externally hosted pictures.
