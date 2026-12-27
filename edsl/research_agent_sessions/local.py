"""Read a Claude Code transcript from this computer into a ResearchAgentSession.

Claude Code writes each session as JSON lines in ``~/.claude/projects/FOLDER/ID.jsonl``.
A transcript holds everything the agent read, so ``clean`` rewrites the home folder,
username and email addresses, and refuses text that looks like a key.
"""

from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re

from edsl.file_trees import FileTree

from .session import ResearchAgentSession

TERMINAL_CODES = re.compile(r"\x1b\[[0-9;?]{0,20}[A-Za-z]")
EMAIL = re.compile(r"(?<![\w.+-])(?!git@)[\w.+-]{1,64}@(?:[\w-]{1,63}\.){1,4}[A-Za-z]{2,12}\b")
KEYS = {
    "private key": re.compile(
        r"-----BEGIN [A-Z ]{0,30}PRIVATE KEY-----"
        r"(?:.{0,8000}?-----END [A-Z ]{0,30}PRIVATE KEY-----)?",
        re.S,
    ),
    "API key": re.compile(
        r"\b(?:sk-[\w-]{16,}|gh[pousr]_\w{20,}|github_pat_\w{20,}|AKIA[A-Z0-9]{16}"
        r"|AIza[\w-]{30,}|xox[abprs]-[\w-]{10,}|hf_\w{20,}|gsk_\w{20,})"
    ),
    "access token": re.compile(
        r"\beyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{5,}|\bBearer [\w.~+/-]{20,}"
    ),
    # NAME_KEY=value, "password": "value". A digit is required, so that ordinary
    # code such as `token = get_access_token` isn't refused.
    "credential": re.compile(
        r"""(?i)(?:api_?key|secret|token|passw(?:or)?d)["']?\s{0,3}[:=]\s{0,3}["']?"""
        r"(?=[\w+/.-]{0,200}\d)[\w+/-]{16,}"
    ),
}
SHARED_USERNAMES = {"admin", "agent", "codespace", "ubuntu", "runner", "vscode", "coder"}


class SecretsFound(ValueError):
    """The transcript holds text that looks like keys."""

    def __init__(self, found):
        self.found = found
        kinds = Counter(kind for _, kind in found)
        places = sorted({number for number, _ in found})
        super().__init__(
            "This session contains text that looks like keys: "
            + ", ".join(f"{kind} ({n})" for kind, n in kinds.items())
            + ". In message"
            + ("s " if len(places) > 1 else " ")
            + ", ".join(map(str, places[:20]))
            + ("…" if len(places) > 20 else "")
            + "."
        )


def claude_projects():
    root = os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude"
    return Path(root) / "projects"


def recent_transcripts(limit=20):
    """The newest local Claude Code sessions, newest first."""
    paths = sorted(
        claude_projects().glob("*/*.jsonl"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    found = []
    for path in paths:
        title, folder, first = "", None, None
        for entry in entries(path):
            title = _title(entry) or title
            folder = folder or entry.get("cwd")
            if first is None and entry.get("type") == "user":
                first = _said(entry)
        if first:  # skip files with no conversation, such as cleared sessions
            changed = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
            found.append(
                {
                    "title": title or first[:80],
                    "folder": folder,
                    "changed_at": changed.isoformat(timespec="seconds"),
                    "path": str(path),
                }
            )
        if len(found) == limit:
            break
    return found


def entries(path):
    with Path(path).open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue  # the last line of a running session can be incomplete
            if isinstance(entry, dict):
                yield entry


def _title(entry):
    return entry.get("customTitle") or entry.get("aiTitle")


def _blocks(entry):
    content = (entry.get("message") or {}).get("content") or []
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [block for block in content if isinstance(block, dict)]


def _said(entry):
    """What a person or the agent said, without text that Claude Code added."""
    if any(entry.get(k) for k in ("isMeta", "isSidechain", "isCompactSummary")):
        return None
    parts = [b.get("text", "") for b in _blocks(entry) if b.get("type") == "text"]
    if entry["type"] == "user":
        parts = [
            re.sub(r"<system-reminder>.*?</system-reminder>", "", p, flags=re.S)
            for p in parts
        ]
    text = "\n\n".join(p.strip() for p in parts if p.strip())
    added = ("<command-", "<local-command", "<task-notification", "<bash-")
    if entry["type"] == "user" and text.startswith(added):
        return None
    return text or None


def _output(content):
    if content is None or isinstance(content, str):
        return content
    return "\n".join(
        block["text"] if block.get("type") == "text" else f"[{block.get('type')}]"
        for block in content
        if isinstance(block, dict)
    )


def read_messages(path):
    """Return the session's id, title and messages, without its subagents' work."""
    messages, calls, title, session_id = [], {}, "", None
    for entry in entries(path):
        title = _title(entry) or title
        if entry.get("type") not in ("user", "assistant") or entry.get("isSidechain"):
            continue
        session_id = session_id or entry.get("sessionId")
        time = entry.get("timestamp")
        text = _said(entry)
        if text:
            messages.append({"role": entry["type"], "content": text, "created_at": time})
        for block in _blocks(entry):
            if block.get("type") == "tool_use":
                if not messages or messages[-1]["role"] != "assistant":
                    messages.append(
                        {"role": "assistant", "content": "", "created_at": time}
                    )
                call = {k: block[k] for k in ("id", "name", "input")}
                calls[block["id"]] = call = {**call, "created_at": time}
                messages[-1].setdefault("tool_calls", []).append(call)
            elif block.get("type") == "tool_result":
                call = calls.get(block.get("tool_use_id"))
                if call:
                    call["output"] = _output(block.get("content"))
                    call["is_error"] = bool(block.get("is_error"))
    if not messages or not session_id:
        raise ValueError(f"{path} has no Claude Code conversation")
    return session_id, title, messages


def _map_text(value, change):
    if isinstance(value, str):
        return change(value)
    if isinstance(value, list):
        return [_map_text(v, change) for v in value]
    if isinstance(value, dict):
        return {change(k): _map_text(v, change) for k, v in value.items()}
    return value


def clean(messages, mask_keys=False, home=None):
    """Return the messages without personal details, and how many were replaced.

    Raises SecretsFound if anything looks like a key, unless ``mask_keys`` is set.
    """
    home = str(home or Path.home()).rstrip("/\\")
    user = re.split(r"[/\\]", home)[-1]
    counts, found, number = Counter(), [], 0
    rules = [
        ("home_folder", re.compile(re.escape(home) + r"(?![\w.-])"), "~"),
        # Claude Code names its folders after paths: -Users-name-project
        (
            "home_folder",
            re.compile(re.escape(re.sub(r"[^A-Za-z0-9]", "-", home)) + r"(?![A-Za-z0-9])"),
            "-home",
        ),
        ("email", EMAIL, "[email]"),
    ]
    if len(user) > 3 and user.lower() not in SHARED_USERNAMES:
        name = re.compile(rf"(?<![A-Za-z0-9]){re.escape(user)}(?![A-Za-z0-9])")
        rules.append(("username", name, "[user]"))

    def change(text):
        # Colour codes make output unreadable, and can hide a name from the rules.
        text = TERMINAL_CODES.sub("", text)
        for kind, pattern in KEYS.items():
            text, n = pattern.subn(f"[{kind} removed]", text)
            found.extend([(number, kind)] * n)
        for kind, pattern, replacement in rules:
            text, n = pattern.subn(replacement, text)
            counts[kind] += n
        return text

    cleaned = []
    for number, message in enumerate(messages, 1):
        cleaned.append(_map_text(message, change))
    if found and not mask_keys:
        raise SecretsFound(found)
    if found:
        counts["key"] = len(found)
    return cleaned, {k: n for k, n in counts.items() if n}


def capture_local(path, description="", title=None, mask_keys=False):
    """Return a cleaned session and how many details of each kind were replaced."""
    session_id, found_title, messages = read_messages(path)
    title = title or found_title or next(
        (m["content"][:80] for m in messages if m["role"] == "user"), "Claude Code session"
    )
    # The title and description can hold the same details.
    texts = [{"role": "", "content": title}, {"role": "", "content": description}]
    cleaned, replaced = clean(messages + texts, mask_keys)
    *messages, title, description = cleaned
    transcript = "# Chat History\n\n" + "".join(
        f"## {m['role'].title()}\n\n{m['content']}\n\n" for m in messages if m["content"]
    )
    session = ResearchAgentSession(
        session_id=session_id,
        title=title["content"],
        captured_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        messages=messages,
        transcript=transcript,
        files=FileTree({}),
        description=description["content"],
    )
    return session, replaced
