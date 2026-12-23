"""CLI transport for Coopr's fixed-seat experiment host."""

import json
import sys
from contextlib import redirect_stdout
from functools import wraps
from io import StringIO
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import click
from filelock import FileLock, Timeout

from edsl.base import BaseException as EDSLException
from edsl.cli_shared import (
    EXIT_AUTH,
    EXIT_NOT_FOUND,
    EXIT_REMOTE,
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    load_results_object,
    output,
    read_json_file,
    save_edsl_object,
)
from edsl.workflows.hosted import (
    HostedClient,
    HostedError,
    job_for,
    read_claim,
    settlement_for,
    write_json,
)


def guarded(function):
    @wraps(function)
    def invoke(*args, **kwargs):
        captured = StringIO()
        try:
            # Lower-level EDSL package/model discovery must not corrupt stdout.
            with redirect_stdout(captured):
                data = function(*args, **kwargs)
            warnings = (
                [captured.getvalue().strip()] if captured.getvalue().strip() else []
            )
            output(data, warnings=warnings)
        except SystemExit:
            # Existing CLI helpers print their own JSON error before exiting.
            sys.stdout.write(captured.getvalue())
            raise
        except HostedError as exc:
            code = {
                401: EXIT_AUTH,
                403: EXIT_AUTH,
                404: EXIT_NOT_FOUND,
                409: EXIT_VALIDATION,
                413: EXIT_VALIDATION,
                422: EXIT_VALIDATION,
            }.get(exc.status, EXIT_REMOTE)
            error("HOSTED_EXPERIMENT_ERROR", str(exc), exit_code=code)
        except Timeout:
            error(
                "WORKER_BUSY",
                "Another command is using this output path",
                exit_code=EXIT_USAGE,
            )
        except (ValueError, KeyError, TypeError, OSError, EDSLException) as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)

    return invoke


def saved_intervention(client, run_id, request, output_path, submit):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(output_path) + ".lock", timeout=0):
        if output_path.exists():
            saved = json.loads(output_path.read_text())
            if (
                saved.get("server") != client.url
                or saved.get("run_id") != str(run_id)
                or {
                    k: v
                    for k, v in saved.get("request", {}).items()
                    if k != "action_id"
                }
                != request
            ):
                raise ValueError(
                    "Intervention receipt belongs to a different run, server or request"
                )
            if "receipt" in saved:
                return {
                    "path": str(output_path),
                    "receipt": saved["receipt"],
                    "reused": True,
                }
        else:
            saved = {
                "server": client.url,
                "run_id": str(run_id),
                "request": {"action_id": str(uuid4()), **request},
            }
            write_json(output_path, saved)
        receipt = submit(run_id, saved["request"])
        if receipt.get("id") != saved["request"]["action_id"]:
            raise ValueError("Intervention receipt did not match the saved request ID")
        write_json(output_path, {**saved, "receipt": receipt})
    return {"path": str(output_path), "receipt": receipt, "reused": False}


def register_hosted_commands(group):
    @group.group("hosted")
    def hosted():
        """Publish and operate experiments on a compatible Coopr host."""

    def server_option(function):
        return click.option(
            "--url", help="Coopr origin; defaults to the active EDSL environment."
        )(function)

    @hosted.command("validate")
    @click.option("--file", "file_path", required=True, type=click.Path(exists=True))
    @click.option("--presentation", type=click.Path(exists=True))
    @click.option(
        "--practice-deployment",
        type=click.UUID,
        help="Check the required tutorial and combined assignment limits before launch.",
    )
    @server_option
    @guarded
    def validate(file_path, presentation, url, practice_deployment):
        """Check host compatibility without publishing or starting a run."""
        from .orchestration import _load_experiment

        definition = _load_experiment(file_path).to_dict()
        report = HostedClient(url).validate(
            definition,
            read_json_file(presentation) if presentation else None,
            **(
                {"practice_deployment_id": str(practice_deployment)}
                if practice_deployment
                else {}
            ),
        )
        if not report["valid"]:
            error(
                "HOSTED_DEFINITION_INVALID",
                "; ".join(report["errors"])
                or "Definition is incompatible with this host",
                suggestion="Adjust the definition using the reported counts and limits, then validate again.",
                exit_code=EXIT_VALIDATION,
                details=[report],
            )
        return report

    @hosted.command("publish")
    @click.option("--file", "file_path", required=True, type=click.Path(exists=True))
    @click.option("--presentation", type=click.Path(exists=True))
    @click.option(
        "--output", "output_path", required=True, type=click.Path(path_type=Path)
    )
    @server_option
    @guarded
    def publish(file_path, presentation, output_path, url):
        from .orchestration import _load_experiment

        if output_path.exists():
            raise ValueError("Choose a new publication receipt path")
        definition = _load_experiment(file_path).to_dict()
        client = HostedClient(url)
        receipt = client.publish(
            definition, read_json_file(presentation) if presentation else None
        )
        write_json(output_path, {"server": client.url, **receipt})
        return {"id": receipt["id"], "path": str(output_path)}

    @hosted.command("launch")
    @click.argument("deployment_id", type=click.UUID)
    @click.option(
        "--output", "output_path", required=True, type=click.Path(path_type=Path)
    )
    @click.option(
        "--practice-deployment",
        type=click.UUID,
        help="Require a separate guided-practice run for every human before starting.",
    )
    @server_option
    @guarded
    def launch(deployment_id, output_path, url, practice_deployment):
        client = HostedClient(url)
        practice_id = str(practice_deployment) if practice_deployment else None
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(str(output_path) + ".lock", timeout=0):
            if output_path.exists():
                saved = json.loads(output_path.read_text())
                if saved.get("server") != client.url or saved.get(
                    "deployment_id"
                ) != str(deployment_id):
                    raise ValueError(
                        "Launch receipt belongs to another deployment/server"
                    )
                if saved.get("practice_deployment_id") != practice_id:
                    raise ValueError(
                        "Launch receipt has a different practice admission policy"
                    )
                if "run" in saved:
                    return {
                        "id": saved["run_id"],
                        "path": str(output_path),
                        "reused": True,
                    }
            else:
                saved = {
                    "server": client.url,
                    "deployment_id": str(deployment_id),
                    "practice_deployment_id": practice_id,
                    "run_id": str(uuid4()),
                }
                write_json(output_path, saved)
            receipt = client.launch(
                deployment_id,
                saved["run_id"],
                **({"practice_deployment_id": practice_id} if practice_id else {}),
            )
            write_json(output_path, {**saved, "run": receipt})
        return {
            "id": saved["run_id"],
            "path": str(output_path),
            "created": receipt["created"],
            "participant_link_count": len(receipt["participant_links"]),
        }

    @hosted.command("status")
    @click.argument("run_id", type=click.UUID)
    @server_option
    @guarded
    def status(run_id, url):
        return HostedClient(url).status(run_id)

    @hosted.command("links")
    @click.argument("run_id", type=click.UUID)
    @server_option
    @guarded
    def links(run_id, url):
        """List human seats and link generations; never returns private links."""
        return HostedClient(url).links(run_id)

    @hosted.command("replace-link")
    @click.argument("run_id", type=click.UUID)
    @click.option("--participant", required=True)
    @click.option("--expect-generation", required=True, type=click.IntRange(min=0))
    @click.option("--reason", required=True)
    @click.option(
        "--output", "output_path", required=True, type=click.Path(path_type=Path)
    )
    @server_option
    @guarded
    def replace_link(run_id, participant, expect_generation, reason, output_path, url):
        """Replace a human seat's link and save the capability privately."""
        if not participant or not reason.strip() or len(reason.strip()) > 1000:
            raise ValueError("Specify a participant and a reason of 1–1000 characters")
        client = HostedClient(url)
        request = {
            "participant": participant,
            "expected_generation": expect_generation,
            "reason": reason.strip(),
        }
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(str(output_path) + ".lock", timeout=0):
            saved = {
                "type": "hosted_participant_link",
                "version": 1,
                "server": client.url,
                "run_id": str(run_id),
                "request": request,
            }
            if output_path.exists():
                existing = json.loads(output_path.read_text())
                if {key: existing.get(key) for key in saved} != saved:
                    raise ValueError(
                        "Link receipt belongs to a different run, server or request"
                    )
                saved = existing
            else:
                write_json(output_path, saved)
            reused = "link" in saved
            if not reused:
                try:
                    link = client.replace_link(run_id, request)
                except HostedError as exc:
                    if exc.status == 409:
                        raise HostedError(
                            "The link generation changed. Run hosted links, then explicitly replace the current generation using a new output path.",
                            409,
                        ) from None
                    raise
                parsed = urlsplit(link.get("path", ""))
                token = parsed.fragment.removeprefix("token=")
                if (
                    link.get("participant") != participant
                    or type(link.get("generation")) is not int
                    or link["generation"] != expect_generation + 1
                    or parsed.scheme
                    or parsed.netloc
                    or parsed.path != f"/api/v0/experiment-runs/{run_id}/play"
                    or not parsed.fragment.startswith("token=")
                    or len(token) != 43
                    or any(
                        c
                        not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
                        for c in token
                    )
                ):
                    raise ValueError(
                        "The replacement response did not match the saved request"
                    )
                saved["link"] = link
                write_json(output_path, saved)
        return {
            "id": str(run_id),
            "participant": participant,
            "generation": saved["link"]["generation"],
            "path": str(output_path),
            "reused": reused,
        }

    @hosted.command("export")
    @click.argument("run_id", type=click.UUID)
    @click.option(
        "--output", "output_path", required=True, type=click.Path(path_type=Path)
    )
    @click.option(
        "--format",
        "export_format",
        type=click.Choice(["json", "filetree"]),
        help="Defaults to FileTree for .ep output paths, JSON otherwise.",
    )
    @server_option
    @guarded
    def export(run_id, output_path, export_format, url):
        """Save complete run evidence as JSON or a private FileTree package."""
        export_format = export_format or (
            "filetree" if output_path.suffix.lower() == ".ep" else "json"
        )
        if (export_format == "filetree") != (output_path.suffix == ".ep"):
            raise ValueError(
                "FileTree exports require .ep; use another suffix for JSON"
            )
        saved = HostedClient(url).status(run_id, export=True)
        if export_format == "filetree":
            from edsl.workflows.hosted_export import save_run_file_tree

            return save_run_file_tree(saved, run_id, output_path)
        write_json(output_path, saved)
        return {"id": str(run_id), "status": saved["status"], "path": str(output_path)}

    @hosted.command("review")
    @click.option(
        "--file",
        "file_path",
        required=True,
        type=click.Path(exists=True, path_type=Path),
    )
    @click.option(
        "--output", "output_path", required=True, type=click.Path(path_type=Path)
    )
    @guarded
    def review(file_path, output_path):
        """Render saved JSON/FileTree run evidence as an offline HTML review."""
        from edsl.workflows.hosted_results import read_run_export
        from edsl.workflows.hosted_review import save_run_html

        return save_run_html(read_run_export(file_path), output_path)

    @hosted.command("results")
    @click.option(
        "--file",
        "file_path",
        required=True,
        type=click.Path(exists=True, path_type=Path),
    )
    @click.option(
        "--step",
        "patterns",
        multiple=True,
        required=True,
        help="Step name or quoted glob; repeat to combine compatible steps.",
    )
    @click.option(
        "--output", "output_path", required=True, type=click.Path(path_type=Path)
    )
    @guarded
    def project_results(file_path, patterns, output_path):
        """Project a saved JSON/FileTree run into Results, without server access."""
        from edsl.workflows.hosted_export import save_snapshot
        from edsl.workflows.hosted_results import read_run_export, run_results

        results, receipt = run_results(read_run_export(file_path), patterns)
        save_snapshot(results, output_path, message=f"Hosted Results {receipt['id']}")
        return {**receipt, "path": str(output_path), "object_type": "Results"}

    @hosted.command("jobs")
    @click.argument("run_id", type=click.UUID)
    @click.option("--page", default=1, type=click.IntRange(min=1), show_default=True)
    @click.option(
        "--page-size", default=25, type=click.IntRange(1, 100), show_default=True
    )
    @click.option("--output", "output_path", type=click.Path(path_type=Path))
    @server_option
    @guarded
    def jobs(run_id, page, page_size, output_path, url):
        """Inspect managed job receipts and recorded costs, one page at a time."""
        ledger = HostedClient(url).jobs(run_id, page=page, page_size=page_size)
        if output_path is None:
            return ledger
        write_json(output_path, ledger)
        return {
            "id": str(run_id),
            "path": str(output_path),
            "page": ledger["page"],
            "total": ledger["total"],
            "summary": ledger["summary"],
        }

    @hosted.command("intervene")
    @click.argument("run_id", type=click.UUID)
    @click.argument("action", type=click.Choice(["pause", "resume", "retry"]))
    @click.option("--reason", required=True, help="Reason retained in the run audit.")
    @click.option(
        "--expect-status",
        required=True,
        type=click.Choice(["running", "paused", "failed"]),
    )
    @click.option(
        "--item",
        "items",
        multiple=True,
        type=click.UUID,
        help="Failed LLM work item to retry; repeat for more than one.",
    )
    @click.option(
        "--output",
        "output_path",
        required=True,
        type=click.Path(path_type=Path),
        help="Durable request/receipt; reuse this path and arguments after an interrupted request.",
    )
    @server_option
    @guarded
    def intervene(run_id, action, reason, expect_status, items, output_path, url):
        if not reason.strip() or len(reason.strip()) > 1000:
            raise ValueError("An intervention requires a reason of 1–1000 characters")
        if (action == "retry") != bool(items) or len(set(items)) != len(items):
            raise ValueError("Only retry requires unique --item values")
        client = HostedClient(url)
        request = {
            "action": action,
            "reason": reason.strip(),
            "expected_status": expect_status,
            "item_ids": [str(item) for item in items],
        }
        return saved_intervention(
            client, run_id, request, output_path, client.intervene
        )

    @hosted.command("automation")
    @click.argument("run_id", type=click.UUID)
    @click.option(
        "--enabled/--disabled",
        default=None,
        required=True,
        help="Allow or stop new Coopr-managed jobs; already dispatched jobs are still collected.",
    )
    @click.option(
        "--max-jobs",
        required=True,
        type=click.IntRange(1, 2000),
        help="Cumulative job reservation limit for this run, not a currency spending limit.",
    )
    @click.option("--reason", required=True)
    @click.option(
        "--output", "output_path", required=True, type=click.Path(path_type=Path)
    )
    @server_option
    @guarded
    def automation(run_id, enabled, max_jobs, reason, output_path, url):
        if not reason.strip() or len(reason.strip()) > 1000:
            raise ValueError("Give a reason of 1–1000 characters")
        client = HostedClient(url)
        request = {"enabled": enabled, "max_jobs": max_jobs, "reason": reason.strip()}
        return saved_intervention(client, run_id, request, output_path, client.automate)

    @hosted.command("claim")
    @click.argument("run_id", type=click.UUID)
    @click.option(
        "--output",
        "root",
        required=True,
        type=click.Path(path_type=Path, file_okay=False),
    )
    @server_option
    @guarded
    def claim(run_id, root, url):
        """Save one frozen LLM interview as Jobs; makes no model calls."""
        client = HostedClient(url)
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        root.chmod(0o700)
        path = root / "claim.json"
        with FileLock(str(root / ".lock"), timeout=0):
            if path.exists():
                saved = read_claim(path, client)
                if saved["run_id"] != str(run_id):
                    raise ValueError("Claim directory belongs to another run")
            else:
                if any(p.name != ".lock" for p in root.iterdir()):
                    raise ValueError("Choose an empty claim directory")
                saved = {
                    "type": "hosted_experiment_claim",
                    "version": 1,
                    "server": client.url,
                    "run_id": str(run_id),
                    "claim_id": str(uuid4()),
                }
                write_json(path, saved)
            reply = client.claim(run_id, saved["claim_id"])
            write_json(path, {**saved, "reply": reply})
            job_path = root / "job.ep"
            if reply["state"] == "claimed" and not job_path.exists():
                save_edsl_object(
                    job_for(reply["execution"]), str(job_path), sync_coop=False
                )
        return {
            "state": reply["state"],
            "claim": str(path),
            "job": str(job_path) if job_path.exists() else None,
        }

    @hosted.command("heartbeat")
    @click.option(
        "--claim",
        "claim_path",
        required=True,
        type=click.Path(exists=True, path_type=Path),
    )
    @server_option
    @guarded
    def heartbeat(claim_path, url):
        client = HostedClient(url)
        saved = read_claim(claim_path, client)
        return client.heartbeat(saved["run_id"], saved["claim_id"])

    @hosted.command("submit")
    @click.option(
        "--claim",
        "claim_path",
        required=True,
        type=click.Path(exists=True, path_type=Path),
    )
    @click.option(
        "--results", "results_path", required=True, type=click.Path(exists=True)
    )
    @server_option
    @guarded
    def submit(claim_path, results_path, url):
        """Validate saved Results, archive the submission, and settle one attempt."""
        client = HostedClient(url)
        with FileLock(str(claim_path.parent / ".lock"), timeout=0):
            saved = read_claim(claim_path, client)
            execution = saved["reply"]["execution"]
            if not execution or execution["id"] != saved["claim_id"]:
                raise ValueError("Claim does not contain an assigned interview")
            results = load_results_object(results_path, sync_coop=False)
            payload = settlement_for(execution, results)
            payload_path = claim_path.parent / "submission.json"
            if (
                payload_path.exists()
                and json.loads(payload_path.read_text()) != payload
            ):
                raise ValueError("This claim already has a different saved submission")
            write_json(payload_path, payload)
            receipt = client.settle(saved["run_id"], saved["claim_id"], payload)
            write_json(claim_path.parent / "receipt.json", receipt)
        return receipt

    @hosted.command("fail")
    @click.option(
        "--claim",
        "claim_path",
        required=True,
        type=click.Path(exists=True, path_type=Path),
    )
    @click.option(
        "--kind",
        required=True,
        type=click.Choice(
            [
                "provider_timeout",
                "provider_unavailable",
                "rate_limited",
                "invalid_answer",
                "provider_auth",
                "invalid_model",
                "insufficient_balance",
                "executor_error",
            ]
        ),
    )
    @server_option
    @guarded
    def fail(claim_path, kind, url):
        """Record an executor failure; the host enforces its bounded retry policy."""
        client = HostedClient(url)
        with FileLock(str(claim_path.parent / ".lock"), timeout=0):
            saved = read_claim(claim_path, client)
            payload = {
                "outcome": "failed",
                "answers": None,
                "error_kind": kind,
                "evidence": {"source": "owner_worker", "calls": []},
            }
            receipt = client.settle(saved["run_id"], saved["claim_id"], payload)
            write_json(claim_path.parent / "receipt.json", receipt)
        return receipt

    @hosted.command("work")
    @click.argument("run_id", type=click.UUID)
    @click.option(
        "--output",
        "root",
        required=True,
        type=click.Path(path_type=Path, file_okay=False),
    )
    @click.option(
        "--execute",
        is_flag=True,
        help="Authorize remote EDSL jobs for the run's LLM seats.",
    )
    @click.option(
        "--max-items", default=2000, type=click.IntRange(1, 2000), show_default=True
    )
    @click.option(
        "--timeout", default=3600, type=click.IntRange(1, 86400), show_default=True
    )
    @click.option(
        "--poll-interval", default=5, type=click.IntRange(1, 30), show_default=True
    )
    @server_option
    @guarded
    def work(run_id, root, execute, max_items, timeout, poll_interval, url):
        """Run LLM seats with durable remote job receipts, heartbeat and recovery."""
        if not execute:
            error(
                "USAGE_ERROR",
                "Use --execute to run remote model jobs; use claim to inspect work without inference.",
                exit_code=EXIT_USAGE,
            )
        from edsl.workflows.hosted_worker import HostedWorker, RemoteJobs

        return HostedWorker(HostedClient(url), RemoteJobs()).run(
            run_id,
            root,
            max_items=max_items,
            timeout=timeout,
            poll_interval=poll_interval,
        )

    @hosted.command("attach-job")
    @click.option(
        "--claim",
        "claim_path",
        required=True,
        type=click.Path(exists=True, path_type=Path),
    )
    @click.option("--job", "job_uuid", required=True, type=click.UUID)
    @server_option
    @guarded
    def attach_job(claim_path, job_uuid, url):
        """Reconcile a lost submission reply by verifying a remote job's identity."""
        from edsl import Jobs
        from edsl.workflows.hosted_worker import RemoteJobs

        client, provider = HostedClient(url), RemoteJobs()
        with FileLock(str(claim_path.parent / ".lock"), timeout=0):
            saved = read_claim(claim_path, client)
            marker = json.loads(
                (claim_path.parent / "provider-submission.json").read_text()
            )
            if (
                marker["inference_server"] != provider.url
                or marker["claim_id"] != saved["claim_id"]
            ):
                raise ValueError(
                    "Submission marker belongs to another claim or inference environment"
                )
            job = Jobs.git.load(claim_path.parent / "job.ep", sync_coop=False)
            provider.verify(str(job_uuid), job, saved["claim_id"])
            destination = claim_path.parent / "remote-job.json"
            receipt = {"job_uuid": str(job_uuid), "inference_server": provider.url}
            if destination.exists() and json.loads(destination.read_text()) != receipt:
                raise ValueError("A different remote job is already attached")
            write_json(destination, receipt)
        return {
            "claim": str(claim_path),
            "job_uuid": str(job_uuid),
            "path": str(destination),
        }
