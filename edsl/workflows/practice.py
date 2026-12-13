"""Declarative guided-practice presentation over the ordinary workflow runtime."""

from importlib.resources import files
import json
from urllib.parse import urlsplit


def validate_practice(experiment):
    config = experiment.metadata.get("guided_practice")
    if config is None:
        return
    keys = {
        "version",
        "title",
        "subtitle",
        "lessons",
        "metrics",
        "tables",
        "activity",
        "help",
        "completion_title",
        "completion_text",
        "return_url",
    }
    if (
        not isinstance(config, dict)
        or set(config) != keys
        or type(config["version"]) is not int
        or config["version"] != 1
    ):
        raise ValueError("Invalid guided_practice version 1 configuration")
    for key in ["title", "subtitle", "completion_title", "completion_text"]:
        if not isinstance(config[key], str) or not config[key].strip():
            raise ValueError(f"guided_practice requires {key}")
    for key in ["lessons", "help"]:
        if (
            not isinstance(config[key], list)
            or not config[key]
            or any(not isinstance(x, str) or not x.strip() for x in config[key])
        ):
            raise ValueError(f"guided_practice requires a nonempty {key} list")
    for key in ["metrics", "tables"]:
        if not isinstance(config[key], list) or any(
            not isinstance(x, dict)
            or set(x) != {"label", "field"}
            or any(not isinstance(v, str) or not v.strip() for v in x.values())
            for x in config[key]
        ):
            raise ValueError(f"guided_practice {key} require label and field")
    if (
        not isinstance(config["activity"], dict)
        or set(config["activity"]) != {"label", "field"}
        or any(not isinstance(x, str) or not x for x in config["activity"].values())
    ):
        raise ValueError("guided_practice activity requires label and field")
    url = config["return_url"]
    if not isinstance(url, str) or (
        url
        and (
            urlsplit(url).scheme not in {"http", "https"}
            or not urlsplit(url).hostname
            or urlsplit(url).username
            or urlsplit(url).password
        )
    ):
        raise ValueError("guided_practice return_url must be an HTTP(S) URL")
    learners = [
        a
        for a in experiment.agents
        if experiment.execution_plan.resolve(a.traits).kind == "human"
    ]
    if len(learners) != 1:
        raise ValueError(
            "A guided practice run requires exactly one learner; use separate runs for separate learners"
        )
    numbers = []
    for step in experiment.workflow.steps:
        if not step.assignee.matches(learners[0].traits):
            continue
        card = step.metadata.get("practice_card")
        allowed = {"number", "title", "body", "submit_label", "confirmation"}
        if (
            not isinstance(card, dict)
            or set(card) != allowed
            or type(card["number"]) is not int
            or card["number"] < 1
        ):
            raise ValueError("Every learner step requires a practice_card")
        if any(not isinstance(card[k], str) for k in allowed - {"number"}):
            raise ValueError("Practice card text must be literal strings")
        if not card["title"] or not card["submit_label"]:
            raise ValueError("Practice cards require a title and submit label")
        if "live_observation" not in step.metadata:
            raise ValueError("Practice cards require an observed participant view")
        if any(
            q.question_type not in {"multiple_choice", "numerical"}
            for q in step.survey.questions
        ):
            raise ValueError(
                "Guided practice supports multiple-choice and numerical controls"
            )
        if "deadline" in step.metadata or "not_before" in step.metadata:
            raise ValueError("Guided practice is untimed")
        numbers.append(card["number"])
    if numbers != list(range(1, len(config["lessons"]) + 1)):
        raise ValueError("Practice cards must cover the ordered lesson list")


def tutorial_catalog():
    return sorted(
        p.name[:-5]
        for p in files("edsl.workflows").joinpath("tutorial_data").iterdir()
        if p.name.endswith(".json")
    )


def load_tutorial(name, *, return_url=None):
    from .experiment import WorkflowExperiment

    if name not in tutorial_catalog():
        raise ValueError(f"Unknown tutorial: {name}")
    data = json.loads(
        files("edsl.workflows").joinpath("tutorial_data", name + ".json").read_text()
    )
    if return_url is not None:
        data["metadata"]["guided_practice"]["return_url"] = return_url
    return WorkflowExperiment.from_dict(data)
