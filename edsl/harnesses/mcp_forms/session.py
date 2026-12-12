"""Workspace-bound survey tools with durable CLI receipts and recovery."""

import asyncio
from pathlib import Path

if __package__:
    from . import forms
    from .native import native_form
else:
    import forms
    from native import native_form


class SurveySession(forms.Adapter):
    def __init__(self, ep, root, workspace, session_id, run_cli_func=None):
        super().__init__(ep, root, run_cli_func)
        self.workspace = str(Path(workspace).resolve())
        self.session_id = session_id
        self.state = forms.state_directory(root, session_id, self.workspace)

    def question_prompt(self, question, index, total, correction):
        return (
            f"Question {index + 1}/{total}: {question['question_text']}\n"
            "Submit your answer to continue. Press Escape for skip, pause, or cancel."
            + correction
        )

    async def render(self, elicit, message, schema):
        return await native_form(elicit, message, schema)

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
                    return await self.render(elicit, message, schema)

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
