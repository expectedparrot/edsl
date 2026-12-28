---
name: edsl-judgment-evaluations
description: Design and run EDSL Evaluation workloads for batched, typed model judgments over supplied contexts, then inspect their Results.
tags: [edsl, evaluation, typed-judgments]
---

# Batched typed judgments

`Evaluation` batches questions sharing a context. Use multiple choice, yes/no or linear scales with every level labeled. Branching, answer piping, memory, free text, option randomization, custom templates and dynamic/direct-answer agents require regular Jobs.

```python
from edsl import JudgmentModel, QuestionMultipleChoice, ScenarioList, Survey

q = QuestionMultipleChoice(question_name="sentiment", question_text="Classify {{ text }}",
                           question_options=["positive", "neutral", "negative"])
rows = ScenarioList.from_list("text", ["Excellent product.", "Delivery arrived late."])
evaluation = Survey([q]).to_evaluation().by(rows).by(JudgmentModel("jev-1.13.0", service_name="typesafe"))
evaluation.save("review.ep")
plan = evaluation.compile()
```

Compile offline. `ep validate --file review.ep --type evaluation` reports rows, provider requests, judgments and scenario field names. For blinded evaluation repeat `--allow-scenario-field FIELD` and keep labels in a separate key. All scenario fields and visible agent traits enter the context. The allowlist checks names only. Agents, scenarios and explicit models form a cross-product.

`plan.run()` calls the provider directly using `TYPESAFE_API_KEY`. Use `await evaluation.run_async()` inside an event loop. The default answer is the mode. `distribution.*` follows rendered option order. `resolution_*` records probabilistic resolution and `raw_model_response` preserves batch and provider metadata.

On `EvaluationRunError`, reuse the cache in `error.partial_results` to retry unfinished batches. Save the cache separately for cross-process recovery. A Results package omits the execution cache and per-run cache-used flags.

For accuracy against separately reviewed labels or agreement among models on saved judgments, use `edsl:edsl-results-classification`.
