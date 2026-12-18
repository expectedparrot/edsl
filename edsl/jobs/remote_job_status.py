"""Remote job status and result recovery shared by Python and the CLI."""

import json


TERMINAL_STATUSES = {
    "completed",
    "failed",
    "partial_failed",
    "partially_failed",
    "cancelled",
    "canceled",
}


def runner_results_available(status):
    """Whether this terminal job exposes interview rows through the runner."""
    return (
        str(status.get("status")).lower()
        in {"completed", "partial_failed", "partially_failed"}
        and (status.get("latest_job_run_details") or {}).get("results_available")
        is True
    )


def recover_runner_results(coop, job_uuid):
    """Return the recovered Results and the published receipt, if available."""
    from edsl.jobs.runner_results import fetch_runner_results
    from edsl.surveys import Survey

    # The submitted questionnaire is needed even for questions skipped by every interview.
    record = coop.new_remote_inference_get(job_uuid=job_uuid, include_json_string=True)
    if record.get("results_uuid"):
        # Publication may have finished between the two requests.
        receipt = record["results_uuid"]
        return coop.pull(receipt, expected_object_type="results"), receipt
    job_data = record.get("job_json_string")
    try:
        job = json.loads(job_data) if isinstance(job_data, str) else job_data
        survey = Survey.from_dict(job["survey"])
    except (ValueError, KeyError, TypeError) as exc:
        raise ValueError(
            "Could not recover the submitted questionnaire for these runner results. "
            "Retry the job lookup when the saved job or published Results is available."
        ) from exc
    results = fetch_runner_results(coop, job_uuid, survey)
    details = (record.get("latest_job_run_details") or {}).get("interview_details") or {}
    completed = details.get("completed_interviews")
    if (
        str(record.get("status")).lower() == "completed"
        and isinstance(completed, int)
        and len(results) < completed
    ):
        raise ValueError(
            f"The runner returned {len(results)} interviews, but the job reports "
            f"{completed} completed. Retry when all results are available."
        )
    results.job_uuid = job_uuid
    return results, None
