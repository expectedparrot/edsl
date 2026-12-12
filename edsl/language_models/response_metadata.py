"""Normalize provider termination and token-usage evidence without parsing answers."""


def _text_present(content):
    if isinstance(content, str):
        return bool(content.strip())
    if isinstance(content, list):
        return any(
            isinstance(part, dict)
            and not part.get("thought", False)
            and part.get("type") not in ("thinking", "reasoning")
            and isinstance(part.get("text"), str)
            and bool(part["text"].strip())
            for part in content
        )
    return False


def _blocks(value):
    return (
        [item for item in value if isinstance(item, dict)]
        if isinstance(value, list)
        else []
    )


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _termination_signals(response):
    """Read explicit provider evidence, without interpreting answer wording."""
    choices = _blocks(response.get("choices"))
    message = _mapping(choices[0].get("message")) if choices else {}
    blocks = _blocks(response.get("content")) + _blocks(message.get("content"))
    output = _blocks(response.get("output"))
    blocks += output
    for item in output:
        blocks += _blocks(item.get("content"))
    candidates = _blocks(response.get("candidates"))
    if candidates:
        blocks += _blocks(_mapping(candidates[0].get("content")).get("parts"))
    bedrock = _mapping(_mapping(response.get("output")).get("message"))
    blocks += _blocks(bedrock.get("content"))
    reasoning = bool(
        message.get("reasoning_content") or message.get("reasoning")
    ) or any(
        item.get("type") in {"thinking", "redacted_thinking", "reasoning"}
        or item.get("thought") is True
        or "reasoningContent" in item
        for item in blocks
    )
    refusal = bool(message.get("refusal")) or any(
        item.get("type") == "refusal" for item in blocks
    )
    feedback = _mapping(
        response.get("prompt_feedback") or response.get("promptFeedback")
    )
    block_reason = feedback.get("block_reason") or feedback.get("blockReason")
    if str(block_reason).lower() in {
        "none",
        "unspecified",
        "block_reason_unspecified",
        "0",
    }:
        block_reason = None
    tools = bool(message.get("tool_calls") or message.get("function_call")) or any(
        item.get("type") in {"function_call", "tool_use", "server_tool_use"}
        or "functionCall" in item
        or "function_call" in item
        for item in blocks
    )
    return reasoning, refusal, block_reason, tools


def _normalized_finish(finish, incomplete, status, refusal, block_reason, error):
    reason = str(finish or incomplete or "").lower().replace("_", "")
    if error or status in {"failed", "cancelled"}:
        return "error"
    if (
        refusal
        or block_reason
        or reason
        in {
            "contentfilter",
            "safety",
            "recitation",
            "blocklist",
            "prohibitedcontent",
            "spii",
            "imagesafety",
            "refusal",
            "guardrailintervened",
        }
    ):
        return "content_filter"
    if reason in {"length", "maxtokens", "maxoutputtokens", "modellength"}:
        return "length"
    if reason in {"toolcalls", "tooluse", "functioncall", "pauseturn"}:
        return "tool_call"
    if reason in {"stop", "endturn", "stopsequence"}:
        return "stop"
    if status in {"incomplete", "in_progress", "queued"}:
        return "incomplete"
    if status == "completed" and not reason:
        return "stop"
    return "unknown"


def response_metadata(response) -> dict:
    """Keep absent usage as None; reasoning is a subset of completion tokens.

    Google reports visible candidate and thought tokens separately; OpenAI and
    Anthropic include reasoning in their output/completion total.
    """
    if not isinstance(response, dict):
        return {}
    finish = response.get("stop_reason") or response.get("stopReason")
    incomplete = _mapping(response.get("incomplete_details")).get("reason")
    visible = None
    usage = _mapping(response.get("usage"))
    input_tokens = usage.get(
        "prompt_tokens", usage.get("input_tokens", usage.get("inputTokens"))
    )
    completion = usage.get(
        "completion_tokens", usage.get("output_tokens", usage.get("outputTokens"))
    )
    details = _mapping(
        usage.get("completion_tokens_details")
        or usage.get("output_tokens_details")
        or {}
    )
    reasoning = details.get("reasoning_tokens", usage.get("reasoning_tokens"))
    total = usage.get("total_tokens", usage.get("totalTokens"))
    if _blocks(response.get("choices")):
        choice = _blocks(response["choices"])[0]
        finish = choice.get("finish_reason")
        visible = _text_present(
            _mapping(choice.get("message")).get("content", choice.get("text"))
        )
    elif "output" in response and isinstance(response["output"], list):
        visible = any(
            item.get("type") == "message" and _text_present(item.get("content"))
            for item in response["output"]
            if isinstance(item, dict)
        )
    elif "content" in response:
        visible = _text_present(response["content"])
    elif _blocks(response.get("candidates")):
        candidate = _blocks(response["candidates"])[0]
        finish = candidate.get("finish_reason", candidate.get("finishReason"))
        visible = _text_present(_mapping(candidate.get("content")).get("parts"))
    elif isinstance(response.get("output"), dict):
        visible = _text_present(
            _mapping(response["output"].get("message")).get("content")
        )

    google_usage = _mapping(
        response.get("usage_metadata") or response.get("usageMetadata")
    )
    if google_usage:
        input_tokens = google_usage.get(
            "prompt_token_count", google_usage.get("promptTokenCount")
        )
        reasoning = google_usage.get(
            "thoughts_token_count", google_usage.get("thoughtsTokenCount")
        )
        output = google_usage.get(
            "candidates_token_count", google_usage.get("candidatesTokenCount")
        )
        completion = (
            (output or 0) + (reasoning or 0)
            if output is not None or reasoning is not None
            else None
        )
        total = google_usage.get(
            "total_token_count", google_usage.get("totalTokenCount")
        )
    else:
        output = (
            max(0, completion - reasoning)
            if isinstance(completion, int) and isinstance(reasoning, int)
            else None
        )

    has_reasoning, refusal, block_reason, tools = _termination_signals(response)
    provider_status = response.get("status")
    if not isinstance(provider_status, str):
        provider_status = None
    provider_error = bool(response.get("error"))
    if block_reason and visible is None:
        visible = False
    if (
        finish is None
        and incomplete is None
        and visible is None
        and not usage
        and not google_usage
        and not provider_status
        and not provider_error
        and not refusal
        and not block_reason
    ):
        return {}
    normalized_finish = _normalized_finish(
        finish, incomplete, provider_status, refusal, block_reason, provider_error
    )
    if tools and visible is False and normalized_finish in {"stop", "unknown"}:
        normalized_finish = "tool_call"
    truncated = str(finish or incomplete or "").lower() in {
        "length",
        "max_tokens",
        "max_output_tokens",
        "model_length",
    }
    return {
        "finish_reason": finish,
        "provider_finish_reason": finish,
        "normalized_finish_reason": normalized_finish,
        "provider_status": provider_status,
        "block_reason": block_reason,
        "refusal_or_block": normalized_finish == "content_filter",
        "provider_error": provider_error or normalized_finish == "error",
        "reasoning_only": (
            visible is False
            and (has_reasoning or (isinstance(reasoning, int) and reasoning > 0))
            if visible is not None
            else None
        ),
        "incomplete_reason": incomplete,
        "truncated": truncated,
        "visible_answer_present": visible,
        "input_tokens": input_tokens,
        "reasoning_tokens": reasoning,
        "visible_output_tokens": output,
        "completion_tokens": completion,
        "total_tokens": total,
    }
