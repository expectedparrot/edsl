"""Incremental, data-only authoring of portable workflow experiments."""

from functools import wraps
import json
import math
from pathlib import Path
import re

import click
from filelock import FileLock
from edsl.cli_shared import error, output, EXIT_VALIDATION, read_json_file


def load_draft(path):
    data = read_json_file(str(path))
    if data.get("type") != "workflow_experiment_draft" or data.get("version") != 1:
        raise ValueError(
            "Expected an authoring draft created with ep orchestration author init"
        )
    return data


def save(data, path):
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    temporary.replace(path)


def named(rows, name):
    matches = [r for r in rows if r["name"] == name]
    if len(matches) != 1:
        raise ValueError(f"Unknown or ambiguous name: {name}")
    return matches[0]


def add(rows, record):
    if any(r["name"] == record["name"] for r in rows):
        raise ValueError(f"Name already exists: {record['name']}")
    rows.append(record)


def edit(fn):
    @wraps(fn)
    def invoke(draft, **kwargs):
        try:
            with FileLock(str(draft) + ".lock", timeout=30):
                data = load_draft(draft)
                details = fn(data, **kwargs)
                save(data, draft)
            output(
                {
                    "path": str(draft),
                    "operation": fn.__name__,
                    "runnable": False,
                    "next_command": f"ep orchestration author build {draft} --output experiment.json",
                    **(details or {}),
                }
            )
        except Exception as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)

    return click.argument("draft", type=click.Path(exists=True, path_type=Path))(invoke)


def validate_authored_answers(survey, values):
    """Validate static answers; defer unresolved response domains to rehearsal.

    Rendering a state-dependent menu requires the preceding accepted responses.
    Never infer that menu from the proposed answer. LiveWorkflow validates the
    stored literal value against the rendered question when the case is replayed.
    """
    from edsl import Survey
    from edsl._data_contracts import validate_data
    from edsl.cli_commands.survey_answers import has_dynamic_options
    from edsl.questions.question_base_gen_mixin import TemplateRenderer
    from edsl.workflows.live import validate_answers

    validate_data(values, path="case answers")
    deferred = []
    static = []
    for question in survey.questions:
        items = getattr(question, "question_items", None)
        dynamic_items = isinstance(items, (str, dict)) or (
            isinstance(items, list)
            and any(TemplateRenderer.has_jinja_syntax(item) for item in items)
        )
        if has_dynamic_options(question) or dynamic_items:
            deferred.append(question.question_name)
        else:
            static.append(question)
    if not deferred:
        return validate_answers(survey, values), deferred
    normalized = dict(values)
    if static:
        normalized.update(
            validate_answers(
                Survey(static),
                {q.question_name: values[q.question_name] for q in static},
            )
        )
    return normalized, deferred


def ancestors(data, row):
    # Parallel chains share predecessors. Visit nodes once rather than expanding
    # every path through successive fan-outs and joins (exponential in blocks).
    pending = [*row["after"], *row.get("settled_after", [])]
    result = set()
    while pending:
        source = pending.pop()
        if source == row["name"]:
            raise ValueError(f"Cyclic workflow dependency: {source}")
        if source in result:
            continue
        previous = named(data["steps"], source)
        result.add(source)
        pending.extend([*previous["after"], *previous.get("settled_after", [])])
    return result


def parse_checked_expression(data, text):
    from edsl.workflows.definition import WorkflowExpression
    from edsl.workflows.expression_syntax import parse_expression

    expression = parse_expression(text)
    for dependency in expression.dependencies:
        named(data["steps"], dependency)

    def check(expr):
        if expr.op in {"step_answer", "step_outputs", "step_submissions"}:
            source = named(data["steps"], expr.options["step_name"])
            question = expr.options.get("question_name")
            if question and question not in [
                q["question_name"] for q in source["survey"]["questions"]
            ]:
                raise ValueError(f"Unknown source question: {question}")
        if expr.op in {"map_submissions", "argmin_by"}:
            source = named(data["steps"], expr.args[0].options["step_name"])
            if expr.options["question_name"] not in [
                q["question_name"] for q in source["survey"]["questions"]
            ]:
                raise ValueError("Unknown mapped question")
        for arg in expr.args:
            if isinstance(arg, WorkflowExpression):
                check(arg)

    check(expression)
    return expression


def rehearsal_case(data, name):
    if not any(c["name"] == name for c in data["cases"]):
        add(
            data["cases"], dict(name=name, responses=[], checks=[], expected_derived={})
        )
    return named(data["cases"], name)


def participant_traits(person):
    return {
        **person.get("traits", {}),
        "role": person["name"],
        "group": person["group"],
    }


def assigned_participants(data, selector):
    from edsl.workflows.definition import ParticipantSelector

    rule = ParticipantSelector(selector)
    return [p for p in data["participants"] if rule.matches(participant_traits(p))]


def check_assigned(data, step, participant):
    row = named(data["steps"], step)
    person = named(data["participants"], participant)
    traits = participant_traits(person)
    if any(traits.get(k) != v for k, v in row["assignee"].items()):
        raise ValueError(f"{participant} is not assigned to {step}")
    return row


def derived_values(data):
    from edsl.workflows.definition import DerivedValue

    return [DerivedValue.from_dict(row) for row in data.get("derived", [])] + [
        DerivedValue.from_dict(row["derived"]) for row in data["matrices"]
    ]


def compile_draft(data):
    from edsl.sharedstate.serialization import reading_definitions

    definitions = {}
    for resource in data.get("states", []):
        if resource["name"] in definitions:
            raise ValueError(f"Duplicate state resource: {resource['name']}")
        definitions[resource["name"]] = resource["definition"]["definition"]
    with reading_definitions(definitions):
        return _compile_draft(data)


def _compile_draft(data):
    from edsl import Agent, Survey
    from edsl.sharedstate import SharedStateMap, step_from_dict
    from edsl.workflows.definition import (
        HumanStep,
        HumanWorkflow,
        ParticipantSelector,
        ParticipantHistory,
        ParticipantSubmissionView,
        DerivedValue,
        WorkflowExpression,
        AllCondition,
        StepCompletedCondition,
        condition_from_dict,
        completion_from_dict,
    )
    from edsl.workflows.execution import ExecutionPlan, ExecutorSpec
    from edsl.workflows.experiment import WorkflowExperiment
    from edsl.workflows.matrix_presentation import matrix_presentation

    agents, plan = [], ExecutionPlan()
    for p in data["participants"]:
        traits = participant_traits(p)
        agents.append(
            Agent(name=p["name"], traits=traits, instruction=p["instruction"])
        )
        plan = plan.bind(
            ParticipantSelector({"role": p["name"]}),
            ExecutorSpec(p["executor"]["kind"], p["executor"]["options"]),
        )
    if not agents or not data["steps"]:
        raise ValueError("Add participants and steps before building")
    steps = []
    for row in data["steps"]:
        from jinja2 import Environment, meta
        from edsl.workflows.visibility import template_references

        allowed = {"workflow", "participant", "shared_state"} | {
            q["question_name"] for q in row["survey"]["questions"]
        }
        for q in row["survey"]["questions"]:
            unknown = (
                meta.find_undeclared_variables(Environment().parse(q["question_text"]))
                - allowed
            )
            if unknown:
                raise ValueError(
                    f"Unbound question placeholders in {row['name']}: {sorted(unknown)}"
                )
        prior = ancestors(data, row)
        for ref in template_references(row["survey"]):
            if len(ref) >= 3 and ref[0] == "workflow":
                if (
                    ref[1] in {"answers", "outputs", "submissions"}
                    and ref[2] not in prior
                ):
                    raise ValueError(
                        f"Question references a step outside its dependencies: {ref[2]}"
                    )
                if ref[1] == "derived":
                    matches = [d for d in derived_values(data) if d.name == ref[2]]
                    if len(matches) != 1:
                        raise ValueError(f"Unknown derived value: {ref[2]}")
                    if not matches[0].dependencies.issubset(prior):
                        raise ValueError(
                            "Derived outcome is not yet available to this step"
                        )
        condition = (
            condition_from_dict(row["condition"]) if row.get("condition") else None
        )
        if condition is not None and row["after"]:
            # Native conditions may intentionally join skipped branches. The CLI
            # distinguishes that with --after-settled; --after still requires
            # success before evaluating an expression that may read its answers.
            condition = AllCondition(
                tuple(StepCompletedCondition(source) for source in row["after"])
                + (condition,)
            )
        steps.append(
            HumanStep(
                name=row["name"],
                survey=Survey.from_dict(row["survey"]),
                assignee=ParticipantSelector(row["assignee"]),
                after=tuple(row["after"]),
                reads=tuple(step_from_dict(op) for op in row.get("reads", [])),
                writes=tuple(step_from_dict(op) for op in row.get("writes", [])),
                settled_after=tuple(row.get("settled_after", [])),
                enabled_when=condition,
                completion=completion_from_dict(row.get("completion")),
                answer_bounds={
                    q: tuple(WorkflowExpression.from_dict(e) for e in pair)
                    for q, pair in row.get("bounds", {}).items()
                },
                output_visibility=(
                    ()
                    if row.get("private")
                    else (ParticipantSelector({"group": row["visible_group"]}),)
                ),
                metadata=row["metadata"],
                participant_history=tuple(
                    ParticipantHistory.from_dict(h) for h in row["history"]
                ),
                participant_submission_views=tuple(
                    ParticipantSubmissionView.from_dict(v) for v in row.get("views", [])
                ),
            )
        )
    derived = derived_values(data)
    metadata = {}
    if data.get("seed") is not None:
        metadata["seed"] = data["seed"]
    if data["matrices"]:
        metadata["matrix_experience"] = {
            "introduction": data["guide"],
            "rounds": [m["round"] for m in data["matrices"]],
        }
    exp = WorkflowExperiment(
        HumanWorkflow(data["name"], steps, derived_values=derived),
        [SharedStateMap.from_dict(s["definition"]) for s in data.get("states", [])],
        agents,
        plan,
        metadata=metadata,
    )
    if any(
        expression.op == "payoff_matrix"
        for value in derived
        for expression in value.fields.values()
    ):
        matrix_presentation(exp)  # Validate presentation, sources and visibility too.
    return exp


def register_author_commands(parent):
    @parent.group("author")
    def author():
        """Build experiments incrementally; compile validated drafts before running."""

    from .orchestration_author_state import register_state_commands

    register_state_commands(author)
    from .orchestration_author_contracts import register_contract_commands

    register_contract_commands(author)
    from .orchestration_author_batch import register_batch_command

    register_batch_command(author)
    from .orchestration_author_history import register_history_checks

    register_history_checks(author)
    from .orchestration_author_timing import register_timing_commands

    register_timing_commands(author)
    from .orchestration_author_observe import register_observation_commands

    register_observation_commands(author)

    @author.command("init")
    @click.option("--name", required=True)
    @click.option("--seed", help="Private reproducibility seed for workflow draws.")
    @click.option("--output", "path", required=True, type=click.Path(path_type=Path))
    def init(name, seed, path):
        try:
            if seed is not None and not seed.strip():
                raise ValueError("Seed must be non-empty")
            with FileLock(str(path) + ".lock", timeout=30):
                if path.exists():
                    raise ValueError("Choose a new draft path")
                save(
                    dict(
                        type="workflow_experiment_draft",
                        version=1,
                        name=name,
                        seed=seed,
                        participants=[],
                        steps=[],
                        matrices=[],
                        derived=[],
                        guide=[],
                        cases=[],
                    ),
                    path,
                )
            output({"path": str(path), "runnable": False})
        except Exception as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)

    @author.command("participant")
    @click.option("--name", required=True)
    @click.option("--group", default="group-1", show_default=True)
    @click.option("--instruction", required=True)
    @click.option("--model")
    @click.option("--service")
    @click.option(
        "--scripted-answer",
        multiple=True,
        help="QUESTION=JSON literal answer; repeat for each question. No model calls.",
    )
    @click.option(
        "--trait",
        multiple=True,
        help="NAME=JSON custom trait. Reserved role equals --name; group uses --group. Use a custom trait for a shared economic role.",
    )
    @edit
    def participant(
        data, name, group, instruction, model, service, scripted_answer, trait
    ):
        if not name.strip() or not group.strip() or bool(model) != bool(service):
            raise ValueError(
                "Use nonempty names/groups; supply both model and service for AI"
            )
        if scripted_answer and model:
            raise ValueError("Scripted answers cannot be combined with model/service")
        answers = {}
        for binding in scripted_answer:
            key, separator, value = binding.partition("=")
            if not separator or not key or key in answers:
                raise ValueError(
                    "Scripted answers require unique QUESTION=JSON bindings"
                )
            answers[key] = json.loads(value)
        if scripted_answer:
            from edsl._data_contracts import validate_data

            validate_data(answers, path="scripted answers")
        traits = {}
        for binding in trait:
            key, separator, value = binding.partition("=")
            if not separator or not key or key in {*traits, "role", "group"}:
                raise ValueError(
                    "Traits require unique NAME=JSON; role and group are reserved"
                )
            traits[key] = json.loads(value)
        add(
            data["participants"],
            dict(
                name=name,
                group=group,
                instruction=instruction,
                traits=traits,
                executor={
                    "kind": "scripted"
                    if scripted_answer
                    else "llm"
                    if model
                    else "human",
                    "options": {"answers": answers}
                    if scripted_answer
                    else {"model": model, "service": service}
                    if model
                    else {},
                },
            ),
        )

    @author.command("step")
    @click.option("--name", required=True)
    @click.option("--survey", required=True, type=click.Path(exists=True))
    @click.option("--participant")
    @click.option("--group")
    @click.option(
        "--where",
        multiple=True,
        help="TRAIT=JSON equality filter within --group; repeat to require all traits. Null is not supported.",
    )
    @click.option("--after", multiple=True)
    @click.option(
        "--after-settled",
        multiple=True,
        help="Wait for completion or skipping of this step.",
    )
    @click.option(
        "--when",
        help="Condition expressed using answer/answers, comparisons and numeric summaries.",
    )
    @click.option(
        "--bound",
        multiple=True,
        type=(str, str, str),
        help="QUESTION MIN_EXPRESSION MAX_EXPRESSION; bounds are evaluated from earlier answers.",
    )
    @click.option("--optional-text", multiple=True)
    @click.option(
        "--history",
        multiple=True,
        help="Earlier own step:question; repeat for more fields.",
    )
    @click.option("--title")
    @click.option(
        "--private",
        is_flag=True,
        help="Keep submitted answers private; explicitly projected own payoffs remain available.",
    )
    @click.option(
        "--view",
        multiple=True,
        help="NAME=SOURCE_STEP exposes a participant-relative view of completed, visible submissions.",
    )
    @edit
    def step(
        data,
        name,
        survey,
        participant,
        group,
        where,
        after,
        optional_text,
        history,
        title,
        private,
        view,
        after_settled,
        when,
        bound,
    ):
        from .surveys import _load_survey

        if bool(participant) == bool(group):
            raise ValueError("Choose exactly one of --participant or --group")
        if where and participant:
            raise ValueError("Use --where with --group, not --participant")
        if participant:
            person = named(data["participants"], participant)
            group = person["group"]
            assignee = {"role": participant, "group": group}
        else:
            if not any(p["group"] == group for p in data["participants"]):
                raise ValueError("Unknown group")
            assignee = {"group": group}
            for binding in where:
                key, separator, raw = binding.partition("=")
                if not separator or not key or key in {*assignee, "role"}:
                    raise ValueError(
                        "Use unique custom TRAIT=JSON filters; role/group are reserved"
                    )
                value = json.loads(raw)
                if value is None:
                    raise ValueError(
                        "Null filters are ambiguous with missing traits; use an explicit value"
                    )
                assignee[key] = value
            if not assigned_participants(data, assignee):
                raise ValueError("No participants match the group and trait filters")
        for source in (*after, *after_settled):
            named(data["steps"], source)
        if set(after) & set(after_settled):
            raise ValueError("A dependency cannot be both completed and settled")
        obj = _load_survey(survey)
        from edsl.workflows.definition import ExpressionCondition

        condition = (
            ExpressionCondition(parse_checked_expression(data, when)).to_dict()
            if when
            else None
        )
        bounds = {}
        for question, low, high in bound:
            if question not in obj.question_names or question in bounds:
                raise ValueError("Bounds require a unique, known question")
            if (
                next(
                    q for q in obj.questions if q.question_name == question
                ).question_type
                != "numerical"
            ):
                raise ValueError("Bounds require a numerical question")
            bounds[question] = [
                parse_checked_expression(data, text).to_dict() for text in (low, high)
            ]
        for question in optional_text:
            if not any(
                q.question_name == question and q.question_type == "free_text"
                for q in obj.questions
            ):
                raise ValueError("Optional fields must name free-text questions")
        memories = {}
        for item in history:
            source, question = item.split(":", 1)
            earlier = named(data["steps"], source)
            if question not in [
                q["question_name"] for q in earlier["survey"]["questions"]
            ]:
                raise ValueError("Unknown history question")
            memories.setdefault(source, []).append(question)
        metadata = {"optional_text_questions": list(optional_text)}
        if title:
            metadata["matrix_title"] = title
        views = []
        for binding in view:
            key, separator, source = binding.partition("=")
            if not separator or not key or source not in (*after, *after_settled):
                raise ValueError("Use --view NAME=SOURCE with a direct dependency")
            add(views, {"name": key, "source_step": source})
        add(
            data["steps"],
            dict(
                name=name,
                survey=obj.to_dict(),
                assignee=assignee,
                visible_group=group,
                after=list(after),
                settled_after=list(after_settled),
                condition=condition,
                bounds=bounds,
                metadata=metadata,
                history=[
                    {"source_step": s, "questions": qs} for s, qs in memories.items()
                ],
                private=private,
                views=views,
            ),
        )

    @author.command("derive")
    @click.option("--name", required=True)
    @click.option(
        "--field",
        multiple=True,
        required=True,
        help='FIELD=EXPRESSION, e.g. retained=10-answer("allocate","transfer").',
    )
    @edit
    def derive(data, name, field):
        from edsl.workflows.definition import DerivedValue

        if any(d.name == name for d in derived_values(data)):
            raise ValueError(f"Name already exists: {name}")
        fields = {}

        for item in field:
            key, separator, formula = item.partition("=")
            if not separator or not key or key in fields:
                raise ValueError("Supply unique FIELD=EXPRESSION assignments")
            expression = parse_checked_expression(data, formula)
            fields[key] = expression
        data.setdefault("derived", []).append(DerivedValue(name, fields).to_dict())

    @author.command("bind-answer")
    @click.option("--step", required=True)
    @click.option("--question", required=True)
    @click.option(
        "--placeholder",
        required=True,
        help="Bare name used as {{ name }} in the question.",
    )
    @click.option("--source", required=True)
    @click.option("--source-question", required=True)
    @click.option("--empty-text")
    @edit
    def bind_answer(
        data, step, question, placeholder, source, source_question, empty_text
    ):
        from edsl import Survey

        target = named(data["steps"], step)
        earlier = named(data["steps"], source)
        if source not in ancestors(data, target):
            raise ValueError("Answer binding must reference a declared dependency")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", placeholder):
            raise ValueError("Use a simple placeholder name")
        if source_question not in [
            q["question_name"] for q in earlier["survey"]["questions"]
        ]:
            raise ValueError("Unknown source question")
        obj = Survey.from_dict(target["survey"])
        q = next((q for q in obj.questions if q.question_name == question), None)
        pattern = r"\{\{\s*" + re.escape(placeholder) + r"\s*\}\}"
        if q is None or not re.search(pattern, q.question_text):
            raise ValueError(f"Question must contain {{{{ {placeholder} }}}}")
        expr = f"workflow.answers[{source!r}][{source_question!r}]"
        if empty_text is not None:
            expr += f" or {empty_text!r}"
        q.question_text = re.sub(
            pattern, lambda _: "{{ " + expr + " }}", q.question_text
        )
        target["survey"] = obj.to_dict()

    @author.command("matrix-round")
    @click.option("--name", required=True, help="Derived outcome name.")
    @click.option("--commit", required=True)
    @click.option("--reply", required=True)
    @click.option("--feedback", required=True)
    @click.option("--action", default="action")
    @click.option("--message", default="message")
    @click.option("--label", required=True)
    @click.option(
        "--cell",
        type=(str, str, float, float),
        multiple=True,
        required=True,
        help="First action, second action, first payoff, second payoff; repeat for all four cells.",
    )
    @edit
    def matrix_round(data, name, commit, reply, feedback, action, message, label, cell):
        from edsl.workflows.definition import WorkflowExpression as E, DerivedValue

        if any(d.name == name for d in derived_values(data)):
            raise ValueError(f"Name already exists: {name}")

        first, second, result = [
            named(data["steps"], s) for s in (commit, reply, feedback)
        ]
        if commit not in second["after"] or not {commit, reply}.issubset(
            result["after"]
        ):
            raise ValueError("Declare commit → reply → feedback dependencies first")
        first_role, second_role = first["assignee"].get("role"), second["assignee"].get(
            "role"
        )
        if not first_role or not second_role or first_role >= second_role:
            raise ValueError(
                "Matrix player names must sort in commit, reply order (e.g. Player1, Player2)"
            )
        q = next(
            (q for q in first["survey"]["questions"] if q["question_name"] == action),
            {},
        )
        choices = q.get("question_options", [])
        if len(choices) != 2 or not all(isinstance(v, str) for v in choices):
            raise ValueError("Matrix rounds require two string actions")
        codes = dict(zip(choices, "AB"))
        matrix, explanations = {}, {}
        for a, b, x, y in cell:
            if (
                a not in codes
                or b not in codes
                or not all(math.isfinite(v) for v in (x, y))
            ):
                raise ValueError("Cells require declared actions and finite payoffs")
            key = codes[a] + codes[b]
            if key in matrix:
                raise ValueError("Duplicate matrix cell")
            matrix[key] = [x, y]
            explanations[key] = {
                "title": f"{a} / {b}",
                "text": f"Player 1 chose {a} and earns {x:g} points. Player 2 chose {b} and earns {y:g} points.",
            }
        if set(matrix) != {"AA", "AB", "BA", "BB"}:
            raise ValueError("Supply all four matrix cells")
        expr = E(
            "payoff_matrix",
            (
                E(
                    "add",
                    (
                        E("step_submissions", options={"step_name": commit}),
                        E("step_submissions", options={"step_name": reply}),
                    ),
                ),
            ),
            {"question_name": action, "action_codes": codes, "matrix": matrix},
        )
        add(
            data["matrices"],
            dict(
                name=name,
                derived=DerivedValue(name, {"payoffs": expr}).to_dict(),
                round={
                    "commit": commit,
                    "reply": reply,
                    "feedback": feedback,
                    "message": message,
                },
            ),
        )
        result["metadata"]["matrix_feedback"] = {
            "decision_step": reply,
            "question": "acknowledge",
            "title": label,
            "explanations": explanations,
        }

    @author.command("matrix")
    @click.option("--name", required=True, help="Derived payoff outcome name.")
    @click.option(
        "--decision",
        required=True,
        help="One simultaneous decision step assigned to exactly two players.",
    )
    @click.option("--feedback", required=True)
    @click.option("--action", default="action")
    @click.option("--cell", type=(str, str, float, float), multiple=True, required=True)
    @click.option(
        "--reveal-outcome",
        is_flag=True,
        help="Explicitly reveal both actions and payoffs in browser feedback.",
    )
    @edit
    def matrix(data, name, decision, feedback, action, cell, reveal_outcome):
        from edsl.workflows.definition import WorkflowExpression as E, DerivedValue

        if any(d.name == name for d in derived_values(data)):
            raise ValueError(f"Name already exists: {name}")
        source, result = named(data["steps"], decision), named(data["steps"], feedback)
        if decision not in result["after"]:
            raise ValueError("Feedback must depend on the simultaneous decision step")
        players = sorted(
            p["name"] for p in assigned_participants(data, source["assignee"])
        )
        if len(players) != 2:
            raise ValueError(
                "A matrix decision must be assigned to exactly two players"
            )
        question = next(
            (q for q in source["survey"]["questions"] if q["question_name"] == action),
            {},
        )
        choices = question.get("question_options", [])
        if (
            question.get("question_type") != "multiple_choice"
            or len(choices) != 2
            or not all(isinstance(c, str) for c in choices)
        ):
            raise ValueError("A matrix requires two string actions")
        codes = dict(zip(choices, "AB"))
        cells, explanations = {}, {}
        for first, second, x, y in cell:
            if (
                first not in codes
                or second not in codes
                or not all(math.isfinite(v) for v in (x, y))
            ):
                raise ValueError("Cells require declared actions and finite payoffs")
            key = codes[first] + codes[second]
            if key in cells:
                raise ValueError("Duplicate matrix cell")
            cells[key] = [x, y]
            explanations[key] = {
                "title": f"{first} / {second}",
                "text": f"{players[0]} chose {first} and earns {x:g} points. {players[1]} chose {second} and earns {y:g} points.",
            }
        if set(cells) != {"AA", "AB", "BA", "BB"}:
            raise ValueError("Supply all four matrix cells")
        expression = E(
            "payoff_matrix",
            (E("step_submissions", options={"step_name": decision}),),
            {"question_name": action, "action_codes": codes, "matrix": cells},
        )
        data.setdefault("derived", []).append(
            DerivedValue(name, {"payoffs": expression}).to_dict()
        )
        if reveal_outcome:
            result["metadata"]["matrix_feedback"] = {
                "decision_step": decision,
                "question": "acknowledge",
                "title": "Round result",
                "explanations": explanations,
            }

    @author.command("guide")
    @click.option("--paragraph", multiple=True, required=True)
    @edit
    def guide(data, paragraph):
        if any(not p.strip() for p in paragraph):
            raise ValueError("Guide paragraphs cannot be blank")
        data["guide"] = list(paragraph)

    @author.command("case-answer")
    @click.option("--case", required=True)
    @click.option("--step", required=True)
    @click.option("--participant", required=True)
    @click.option("--answer", multiple=True, help="question=value (literal text).")
    @click.option(
        "--answer-json",
        multiple=True,
        help="question=JSON for numbers, lists, matrices or allocations.",
    )
    @click.option(
        "--expect-derived",
        multiple=True,
        help="outcome.field=JSON expected value (exact comparison).",
    )
    @click.option("--expect-text", multiple=True)
    @click.option(
        "--expect-payoff",
        type=(str, float),
        multiple=True,
        help="Outcome name and this participant’s expected points.",
    )
    @edit
    def case_answer(
        data,
        case,
        step,
        participant,
        answer,
        answer_json,
        expect_text,
        expect_payoff,
        expect_derived,
    ):
        from edsl import Survey

        row = check_assigned(data, step, participant)
        values = {}
        for pair in answer:
            key, value = pair.split("=", 1)
            if key in values:
                raise ValueError("Duplicate answer")
            values[key] = value
        for pair in answer_json:
            key, value = pair.split("=", 1)
            if key in values:
                raise ValueError("Duplicate answer")
            values[key] = json.loads(value)
        survey = Survey.from_dict(row["survey"])
        if set(values) != set(survey.question_names):
            raise ValueError("Supply exactly the survey question names")
        from edsl.workflows.structured import structured_contract_from_dict

        values, deferred = validate_authored_answers(survey, values)
        from edsl.workflows.structured import validate_text_requirements

        validate_text_requirements(
            survey, values, row["metadata"].get("optional_text_questions", ())
        )
        for raw_contract in row["metadata"].get("response_contracts", []):
            contract = structured_contract_from_dict(raw_contract)
            if hasattr(contract, "normalize"):
                values = contract.normalize(values)
            contract.validate(values)
        c = rehearsal_case(data, case)
        if any(
            r.get("step") == step and r.get("participant") == participant
            for r in c["responses"]
        ):
            raise ValueError("Duplicate case response")
        c["responses"].append(dict(step=step, participant=participant, answers=values))
        c["checks"].append(
            dict(step=step, participant=participant, contains=list(expect_text))
        )
        for outcome, value in expect_payoff:
            if not any(
                d.name == outcome and "payoffs" in d.fields
                for d in derived_values(data)
            ):
                raise ValueError("Unknown payoff outcome")
            if not math.isfinite(value):
                raise ValueError("Expected payoff must be finite")
            c["expected_derived"].setdefault(outcome, {"payoffs": {}})["payoffs"][
                participant
            ] = value
        for expectation in expect_derived:
            key, value = expectation.split("=", 1)
            outcome, field = key.split(".", 1)
            if not any(
                d.name == outcome and field in d.fields for d in derived_values(data)
            ):
                raise ValueError(f"Unknown derived field: {key}")
            expected = c["expected_derived"].setdefault(outcome, {})
            parsed = json.loads(value)
            if field in expected and expected[field] != parsed:
                raise ValueError(f"Conflicting expectation: {key}")
            expected[field] = parsed
        return {
            "answer_validation": {
                "validated_questions": [
                    q for q in survey.question_names if q not in deferred
                ],
                "deferred_questions": deferred,
            }
        }

    @author.command("case-reject")
    @click.option("--case", required=True)
    @click.option("--step", required=True)
    @click.option("--participant", required=True)
    @click.option(
        "--answers",
        required=True,
        help="JSON object submitted as an invalid attempt before the valid case answer.",
    )
    @click.option(
        "--error-contains",
        default="",
        help="Optional expected substring of the rejection error.",
    )
    @edit
    def case_reject(data, case, step, participant, answers, error_contains):
        check_assigned(data, step, participant)
        values = json.loads(answers)
        if not isinstance(values, dict):
            raise ValueError("Invalid-attempt answers must be a JSON object")
        c = rehearsal_case(data, case)
        c.setdefault("reject", []).append(
            dict(
                step=step,
                participant=participant,
                answers=values,
                message=error_contains,
            )
        )

    @author.command("case-check")
    @click.option("--case", required=True)
    @click.option("--step", required=True)
    @click.option("--participant", required=True)
    @click.option(
        "--status",
        default="completed",
        type=click.Choice(["completed", "skipped", "superseded", "expired"]),
    )
    @click.option("--expect-text", multiple=True)
    @click.option("--forbid-text", multiple=True)
    @click.option(
        "--expect-answers",
        help="Exact JSON answer object, including automatic expiry answers.",
    )
    @click.option("--response-source", type=click.Choice(["submitted", "timeout"]))
    @click.option(
        "--bound",
        multiple=True,
        type=(str, str, str),
        help="QUESTION min_value|max_value JSON_VALUE as shown to the participant.",
    )
    @edit
    def case_check(
        data,
        case,
        step,
        participant,
        status,
        expect_text,
        forbid_text,
        bound,
        expect_answers,
        response_source,
    ):
        row = check_assigned(data, step, participant)
        expected = json.loads(expect_answers) if expect_answers is not None else None
        if expect_answers is not None and not isinstance(expected, dict):
            raise ValueError("Expected answers must be a JSON object")
        if (
            expect_answers is not None or response_source is not None
        ) and status != "completed":
            raise ValueError("Answer/source checks require completed status")
        bounds = {}
        for question, key, value in bound:
            if question not in [
                q["question_name"] for q in row["survey"]["questions"]
            ] or key not in {"min_value", "max_value"}:
                raise ValueError("Unknown numerical bound")
            bounds.setdefault(question, {})[key] = json.loads(value)
        rehearsal_case(data, case)["checks"].append(
            dict(
                step=step,
                participant=participant,
                status=status,
                contains=list(expect_text),
                excludes=list(forbid_text),
                bounds=bounds,
                **({"answers": expected} if expect_answers is not None else {}),
                **(
                    {"response_source": response_source}
                    if response_source is not None
                    else {}
                ),
            )
        )

    @author.command("build")
    @click.argument("draft", type=click.Path(exists=True, path_type=Path))
    @click.option("--output", "path", required=True, type=click.Path(path_type=Path))
    def build(draft, path):
        try:
            if path.exists():
                raise ValueError("Choose a new output path")
            exp = compile_draft(load_draft(draft))
            exp.save(path)
            output(
                {
                    "path": str(path),
                    "steps": len(exp.workflow.steps),
                    "participants": len(exp.agents),
                    "valid": True,
                }
            )
        except Exception as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)

    @author.command("rehearse")
    @click.argument("draft", type=click.Path(exists=True, path_type=Path))
    @click.option("--output", "path", required=True, type=click.Path(path_type=Path))
    def rehearse(draft, path):
        try:
            from edsl.workflows.templates import ExperimentTemplate, rehearse_template

            data = load_draft(draft)
            if path.exists() or not data["cases"]:
                raise ValueError("Declare cases and choose a new output directory")
            if any(
                not re.fullmatch(r"[A-Za-z0-9_-]+", c["name"]) for c in data["cases"]
            ):
                raise ValueError(
                    "Case names must contain only letters, digits, underscores or hyphens"
                )
            template = ExperimentTemplate(
                dict(
                    type="workflow_experiment_template",
                    version=1,
                    name=data["name"],
                    description="CLI-authored experiment",
                    family="Authored",
                    parameters={},
                    # Already compiled data must not be reinterpreted as template
                    # directives (notably native $state_definition references).
                    experiment={"$literal": compile_draft(data).to_dict()},
                    rehearsals=data["cases"],
                )
            )
            receipts = [
                rehearse_template(template, c["name"], path / c["name"])
                for c in data["cases"]
            ]
            output({"rehearsals": receipts, "output_dir": str(path)})
        except Exception as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
