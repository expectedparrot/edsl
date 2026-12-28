"""A captured Research Agent session with a transcript and a FileTree."""

from datetime import datetime
from uuid import UUID

from edsl.base import Base
from edsl.file_trees import FileTree
from edsl.utilities.object_markdown import MarkdownPreviewMixin

from .persistence import session_git


class ResearchAgentSession(MarkdownPreviewMixin, Base):
    """A versioned copy of the visible conversation and exported workspace files."""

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
            self.messages.append(turn)
        self.title = title
        self.captured_at = captured_at
        self.description = description
        self.transcript = transcript
        self.files = files

    @property
    def search_description(self):
        return "\n\n".join(filter(None, (self.title, self.description)))

    def to_dict(self, add_edsl_version=True):
        data = {
            "session_id": self.session_id,
            "title": self.title,
            "description": self.description,
            "captured_at": self.captured_at,
            "messages": [dict(m) for m in self.messages],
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
        return f"ResearchAgentSession({self.title!r}, {len(self.messages)} messages, {len(self.files)} files)"
