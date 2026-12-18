import importlib.util
import json
from pathlib import Path
import subprocess

import pytest

spec = importlib.util.spec_from_file_location(
    "log_ep", Path(__file__).resolve().parents[1] / "harnesses/trials/log_ep.py")
logger = importlib.util.module_from_spec(spec)
spec.loader.exec_module(logger)


@pytest.mark.parametrize("args,stdout,code,format,status", [
    (["--help"], b"Usage: ep [OPTIONS]\n", 0, "text", None),
    (["surveys", "show", "x.ep", "--markdown"], b"# Question\n", 0, "text", None),
    (["info"], b'{"status":"ok","data":{},"warnings":["notice"]}\n', 0, "envelope", "ok"),
    (["validate", "--json", "{}"], b'{"status":"error","error":{"code":"VALIDATION_ERROR"}}\n', 5, "envelope", "error"),
])
def test_preserves_outputs_and_classifies(monkeypatch, tmp_path, capfdbinary, args, stdout, code, format, status):
    monkeypatch.chdir(tmp_path)
    def run(argv, **kwargs):
        assert argv == ["ep", *args]
        return subprocess.CompletedProcess(argv, code, stdout, b"diagnostic\n")
    monkeypatch.setattr(logger.subprocess, "run", run)
    assert logger.main(args) == code
    captured = capfdbinary.readouterr()
    assert captured.out == stdout
    assert captured.err == b"diagnostic\n"
    record = json.loads((tmp_path / "commands.jsonl").read_text())
    assert (record["output_format"], record["status"], record["exit_code"]) == (format, status, code)
    assert (tmp_path / record["stdout_file"]).read_bytes() == stdout


@pytest.mark.parametrize("args", [
    ["auth", "login", "--api_key=sample-secret"],
    ["profiles", "create", "trial", "--set", "EXPECTED_PARROT_API_KEY=sample-secret"],
    ["profiles", "update", "trial", "--set=EXPECTED_PARROT_AUTH_TOKEN=sample-secret"],
    ["profiles", "create", "trial", "--set", "EXPECTED_PARROT_URL=example", "--set", "EXPECTED_PARROT_PASSWORD=sample-secret"],
    ["profiles", "update", "trial", "EXPECTED_PARROT_URL=example, EXPECTED_PARROT_CLIENT_SECRET=sample-secret"],
])
def test_rejects_credential_arguments_without_persisting(monkeypatch, tmp_path, capsys, args):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(logger.subprocess, "run", lambda *a, **kw: pytest.fail("ep was invoked"))
    assert logger.main(args) == 2
    assert list(tmp_path.iterdir()) == []
    assert "sample-secret" not in capsys.readouterr().err


def test_profile_logger_accepts_nonsecret_values_and_environment_references():
    args = ["profiles", "update", "trial", "--api-key-env", "EXPECTED_PARROT_API_KEY",
            "--set=EXPECTED_PARROT_URL=https://example.org?token=label"]
    assert not logger.has_credential_argument(args)


def test_trial_summary_counts_starts_before_successful_work(tmp_path):
    script = Path(__file__).resolve().parents[1] / "harnesses/trials/summarize.py"
    log = tmp_path / "commands.jsonl"
    calls = [
        (2, ["agents", "create"], 2),
        (1, ["agents", "create", "--help"], 0),
        (4, ["inspect", "panel.ep"], 0),
        (3, ["personas", "create"], 0),
    ]
    log.write_text("".join(json.dumps({
        "argv": ["ep", *args], "exit_code": code,
        "started_at": f"2026-12-10T00:00:0{second}+00:00",
    }) + "\n" for second, args, code in calls))
    import sys
    cmd = [sys.executable, str(script), str(log), "--task-command", "agents create"]
    missing = json.loads(subprocess.check_output(cmd))
    assert missing["calls_before_task"] is None and missing["seconds_to_task"] is None
    summary = json.loads(subprocess.check_output([
        *cmd, "--task-command", "personas create", "--session-start", "2026-12-10T00:00:00+00:00",
    ]))
    assert summary == {
        "cli_calls": 4, "failed_calls": 1, "discovery_calls": 1,
        "calls_before_task": 2, "seconds_to_task": 3.0, "time_origin": "session_start",
    }


def test_count_check_exposure_and_use_are_distinct(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "harnesses" / "trials"))
    from benchmark import interview_count_checks

    help_output = tmp_path / "command-help.stdout.txt"
    help_output.write_text("  --expect-interviews INTEGER")
    calls = [
        {"argv": ["ep", "run", "--help"], "exit_code": 0, "stdout_file": str(help_output)},
        {"argv": ["ep", "jobs", "build", "--expect-interviews=6"], "exit_code": 5},
        {"argv": ["ep", "jobs", "variants", "--expect-interviews", "6"], "exit_code": 0},
        {"argv": ["ep", "run", "--question", "Review.", "--model", "test"], "exit_code": 0},
    ]
    assert interview_count_checks(calls, tmp_path) == {
        "shown_in_help": ["run"], "attempted": ["jobs build"]}
