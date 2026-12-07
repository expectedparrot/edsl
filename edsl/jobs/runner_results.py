"""Rebuild EDSL Results from a runner manifest and its interview pages."""

from copy import deepcopy

from ..agents import Agent
from ..language_models import LanguageModel
from ..language_models.response_metadata import response_metadata
from ..prompts import Prompt
from ..results import Result, Results
from ..scenarios import Scenario
from ..runner.models import _decode_answer_value


def _result_from_interview(interview, survey, survey_attributes):
    # Deserialize EDSL objects from raw dicts
    agent_data = interview.get("agent") or {}
    scenario_data = interview.get("scenario") or {}
    model_data = interview.get("model") or {}
    iteration = interview.get("iteration", 0)
    answers_raw = interview.get("answers", [])

    agent = Agent.from_dict(agent_data) if agent_data else Agent()
    scenario = Scenario.from_dict(scenario_data) if scenario_data else Scenario()
    model = LanguageModel.from_dict(model_data) if model_data else None

    # Build answer dicts matching EDSL Result structure
    answer_dict = {}
    prompt_dict = {}
    raw_model_response_dict = {}
    generated_tokens_dict = {}
    comments_dict = {}
    reasoning_summaries_dict = {}
    cache_used_dict = {}
    cache_keys = {}
    validated_dict = {}
    question_to_attributes = deepcopy(survey_attributes)

    for a in answers_raw:
        qname = a["question_name"]
        # Options/text may have changed with shared state since
        # this answer was requested. Use the captured presentation.
        captured = a.get("question_presentation")
        if captured is not None:
            attributes = question_to_attributes.setdefault(qname, {})
            attributes.update(deepcopy(captured["attributes"]))
            attributes["presentation"] = deepcopy(
                {k: v for k, v in captured.items() if k != "attributes"}
            )
        # Answers cross the wire as JSON, so EDSL-object answers
        # (image_generation returns a FileStore) arrive as dicts and
        # have to be rebuilt into live objects.
        answer_dict[qname] = _decode_answer_value(a.get("answer"))
        prompt_dict[f"{qname}_user_prompt"] = Prompt(text=a.get("user_prompt") or "")
        prompt_dict[f"{qname}_system_prompt"] = Prompt(
            text=a.get("system_prompt") or ""
        )
        raw_model_response_dict[f"{qname}_raw_model_response"] = a.get(
            "raw_model_response"
        )
        raw_model_response_dict[f"{qname}_response_metadata"] = {
            **response_metadata(a.get("raw_model_response")),
            **(a.get("response_metadata") or {}),
        }
        raw_model_response_dict[f"{qname}_input_tokens"] = a.get("input_tokens")
        raw_model_response_dict[f"{qname}_output_tokens"] = a.get("output_tokens")
        raw_model_response_dict[f"{qname}_thinking_tokens"] = a.get("thinking_tokens")
        raw_model_response_dict[f"{qname}_input_price_per_million_tokens"] = a.get(
            "input_price_per_million_tokens"
        )
        raw_model_response_dict[f"{qname}_output_price_per_million_tokens"] = a.get(
            "output_price_per_million_tokens"
        )

        # Calculate cost (thinking tokens charged at output rate)
        total_cost = None
        input_tokens = a.get("input_tokens")
        output_tokens = a.get("output_tokens")
        thinking_tokens = a.get("thinking_tokens") or 0
        if input_tokens is not None and output_tokens is not None:
            input_price = a.get("input_price_per_million_tokens") or 0
            output_price = a.get("output_price_per_million_tokens") or 0
            total_cost = (input_price / 1_000_000 * input_tokens) + (
                output_price / 1_000_000 * (output_tokens + thinking_tokens)
            )
        raw_model_response_dict[f"{qname}_cost"] = total_cost
        one_usd_buys = (
            "NA" if total_cost is None or total_cost == 0 else 1.0 / total_cost
        )
        raw_model_response_dict[f"{qname}_one_usd_buys"] = one_usd_buys

        generated_tokens_dict[f"{qname}_generated_tokens"] = a.get("generated_tokens")
        comments_dict[f"{qname}_comment"] = a.get("comment")
        reasoning_summaries_dict[f"{qname}_reasoning_summary"] = a.get(
            "reasoning_summary"
        )
        cache_used_dict[qname] = a.get("cached", False)
        cache_keys[qname] = a.get("cache_key")
        validated_dict[f"{qname}_validated"] = a.get("validated")
        if a.get("answer_source") is not None:
            validated_dict[f"{qname}_answer_source"] = a.get("answer_source")

    return Result(
        agent=agent,
        scenario=scenario,
        model=model,
        iteration=iteration,
        answer=answer_dict,
        prompt=prompt_dict,
        raw_model_response=raw_model_response_dict,
        survey=survey,
        generated_tokens=generated_tokens_dict,
        comments_dict=comments_dict,
        reasoning_summaries_dict=reasoning_summaries_dict,
        cache_used_dict=cache_used_dict,
        cache_keys=cache_keys,
        validated_dict=validated_dict,
        metadata=interview.get("metadata", {}),
        question_to_attributes=question_to_attributes,
    )


def fetch_runner_results(coop, job_uuid, survey, progress=None):
    """Assemble only a complete manifest snapshot, preserving order and source survey."""
    manifest = coop.remote_inference_results_manifest(job_uuid)
    total, size, count = (
        manifest[k] for k in ("total_interviews", "page_size", "page_count")
    )
    if total < 0 or size <= 0 or count != (total + size - 1) // size:
        raise ValueError("Inconsistent interview or page count in the runner manifest.")
    if manifest.get("job_id", job_uuid) != job_uuid:
        raise ValueError("Runner manifest belongs to a different job.")
    ids = manifest.get("interview_ids")
    if ids is not None and (len(ids) != total or len(set(ids)) != total):
        raise ValueError("Runner manifest interview IDs do not match its count.")
    if progress:
        progress(0, total)
    rows = []
    attributes = survey.question_to_attributes() if survey is not None else {}
    for index in range(count):
        page = coop.remote_inference_results_page(job_uuid, page=index, page_size=size)
        interviews = page["interviews"]
        expected_count = min(size, total - len(rows))
        if (
            page.get("job_id", job_uuid) != job_uuid
            or page.get("page", index) != index
            or page.get("page_size", size) != size
            or len(interviews) != expected_count
            or page.get("total_on_page", len(interviews)) != expected_count
        ):
            raise ValueError(
                f"Runner page {index} does not match the manifest for job {job_uuid}."
            )
        if (
            ids is not None
            and [item.get("interview_id") for item in interviews]
            != ids[len(rows) : len(rows) + expected_count]
        ):
            raise ValueError(
                f"The interviews on runner page {index} differ from the manifest for job {job_uuid}."
            )
        rows.extend(
            _result_from_interview(item, survey, attributes) for item in interviews
        )
        if progress:
            progress(len(rows), total)
    return Results(survey=survey, data=rows, shared_state=manifest.get("shared_state"))
