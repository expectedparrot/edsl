"""Preview a saved job's text prompts without running model inference."""

from base64 import b64decode
from hashlib import sha256
from itertools import islice
from pathlib import PureWindowsPath
import re

import click

from edsl.cli_shared import (
    EXIT_VALIDATION,
    error,
    load_any_object,
    load_json_object,
    output,
)


def prompt_text_mismatches(data, expect_text, forbid_text, scope="either"):
    """Find missing required literals and disallowed literals present in scope."""
    texts = (data["user_prompt"], data["system_prompt"]) if scope == "either" else (data[f"{scope}_prompt"],)
    missing = [value for value in expect_text if not any(value in text for text in texts)]
    forbidden = [value for value in forbid_text if any(value in text for text in texts)]
    return missing, forbidden


def check_prompt_text(data, expect_text, forbid_text):
    """Apply literal checks to the user and system prompts returned by a preview."""
    missing, forbidden = prompt_text_mismatches(data, expect_text, forbid_text)
    if missing or forbidden:
        error(
            "PROMPT_TEXT_MISMATCH",
            "The rendered prompts failed the requested text checks.",
            suggestion="Inspect both prompts below. Check answer piping, memory, scenario and respondent traits.",
            details=[{**data, "missing_text": missing, "forbidden_text_found": forbidden}],
            exit_code=EXIT_VALIDATION,
        )


def _attachment_summary(file):
    """Inspect embedded bytes without reconstructing the original file on disk."""
    content = b64decode(file.base64_string)
    name = file.get("path")
    return {
        "name": file.get("display_name") or (PureWindowsPath(name).name if name else None),
        "mime_type": file.mime_type,
        "size_bytes": len(content),
        "sha256": sha256(content).hexdigest(),
    }


def assigned_interviews(jobs_path, *, iterations=None, skip_retry=False):
    """Expand the saved job once in its normal assignment and iteration order."""
    job, interviews, count = load_assignment_schedule(jobs_path, iterations=iterations, skip_retry=skip_retry)
    return job.survey, interviews, count


def load_assignment_schedule(jobs_path, *, iterations=None, skip_retry=False):
    """Load the source collections and the iterator over their realized schedule."""
    from edsl.jobs import Jobs

    job = load_any_object(jobs_path, preview=True)
    if not isinstance(job, Jobs):
        raise ValueError(f"Expected Jobs, found {type(job).__name__}.")
    return expand_assignment_schedule(job, iterations=iterations, skip_retry=skip_retry)


def expand_assignment_schedule(job, *, iterations=None, skip_retry=False):
    """Use the same interview ordering for previews, direct responses and rehearsals."""
    from edsl.jobs.async_interview_runner import AsyncInterviewRunner

    if any(getattr(q, "option_sample_size", None) for q in job.survey.questions) or (
        job.survey.question_order["blocks"] and job.survey.rule_collection.non_default_rules
    ):
        raise ValueError(
            "Assigned-interview preview and test-case cannot reproduce option sampling "
            "or routed question-order blocks. Use ep run --local with a test model "
            "and inspect the recorded Results."
        )
    job.run_config.parameters.skip_retry = skip_retry
    job.replace_missing_objects()
    if job.treatment_assignment:
        scheduled = job.treatment_assignment.planned_iterations
        if iterations is not None and iterations != scheduled:
            raise ValueError(
                f"The saved treatment schedule requires {scheduled} iterations."
            )
        job.run_config.parameters.n = scheduled
        planned_interviews = len(job.agents) * len(job.models) * scheduled
    else:
        if iterations is not None:
            job.run_config.parameters.n = iterations
        planned_interviews = len(job) * job.run_config.parameters.n
    interviews = AsyncInterviewRunner(job, job.run_config)._expand_interviews()
    return job, interviews, planned_interviews


def assigned_interview(jobs_path, interview_index, *, skip_retry=False):
    """Select one interview without executing the preceding interviews."""
    _, interviews, planned_interviews = assigned_interviews(
        jobs_path, skip_retry=skip_retry
    )
    interview = next(islice(interviews, interview_index, interview_index + 1), None)
    if interview is None:
        raise ValueError(
            f"No assigned interview at index {interview_index}. This job plans {planned_interviews} interviews."
        )
    return interview, planned_interviews


def register(group):

    @group.command("preview-prompt")
    @click.argument("jobs_path", type=click.Path(exists=True))
    @click.argument("question_name")
    @click.option(
        "--interview-index",
        default=0,
        show_default=True,
        type=click.IntRange(min=0),
        help="Zero-based interview in the job's assignment order.",
    )
    @click.option("--answers", help="Sample earlier answers as a JSON object or file.")
    @click.option(
        "--answer-file",
        multiple=True,
        type=(str, click.Path(exists=True, dir_okay=False, readable=True)),
        metavar="QUESTION FILE",
        help="Use a local file in an earlier file_upload answer. Repeat in upload order.",
    )
    @click.option(
        "--expect-text",
        multiple=True,
        help="Require this literal text in either prompt. Repeatable.",
    )
    @click.option(
        "--forbid-text",
        multiple=True,
        help="Reject this literal text in either prompt. Repeatable.",
    )
    @click.option(
        "--expect-files",
        type=click.IntRange(min=0),
        help="Require this many FileStore attachments in the rendered prompt.",
    )
    @click.option(
        "--expect-file-sha256",
        multiple=True,
        metavar="HEX",
        help="Require exactly these attachment digests, in the given order. Repeat for each file.",
    )
    @click.option(
        "--expect-comments",
        type=click.BOOL,
        help="Check the question’s include_comment setting. Inspect the rendered text for custom instructions.",
    )
    def preview_prompt(
        jobs_path,
        question_name,
        interview_index,
        answers,
        answer_file,
        expect_text,
        forbid_text,
        expect_files,
        expect_file_sha256,
        expect_comments,
    ):
        """Render one question for an assigned interview in a saved Jobs file.

        Uses the saved agent, scenario and model. This previews the question in
        isolation. Use surveys check-paths to verify that routing reaches it.
        Text checks are case-sensitive.
        """
        from edsl.jobs.fetch_invigilator import FetchInvigilator

        try:
            expected_digests = [s.lower() for s in expect_file_sha256]
            if any(not re.fullmatch(r"[0-9a-f]{64}", s) for s in expected_digests):
                raise ValueError(
                    "--expect-file-sha256 requires a 64-digit hexadecimal SHA-256 digest for each file."
                )
            interview, planned_interviews = assigned_interview(
                jobs_path, interview_index
            )
            survey = interview.survey
            prior = load_json_object(answers) if answers is not None else {}
            question = survey.get(question_name)
            earlier = survey.question_names[
                : survey.question_names.index(question_name)
            ]
            if invalid := prior.keys() - set(earlier):
                raise ValueError(
                    f"--answers must name earlier questions. Invalid names: {sorted(invalid)}."
                )
            if answer_file:
                from edsl import FileStore

                answer_names = set(prior)
                for name, path in answer_file:
                    if (
                        name not in earlier
                        or survey.get(name).question_type != "file_upload"
                    ):
                        raise ValueError(
                            f"--answer-file {name!r} must name an earlier file_upload question."
                        )
                    if name in answer_names:
                        raise ValueError(
                            f"Use either --answer-file or --answers for {name!r}."
                        )
                    prior.setdefault(name, []).append(FileStore(path))
            prompts = FetchInvigilator(interview, current_answers=prior)(
                question
            ).get_prompts()
            texts = {key: prompts[key].text for key in ("user_prompt", "system_prompt")}
            data = {
                "planned_interviews": planned_interviews,
                "interview_index": interview_index,
                "indices": interview.indices,
                "iteration": interview.iteration,
                "question_name": question_name,
                "include_comment": getattr(question, "include_comment", None),
                "attachments": [
                    _attachment_summary(f) for f in prompts.get("files_list", [])
                ],
                **texts,
            }
            if (
                expect_comments is not None
                and data["include_comment"] != expect_comments
            ):
                error(
                    "PROMPT_COMMENT_MISMATCH",
                    "The question’s include_comment setting differs from the requested value.",
                    suggestion="Set include_comment on the question and inspect both rendered prompts for instructions asking for an explanation.",
                    details=[data],
                    exit_code=EXIT_VALIDATION,
                )
            if expect_files is not None and len(data["attachments"]) != expect_files:
                error(
                    "PROMPT_ATTACHMENT_MISMATCH",
                    f"Expected {expect_files} attached files, found {len(data['attachments'])}.",
                    suggestion="Check the FileStore references in this question. For an earlier upload, supply each local fixture with --answer-file QUESTION FILE in upload order.",
                    details=[data],
                    exit_code=EXIT_VALIDATION,
                )
            if expected_digests and expected_digests != [
                a["sha256"] for a in data["attachments"]
            ]:
                error(
                    "PROMPT_ATTACHMENT_MISMATCH",
                    "The attached files differ from the expected SHA-256 digests or order.",
                    suggestion="Compare the listed attachments with the expected files for this interview. Check the scenario and question template.",
                    details=[{**data, "expected_sha256": expected_digests}],
                    exit_code=EXIT_VALIDATION,
                )
            check_prompt_text(data, expect_text, forbid_text)
            output(data)
        except Exception as exc:
            error(
                "VALIDATION_ERROR",
                str(exc),
                exit_code=EXIT_VALIDATION,
                suggestion="Check the saved job, interview index, question name, and sample earlier answers.",
            )
