"""Shared EDSL CLI bridge for native MCP forms.

Only the CLI reads/writes EDSL mailboxes. This module owns private recovery
drafts and never accepts answers as tool arguments from the model.
"""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile


class CLIError(RuntimeError):
    def __init__(self, code, message):
        super().__init__(f"{code}: {message}")
        self.code = code


def state_directory(root, session_id, cwd):
    if not session_id or not cwd:
        raise ValueError("A host session ID and workspace are required.")
    identity = json.dumps([session_id, str(Path(cwd).resolve())])
    return Path(root) / "sessions" / hashlib.sha256(identity.encode()).hexdigest()


def binding_path(root, session_id):
    return Path(root) / "bindings" / (hashlib.sha256(session_id.encode()).hexdigest() + ".json")


def bound_workspace(root, session_id, cwd):
    binding = read(binding_path(root, session_id))
    return binding["workspace_root"] if binding else str(Path(cwd).resolve())


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as stream:
            temporary = stream.name
            json.dump(value, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


def read(path):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return None


def run_cli(ep, cwd, arguments, **environment):
    completed = subprocess.run(
        [ep, *arguments], cwd=cwd, env={**os.environ, **environment},
        capture_output=True, text=True, timeout=45,
    )
    try:
        result = json.loads(completed.stdout)
    except ValueError as exc:
        raise CLIError("INVALID_CLI_OUTPUT", "EDSL did not return a JSON envelope.") from exc
    if completed.returncode or result.get("status") != "ok":
        error = result.get("error", {})
        raise CLIError(error.get("code", "CLI_ERROR"),
                       " ".join(filter(None, [error.get("message"), error.get("suggestion")])))
    return result


def paused(message="Survey paused. Submit a new message to resume the retained questions."):
    return {"continue": False, "stopReason": message}


class Adapter:
    def __init__(self, ep, root, run_cli_func=None):
        self.run_cli = run_cli_func or run_cli
        self.ep = ep
        self.root = root
        self.locks = {}

    async def collect(self, session_id, cwd, elicit, event=None):
        cwd = bound_workspace(self.root, session_id, cwd)
        state = state_directory(self.root, session_id, cwd)
        lock = self.locks.setdefault(str(state), asyncio.Lock())
        async with lock:
            try:
                return await self._collect(state, cwd, elicit, event)
            except Exception as exc:
                return paused(f"EDSL survey input retained: {exc}. Submit a new message to retry.")

    async def _collect(self, state, cwd, elicit, event):
        state.mkdir(parents=True, exist_ok=True, mode=0o700)
        draft_path = state / "draft.json"
        mailbox = str(state / "mailbox")
        warnings = []

        async def cli(*args):
            result = await asyncio.to_thread(self.run_cli, self.ep, cwd, list(args))
            warnings.extend(result.get("warnings", []))
            return result["data"]

        pending = await cli("user-input", "pending", "--directory", mailbox)
        draft = read(draft_path)
        if not pending.get("request") and not (draft or {}).get("submission"):
            return {}
        if not (draft or {}).get("submission"):
            request = pending["request"]
            if request.get("protocol") != "edsl.user-input.v1" or Path(request["workspace_root"]).resolve() != Path(cwd).resolve():
                raise ValueError("Unsupported user-input protocol or mismatched workspace.")
            questions = request["survey"]["questions"]
            if not questions or any(q["question_type"] not in {"multiple_choice", "checkbox", "free_text"} for q in questions):
                raise ValueError("This adapter cannot render this questionnaire faithfully.")
            if not draft or draft["request_id"] != request["request_id"]:
                draft = {"request_id": request["request_id"], "answers": {}}
            cancelled = False
            while True:
                for index, question in enumerate(questions):
                    name = question["question_name"]
                    if name in draft["answers"]:
                        continue
                    correction = ""
                    while True:
                        result = await elicit(
                            self.question_prompt(question, index, len(questions), correction),
                            question_schema(question),
                        )
                        if result.get("action") != "accept":
                            return paused()
                        content = result.get("content") or {}
                        action = content.get("navigation", "Use this answer")
                        if action == "Pause for later":
                            return paused()
                        if action == "Cancel survey":
                            cancelled = True
                            break
                        if action == "Skip this question":
                            draft["answers"][name] = {"status": "skipped"}
                            break
                        if action != "Use this answer":
                            raise ValueError("Unknown navigation action.")
                        value = content.get("answer")
                        kind = question["question_type"]
                        if kind == "free_text" and value is None:
                            value = ""
                        if kind == "checkbox" and value is None:
                            value = []
                        if not valid_answer(question, value):
                            # Keep the exact question and let the human correct the input.
                            correction = "\nPlease provide a valid answer, including the required number of selections, or explicitly skip."
                            continue
                        draft["answers"][name] = {"status": "answered", "value": value}
                        break
                    if cancelled:
                        break
                    save(draft_path, draft)
                if cancelled:
                    result = await elicit("Cancel this survey without submitting answers?", action_schema(["Keep it pending", "Cancel survey"]))
                    if result.get("action") != "accept" or (result.get("content") or {}).get("action") != "Cancel survey":
                        return paused()
                    break
                summary = []
                for question in questions:
                    answer = draft["answers"][question["question_name"]]
                    value = "(Skipped)" if answer["status"] == "skipped" else json.dumps(answer["value"], ensure_ascii=False)
                    summary.append(f"{question['question_text']}\n{value}")
                result = await elicit("Review your answers\n\n" + "\n\n".join(summary),
                                      action_schema(["Submit answers", "Edit answers", "Cancel survey", "Pause for later"]))
                if result.get("action") != "accept":
                    return paused()
                action = (result.get("content") or {}).get("action")
                if action == "Submit answers":
                    break
                if action == "Cancel survey":
                    cancelled = True
                    continue
                if action != "Edit answers":
                    return paused()
                draft["answers"] = {}
                save(draft_path, draft)
            draft["submission"] = {
                "request_id": draft["request_id"], "status": "cancelled" if cancelled else "answered",
                "answers": {} if cancelled else draft["answers"],
            }
            save(draft_path, draft)
        try:
            receipt = await cli("user-input", "respond", "--directory", mailbox, "--json", json.dumps(draft["submission"]))
        except CLIError as exc:
            if exc.code == "VALIDATION_ERROR":
                del draft["submission"]
                save(draft_path, draft)
            raise
        draft_path.unlink()
        return self.format_receipt(receipt, warnings, event)

    def question_prompt(self, question, index, total, correction):
        return (f"Question {index + 1}/{total}: {question['question_text']}\n"
                "Submit your answer, or select a navigation action. Dismissing the form pauses the survey." + correction)

    def format_receipt(self, receipt, warnings, event):
        return {"user_survey_response": receipt, "warnings": warnings,
                "instruction": "Use only these actual user answers. Skipped or cancelled questions have no answer."}



def question_schema(question):
    kind = question["question_type"]
    answer = {"type": "string", "title": "Your answer"}
    if kind == "multiple_choice":
        answer["enum"] = question["question_options"]
    elif kind == "checkbox":
        answer = {"type": "array", "title": "Your selections", "items": {"type": "string", "enum": question["question_options"]}}
        # Bounds are checked after submission so navigation can skip a required choice.
        answer["description"] = f"Choose {question.get('min_selections') or 0} to {question.get('max_selections') or len(question['question_options'])} options."
    return {"type": "object", "properties": {
        "answer": answer,
        "navigation": {"type": "string", "title": "Navigation", "enum": ["Use this answer", "Skip this question", "Cancel survey", "Pause for later"], "default": "Use this answer"},
    }}


def action_schema(actions):
    return {"type": "object", "properties": {"action": {"type": "string", "title": "Next action", "enum": actions}}, "required": ["action"]}


def valid_answer(question, value):
    kind = question["question_type"]
    if kind == "free_text":
        return isinstance(value, str)
    if kind == "multiple_choice":
        return isinstance(value, str) and value in question["question_options"]
    return (isinstance(value, list) and all(isinstance(x, str) and x in question["question_options"] for x in value)
            and len(set(value)) == len(value)
            and len(value) >= (question.get("min_selections") or 0)
            and len(value) <= (question.get("max_selections") if question.get("max_selections") is not None else len(question["question_options"])))
