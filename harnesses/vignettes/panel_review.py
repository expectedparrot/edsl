"""Convert visible Harbor events to the catalog's grading evidence."""

import json


def opencode_failures(agent, prefix=""):
    # OpenCode's ATIF tool observations omit the native shell exit status.
    failed = set()
    for line in (agent / (prefix + "opencode-v2.txt")).read_text().split("\n"):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict) or event.get("type") != "tool_use":
            continue
        part = event["part"]
        state = part["state"]
        metadata = (state.get("metadata") or {}).get("metadata") or {}
        if state["status"] == "error" or metadata.get("exit") not in (None, 0):
            failed.add(part["id"])
    return failed


def read_trial(agent, messages, plan):
    if plan["candidate"] == "opencode" and len(messages) > 1:
        turns = [
            read_trace(
                agent, [message], plan, f"turn-{i}-" if i < len(messages) else ""
            )
            for i, message in enumerate(messages, 1)
        ]
        calls = [call for turn in turns for call in turn[0]]
        transcript = [entry for turn in turns for entry in turn[1]]
        tokens = {k: sum(turn[4][k] for turn in turns) for k in turns[0][4]}
        return calls, transcript, turns[-1][2], turns[-1][3], tokens
    return read_trace(agent, messages, plan)


def researcher_steps(steps):
    # Claude Code emits Skill output as a synthetic user message.
    pending = set()
    for step in steps:
        if step["source"] == "agent":
            pending = {
                "Base directory for this skill: /logs/agent/sessions/skills/"
                + tool["arguments"]["skill"]
                for tool in step.get("tool_calls") or []
                if tool["function_name"] == "Skill" and tool["arguments"].get("skill")
            }
        elif step["source"] == "user":
            header = step["message"].partition("\n")[0]
            if header in pending:
                pending.remove(header)
                continue
            pending.clear()
        yield step


def read_trace(agent, messages, plan, prefix=""):
    trace = json.loads((agent / (prefix + "trajectory.json")).read_text())
    steps = trace["steps"]
    if plan["candidate"] == "claude":
        steps = list(researcher_steps(steps))
    users = [s["message"].strip() for s in steps if s["source"] == "user"]
    if not messages or users != [m["content"].strip() for m in messages]:
        raise ValueError("Unexpected researcher message in trajectory")
    models = {
        s["model_name"] for s in steps if s["source"] == "agent" and s.get("model_name")
    }
    provider, model = plan["candidate_provider"], plan["model"]
    if not models or not models <= {model, f"{provider}/{model}"}:
        raise ValueError(f"Unexpected models: {models}")
    failed = (
        opencode_failures(agent, prefix) if plan["candidate"] == "opencode" else set()
    )
    calls = []
    transcript = []
    prompts = iter(messages)
    for step in steps:
        if step["source"] == "user":
            if transcript:
                finish_turn(transcript)
            transcript.append(dict(role="user", text=next(prompts)["content"]))
        if step["source"] != "agent":
            continue
        if step.get("message"):
            transcript.append(
                dict(role="assistant", text=step["message"], stop_reason=None)
            )
        results = {
            r["source_call_id"]: r
            for r in (step.get("observation") or {}).get("results", [])
        }
        for tool in step.get("tool_calls") or []:
            key = tool["tool_call_id"]
            name = tool["function_name"]
            if name.lower() in ("shell", "bash"):
                name = "command_execution"
            call = dict(id=key, name=name, args=tool["arguments"])
            observation = results[key]
            extra = observation.get("extra") or {}
            error = bool(
                extra.get("is_error")
                or extra.get("tool_result_is_error")
                or key in failed
            )
            calls.append(dict(**call, error=error))
            transcript.extend(
                [
                    dict(role="tool_call", **call),
                    dict(
                        role="toolResult",
                        id=key,
                        text=observation["content"],
                        error=error,
                    ),
                ]
            )
    finish_turn(transcript)
    metrics = trace["final_metrics"]
    prompt = metrics["total_prompt_tokens"]
    cached = metrics.get("total_cached_tokens") or 0
    completion = metrics["total_completion_tokens"]
    tokens = dict(
        input=prompt - cached,
        cacheRead=cached,
        output=completion,
        totalTokens=prompt + completion,
    )
    return calls, transcript, transcript[-1]["text"], {model}, tokens


def finish_turn(transcript):
    if transcript[-1]["role"] != "assistant" or not transcript[-1]["text"].strip():
        raise ValueError("Missing final response")
    transcript[-1]["stop_reason"] = "stop"
