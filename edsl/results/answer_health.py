"""Per-question answer diagnostics, including for older saved Results."""

from ..language_models.response_metadata import response_metadata


def answer_health(results):
    """Return evidence about presence and termination, not semantic correctness."""
    from ..scenarios import Scenario, ScenarioList

    rows = []
    for index, result in enumerate(results):
        answers = result.get("answer") or {}
        raw = result.get("raw_model_response") or {}
        validation = result.get("validated_dict") or {}
        names = dict.fromkeys(getattr(results.survey, "question_names", []))
        names.update(dict.fromkeys(answers))
        for key in raw:
            for suffix in (
                "_raw_model_response",
                "_response_metadata",
                "_question_presented",
            ):
                if key.endswith(suffix):
                    names[key.removesuffix(suffix)] = None
                    break
        model = result.get("model")
        model_name = (
            model.get("model")
            if isinstance(model, dict)
            else getattr(model, "model", None)
        )
        for name in names:
            stored = raw.get(f"{name}_response_metadata") or {}
            metadata = {
                **stored,
                **response_metadata(raw.get(f"{name}_raw_model_response")),
            }
            answer = answers.get(name)
            empty = isinstance(answer, str) and not answer.strip()
            present = name in answers and answer is not None and not empty
            validated = validation.get(f"{name}_validated")
            failure = metadata.get("failure")
            failed = (
                bool(failure)
                or validated is False
                or bool(metadata.get("provider_error"))
            )
            blocked = bool(metadata.get("refusal_or_block"))
            truncated = metadata.get("truncated")
            reasoning_only = metadata.get("reasoning_only")
            finish = metadata.get("normalized_finish_reason", "unknown")
            task_status = metadata.get("task_status")
            question_presented = raw.get(f"{name}_question_presented")
            if task_status == "skipped" or question_presented is False:
                status = "skipped"
            elif failed:
                status = "failed"
            elif blocked:
                status = "blocked"
            elif truncated:
                status = "truncated"
            elif finish == "tool_call":
                status = "tool_call"
            elif finish == "incomplete":
                status = "incomplete"
            elif reasoning_only:
                status = "reasoning_only"
            elif empty or (
                not present and metadata.get("visible_answer_present") is False
            ):
                status = "empty"
            elif present:
                status = "answered"
            else:
                status = "missing"
            rows.append(
                Scenario(
                    {
                        "result_index": index,
                        "question_name": name,
                        "model": model_name,
                        "iteration": result.get("iteration"),
                        "status": status,
                        "answer_present": present,
                        "empty_answer": empty,
                        "validated": validated,
                        "question_presented": question_presented,
                        "generated_token_count": metadata.get("completion_tokens"),
                        "finish_reason": finish,
                        "provider_finish_reason": metadata.get(
                            "provider_finish_reason", metadata.get("finish_reason")
                        ),
                        "provider_status": metadata.get("provider_status"),
                        "incomplete_reason": metadata.get("incomplete_reason"),
                        "block_reason": metadata.get("block_reason"),
                        "possibly_truncated": truncated,
                        "reasoning_only": reasoning_only,
                        "exception_or_refusal": failed or blocked,
                        "failure": failure,
                        "provider_calls_attempted": metadata.get(
                            "provider_calls_attempted"
                        ),
                    }
                )
            )
    return ScenarioList(rows)
