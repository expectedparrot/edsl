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


def test_rejects_credential_arguments_without_persisting(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    assert logger.main(["auth", "login", "--api_key=sample-secret"]) == 2
    assert list(tmp_path.iterdir()) == []
    assert "sample-secret" not in capsys.readouterr().err
