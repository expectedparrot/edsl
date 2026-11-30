"""Inspect saved option shuffles and pins before interview data is available."""


def _contains_template(value):
    if isinstance(value, str):
        return any(tag in value for tag in ("{{", "{%", "{#"))
    if isinstance(value, list):
        return any(_contains_template(item) for item in value)
    return False


def review_option_order(survey):
    questions = survey.question_names_to_questions()
    shuffle = list(dict.fromkeys(survey.questions_to_randomize))
    pins = survey.options_to_pin
    warnings = []
    deferred = []
    verified = []
    checked = 0

    if not isinstance(pins, dict):
        warnings.append(
            {
                "code": "INVALID_OPTION_PINS",
                "message": "The saved options_to_pin setting must map question names to lists of values.",
                "suggestion": "Provide a JSON object keyed by question name.",
            }
        )
        pins = {}

    for name in pins:
        if name not in shuffle and pins[name]:
            reason = (
                "is absent from the survey"
                if name not in questions
                else "has no option shuffle"
            )
            warnings.append(
                {
                    "code": "INACTIVE_OPTION_PINS",
                    "question": name,
                    "pins": pins[name],
                    "message": f"Pinned options for {name!r} have no effect because the question {reason}.",
                    "suggestion": "Remove obsolete pins or configure the intended question.",
                }
            )

    for name in shuffle:
        question = questions.get(name)
        choices = getattr(question, "question_options", None)
        pinned = pins.get(name, [])
        if not isinstance(pinned, list):
            warnings.append(
                {
                    "code": "INVALID_OPTION_PINS",
                    "question": name,
                    "message": f"The pins for {name!r} must be a list of option values.",
                    "suggestion": "Supply a JSON list of values to keep in their original slots.",
                }
            )
            continue
        if isinstance(choices, (str, dict)) or _contains_template(choices):
            deferred.append({"question": name, "pins": pinned})
            continue
        checked += 1
        warning_count = len(warnings)
        choices = choices if isinstance(choices, list) else []
        for value in pinned:
            if value not in choices:
                warnings.append(
                    {
                        "code": "UNKNOWN_PINNED_OPTION",
                        "question": name,
                        "label": value,
                        "choices": choices[:20],
                        "choice_count": len(choices),
                        "message": f"The pin {value!r} on {name!r} matches no fixed choice and will hold no option in place.",
                        "suggestion": "Compare the pin with the current choice values and use the exact value and type.",
                    }
                )
        movable = [option for option in choices if option not in pinned]
        if not movable or all(option == movable[0] for option in movable):
            warnings.append(
                {
                    "code": "INEFFECTIVE_OPTION_SHUFFLE",
                    "question": name,
                    "pins": pinned,
                    "movable_count": len(movable),
                    "message": f"The option shuffle on {name!r} cannot change the order. Fewer than two different option values can move.",
                    "suggestion": "Leave at least two different values unpinned if this list should rotate.",
                }
            )

        if len(warnings) == warning_count:
            verified.append(
                {
                    "question": name,
                    "movable_count": len(movable),
                    "pinned_slots": [
                        {"value": value, "position": position}
                        for position, value in enumerate(choices, start=1)
                        if value in pinned
                    ],
                }
            )

    scope = {
        "fixed_question_count": checked,
        "verified_fixed_shuffles": verified,
        "requires_interview_data": deferred,
    }
    return scope, warnings
