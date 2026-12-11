---
name: edsl-run
description: Ask an AI model a question or run a prepared EDSL survey or Jobs package, save results, and retrieve the completed answers.
tags: [edsl, execution]
---

# Run a question or saved job

```bash
ep run --question "What is the capital of France?" --model MODEL_ID --output results.ep
ep results select --file results.ep --column 'answer.*' --column model.model
```

If choosing a model, `ep models --text --sort input-price --limit 5` returns IDs, services and prices. Check cloud access with `ep auth status` and `ep check`. Foreground runs wait and require `--output`. The JSON receipt identifies the saved Results. Read answers from that file.

```bash
ep validate --file jobs.ep
ep run jobs.ep --output results.ep
```

Component flags replace the matching part of a saved job. For a known study size, add `--expect-interviews N` to check the final plan per iteration before inference. `--local` selects the local runner. Hosted models still call their providers. Estimate a large run with `ep jobs cost jobs.ep`.

`ep run jobs.ep --background` returns a UUID. Use `ep jobs status UUID` and `ep jobs results UUID --output results.ep`, or submit with `--background --wait --output results.ep`. Check the existing job before resubmitting after a failure.
