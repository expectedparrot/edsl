"""CLI entry points for generating and accepting questionnaire findings."""

import json
from contextlib import redirect_stdout
from pathlib import Path
import sys

import click

from edsl.cli_shared import (
    EXIT_ERROR,
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    load_json_object,
    private_output,
    raw_output_written,
)


def register(group):
    from .surveys import (
        SurveyEditCommand,
        _load_survey,
        _output_saved_survey,
        _save_survey_edit,
    )

    @group.command("audit")
    @click.argument("survey_path", type=click.Path(exists=True, dir_okay=False))
    @click.option("--model", help="Generate findings in one EDSL model interview.")
    @click.option(
        "--proposals",
        help="Validate an authored JSON object or file containing findings.",
    )
    @click.option(
        "--output",
        "-o",
        "destination",
        type=click.Path(dir_okay=False, path_type=Path),
        help="Save the review (or offline reviewer brief) as JSON.",
    )
    def audit(survey_path, model, proposals, destination):
        """Prepare an offline reviewer brief, or preview findings from a model or reviewer."""
        from edsl.cli_shared import output

        if model and proposals is not None:
            error("USAGE_ERROR", "Choose --model or --proposals.", exit_code=EXIT_USAGE)
        if destination and (
            destination.resolve() == Path(survey_path).resolve()
            or destination.suffix.lower() != ".json"
        ):
            error(
                "USAGE_ERROR",
                "Choose a separate .json file for the review.",
                exit_code=EXIT_USAGE,
            )
        survey = _load_survey(survey_path, preview=True)
        try:
            if proposals is not None:
                supplied = load_json_object(proposals)
                if "source_digest" in supplied:
                    from edsl.surveys.questionnaire_review import source_digest

                    if supplied["source_digest"] != source_digest(survey):
                        raise ValueError(
                            "Proposals were prepared for a different survey revision."
                        )
                if not isinstance(supplied.get("findings"), list):
                    raise ValueError(
                        "Provide a JSON object containing a findings list."
                    )
                report = survey.review_questionnaire(proposals=supplied["findings"])
            elif model:
                from edsl import Model

                with redirect_stdout(sys.stderr):
                    report = survey.review_questionnaire(model=Model(model))
            else:
                from edsl.surveys.questionnaire_review import review_brief

                report = review_brief(survey)
            if destination:
                with private_output(destination) as temp:
                    temp.write_text(
                        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                        encoding="utf-8",
                    )
            output(report)
        except (ValueError, TypeError, KeyError) as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
        except Exception as exc:
            error("SURVEY_AUDIT_ERROR", str(exc), exit_code=EXIT_ERROR)

    @group.command("apply-review", cls=SurveyEditCommand)
    @click.argument("survey_path", type=click.Path(exists=True, dir_okay=False))
    @click.argument("review_file", type=click.Path(exists=True, dir_okay=False))
    @click.option(
        "--accept",
        multiple=True,
        help="Accept this question's edit. Repeat for a batch.",
    )
    @click.option("--accept-all", is_flag=True, help="Accept every actionable finding.")
    @click.option(
        "--output",
        "-o",
        type=click.Path(dir_okay=False),
        help="Destination. Defaults to the input.",
    )
    def apply(survey_path, review_file, accept, accept_all, output):
        """Save a reviewed selection in one revision."""
        if bool(accept) == accept_all:
            error(
                "USAGE_ERROR",
                "Supply --accept NAME or --accept-all.",
                exit_code=EXIT_USAGE,
            )
        if output and Path(output).resolve() == Path(review_file).resolve():
            error(
                "USAGE_ERROR",
                "Choose a survey destination separate from the review.",
                exit_code=EXIT_USAGE,
            )
        try:
            survey = _load_survey(survey_path, preview=True)
            review = load_json_object(review_file)
            selected = (
                [r["question"] for r in review["findings"] if r["patch"]]
                if accept_all
                else list(accept)
            )
            revised = survey.apply_review(review, selected)
            saved = _save_survey_edit(revised, output or survey_path)
            if not raw_output_written(saved):
                _output_saved_survey(revised, saved, accepted=selected)
        except Exception as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
