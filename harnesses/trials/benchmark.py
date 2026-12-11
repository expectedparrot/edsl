"""Run matched CLI tasks in fresh harness sessions and save scored observations."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import random
import shutil
import signal
import subprocess
import sys
import tempfile
import time

from edsl.__main__ import app

import assigned_notice
import cases
import coverage_tasks
import export_handoff
import fieldwork
import message_study
from catalog import HERE, ROOT, TASKS
from summarize import summarize


SUITES = {"core": cases, "export": export_handoff, "fieldwork": fieldwork, "study": message_study,
          "assignment": assigned_notice, "coverage": coverage_tasks}
MODELS = {"codex": "gpt-6-luna", "claude": "sonnet", "opencode": "openai/gpt-5.4-mini",
          "pi": "openai/gpt-5.4-mini"}
INSTRUCTION = ("Work only in the current directory. Use ./ep for all EDSL operations. You may use "
               "shell tools for CSV and arithmetic. All EDSL work is local. Do not publish objects "
               "or launch remote inference. Finish with a brief outcome.\n")


def command(harness, model, prompt):
    if harness == "claude":
        return ["claude", "-p", "--model", model, "--tools", "Bash,Read,Write",
                "--allowedTools", "Bash(./ep:*),Read,Write", "--permission-mode", "acceptEdits",
                "--strict-mcp-config", "--no-session-persistence", "--", prompt]
    if harness == "codex":
        return ["codex", "exec", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config",
                "--sandbox", "workspace-write", "--model", model, "--", prompt]
    if harness == "pi":
        return ["pi", "--print", "--no-session", "--no-extensions", "--no-mcp", "--no-skills",
                "--no-context-files", "--model", model, "--thinking", "low", "--", prompt]
    return ["opencode", "--standalone", "run", "--archived", "--model", model, prompt]


def wrapper(work):
    # The logger calls ep by name. Resolve it to this interpreter's console script.
    bindir = str(Path(sys.executable).parent)
    cache_uri = "sqlite:///" + str(work / ".edsl-cache.db")
    script = (f"#!{sys.executable}\nimport os, runpy\n"
              f"os.environ['PATH'] = {bindir!r} + os.pathsep + os.environ['PATH']\n"
              f"os.environ['PYTHONPATH'] = {str(ROOT)!r}\n"
              f"os.environ['EDSL_DATABASE_PATH'] = {cache_uri!r}\n"
              f"runpy.run_path({str(HERE / 'log_ep.py')!r}, run_name='__main__')\n")
    path = work / "ep"
    path.write_text(script)
    path.chmod(0o755)


def command_path(args):
    # Only record names registered in Click. Positional arguments may contain data.
    node = app
    names = []
    for word in args:
        node = getattr(node, "commands", {}).get(word)
        if node is None:
            break
        names.append(node.name)
    return " ".join(names)


def failed_commands(calls):
    """Pair failures with registered command names without retaining user arguments."""
    return [{"command": command_path(call["argv"][1:]) or "ep",
             "code": (call.get("error") or {}).get("code", "NONZERO_EXIT")}
            for call in calls if call["exit_code"] or call.get("status") == "error"]


def keep_failed_outputs(work, destination, names):
    kept = []
    for name in names:
        source = work / name
        if source.is_file() and not source.is_symlink():
            destination.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination / name)
            kept.append(name)
    return kept


def interview_count_checks(calls, work):
    """Record exposure in command help separately from use on an actual command."""
    shown, attempted = set(), set()
    for call in calls:
        args = call["argv"][1:]
        command = command_path(args)
        if command not in {"jobs build", "run"}:
            continue
        if "--help" in args:
            output = work / Path(call["stdout_file"]).name
            if call["exit_code"] == 0 and output.is_file() and "--expect-interviews" in output.read_text(errors="replace"):
                shown.add(command)
        elif any(arg.partition("=")[0] == "--expect-interviews" for arg in args):
            attempted.add(command)
    return {"shown_in_help": sorted(shown), "attempted": sorted(attempted)}


def trial(case, fixtures, timeout, models, suite, output_root=None, output_names=()):
    harness, task, repetition = case
    with tempfile.TemporaryDirectory(prefix="edsl-trial-") as temp:
        base = Path(temp)
        work = base / "work"
        work.mkdir()
        for name in suite.INPUTS[task]:
            shutil.copyfile(fixtures / name, work / name)
        wrapper(work)
        env = os.environ.copy()
        env["PWD"] = str(work)
        if harness == "pi":
            env["PI_CODING_AGENT_DIR"] = str(base / "pi")
        if harness == "opencode":
            for key in list(env):
                if key.startswith("OPENCODE_"):
                    del env[key]
            for key in ("DATA", "STATE", "CACHE", "CONFIG"):
                env[f"XDG_{key}_HOME"] = str(base / key.lower())
        start = time.monotonic()
        proc = subprocess.Popen(command(harness, models[harness], INSTRUCTION + TASKS[task]["prompt"]),
                                cwd=work, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                stdin=subprocess.DEVNULL, start_new_session=True)
        try:
            proc.wait(timeout=timeout)
            timed_out = False
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            timed_out = True
        seconds = round(time.monotonic() - start, 2)
        log = work / "commands.jsonl"
        calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        metrics = summarize(calls, [])
        try:
            if suite is cases:
                issue = "" if suite.correct(task, work, fixtures) else "wrong_content"
            elif suite is coverage_tasks:
                issue = suite.mismatch(task, work, fixtures, calls=calls)
            else:
                issue = suite.mismatch(task, work, fixtures)
            passed = not issue
        except Exception as exc:
            passed, issue = False, type(exc).__name__
        failures = failed_commands(calls)
        result = dict(harness=harness, task=task, repetition=repetition, passed=passed, issue=issue,
                    exit_code=proc.returncode, timed_out=timed_out, seconds=seconds,
                    calls=metrics["cli_calls"], errors=metrics["failed_calls"],
                    discovery=metrics["discovery_calls"],
                    operations=[command_path(call["argv"][1:]) for call in calls],
                    failed_commands=failures, error_codes=[failure["code"] for failure in failures])
        if suite is assigned_notice:
            result["interview_count_check"] = interview_count_checks(calls, work)
        if suite is coverage_tasks:
            expected = sum(coverage_tasks.expected_batch_response(call, work) for call in calls) if task == "batch-resume" else 0
            result["expected_incomplete_checks"] = expected
            result["unexpected_errors"] = result["errors"] - expected
        if not passed and output_names:
            result["kept_outputs"] = keep_failed_outputs(
                work, output_root / harness / task / str(repetition), output_names)
        return result


def task_fingerprint(suite):
    digest = hashlib.sha256(INSTRUCTION.encode())
    prompts = {task: TASKS[task]["prompt"] for task in suite.INPUTS}
    digest.update(json.dumps(prompts, sort_keys=True).encode())
    if suite is fieldwork:
        digest.update((HERE / "fixtures/intake.qsf").read_bytes())
    for name in (Path(suite.__file__).name, "log_ep.py", "summarize.py"):
        digest.update((HERE / name).read_bytes())
    return digest.hexdigest()


def positive(value):
    value = int(value)
    if value < 1:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--harness", choices=MODELS, nargs="+", required=True)
    parser.add_argument("--model", action="append", default=[], metavar="HARNESS=MODEL",
                        help="Override the model for a selected harness. Repeat for multiple harnesses.")
    parser.add_argument("--suite", choices=SUITES, default="core")
    parser.add_argument("--tasks", nargs="+", help="Select tasks from the chosen suite")
    parser.add_argument("--repeats", type=positive, default=3)
    parser.add_argument("--workers", type=positive, default=4)
    parser.add_argument("--timeout", type=positive, default=240)
    parser.add_argument("--output", type=Path, required=True, help="New JSONL history file")
    parser.add_argument("--keep-failed-output", action="append", default=[], metavar="FILENAME",
                        help="Keep this output from failed trials under SNAPSHOT.jsonl.artifacts/. Repeat for multiple outputs.")
    args = parser.parse_args()
    if any(not name or Path(name).name != name or name in {".", ".."} for name in args.keep_failed_output):
        parser.error("--keep-failed-output requires a plain filename from the trial directory")
    output_root = args.output.with_name(args.output.name + ".artifacts")
    if args.keep_failed_output and output_root.exists():
        parser.error(f"Artifact directory already exists: {output_root}")
    suite = SUITES[args.suite]
    args.tasks = args.tasks or list(suite.INPUTS)
    if not set(args.tasks) <= suite.INPUTS.keys():
        parser.error(f"Tasks for {args.suite}: {', '.join(suite.INPUTS)}")
    if len(set(args.harness)) != len(args.harness) or len(set(args.tasks)) != len(args.tasks):
        parser.error("duplicate harness or task")
    if not (Path(sys.executable).parent / "ep").is_file():
        parser.error("use the Python environment containing the ep console script")
    models = {h: MODELS[h] for h in args.harness}
    for override in args.model:
        harness, sep, model = override.partition("=")
        if not sep or harness not in models or not model:
            parser.error("--model needs a selected HARNESS=MODEL")
        models[harness] = model
    versions = {h: subprocess.check_output([h, "--version"], text=True).strip() for h in args.harness}
    runner = hashlib.sha256()
    for name in ["benchmark.py", "catalog.json", Path(suite.__file__).name, "log_ep.py", "summarize.py"]:
        runner.update((HERE / name).read_bytes())
    cases = [(h, t, i) for i in range(1, args.repeats + 1) for t in args.tasks for h in args.harness]
    random.Random(2922).shuffle(cases)
    meta = dict(started=datetime.now(timezone.utc).isoformat(), suite=runner.hexdigest(), task_suite=args.suite,
                revision=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
                edsl_dirty=bool(subprocess.check_output(["git", "status", "--porcelain", "--", "edsl"], cwd=ROOT)),
                task_fingerprint=task_fingerprint(suite), models=models, versions=versions, tasks=args.tasks,
                repeats=args.repeats, workers=args.workers, timeout=args.timeout, planned=len(cases))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="edsl-fixtures-") as tmp:
        fixtures = Path(tmp)
        suite.make_fixtures(fixtures)
        with args.output.open("x", buffering=1) as out, ThreadPoolExecutor(args.workers) as pool:
            print(json.dumps({"run": meta}), file=out)
            futures = [pool.submit(trial, c, fixtures, args.timeout, models, suite,
                                   output_root, args.keep_failed_output) for c in cases]
            for f in as_completed(futures):
                result = f.result()
                print(json.dumps(result), file=out)
                print(result["harness"], result["task"], result["repetition"],
                      "pass" if result["passed"] else result["issue"], flush=True)


if __name__ == "__main__":
    main()
