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
import stat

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
MAX_FILE_BYTES = 20_000_000
MAX_TOTAL_BYTES = 50_000_000
# Runs of path characters in commands and output, long enough to have a name.
PATH_TEXT = re.compile(r"(?:~/|/|\./)?[\w@%+=:,.-]+(?:/[\w@%+=:,.-]+){0,20}/?")
SKIPPED_FOLDERS = {
    "node_modules", "__pycache__", "venv", "site-packages", "Library", "AppData",
}
SECRET_NAME = re.compile(
    r"(?i)^\.|\.(?:pem|key|p12|pfx|keychain|kdbx)$|^id_(?:rsa|dsa|ecdsa|ed25519)"
    r"|credential|secret|(?:api|access|private|ssh)[_-]?key|(?:^|[_-])keys(?:\.|$)"
)
SHARED_USERNAMES = {"admin", "agent", "codespace", "ubuntu", "runner", "vscode", "coder", "user", "root"}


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


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, (list, dict)):
        for item in value.values() if isinstance(value, dict) else value:
            yield from _strings(item)


def session_folder(path):
    """The folder the session started in."""
    return next((Path(e["cwd"]) for e in entries(path) if e.get("cwd")), None)


def session_files(path):
    """Files the session named that were created or changed after it started."""
    folders, names, started = [], set(), None
    for entry in entries(path):
        if entry.get("type") not in ("user", "assistant"):
            continue
        if entry.get("cwd") and entry["cwd"] not in folders:
            folders.append(entry["cwd"])
        started = started or entry.get("timestamp")
        if entry.get("isSidechain"):
            continue
        mentioned = [_said(entry)]
        for block in _blocks(entry):
            mentioned.extend([block.get("input"), block.get("content")])
        for text in _strings(mentioned):
            # A tool's file_path can have spaces, which PATH_TEXT can't match.
            if len(text) < 500 and "\n" not in text:
                names.add(text.strip())
            names.update(m[0] for m in PATH_TEXT.finditer(TERMINAL_CODES.sub("", text)))
    if not started:
        return []
    since = datetime.fromisoformat(started.replace("Z", "+00:00")).timestamp()
    found = set()
    for name in names:
        name = name.rstrip(".,:;/")
        if not name or "\0" in name:
            continue
        name = os.path.expanduser(name)
        for folder in folders:
            # normpath, not resolve: a link must not lead outside the folder unseen.
            file = Path(os.path.normpath(os.path.join(folder, name)))
            try:
                info = file.lstat()
            except (OSError, ValueError):
                continue
            if stat.S_ISREG(info.st_mode) and info.st_mtime >= since:
                found.add(file)
    return sorted(found)


def gather_files(root, found, extra=()):
    """Return a FileTree of the files, and the ones left out with the reason.

    ``found`` files are kept only if they're ordinary work inside ``root``. ``extra``
    ones were asked for by name, so only a key or their size keeps them out.
    """
    root = Path(os.path.normpath(root))
    resolved_root = root.resolve()
    kept, skipped, total = {}, {}, 0
    asked = [Path(os.path.normpath(os.path.join(os.getcwd(), f))) for f in extra]
    for file in dict.fromkeys([*asked, *found]):
        inside = file.is_relative_to(root)
        name = file.relative_to(root).as_posix() if inside else file.name
        if file not in asked:
            parts = file.relative_to(root).parts if inside else ()
            if not inside or any(
                p.startswith(".") or p in SKIPPED_FOLDERS for p in parts[:-1]
            ):
                continue
            # lstat on the leaf cannot detect a symlinked parent directory.
            # Never follow a link during automatic workspace capture.
            try:
                if file.resolve(strict=True) != resolved_root / name:
                    continue
            except (OSError, RuntimeError):
                continue
        reason, data = None, b""
        if file not in asked and SECRET_NAME.search(file.name):
            reason = "its name suggests it is private"
        elif name in kept:
            reason = "another file has the same name"
        elif file.stat().st_size > MAX_FILE_BYTES:
            reason = "it is too large"
        else:
            data = file.read_bytes()
            if total + len(data) > MAX_TOTAL_BYTES:
                reason = "the session is too large"
            elif any(p.search(data.decode("utf-8", "ignore")) for p in KEYS.values()):
                reason = "it contains text that looks like a key"
        if reason:
            skipped[name] = reason
        else:
            kept[name] = data
            total += len(data)
    return FileTree(kept), skipped


def _map_text(value, change):
    if isinstance(value, str):
        return change(value)
    if isinstance(value, list):
        return [_map_text(v, change) for v in value]
    if isinstance(value, dict):
        # Redact secrets and personal paths even in dynamic keys, but never
        # rewrite field names or tool identifiers just because they match a login.
        return {
            change(k, username=False): (
                change(v, username=False)
                if k in {"role", "id", "name", "created_at"} and isinstance(v, str)
                else _map_text(v, change)
            )
            for k, v in value.items()
        }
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

    def change(text, *, username=True):
        # Colour codes make output unreadable, and can hide a name from the rules.
        text = TERMINAL_CODES.sub("", text)
        for kind, pattern in KEYS.items():
            text, n = pattern.subn(f"[{kind} removed]", text)
            found.extend([(number, kind)] * n)
        for kind, pattern, replacement in rules:
            if kind == "username" and not username:
                continue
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


def capture_local(
    path, description="", title=None, mask_keys=False, find_files=True, extra_files=()
):
    """Return a cleaned session, how many details of each kind were replaced, and the
    files left out with the reason.

    Files are copied as they are. Rewriting them could break them.
    """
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
    files, skipped = gather_files(
        session_folder(path) or Path.cwd(),
        session_files(path) if find_files else [],
        extra_files,
    )
    session = ResearchAgentSession(
        session_id=session_id,
        title=title["content"],
        captured_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        messages=messages,
        transcript=transcript,
        files=files,
        description=description["content"],
    )
    return session, replaced, skipped
