"""Explicit browser labels and expandable instructions; full prompts stay intact."""


def validate_question_presentation(step):
    config = step.metadata["question_presentation"]
    names = {q.question_name for q in step.survey.questions}
    if not isinstance(config, dict) or set(config) - names:
        raise ValueError("Question presentation must name existing questions")
    for spec in config.values():
        if (
            not isinstance(spec, dict)
            or set(spec) != {"label", "details_title", "collapsed"}
            or type(spec["collapsed"]) is not bool
            or any(
                not isinstance(spec[k], str) or not spec[k].strip()
                for k in ("label", "details_title")
            )
        ):
            raise ValueError(
                "Question presentation requires label, details_title and Boolean collapsed"
            )
