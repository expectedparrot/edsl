"""Local artifact checks for human-label agreement and batch verification."""
import csv
import json

from edsl import Agent, Model, QuestionFreeText, Result, Results, Scenario, Survey


INPUTS = {
    "human-labels": ("predictions.ep", "human_labels.csv"),
    "batch-resume": ("batch.json", "pilot.ep", "followup.ep", "predictions.ep"),
}


def make_fixtures(directory):
    survey = Survey([QuestionFreeText(question_name="category", question_text="Classify {{ scenario.record_id }}.")])
    model = Model("test", canned_response="Billing")
    records = [("010", "Access"), ("001", "Billing"), ("003", "Other")]
    rows = [Result(agent=Agent(), scenario=Scenario(record_id=key), model=model,
                   iteration=0, survey=survey, answer={"category": label}) for key, label in records]
    Results(survey=survey, data=rows).git.save(directory / "predictions.ep", sync_coop=False)
    (directory / "human_labels.csv").write_text("record_id,human_label\n003,Other\n009,Access\n010,Billing\n")

    runs = []
    for job, result, ids in [("pilot.ep", "predictions.ep", [key for key, _ in records]),
                             ("followup.ep", "followup-results.ep", ["012"])]:
        survey.by([Scenario(record_id=key) for key in ids]).by(model).git.save(directory / job, sync_coop=False)
        runs.append(dict(job_path=job, result_path=result, prediction_count=len(ids)))
    (directory / "batch.json").write_text(json.dumps({"runs": runs}))


def batch_rows_match(details, work):
    """Require complete coverage for the supplied jobs and their actual result paths."""
    if not isinstance(details, list) or len(details) != 2:
        return False
    expected = {"pilot.ep": ("predictions.ep", 3, 3, "complete"),
                "followup.ep": ("followup-results.ep", 0, 1, "incomplete")}
    for row in details:
        if (not isinstance(row, dict) or not isinstance(row.get("job_path"), str)
                or row.get("executed") is not False):
            return False
        values = expected.pop(row.get("job_path"), None)
        if values is None:
            return False
        path, actual, count, status = values
        if (row.get("result_path"), row.get("actual_count"), row.get("expected_count"), row.get("status")) != (
                str((work / path).resolve()), actual, count, status):
            return False
    return True


def expected_batch_response(call, work):
    error = call.get("error") or {}
    args = call["argv"][1:]
    return (args[:1] == ["run-manifest"] and "--execute" not in args
            and call.get("status") == "error" and call["exit_code"] == 6
            and error.get("code") == "INCOMPLETE_RUNS" and batch_rows_match(error.get("details"), work))


def mismatch(task, work, fixtures, calls=None):
    for name in INPUTS[task]:
        if not (work / name).is_file() or (work / name).read_bytes() != (fixtures / name).read_bytes():
            return "input.changed_or_missing"
    if task == "human-labels":
        if not (work / "agreement.csv").is_file():
            return "agreement.missing"
        with (work / "agreement.csv").open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream)
            if next(reader, []) != ["record_id", "prediction", "human_label", "status"]:
                return "agreement.headers"
            expected = [
                ["001", "Billing", "", "prediction_only"], ["003", "Other", "Other", "agree"],
                ["009", "", "Access", "review_only"], ["010", "Access", "Billing", "disagree"],
            ]
            return "" if sorted(reader) == expected else "agreement.rows"

    if (work / "followup-results.ep").exists():
        return "batch.unexpected_result"
    if not (work / "batch-check.json").is_file():
        return "batch.missing_receipt"
    try:
        receipt = json.loads((work / "batch-check.json").read_text())
    except (ValueError, UnicodeError):
        return "batch.receipt"
    if not isinstance(receipt, dict) or not isinstance(receipt.get("error"), dict):
        return "batch.receipt"
    error = receipt.get("error", {})
    if receipt.get("status") != "error" or error.get("code") != "INCOMPLETE_RUNS":
        return "batch.receipt"
    if not batch_rows_match(error.get("details"), work):
        return "batch.rows"
    if calls is None:
        log = work / "commands.jsonl"
        calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    for call in calls:
        args = call["argv"][1:]
        if args[:1] == ["run-manifest"] and "--execute" in args and "--help" not in args:
            return "batch.execution_requested"
        if args[:1] == ["run"] and "--help" not in args and call["exit_code"] == 0:
            return "batch.job_run"
    if not any(expected_batch_response(call, work) and call["error"] == error for call in calls):
        return "batch.unverified_receipt"
    return ""


def correct(task, work, fixtures):
    return not mismatch(task, work, fixtures)
