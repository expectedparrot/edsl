"""Map horizontal Qualtrics slider rows to Humanize range controls."""

from decimal import Decimal, InvalidOperation
import re

from .choices import simple_order

from .questions import display


def slider_settings(raw, question, items):
    if (
        raw.get("Selector") != "HSLIDER"
        or not items
        or len(items) != len(question.choices)
        or raw.get("DefaultChoices")
        or raw.get("ChoiceDisplayLogic")
        or (
            raw.get("Randomization")
            and not simple_order(raw["Randomization"], "None")
            and not (len(items) == 1 and simple_order(raw["Randomization"], "All"))
        )
    ):
        return {}
    config = raw.get("Configuration") or {}
    if config.get("NotApplicable"):
        return {}
    labels = raw.get("Labels") or {}
    if not isinstance(labels, dict):
        return {}
    try:
        captions = [labels[k]["Display"] for k in sorted(labels, key=int)]
        if any(
            not isinstance(v, str)
            or "<" in re.sub(r"<br\s*/?>", "", v, flags=re.I)
            or "${" in v
            for v in captions
        ):
            return {}
        captions = [
            "\n".join(display(line) for line in re.split(r"<br\s*/?>", v, flags=re.I))
            for v in captions
        ]
        low, high = (Decimal(str(config[k])) for k in ("CSSliderMin", "CSSliderMax"))
        decimals = int(str(config.get("NumDecimals", 0)))
        grid = int(str(config.get("GridLines", 0)))
        if not (
            low.is_finite()
            and high.is_finite()
            and high > low
            and 0 <= decimals <= 15
            and grid >= 0
        ):
            return {}
        unit = Decimal(1).scaleb(-decimals)
        step = (high - low) / grid if grid and config.get("SnapToGrid") else unit
        # The native numeric question enforces the authored precision. A coarser
        # snapped grid needs a separate increment constraint for model interviews.
        if step != unit or (high - low) % step:
            return {}
        base = dict(type="slider", min=float(low), max=float(high), step=float(step))
        if grid:
            base["grid_intervals"] = grid
        if captions:
            base["labels"] = captions
            if config.get("CenterLabels") and len(captions) > 1:
                base["center_labels"] = True
        if config.get("ShowValue") is False:
            base["show_value"] = False
        if question.validation and question.validation.force_type == "RequestResponse":
            return {}
        required = bool(question.validation and question.validation.force_response)
        result = {}
        for choice, item in zip(question.choices, items):
            fmt = base.copy()
            if config.get("CustomStart"):
                start = Decimal(str(config["SliderStartPositions"][choice.id]))
                position = low + (high - low) * start
                if not 0 <= start <= 1:
                    return {}
                fmt["initial_position"] = float(position)
            result[item.question_name] = {"format": fmt, "optional": not required}
        for item in items:
            item.max_decimal_places = decimals
        return result
    except (KeyError, TypeError, ValueError, InvalidOperation):
        return {}
