"""Run ep with unchanged output/exit status and log one usability-trial command.

From the assigned trial directory: python /path/to/log_ep.py <ep arguments>
The working directory receives commands.jsonl and separate stdout/stderr files.
No shell, environment dump, agent transcript, or private reasoning is recorded.
"""

import datetime
import json
from pathlib import Path
import subprocess
import sys
import time
import uuid


def has_credential_argument(args):
    profile_write = args[:2] in (["profiles", "create"], ["profiles", "update"])
    for arg in args:
        if arg.partition("=")[0] in {"--api-key", "--api_key", "--token", "--password", "--secret"}:
            return True
        if profile_write:
            # Click accepts repeated --set, --set=..., and positional lists of assignments.
            for setting in arg.removeprefix("--set=").split(","):
                key, equals, _ = setting.partition("=")
                key = key.strip().upper()
                if equals and any(marker in key for marker in ("API_KEY", "TOKEN", "SECRET", "PASSWORD")):
                    return True
    return False


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    # These trials use existing authentication; don't persist credential inputs.
    if has_credential_argument(args):
        print("Credential arguments cannot be recorded by the trial logger.", file=sys.stderr)
        return 2
    call_id = uuid.uuid4().hex[:12]
    started = datetime.datetime.now(datetime.timezone.utc).isoformat()
    start = time.monotonic()
    try:
        proc = subprocess.run(["ep", *args], capture_output=True)
        stdout, stderr, code = proc.stdout, proc.stderr, proc.returncode
    except OSError as exc:
        stdout, stderr, code = b"", str(exc).encode(), 127
    duration = time.monotonic() - start
    stdout_path = Path(f"command-{call_id}.stdout.txt")
    stderr_path = Path(f"command-{call_id}.stderr.txt")
    stdout_path.write_bytes(stdout)
    stderr_path.write_bytes(stderr)
    try:
        parsed = json.loads(stdout)
    except (ValueError, UnicodeError):
        parsed = None
    envelope = isinstance(parsed, dict) and parsed.get("status") in {"ok", "error"}
    record = {
        "argv": ["ep", *args], "cwd": str(Path.cwd()), "started_at": started,
        "duration_seconds": duration, "exit_code": code,
        "output_format": "envelope" if envelope else "json" if parsed is not None else "text",
        "status": parsed.get("status") if envelope else None,
        "warnings": parsed.get("warnings", []) if envelope else [],
        "error": parsed.get("error") if envelope else None,
        "stdout_file": str(stdout_path), "stderr_file": str(stderr_path),
    }
    with Path("commands.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, ensure_ascii=False) + "\n")
    sys.stdout.buffer.write(stdout)
    sys.stderr.buffer.write(stderr)
    return code if code >= 0 else 128 - code


if __name__ == "__main__":
    sys.exit(main())
