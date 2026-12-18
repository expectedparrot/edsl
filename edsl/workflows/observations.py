"""Versioned, data-only observations alongside a stable decision form."""

from jinja2 import Environment, meta


def validate_live_observation(step):
    config = step.metadata.get("live_observation")
    if not isinstance(config, dict) or set(config) - {"tables"} != {
        "version",
        "targets",
        "title",
        "text",
        "submission_policy",
    }:
        raise ValueError(
            "live_observation requires version, targets, title, text and submission_policy"
        )
    if type(config["version"]) is not int or config["version"] != 1:
        raise ValueError("Unsupported live_observation version")
    if config["submission_policy"] != "latest_state":
        raise ValueError("live_observation submission_policy must be latest_state")
    targets = config["targets"]
    available = [read.target for read in step.reads]
    if (
        not isinstance(targets, list)
        or not targets
        or any(not isinstance(t, str) for t in targets)
        or len(targets) != len(set(targets))
        or any(available.count(t) != 1 for t in targets)
    ):
        raise ValueError(
            "live_observation targets must name distinct, unambiguous step reads"
        )
    if any(
        not isinstance(config[k], str) or not config[k].strip()
        for k in ("title", "text")
    ):
        raise ValueError("live_observation title and text must be nonempty strings")
    if "tables" in config:
        from .observation_tables import validate_tables, validate_table_reads

        validate_tables(config["tables"], targets)
        validate_table_reads(config["tables"], step.reads)
    env = Environment()
    env.filters["verbatim"] = lambda x: x
    if meta.find_undeclared_variables(env.parse(config["text"])) - {
        "shared_state",
        "participant",
    }:
        raise ValueError(
            "live_observation text may reference only shared_state and participant"
        )

    def check(value):
        if isinstance(value, dict):
            for child in value.values():
                check(child)
        elif isinstance(value, (list, tuple)):
            for child in value:
                check(child)
        elif isinstance(
            value, str
        ) and "shared_state" in meta.find_undeclared_variables(env.parse(value)):
            raise ValueError(
                "Put changing shared_state text in live_observation, not the frozen survey"
            )

    for question in step.survey.questions:
        check(question.to_dict())


def survey_with_observation(survey, observation):
    """Give model participants exactly the text offered in the browser panel."""
    from edsl import Survey

    data = survey.to_dict()
    prefix = observation["title"] + "\n" + observation["text"] + "\n\n"
    for question in data["questions"]:
        if "question_name" in question:
            question["question_text"] = prefix + question["question_text"]
    data["memory_plan"]["survey_question_texts"] = [
        q["question_text"] for q in data["questions"] if "question_name" in q
    ]
    return Survey.from_dict(data)
