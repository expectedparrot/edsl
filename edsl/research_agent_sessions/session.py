"""A captured Research Agent session with a transcript and a FileTree."""

from copy import deepcopy
from datetime import datetime
import json
from uuid import UUID

from edsl.base import Base
from edsl.file_trees import FileTree
from edsl.utilities.object_markdown import MarkdownPreviewMixin

from .persistence import session_git


def _tool_call(call):
    """Check one tool call and keep only the fields a session defines."""
    if not isinstance(call, dict) or not isinstance(call.get("name"), str):
        raise ValueError("Each tool call needs a name")
    kept = {"name": call["name"], "input": call.get("input", {})}
    if not isinstance(kept["input"], dict):
        raise ValueError("Tool call input must be a dictionary")
    try:
        kept["input"] = json.loads(json.dumps(kept["input"], allow_nan=False))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Tool call input must be valid JSON: {exc}") from exc
    kept["output"] = call.get("output")
    if kept["output"] is not None and not isinstance(kept["output"], str):
        raise ValueError("Tool call output must be text, or None if there was none")
    kept["is_error"] = call.get("is_error", False)
    if not isinstance(kept["is_error"], bool):
        raise ValueError("Tool call is_error must be true or false")
    for key in ("id", "created_at"):
        if call.get(key) is not None:
            if not isinstance(call[key], str):
                raise ValueError(f"Tool call {key} must be text")
            kept[key] = call[key]
    return kept


class ResearchAgentSession(MarkdownPreviewMixin, Base):
    """A versioned copy of a conversation, its tool calls and its workspace files.

    Each message is a dictionary with ``role`` and ``content`` text, and optionally
    ``created_at`` and ``tool_calls``. The calls are the ones the agent made after
    that message, in order. Each has:

    - ``name``: the tool, e.g. ``"Bash"``
    - ``input``: a dictionary of its arguments
    - ``output``: the text it returned, or None if it returned nothing
    - ``is_error``: True if the call failed
    - ``id`` and ``created_at``: optional text

    Tool calls can hold file contents, paths and keys that the conversation never
    shows. Review them before sharing a session, or share ``without_tool_calls()``.
    """

    git = session_git()

    def __init__(
        self,
        session_id: str,
        title: str,
        captured_at: str,
        messages: list[dict],
        transcript: str,
        files: FileTree,
        description: str = "",
    ):
        self.session_id = str(UUID(session_id))
        if not all(
            isinstance(s, str) for s in (title, captured_at, transcript, description)
        ):
            raise TypeError(
                "Title, capture timestamp, transcript and description must be strings"
            )
        if (
            datetime.fromisoformat(captured_at.replace("Z", "+00:00")).utcoffset()
            is None
        ):
            raise ValueError("captured_at must include a timezone")
        if not isinstance(files, FileTree):
            raise TypeError("files must be a FileTree")
        if not isinstance(messages, list):
            raise TypeError("messages must be a list")
        self.messages = []
        for message in messages:
            if not isinstance(message, dict) or not all(
                isinstance(message.get(k), str) for k in ("role", "content")
            ):
                raise ValueError(
                    "Each transcript message needs a role and text content"
                )
            turn = {"role": message["role"], "content": message["content"]}
            if message.get("created_at") is not None:
                if not isinstance(message["created_at"], str):
                    raise ValueError("Message timestamp must be text")
                turn["created_at"] = message["created_at"]
            calls = message.get("tool_calls")
            if calls is not None and not isinstance(calls, list):
                raise ValueError("Message tool_calls must be a list")
            if calls:
                turn["tool_calls"] = [_tool_call(call) for call in calls]
            self.messages.append(turn)
        self.title = title
        self.captured_at = captured_at
        self.description = description
        self.transcript = transcript
        self.files = files

    @property
    def search_description(self):
        return "\n\n".join(filter(None, (self.title, self.description)))

    @property
    def tool_calls(self):
        """Every tool call in the session, in order."""
        return [call for m in self.messages for call in m.get("tool_calls", [])]

    def without_tool_calls(self):
        """Return a copy with only what was said."""
        data = self.to_dict(add_edsl_version=False)
        for message in data["messages"]:
            message.pop("tool_calls", None)
        data["messages"] = [m for m in data["messages"] if m["content"]]
        return type(self).from_dict(data)

    def to_dict(self, add_edsl_version=True):
        data = {
            "session_id": self.session_id,
            "title": self.title,
            "description": self.description,
            "captured_at": self.captured_at,
            "messages": deepcopy(self.messages),
            "transcript": self.transcript,
            "files": self.files.to_dict(add_edsl_version=False),
        }
        if add_edsl_version:
            from edsl import __version__

            data.update(
                edsl_class_name="ResearchAgentSession", edsl_version=__version__
            )
        return data

    @classmethod
    def from_dict(cls, data):
        return cls(
            session_id=data["session_id"],
            title=data["title"],
            captured_at=data["captured_at"],
            messages=data["messages"],
            transcript=data["transcript"],
            files=FileTree.from_dict(data["files"]),
            description=data.get("description", ""),
        )

    @classmethod
    def example(cls):
        return cls(
            "00000000-0000-4000-8000-000000000001",
            "Survey pretesting",
            "2026-01-01T00:00:00Z",
            [{"role": "user", "content": "Review the survey."}],
            "# Chat History\n\n## User\n\nReview the survey.\n",
            FileTree({"survey.md": "# Survey\n"}),
        )

    def to_html(self, filename=None, *, embedded=False):
        from .reader import render_session

        return render_session(self, filename, embedded=embedded)

    def code(self):
        return f"ResearchAgentSession.from_dict({self.to_dict(False)!r})"

    def _eval_repr_(self):
        return self.code()

    def _summary_repr(self):
        calls = f", {len(self.tool_calls)} tool calls" if self.tool_calls else ""
        return f"ResearchAgentSession({self.title!r}, {len(self.messages)} messages{calls}, {len(self.files)} files)"
