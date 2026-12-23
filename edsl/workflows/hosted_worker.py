"""Restartable owner worker using ordinary remote EDSL Jobs and Results.

The host owns game state. This worker owns only external-job receipts and files.
It never reissues an ambiguous remote submission automatically.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from filelock import FileLock
from requests import RequestException

from edsl.base import BaseException as EDSLError

from .hosted import HostedError, identifier, job_for, settlement_for, write_json

REMOTE_ERRORS = (EDSLError, RequestException, ValueError, TypeError, KeyError, OSError)


class RemoteJobs:
    """Use the active EDSL account's standard inference and billing paths."""

    def __init__(self):
        from edsl.coop import Coop

        self.coop = Coop(interactive=False)
        if not self.coop.has_api_key:
            raise HostedError("An owner API key is required for remote inference", 401)
        self.url = self.coop.api_url

    def submit(self, job, claim_id):
        try:
            receipt = self.coop.remote_inference_create(
                job,
                description=f"Hosted experiment claim {identifier(claim_id)}",
                visibility="private",
                initial_results_visibility="private",
                iterations=1,
                fresh=True,
                task_timeout=240,
            )
            return identifier(receipt["uuid"])
        except REMOTE_ERRORS:
            raise HostedError(
                "Remote submission was not acknowledged. Inspect 'ep jobs list' "
                "before attempting further inference; the saved claim identifies the job."
            ) from None

    def status(self, job_uuid):
        try:
            return self.coop.new_remote_inference_get(job_uuid=identifier(job_uuid))
        except REMOTE_ERRORS:
            raise HostedError(
                "Could not read the saved remote job; resume this worker directory"
            ) from None

    def results(self, results_uuid):
        try:
            return self.coop.pull(
                identifier(results_uuid), expected_object_type="results"
            )
        except REMOTE_ERRORS:
            raise HostedError(
                "Could not retrieve saved remote Results; resume this worker directory"
            ) from None

    def verify(self, job_uuid, job, claim_id):
        from edsl import Jobs
        from edsl._data_contracts import definition_fingerprint

        try:
            record = self.coop.new_remote_inference_get(
                job_uuid=identifier(job_uuid), include_json_string=True
            )
            remote_job = Jobs.from_dict(json.loads(record["job_json_string"]))
        except REMOTE_ERRORS:
            raise HostedError(
                "Could not retrieve the remote job definition for verification"
            ) from None
        if record.get(
            "description"
        ) != f"Hosted experiment claim {identifier(claim_id)}" or definition_fingerprint(
            remote_job.to_dict()
        ) != definition_fingerprint(
            job.to_dict()
        ):
            raise ValueError("Remote job does not match this claim and saved interview")


def _read(path):
    return json.loads(path.read_text())


def _save_object(obj, path):
    # A new .ep package needs a nonexistent destination, unlike a plain JSON
    # writer. Stage it in a private sibling directory before atomic replacement.
    with TemporaryDirectory(dir=path.parent) as directory:
        temporary = Path(directory) / path.name
        obj.git.save(temporary, sync_coop=False)
        temporary.chmod(0o600)
        os.replace(temporary, path)


class HostedWorker:
    def __init__(self, client, provider, *, clock=time.monotonic, sleep=time.sleep):
        self.client = client
        self.provider = provider
        self.clock = clock
        self.sleep = sleep
        self._heartbeat_at = {}

    def _turn(self, root, saved):
        """One short poll; remote inference is always a background job."""
        path = root / "claim.json"
        reply = self.client.claim(saved["run_id"], saved["claim_id"])
        write_json(path, {**saved, "reply": reply})
        submission = root / "submission.json"
        if submission.exists():
            # Includes a lost settlement ACK: never rerun the provider for that.
            receipt = self.client.settle(
                saved["run_id"], saved["claim_id"], _read(submission)
            )
            write_json(root / "receipt.json", receipt)
            return "finished", receipt
        if reply["state"] == "settled":
            receipt = reply["execution"]["receipt"]
            write_json(root / "receipt.json", receipt)
            return "finished", receipt
        marker = root / "provider-submission.json"
        job_receipt = root / "remote-job.json"
        if marker.exists() and not job_receipt.exists():
            raise HostedError(
                f"Remote submission may already exist for claim {saved['claim_id']}. "
                "Inspect 'ep jobs list' and attach the verified job receipt before resuming."
            )
        if reply["state"] != "claimed" and not job_receipt.exists():
            return reply["state"], reply
        execution = reply["execution"]
        if not execution:
            raise ValueError("Saved remote job has no corresponding host execution")
        now = self.clock()
        if reply["state"] == "claimed" and now >= self._heartbeat_at.get(
            saved["claim_id"], 0
        ):
            self.client.heartbeat(saved["run_id"], saved["claim_id"])
            self._heartbeat_at[saved["claim_id"]] = now + 30
        results_path = root / "results.ep"
        if not job_receipt.exists():
            job = job_for(execution)
            _save_object(job, root / "job.ep")
            # Persist before calling the service. An interruption in the next two
            # lines is ambiguous and must not be treated as permission to spend again.
            write_json(
                marker,
                {"claim_id": saved["claim_id"], "inference_server": self.provider.url},
            )
            job_uuid = self.provider.submit(job, saved["claim_id"])
            write_json(
                job_receipt,
                {
                    "job_uuid": identifier(job_uuid),
                    "inference_server": self.provider.url,
                },
            )
        remote = _read(job_receipt)
        if remote["inference_server"] != self.provider.url:
            raise ValueError("Remote job belongs to another inference environment")
        status = self.provider.status(remote["job_uuid"])
        kind = str(status.get("status", "")).lower()
        if kind not in {
            "completed",
            "failed",
            "partial_failed",
            "partially_failed",
            "cancelled",
            "canceled",
        }:
            return "working", {"job_uuid": remote["job_uuid"], "status": kind}
        source = (
            "scripted_test"
            if execution["request"]["executor"]["options"]["service"] == "test"
            else "owner_worker"
        )
        evidence = {
            "source": source,
            "calls": [],
            "job_uuid": remote["job_uuid"],
            "results_uuid": status.get("results_uuid"),
        }
        if kind == "completed":
            if not status.get("results_uuid"):
                # Some runner versions publish their result package asynchronously.
                return "working", {
                    "job_uuid": remote["job_uuid"],
                    "status": "publishing_results",
                }
            if not results_path.exists():
                results = self.provider.results(status["results_uuid"])
                _save_object(results, results_path)
            else:
                from edsl import Results

                results = Results.git.load(results_path, sync_coop=False)
            payload = settlement_for(execution, results)
            payload["evidence"].update(
                job_uuid=remote["job_uuid"], results_uuid=status["results_uuid"]
            )
        else:
            # Do not infer that an unclassified remote failure is safe to retry.
            payload = {
                "outcome": "failed",
                "answers": None,
                "error_kind": "executor_error",
                "evidence": evidence,
            }
        write_json(submission, payload)
        receipt = self.client.settle(saved["run_id"], saved["claim_id"], payload)
        write_json(root / "receipt.json", receipt)
        return "finished", receipt

    def run(self, run_id, root, *, max_items=2000, timeout=3600, poll_interval=5):
        run_id, root = identifier(run_id), Path(root)
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        with FileLock(str(root / ".worker.lock"), timeout=0):
            manifest = root / "worker.json"
            identity = {
                "type": "hosted_experiment_worker",
                "version": 1,
                "server": self.client.url,
                "inference_server": self.provider.url,
                "run_id": run_id,
            }
            if manifest.exists():
                state = _read(manifest)
                if any(state.get(key) != value for key, value in identity.items()):
                    raise ValueError(
                        "Worker directory belongs to another run or environment"
                    )
            else:
                if any(p.name != ".worker.lock" for p in root.iterdir()):
                    raise ValueError("Choose an empty worker directory")
                state = {**identity, "current": None, "finished": []}
                write_json(manifest, state)
            root.chmod(0o700)
            deadline = self.clock() + timeout
            processed, accepted = 0, 0
            while self.clock() < deadline and processed < max_items:
                if state["current"] is None:
                    state["current"] = str(uuid4())
                    write_json(manifest, state)
                claim_id = identifier(state["current"])
                directory = root / claim_id
                directory.mkdir(exist_ok=True, mode=0o700)
                saved = {
                    "type": "hosted_experiment_claim",
                    "version": 1,
                    "server": self.client.url,
                    "run_id": run_id,
                    "claim_id": claim_id,
                }
                with FileLock(str(directory / ".lock"), timeout=0):
                    if not (directory / "claim.json").exists():
                        write_json(directory / "claim.json", saved)
                    outcome, receipt = self._turn(directory, saved)
                if outcome in {"finished", "settled", "expired"}:
                    state["finished"].append(claim_id)
                    state["current"] = None
                    write_json(manifest, state)
                    processed += 1
                    accepted += bool(receipt.get("accepted"))
                    continue
                if outcome == "stopped":
                    state["current"] = None
                    write_json(manifest, state)
                    break
                self.sleep(min(poll_interval, max(0, deadline - self.clock())))
            status = self.client.status(run_id)
            return {
                "state": status["status"],
                "processed": processed,
                "accepted": accepted,
                "directory": str(root),
                "pending_claim": state["current"],
            }
