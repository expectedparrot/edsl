"""Schema inspection commands for the EDSL CLI."""

from __future__ import annotations

import inspect

import click

from edsl.cli_shared import EXIT_ERROR, EXIT_NOT_FOUND, EXIT_USAGE, error, output


def question_constructor_parameters(cls):
    """Describe explicitly named keyword parameters of the installed question type."""
    parameters = {}
    for param in inspect.signature(cls.__init__).parameters.values():
        if param.name == "self" or param.kind not in (param.POSITIONAL_OR_KEYWORD, param.KEYWORD_ONLY):
            continue
        field = {"required": param.default is param.empty}
        if param.annotation is not param.empty:
            field["annotation"] = (param.annotation if isinstance(param.annotation, str)
                                   else inspect.formatannotation(param.annotation))
        if param.default is not param.empty:
            field["default"] = param.default
        parameters[param.name] = field
    return parameters


def register(schema: click.Group) -> None:
    # ---------------------------------------------------------------------------
    # ep schema
    # ---------------------------------------------------------------------------

    def _get_schema_classes():
        """Return a map of schema names to (class, description) for all introspectable types."""
        from edsl.agents import Agent, AgentList
        from edsl.scenarios import Scenario, ScenarioList
        from edsl.collections import Collection
        from edsl.research_agent_sessions import ResearchAgentSession
        from edsl.file_trees import FileTree
        from edsl.surveys import Survey
        from edsl.language_models import Model
        from edsl.language_models.model_list import ModelList
        from edsl.jobs import Jobs
        from edsl.results import Results
        from edsl.prompts import Prompt
        from edsl.questions.register_questions_meta import RegisterQuestionsMeta

        # Force import of question types

        classes = {
            "Agent": (Agent, "A respondent with traits and optional instructions."),
            "AgentList": (AgentList, "A list of Agent objects. Pass to 'ep run --agent_list'."),
            "Persona": (Agent, "Alias for Agent, a respondent with traits and optional instructions."),
            "PersonaList": (AgentList, "Alias for AgentList. Pass a saved panel to 'ep run --personas'."),
            "Scenario": (Scenario, "Template parameters for questions using Jinja2 {{variable}} syntax."),
            "ScenarioList": (ScenarioList, "A list of Scenario objects. Pass to 'ep run --scenario_list'."),
            "ResearchAgentSession": (ResearchAgentSession, "A captured conversation, Markdown transcript, and workspace files."),
            "FileTree": (FileTree, "A directory snapshot of versioned text and opaque file assets."),
            "Collection": (Collection, "An ordered collection of typed references to Coop objects."),
            "Survey": (Survey, "A collection of questions with optional flow logic."),
            "Model": (Model, "An LLM configuration. Pass to 'ep run --model'."),
            "ModelList": (ModelList, "A list of Model objects. Pass to 'ep run --model_list'."),
            "Jobs": (Jobs, "A complete job spec (survey + agents + models + scenarios). Pass to 'ep run --jobs'."),
            "Results": (Results, "Output from a job run. Pass to 'ep results select --file'."),
            "Prompt": (Prompt, "Reusable text or Jinja template. Save as .json and share with 'ep push'."),
        }

        # Add question types
        type_map = RegisterQuestionsMeta.question_types_to_classes()
        for qtype, cls in sorted(type_map.items()):
            doc = inspect.cleandoc(cls.__doc__ or "")
            summary = " ".join(doc.partition("\n\n")[0].split())
            classes[qtype] = (cls, summary or f"Question type '{qtype}'.")

        return classes


    @schema.command("list")
    @click.option("--search", help="Match each word in the type name or description (case-insensitive).")
    def schema_list(search):
        """List all types available for schema introspection.

        \b
        Examples:
          ep schema list
          ep schema list --search prices
          ep schema show --class Survey
          ep schema show --question_type free_text
        """
        classes = _get_schema_classes()

        object_types = []
        question_types = []
        terms = (search or "").casefold().replace("_", " ").split()
        for name, (cls, desc) in classes.items():
            searchable = f"{name} {desc}".casefold().replace("_", " ")
            if not all(term in searchable for term in terms):
                continue
            entry = {"name": name, "description": desc}
            if name[0].isupper():
                object_types.append(entry)
            else:
                question_types.append(entry)

        output({"object_types": object_types, "question_types": question_types})


    @schema.command("show")
    @click.argument("name", required=False)
    @click.option("--class", "class_name", default=None, help="EDSL class to inspect (e.g. Agent, ScenarioList, Survey, Jobs).")
    @click.option("--question-type", "--question_type", default=None, help="Question type to inspect (e.g. free_text, multiple_choice).")
    def schema_show(name, class_name, question_type):
        """Show a serialized example and, for questions, the named constructor parameters.

        \b
        Examples:
          ep schema show --class Survey
          ep schema show linear_scale
          ep schema show --class Jobs
          ep schema show --question_type multiple_choice
          ep schema show --question_type free_text
        """
        if name and (class_name or question_type):
            error("USAGE_ERROR", "Use a positional name or a type flag, one at a time.", exit_code=EXIT_USAGE)
        if name:
            # schema list groups the same registry by its object/question naming convention.
            if name[0].isupper():
                class_name = name
            else:
                question_type = name
        if class_name and question_type:
            error("USAGE_ERROR", "--class and --question_type are mutually exclusive.",
                   exit_code=EXIT_USAGE)
        if not class_name and not question_type:
            error("USAGE_ERROR", "Provide NAME, --class or --question_type.",
                   suggestion="Use 'ep schema list' to see available types.",
                   exit_code=EXIT_USAGE)

        classes = _get_schema_classes()
        schema_type = class_name or question_type

        if schema_type not in classes:
            # Suggest from the right category
            if class_name:
                available = sorted(n for n in classes if n[0].isupper())
            else:
                available = sorted(n for n in classes if n[0].islower())
            error("NOT_FOUND", f"Unknown type: '{schema_type}'",
                   suggestion=f"Available: {', '.join(available)}",
                   exit_code=EXIT_NOT_FOUND)

        cls, desc = classes[schema_type]

        try:
            example = cls.example()
            serialized = example.to_dict()
        except Exception as e:
            error("RUN_ERROR", f"Failed to generate example for '{schema_type}': {e}",
                   exit_code=EXIT_ERROR)

        data = {"type": schema_type, "description": desc, "example": serialized}
        if schema_type[0].islower():
            data["constructor_parameters"] = question_constructor_parameters(cls)
        if question_type:
            related = [
                {"name": name, "description": description}
                for name, (_, description) in classes.items()
                if (name.startswith(question_type + "_") or name.endswith("_" + question_type)
                    or question_type.startswith(name + "_") or question_type.endswith("_" + name))
            ]
            if related:
                data["related_question_types"] = related
        output(data)


    @schema.command("error")
    def schema_error():
        """Documents the error envelope and all known error codes.

        \b
        Examples:
          ep schema error
          ep validate --file survey.json --type Survey
        """
        output({
            "envelope": {
                "status": "error",
                "error": {
                    "code": "string — error code",
                    "message": "string — human-readable description",
                    "suggestion": "string — what to do next (optional)",
                    "details": "array — detailed sub-errors for validation (optional)",
                },
            },
            "exit_codes": {
                "0": "Success",
                "1": "General error",
                "2": "Usage error (bad arguments, conflicting flags)",
                "3": "Resource not found",
                "4": "Authentication error",
                "5": "Validation error",
                "6": "Remote service error",
            },
            "known_error_codes": [
                "FILE_NOT_FOUND", "INVALID_JSON", "USAGE_ERROR",
                "UNKNOWN_QUESTION_TYPE", "INVALID_MODEL", "MODEL_LIST_ERROR",
                "AUTH_TIMEOUT", "AUTH_ERROR",
                "VALIDATION_ERROR", "RUN_ERROR",
                "COOP_ERROR", "BALANCE_ERROR", "AUTH_REQUIRED", "NOT_FOUND",
                "CONFIRMATION_REQUIRED", "DELETE_ERROR", "DEPENDENCY_ERROR",
                "HUMANIZE_ERROR", "JOBS_ERROR", "METADATA_ERROR", "PROFILE_ERROR",
                "RESULTS_NOT_AVAILABLE", "SEARCH_ERROR", "SETTINGS_ERROR",
                "SHARE_ERROR", "UNSUPPORTED_OBJECT",
            ],
        })
