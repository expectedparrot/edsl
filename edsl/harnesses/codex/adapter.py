"""Map EDSL forms to Codex's native text, choice and boolean controls."""

import asyncio
from pathlib import Path

if __package__:
    from edsl.harnesses.mcp_forms import forms
else:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mcp_forms"))
    import forms


async def codex_form(elicit, message, schema):
    """Codex 0.169 drops array fields; collect each checkbox as a native bool."""
    properties = schema["properties"]
    answer = properties.get("answer", {})
    if answer.get("type") != "array":
        return await elicit(message, schema)
    options = answer["items"]["enum"]
    keys = [f"answer_{index:04d}" for index in range(len(options))]
    translated = {
        "type": "object",
        "properties": {
            key: {
                "type": "boolean",
                "title": label,
                "description": f"Include this option: {label}",
            }
            for key, label in zip(keys, options)
        },
    }
    translated["properties"]["navigation"] = properties["navigation"]
    # Optional fields permit skip/cancel. Require explicit decisions in our
    # decoder before accepting an answer, never interpret dropped fields as No.
    result = await elicit(
        message
        + "\n"
        + answer.get("description", "")
        + "\nFor each option choose True to include it or False to exclude it.",
        translated,
    )
    if result.get("action") != "accept":
        return result
    content = result.get("content") or {}
    decoded = {"navigation": content.get("navigation", "Use this answer")}
    if all(type(content.get(key)) is bool for key in keys):
        decoded["answer"] = [label for key, label in zip(keys, options) if content[key]]
    else:
        # The shared engine repeats invalid answers. None would mean an empty
        # checkbox selection, so use an explicitly invalid value instead.
        decoded["answer"] = "__missing_checkbox_decisions__"
    return {"action": "accept", "content": decoded}


class Adapter(forms.Adapter):
    def __init__(self, ep, root, workspace, session_id, run_cli_func=None):
        super().__init__(ep, root, run_cli_func)
        self.workspace = str(Path(workspace).resolve())
        self.session_id = session_id
        self.state = forms.state_directory(root, session_id, self.workspace)

    async def administer(self, elicit, survey_path=None, output_path=None):
        lock = self.locks.setdefault(str(self.state), asyncio.Lock())
        async with lock:
            try:
                warnings = []
                if survey_path is not None:
                    # Never replace a paused survey or lose a submission whose
                    # successful CLI acknowledgement was interrupted.
                    pending = await asyncio.to_thread(
                        self.run_cli,
                        self.ep,
                        self.workspace,
                        [
                            "user-input",
                            "pending",
                            "--directory",
                            str(self.state / "mailbox"),
                        ],
                    )
                    if pending["data"].get("request") or (
                        forms.read(self.state / "draft.json") or {}
                    ).get("submission"):
                        return {
                            "status": "pending",
                            "instruction": "Call resume_user_survey to finish the pending survey before starting another.",
                        }
                    result = await asyncio.to_thread(
                        self.run_cli,
                        self.ep,
                        self.workspace,
                        ["ask", survey_path, "--output", output_path],
                        EP_USER_INPUT_DIR=str(self.state / "mailbox"),
                        EP_WORKSPACE_ROOT=self.workspace,
                    )
                    warnings.extend(result.get("warnings", []))

                async def native(message, schema):
                    return await codex_form(elicit, message, schema)

                result = await self._collect(self.state, self.workspace, native, None)
                if not result:
                    return {"status": "idle", "instruction": "No survey is pending."}
                result.setdefault("warnings", [])[:0] = warnings
                if result.get("continue") is False:
                    result["status"] = "paused"
                    result["instruction"] = (
                        "Stop here. Wait for the user to ask to resume, then call resume_user_survey. Do not infer or submit answers."
                    )
                else:
                    result["status"] = "complete"
                return result
            except Exception as exc:
                return {
                    "status": "error",
                    "message": str(exc),
                    "instruction": "The survey was not completed. Stop and report the error; use resume_user_survey to recover pending input. Never invent answers.",
                }
