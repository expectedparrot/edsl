"""Portable wall-clock deadlines; clocks and expiry actions belong to the host."""

import math

from edsl._data_contracts import validate_data


def release_config(step):
    """An absolute offset from an ancestor's settlement, not a client delay."""
    if "not_before" not in step.metadata:
        return None
    config = step.metadata["not_before"]
    if not isinstance(config, dict) or set(config) != {
        "version",
        "seconds",
        "anchor_step",
    }:
        raise ValueError("Invalid not_before configuration")
    seconds = config["seconds"]
    if (
        type(config["version"]) is not int
        or config["version"] != 1
        or type(seconds) not in (int, float)
        or not math.isfinite(seconds)
        or not 0 <= seconds <= 86400
        or not isinstance(config["anchor_step"], str)
        or not config["anchor_step"].strip()
    ):
        raise ValueError(
            "not_before version 1 requires an anchor_step and seconds in [0, 86400]"
        )
    return dict(config)


def deadline_config(step):
    if "deadline" not in step.metadata:
        return None
    config = step.metadata["deadline"]
    if not isinstance(config, dict) or set(config) - {
        "version",
        "seconds",
        "anchor_step",
        "on_expiry",
        "answers",
    }:
        raise ValueError("Invalid deadline configuration")
    seconds = config.get("seconds")
    if (
        type(config.get("version")) is not int
        or config.get("version") != 1
        or type(seconds) not in (int, float)
        or not math.isfinite(seconds)
        or not 0 < seconds <= 86400
    ):
        raise ValueError("Deadline version 1 requires seconds in (0, 86400]")
    anchor = config.get("anchor_step")
    if anchor is not None and (not isinstance(anchor, str) or not anchor.strip()):
        raise ValueError("Deadline anchor_step must name an ancestor step")
    action = config.get("on_expiry", "skip")
    if action not in {"skip", "answer"}:
        raise ValueError("Deadline on_expiry must be skip or answer")
    if action == "answer":
        if step.answer_bounds:
            raise ValueError(
                "Expiry answers cannot use dynamic answer bounds; use skip"
            )
        answers = config.get("answers")
        if not isinstance(answers, dict) or set(answers) != set(
            step.survey.question_names
        ):
            raise ValueError("Deadline answers must cover exactly the step's questions")
        validate_data(answers, path="deadline answers")
        from .structured import structured_contract_from_dict

        for data in step.metadata.get("response_contracts", ()):
            contract = structured_contract_from_dict(data)
            if hasattr(contract, "normalize"):
                answers = contract.normalize(answers)
            contract.validate(answers)
    elif "answers" in config:
        raise ValueError("A skip deadline cannot contain answers")
    return {**config, "on_expiry": action}
