"""Local, name-based edits to native Survey objects."""

import ast
import sys
from contextlib import redirect_stdout
from pathlib import Path

import click

from edsl.cli_shared import (
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    output,
    load_json_object,
    read_serialized_object,
    raw_output_written,
)


def update_question(survey, name, fields):
    return survey.update_questions({name: fields})


def replace_question(survey, name, replacement):
    # Serialized order includes instructions, so use the name, not a question index.
    data = survey.to_dict()
    for i, item in enumerate(data["questions"]):
        if item.get("question_name") == name:
            data["questions"][i] = replacement.to_dict()
            break
    else:
        raise ValueError(f"Unknown question: {name}")
    memory = data["memory_plan"]
    index = memory["survey_question_names"].index(name)
    memory["survey_question_texts"][index] = replacement.question_text
    return type(survey).from_dict(data)


def rename_option(survey, name, old, new):
    """Change one fixed choice and its explicit pin and routing references."""
    from copy import deepcopy
    from .routing_labels import _static_text, rename_rule_label
    from .option_wording import rename_option_wording

    question = survey.get(name)
    options = getattr(question, "question_options", None)
    if (question.question_type not in ("multiple_choice", "yes_no", "checkbox")
            or not isinstance(options, list) or not all(_static_text(option) for option in options)):
        raise ValueError("Choose a multiple-choice, yes/no or checkbox question with fixed text options.")
    if old not in options or new in options or not new.strip() or not _static_text(new):
        raise ValueError("Use an existing option and a different, nonblank, fixed text label that is not already an option.")

    data = deepcopy(survey.to_dict())
    item = next(q for q in data["questions"] if q.get("question_name") == name)
    item["question_options"] = [new if option == old else option for option in options]
    pins = data.get("options_to_pin", {}).get(name, [])
    pinned = old in pins
    if pinned:
        data["options_to_pin"][name] = [new if pin == old else pin for pin in pins]

    changed = []
    review = []
    for rule in data["rule_collection"]["rules"]:
        previous = rule["expression"]
        updated = rename_rule_label(previous, name, question.question_type, old, new)
        location = {"question": survey.question_names[rule["current_q"]],
                    "phase": "before" if rule["before_rule"] else "after", "priority": rule["priority"]}
        if updated != previous:
            rule["expression"] = updated
            changed.append({**location, "previous": previous, "expression": updated})
        nodes = list(ast.walk(ast.parse(updated, mode="eval")))
        references_question = name in rule.get("question_name_to_index", {}) or any(
            isinstance(node, ast.Name) and node.id == name for node in nodes
        )
        if references_question and any(isinstance(node, ast.Constant) and node.value == old for node in nodes):
            review.append({**location, "expression": updated})
    wording, pending = rename_option_wording(data["questions"], name, old, new,
                                            checkbox=question.question_type == "checkbox")
    edited_texts = {entry["item"] for entry in wording if entry["field"] == "question_text"}
    for q in data["questions"]:
        if q.get("question_name") in edited_texts:
            index = survey.question_name_to_index[q["question_name"]]
            data["memory_plan"]["survey_question_texts"][index] = q["question_text"]
    return type(survey).from_dict(data), {
        "question": name, "old": old, "new": new, "updated_pin": pinned, "updated_rules": changed,
        "rules_to_review": review,
        "updated_wording": wording, "wording_to_review": pending,
    }


def set_groups(survey, groups):
    if not isinstance(groups, dict):
        raise ValueError(
            "Groups must be an object mapping group names to [only] or [first, last]."
        )
    survey.question_groups = {}
    for name, bounds in groups.items():
        if not isinstance(bounds, list) or len(bounds) not in (1, 2):
            raise ValueError(
                f"Group {name!r} expects [only_question] or [first_question, last_question] "
                "for an inclusive range."
            )
        survey.add_question_group(bounds[0], bounds[-1], name)
    return survey


def replace_rule(
    survey, question, expression, when, priority, destination, match_expression
):
    """Change one authored rule while preserving its position in the collection."""
    from edsl.surveys.base import EndOfSurvey
    from edsl.surveys.rules.rule import Rule
    from edsl.surveys.rules.rule_collection import RuleCollection

    current = survey._get_question_index(question)
    rules = survey.rule_collection
    matches = [
        rule
        for rule in rules.non_default_rules
        if rule.current_q == current
        and (when is None or rule.before_rule == (when == "before"))
        and (priority is None or rule.priority == priority)
        and (match_expression is None or rule.expression == match_expression)
    ]
    if not matches:
        raise ValueError(
            f"No matching custom rule on {question!r}. Inspect it with ep surveys show."
        )
    if len(matches) > 1:
        choices = ", ".join(
            f"--when {'before' if r.before_rule else 'after'} --priority {r.priority}"
            for r in matches
        )
        raise ValueError(
            f"Multiple rules on {question!r}. Select a phase and priority ({choices}), or use --match-expression."
        )
    old = matches[0]
    next_q = old.next_q
    if destination is not None:
        if old.before_rule:
            raise ValueError(
                "A before-question rule skips its question. Use --next on an after-answer rule."
            )
        next_q = (
            EndOfSurvey
            if destination == "EndOfSurvey"
            else survey._get_question_index(destination)
        )
    expression = expression.strip()
    try:
        ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"Invalid rule expression: {exc.msg}") from exc

    # The native rule constructor validates references and rebuilds its parsed expression.
    with redirect_stdout(sys.stderr):
        updated = Rule(
            current,
            expression,
            next_q,
            survey.question_name_to_index,
            old.priority,
            old.before_rule,
            block_exit=old.block_exit,
        )
    if old.before_rule and current in updated.named_questions_by_index:
        raise ValueError(
            f"The answer to {question!r} is unavailable before the question is asked."
        )
    # Rebuild the collection so warmed rule lookups cannot retain the old rule.
    survey.rule_collection = RuleCollection(
        num_questions=rules.num_questions,
        rules=[updated if rule is old else rule for rule in rules],
        question_name_to_index=survey.question_name_to_index,
    )
    try:
        survey._validate_question_order(survey.question_order)
    except Exception:
        survey.rule_collection = rules
        raise
    return survey


def register(group):
    from .surveys import (
        SurveyEditCommand,
        apply_interview_options,
        interview_options,
        _load_survey,
        _save_survey_edit,
        _output_saved_survey,
    )

    local_file = click.Path(exists=True, dir_okay=False)

    def edit(path, destination, operation):
        try:
            survey = operation(_load_survey(path, preview=True))
            saved = _save_survey_edit(survey, destination or path)
            if not raw_output_written(saved):
                _output_saved_survey(survey, saved)
        except Exception as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)

    from .survey_question_model import register as register_question_model

    from .humanize_wording import check_web_wording
    from .survey_prompt_checks import check_prompts

    register_question_model(group, edit)
    group.add_command(check_prompts)
    group.add_command(check_web_wording)

    @group.command("update-questions", cls=SurveyEditCommand)
    @click.argument("survey_path", type=local_file)
    @click.option("--patches", required=True, help="JSON object or file mapping question names to field patches.")
    @click.option("--output", "-o", type=click.Path(dir_okay=False), help="Destination. Defaults to the input.")
    def update_many(survey_path, patches, output):
        """Validate and save several question updates in one revision."""
        fields = load_json_object(patches)
        edit(survey_path, output, lambda survey: survey.update_questions(fields))

    @group.command("update-question", cls=SurveyEditCommand)
    @interview_options
    @click.argument("survey_path", type=local_file)
    @click.argument("name")
    @click.option("--patch", help="JSON object or file of question fields to change.")
    @click.option("--question-text", help="Set the question wording.")
    @click.option(
        "--option",
        "options",
        multiple=True,
        help="Set the ordered string options. Repeat per option.",
    )
    @click.option(
        "--output",
        "-o",
        type=click.Path(dir_okay=False),
        help="Write a separate revision. Defaults to the input.",
    )
    def update(
        survey_path,
        name,
        patch,
        question_text,
        options,
        output,
        interview_guide_file,
        max_turns,
    ):
        """Change selected fields while keeping the rest of the question and survey.

        For a single fixed label, use rename-option to carry its pin and direct
        skip-rule comparisons over to the new label.

        Run ep schema show --question-type TYPE to find the installed settings
        accepted by that question's constructor, including optional fields.

        To keep approved wording and add a reminder to selected model prompts,
        use ep surveys add-instruction with --for-question for each target.

        To revise an AI interview guide and check the saved settings:

        \b
        ep surveys update-question survey.ep debrief --interview-guide-file guide.md --max-turns 3 --output review.ep
        ep surveys questions review.ep
        """
        fields = load_json_object(patch) if patch is not None else {}
        for key, value in (
            ("question_text", question_text),
            ("question_options", list(options) if options else None),
        ):
            if value is not None:
                if key in fields:
                    error(
                        "USAGE_ERROR",
                        f"{key} was specified twice.",
                        exit_code=EXIT_USAGE,
                    )
                fields[key] = value

        def apply(survey):
            apply_interview_options(
                fields, survey.get(name).question_type, interview_guide_file, max_turns
            )
            return update_question(survey, name, fields)

        edit(survey_path, output, apply)

    @group.command("rename-option", cls=SurveyEditCommand)
    @click.argument("survey_path", type=local_file)
    @click.argument("question")
    @click.argument("old")
    @click.argument("new")
    @click.option("--output", "-o", type=click.Path(dir_okay=False), help="Save a separate revision.")
    def rename_option_cmd(survey_path, question, old, new, output):
        """Rename one fixed text choice in its slot, its pin, and direct routing comparisons.

        Simple Jinja wording comparisons, including membership in a checkbox
        answer, follow the renamed label. Inspect updated_wording and any
        wording_to_review entries. Rehearse rendered text with check-wording.
        """
        try:
            survey, receipt = rename_option(_load_survey(survey_path, preview=True), question, old, new)
            saved = _save_survey_edit(survey, output or survey_path)
            if not raw_output_written(saved):
                warnings = []
                if receipt["rules_to_review"]:
                    warnings.append({
                        "code": "REVIEW_ROUTING_LABEL",
                        "message": "Some rules that read this answer still contain the old label.",
                        "suggestion": "Review data.option_rename.rules_to_review and rehearse the affected paths.",
                    })
                if receipt["wording_to_review"]:
                    warnings.append({
                        "code": "REVIEW_OPTION_WORDING",
                        "message": "Respondent wording needs review after the option rename.",
                        "suggestion": (
                            "Inspect the fields in data.option_rename.wording_to_review. "
                            "Check comparisons to the old label, including through local aliases. "
                            "Preserve participant-facing text. Verify both answers with ep surveys check-wording SURVEY --answers JSON --expect QUESTION TEXT."
                        ),
                    })
                _output_saved_survey(survey, saved, warnings=warnings, option_rename=receipt)
        except Exception as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)

    @group.command("replace-question", cls=SurveyEditCommand)
    @click.argument("survey_path", type=local_file)
    @click.argument("name")
    @click.option(
        "--question-json",
        required=True,
        help="New question definition as JSON or a file. Include type and its required fields. Defaults to the existing name and wording.",
    )
    @click.option(
        "--output",
        "-o",
        type=click.Path(dir_okay=False),
        help="Write a separate revision. Defaults to the input.",
    )
    def replace(survey_path, name, question_json, output):
        """Replace a question, including its type, at its existing position.

        Survey routes, groups, memory and references keep the same question name.
        Supply all question-specific settings for the new definition.

        \b
        Example:
          ep surveys replace-question intake.ep rating --question-json '{"type":"linear_scale","options":[1,2,3,4,5]}'
        """
        from .surveys import _build_question

        def apply(survey):
            spec = load_json_object(question_json)
            original = survey.get(name)
            for key in ("name", "question_name"):
                if key in spec and spec[key] != name:
                    raise ValueError(
                        "The replacement must keep the existing name. Use rename-question for a name change."
                    )
            definition = {
                "question_name": name,
                "question_text": original.question_text,
                **spec,
            }
            replacement = _build_question(definition)
            if name in survey.questions_to_randomize and not hasattr(
                replacement, "question_options"
            ):
                raise ValueError(
                    f"Remove {name!r} from the option-randomization policy before replacing it with a question without choices."
                )
            if (
                name in survey.questions_to_randomize
                and replacement.question_type == "linear_scale"
                and original.question_type != "linear_scale"
            ):
                raise ValueError(
                    f"Remove {name!r} from the option-randomization policy before replacing it with a linear scale, whose options can't be shuffled."
                )
            return replace_question(survey, name, replacement)

        edit(survey_path, output, apply)

    @group.command("compose")
    @click.argument("first", type=local_file)
    @click.argument("second", type=local_file)
    @click.option(
        "--output", "-o", "destination", required=True, type=click.Path(dir_okay=False)
    )
    def compose(first, second, destination):
        """Combine two survey modules in order, preserving routes, pages, and memory.

        Normal completion continues to the next module. Explicit stop rules end
        the entire survey. Use rename-question on copies to resolve name collisions.
        """
        from edsl.surveys.composition import compose_surveys

        target = Path(destination)
        if target.exists() and any(target.samefile(path) for path in (first, second)):
            error(
                "USAGE_ERROR",
                "Choose an output distinct from both source surveys.",
                exit_code=EXIT_USAGE,
            )
        try:
            survey = compose_surveys(
                _load_survey(first, preview=True), _load_survey(second, preview=True)
            )
            saved = _save_survey_edit(survey, destination)
            if not raw_output_written(saved):
                _output_saved_survey(survey, saved)
        except Exception as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)

    @group.command("rename-question", cls=SurveyEditCommand)
    @click.argument("survey_path", type=local_file)
    @click.argument("old_name")
    @click.argument("new_name")
    @click.option(
        "--output",
        "-o",
        type=click.Path(dir_okay=False),
        help="Write a separate revision. Defaults to the input.",
    )
    def rename(survey_path, old_name, new_name, output):
        """Rename one question, including rule and piping references.

        To swap two occupied names or rename several fields in one revision,
        use ep surveys rename-questions --help.
        """
        edit(survey_path, output, lambda s: s.with_renamed_question(old_name, new_name))

    @group.command("rename-questions", cls=SurveyEditCommand)
    @click.argument("survey_path", type=local_file)
    @click.option("--rename", "pairs", nargs=2, multiple=True, required=True, metavar="OLD NEW",
                  help="Map an original field to its final name. Repeat for each rename.")
    @click.option("--output", "-o", type=click.Path(dir_okay=False),
                  help="Write a separate revision. Defaults to the input.")
    def rename_questions(survey_path, pairs, output):
        """Rename several question fields together, including swaps and cycles.

        ep surveys rename-questions pilot.ep --rename a b --rename b a -o field.ep
        """
        names = dict(pairs)
        if len(names) != len(pairs):
            error("USAGE_ERROR", "Each original question may appear only once in --rename.", exit_code=EXIT_USAGE)
        edit(survey_path, output, lambda survey: survey.rename(names))

    @group.command("set-groups", cls=SurveyEditCommand)
    @click.argument("survey_path", type=local_file)
    @click.option(
        "--groups",
        required=True,
        help=(
            "JSON object or file keyed by Python identifiers distinct from question names (e.g. first_page). "
            "Use one question name or the endpoints of an inclusive range, "
            'e.g. {"intro":["q1"],"detail":["q2","q5"]}. Use {} to clear.'
        ),
    )
    @click.option(
        "--output",
        "-o",
        type=click.Path(dir_okay=False),
        help="Write a separate revision. Defaults to the input.",
    )
    def groups_cmd(survey_path, groups, output):
        """Replace all question group boundaries in one local edit.

        To check the screens in a grouped browser survey, run:

        \b
        ep humanize schema validate --survey survey.ep --schema web.json --expect-page q1 --expect-page q2,q3
        """
        edit(survey_path, output, lambda s: set_groups(s, load_json_object(groups)))

    @group.command("replace-rule", cls=SurveyEditCommand)
    @click.argument("survey_path", type=local_file)
    @click.option(
        "--question",
        required=True,
        help="Question where the existing rule is evaluated.",
    )
    @click.option("--expression", required=True, help="New condition for this rule.")
    @click.option(
        "--when",
        type=click.Choice(["before", "after"]),
        help="Select by evaluation phase.",
    )
    @click.option(
        "--priority",
        type=click.IntRange(min=0),
        help="Select by existing rule priority.",
    )
    @click.option(
        "--match-expression", help="Select a rule by its exact existing expression."
    )
    @click.option(
        "--next",
        "destination",
        help="New destination for an after-answer rule: a question name or EndOfSurvey.",
    )
    @click.option(
        "--output",
        "-o",
        type=click.Path(dir_okay=False),
        help="Output path. Defaults to the input.",
    )
    def replace_rule_cmd(
        survey_path,
        question,
        expression,
        when,
        priority,
        destination,
        match_expression,
        output,
    ):
        """Replace one custom routing rule in place, preserving its precedence.

        Inspect rules with ep surveys show. If a question has multiple rules,
        select the intended one by phase and priority. Omit --next to keep the
        destination. Recheck the saved file with ep surveys check-paths.
        """
        edit(
            survey_path,
            output,
            lambda s: replace_rule(
                s, question, expression, when, priority, destination, match_expression
            ),
        )

    @group.command(
        "check-paths",
        short_help="Trace sample answers or check expected question paths and web pages.",
    )
    @click.argument("survey_path", type=local_file)
    @click.option(
        "--schema",
        type=local_file,
        help="Browser settings JSON for grouped presentation.",
    )
    @click.option(
        "--paths",
        help="JSON object or file of named paths, each a list of {page, answers} steps.",
    )
    @click.option(
        "--cases",
        type=click.Path(exists=True, dir_okay=False, path_type=Path),
        help="JSON file of named cases with answers and expected_path. Use {\"any_order\": [\"a\", \"b\"]} for a shuffled block.",
    )
    @click.option(
        "--routes",
        help="Named sets of sample answers (JSON or file). Trace question names, or use --schema to trace grouped web pages.",
    )
    @click.option(
        "--page-csv",
        type=click.Path(dir_okay=False, path_type=Path),
        help="Save the respondent-visible items in display order, one row per route and page.",
    )
    def check_paths(survey_path, schema, paths, cases, routes, page_csv):
        """Check routes through a saved survey without running models or publishing.

        Use --cases for question-level assertions with optional scenario and agent
        context. A path step such as {"any_order":["a","b"]} matches one complete
        shuffled block. Write each expectation from the research brief. When two
        follow-ups are alternatives, each path should contain exactly the one
        intended for that respondent. A mismatch identifies a release blocker.

        With grouped Humanize settings,
        --routes traces the visible screens for each set of sample answers. Use
        --paths to assert an expected sequence of pages. A background-only group
        is traversed without serving a screen. Model outcomes are supplied locally.

        \b
        ep surveys check-paths survey.ep --routes applicants.json
        ep surveys check-paths survey.ep --schema web.json --routes routes.json --page-csv screens.csv
        routes.json: {"member":{"membership":"Current"},"new_visitor":{"membership":"New"}}
        ep surveys check-paths survey.ep --cases paths.json
        {"cases":[{"name":"declines","answers":{"consent":"No"},"expected_path":["consent"]}]}

        For a survey that shuffles or samples questions, a case can name
        "block_order", "question_order" or "sampled_questions". A case without
        them must hold in every permitted order, up to 24; past that, name one.
        {"cases":[{"name":"B first","block_order":{"sections":["B","A"]},"answers":{"b1":"No"},"expected_path":["intro","b1"]}]}
        """
        if cases is not None and (
            schema is not None
            or paths is not None
            or routes is not None
            or page_csv is not None
        ):
            error(
                "USAGE_ERROR",
                "Use --cases alone for question-level assertions.",
                exit_code=EXIT_USAGE,
            )
        question_trace = routes is not None and schema is None and paths is None and page_csv is None
        if cases is None and not question_trace and (schema is None or (paths is None) == (routes is None)):
            error(
                "USAGE_ERROR",
                "Use --cases or --routes for questions, or --schema with exactly one of --paths and --routes for pages.",
                exit_code=EXIT_USAGE,
            )

        try:
            survey = _load_survey(survey_path, preview=True)
            if question_trace:
                from .survey_paths import question_routes

                visited = question_routes(survey, load_json_object(routes))
                return output({"routes": [{"name": name, "visited": path} for name, path in visited.items()]})
            if cases is not None:
                from .survey_paths import check_question_paths

                return check_question_paths(survey, cases)

            from edsl.coop.coop_humanize_schema import validate_humanize_schema

            settings = read_serialized_object(Path(schema))
            validate_humanize_schema(survey, settings)
            if settings.get("survey", {}).get("presentation") != "group":
                raise ValueError(
                    "The browser settings must enable grouped presentation."
                )
            from .survey_page_paths import grouped_page_report, write_page_csv

            source = paths if paths is not None else routes
            definitions = load_json_object(source)
            traces = grouped_page_report(
                survey, definitions, expectations=paths is not None
            )
            data = {"routes": traces}
            if paths is not None:
                data["passed_paths"] = list(definitions)
            if page_csv is not None:
                write_page_csv(page_csv, traces, [survey_path, schema, source])
                data["saved"] = {
                    "path": str(page_csv),
                    "row_count": sum(len(r["pages"]) for r in traces),
                }
            output(data)
        except Exception as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
