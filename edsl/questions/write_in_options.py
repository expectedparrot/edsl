"""Text-entry choices stored as a bare label or an exact 'label: text' answer."""


def primary_write_in(options, modes, other, use_code):
    """Check that the answer format identifies one choice after any shuffle."""
    if (
        use_code or not isinstance(modes, dict) or not modes
        or not isinstance(options, list) or not all(isinstance(opt, str) for opt in options)
        or any(
            not label or label not in options or mode not in ("optional", "required")
            or any(opt.startswith(label + ": ") for opt in options)
            for label, mode in modes.items()
        )
    ):
        raise ValueError("Write-ins require distinct, unambiguous text options and valid modes")
    # Package JSON sorts mapping keys. Preserve the same primary choice on reload.
    return other if other in modes else next(opt for opt in options if opt in modes)


def split_write_in(answer, options, modes):
    """Return the served label and optional text. Preserve punctuation and spaces."""
    if isinstance(answer, str):
        if answer in options and modes.get(answer) != "required":
            return answer, None
        for label in modes:
            prefix = label + ": "
            if answer.startswith(prefix) and label in options and answer[len(prefix):].strip():
                return label, answer[len(prefix):]
    raise ValueError("Select a listed option and supply any required write-in text")
