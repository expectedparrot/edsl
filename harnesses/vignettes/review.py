"""Bridge Harbor's per-turn logs to the original EDSL evaluation contract."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime

from build import ROOT, fingerprint


def unpack(agent, messages):
    calls, transcript, thread = [], [], None
    for turn, message in enumerate(messages, 1):
        transcript.append(dict(role="user", text=message["content"]))
        events = []
        for line in (agent / f"turn-{turn}.jsonl").read_text().split("\n"):
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            # Codex diagnostics can include lines of valid JSON source code.
            if isinstance(event, dict) and isinstance(event.get("type"), str):
                events.append(event)
        threads = [e["thread_id"] for e in events if e["type"] == "thread.started"]
        if len(threads) != 1 or (thread and threads[0] != thread):
            raise ValueError("Researcher turns must share one session")
        thread = threads[0]
        if not any(e["type"] == "turn.completed" for e in events):
            raise ValueError(f"Turn {turn} did not finish")
        last = None
        for e in events:
            if e["type"] != "item.completed":
                continue
            item = e["item"]
            kind = item["type"]
            if kind == "agent_message":
                last = dict(role="assistant", text=item["text"], stop_reason=None)
                transcript.append(last)
            elif kind not in ("reasoning", "todo_list"):
                error = (
                    item.get("exit_code") not in (None, 0)
                    or item.get("status") == "failed"
                )
                args = {
                    k: v
                    for k, v in item.items()
                    if k
                    not in (
                        "id",
                        "type",
                        "aggregated_output",
                        "result",
                        "status",
                        "exit_code",
                    )
                }
                call = dict(id=f"{turn}/{item['id']}", name=kind, args=args)
                calls.append(dict(**call, error=error))
                transcript.append(dict(role="tool_call", **call))
                text = item.get(
                    "aggregated_output", item.get("result", item.get("status"))
                )
                transcript.append(
                    dict(
                        role="toolResult",
                        id=call["id"],
                        text=str(text or ""),
                        error=error,
                    )
                )
        if not last:
            raise ValueError(f"Turn {turn} has no final response")
        last["stop_reason"] = "stop"
    return calls, transcript, last["text"]


def usage(agent, accounting):
    """Keep Unicode line separators inside JSON strings in legacy accounting."""
    try:
        return accounting(agent, None)
    except json.JSONDecodeError:
        # The catalog reader splits on U+0085, U+2028 and U+2029 too.
        # Re-encode only valid physical records and leave the raw log alone.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for f in (agent / "sessions").rglob("rollout-*.jsonl"):
                path = root / f.relative_to(agent)
                path.parent.mkdir(parents=True, exist_ok=True)
                with f.open() as src, path.open("w") as dest:
                    for line in src:
                        print(
                            json.dumps(json.loads(line), ensure_ascii=True), file=dest
                        )
            return accounting(root, None)


def snapshot(ev, work, name, plan):
    from codex_runner import accounting

    case = work / "private" / name
    if ev.case_digest(case) != plan["tasks"][name]:
        raise ValueError(f"{name}: case snapshot changed")
    for skill, digest in plan.get("guidance_sha256", {}).items():
        source = work / "tasks" / name / "environment" / f"{skill}.md"
        if hashlib.sha256(source.read_bytes()).hexdigest() != digest:
            raise ValueError(f"{name}: {skill} guidance changed")
    trials = [
        f.parent
        for f in (work / "jobs/vignettes").glob(name + "__*/result.json")
        if not ev.read(f).get("exception_info")
    ]
    if len(trials) != 1:
        raise ValueError(
            f"{name}: expected one completed Harbor trial, found {len(trials)}"
        )
    (trial,) = trials
    agent = trial / "agent"
    messages = ev.messages_for(case)
    result = ev.read(trial / "result.json")
    harness = plan.get("candidate", "codex")
    provider = plan.get("candidate_provider", "openai")
    if harness == "codex":
        calls, transcript, final = unpack(agent, messages)
        models, tokens, _ = usage(agent, accounting)
    else:
        from panel_review import read_trial

        calls, transcript, final, models, tokens = read_trial(agent, messages, plan)
    seconds = (
        datetime.fromisoformat(result["finished_at"])
        - datetime.fromisoformat(result["started_at"])
    ).total_seconds()
    folder = work / "records" / name
    if folder.exists():
        if ev.read(folder / "run.json")["trial"] != trial.name:
            raise ValueError("Review belongs to another trial")
        return folder
    folder.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        p = Path(tmp) / "snapshot"
        shutil.copytree(case, p / "case")
        shutil.copytree(trial / "verifier/workspace", p / "workspace", symlinks=True)
        if (agent / "turns").exists():
            shutil.copytree(agent / "turns", p / "turns", symlinks=True)
        if any(f.is_symlink() for f in p.rglob("*")):
            raise ValueError("Unexpected link in evidence")
        if (case / "remote-job.json").exists():
            shutil.copyfile(
                trial / "verifier/remote-requests.json", p / "remote-requests.json"
            )
        with ev.recording_output(p, os.environ) as records:
            for filename, rows in [
                ("transcript", transcript),
                ("user-messages", messages),
            ]:
                (records / (filename + ".jsonl")).write_text(
                    "".join(json.dumps(r) + "\n" for r in rows)
                )
            ev.write(records / "tool-calls.json", calls)
            (records / "final.md").write_text(final + "\n")
        meta = {k: v for k, v in plan.items() if k != "tasks"}
        ev.write(
            p / "run.json",
            dict(
                **meta,
                case=name,
                trial=trial.name,
                case_sha256=plan["tasks"][name],
                harness=harness,
                provider=provider,
                thinking="default",
                status="completed",
                started_utc=result["started_at"],
                duration_seconds=seconds,
                user_turns=len(messages),
                dialogue_mode="script",
                skills="harness",
                skill_sha256=plan.get("guidance_sha256", {}).get("expectedparrot")
                or hashlib.sha256(
                    (ROOT / "edsl/skills/expectedparrot/SKILL.md").read_bytes()
                ).hexdigest(),
                tool_calls=len(calls),
                tool_errors=sum(c["error"] for c in calls),
                tokens=tokens,
                observed_models=[[provider, m] for m in sorted(models)],
                cost_usd=(result.get("agent_result") or {}).get("cost_usd"),
            ),
        )
        p.rename(folder)
    return folder


def grade(ev, work, parallel):
    plan = ev.read(work / "plan.json")
    import edsl

    if Path(edsl.__file__).resolve().parent != ROOT / "edsl":
        raise ValueError("Grade with the EDSL checkout used for the candidates")
    if "source_sha256" in plan and plan["source_sha256"] != fingerprint():
        raise ValueError("EDSL sources changed since recording")
    if ev.edsl_provenance(ROOT)["edsl_revision"] != plan["edsl_revision"]:
        raise ValueError("Select the EDSL revision used for the candidates")

    def one(name):
        folder = snapshot(ev, work, name, plan)
        # A fresh interpreter per case isolates grader imports and temporary module names.
        subprocess.run(
            [
                sys.executable,
                "-c",
                "import evaluate,sys; from pathlib import Path; evaluate.grade(Path(sys.argv[1]))",
                str(folder),
            ],
            cwd=ev.ROOT,
            check=True,
        )

    with ThreadPoolExecutor(max_workers=parallel) as pool:
        list(pool.map(one, plan["tasks"]))
    from report import report

    report(ev, work)
