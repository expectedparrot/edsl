"""Classical, complete-case scale diagnostics for a single response source."""

import math
from statistics import mean, variance

from .completion_summary import _answer_present


def number(value):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _names(value, field):
    if (
        not isinstance(value, list)
        or any(not isinstance(x, str) or not x.strip() for x in value)
        or len(set(value)) != len(value)
    ):
        raise ValueError(f"{field} must be an array of distinct question names.")
    return value


def _factor(correlations):
    """Fit one common factor by iterating the reduced correlation matrix."""
    try:
        import numpy as np
    except ImportError:
        return {"status": "numpy_unavailable"}
    matrix = np.array(correlations)
    eigenvalues = np.linalg.eigvalsh(matrix)[::-1]
    report = {
        "eigenvalues": eigenvalues.tolist(),
        "method": "one-factor principal axis, standardized items",
    }
    if len(matrix) < 3 or eigenvalues[-1] <= 1e-10:
        return dict(report, status="underidentified_or_singular")
    if eigenvalues[0] - eigenvalues[1] <= 1e-10:
        return dict(report, status="no_unique_leading_factor")
    communalities = np.ones(len(matrix))
    for _ in range(500):
        np.fill_diagonal(matrix, communalities)
        values, vectors = np.linalg.eigh(matrix)
        if values[-1] <= 0:
            break
        loadings = vectors[:, -1] * math.sqrt(values[-1])
        updated = loadings**2
        if np.max(np.abs(updated - communalities)) < 1e-8:
            if np.any(updated >= 1):
                return dict(report, status="improper_solution")
            if loadings.sum() < 0:
                loadings = -loadings
            common = float(loadings.sum() ** 2)
            unique = float((1 - updated).sum())
            return dict(
                report,
                status="computed",
                loadings=loadings.tolist(),
                mcdonald_omega=common / (common + unique),
            )
        communalities = updated
    return dict(report, status="did_not_converge")


def scale_diagnostics(rows, definition, available):
    """Score numeric answers. Reject invalid responses even on incomplete rows."""
    unknown = definition.keys() - {
        "items",
        "scale_id",
        "instrument_revision",
        "missing",
        "expected_dimensions",
        "reverse_scored",
        "reverse-scored",
        "range",
    }
    if unknown:
        raise ValueError(f"Unknown scale fields: {sorted(unknown)}.")
    if definition.get("missing", "require_complete") != "require_complete":
        raise ValueError("Only missing=require_complete is supported.")
    if definition.get("expected_dimensions", 1) != 1:
        raise ValueError("Score one declared dimension at a time.")
    names = _names(definition.get("items"), "items")
    if len(names) < 2 or set(names) - set(available):
        raise ValueError("Provide at least two distinct items present in this source.")
    if "reverse_scored" in definition and "reverse-scored" in definition:
        raise ValueError("Declare reverse_scored only once.")
    reverse = _names(
        definition.get("reverse_scored", definition.get("reverse-scored", [])),
        "reverse_scored",
    )
    if set(reverse) - set(names):
        raise ValueError("Each reverse_scored item must also be in items.")
    bounds = definition.get("range")
    if reverse or "range" in definition:
        if (
            not isinstance(bounds, list)
            or len(bounds) != 2
            or any(number(x) is None for x in bounds)
            or float(bounds[0]) >= float(bounds[1])
        ):
            raise ValueError(
                "Provide range as [low, high] with increasing finite endpoints for reverse scoring."
            )
        low, high = map(float, bounds)
    complete = []
    for index, row in enumerate(rows, 1):
        scored = []
        for name in names:
            raw = row.get(name)
            if not _answer_present(raw):
                continue
            x = number(raw)
            if x is None or (bounds and not low <= x <= high):
                raise ValueError(
                    f"Expected a finite in-range numeric answer for {name} in row {index}."
                )
            scored.append(low + (high - x) if name in reverse else x)
        if len(scored) == len(names):
            complete.append(scored)
    n, k = len(complete), len(names)
    result = {
        "definition": definition,
        "n": n,
        "excluded": len(rows) - n,
        "cronbach_alpha": None,
        "mcdonald_omega": None,
        "items": [],
        "inter_item_correlations": None,
        "dimensionality": {"status": "insufficient_data"},
    }
    if n < 2:
        return result
    columns = list(zip(*complete))
    totals = list(map(sum, complete))
    total_var = variance(totals)
    variances = list(map(variance, columns))
    var_sum = sum(variances)

    def alpha(count, item_variance_sum, sum_variance):
        if count > 1 and sum_variance > 0:
            return count / (count - 1) * (1 - item_variance_sum / sum_variance)

    def correlation(a, b):
        from statistics import correlation as pearson, StatisticsError

        try:
            return pearson(a, b)
        except StatisticsError:
            return None

    result["cronbach_alpha"] = alpha(k, var_sum, total_var)
    for name, col, var in zip(names, columns, variances):
        rest = [total - value for total, value in zip(totals, col)]
        result["items"].append(
            {
                "question": name,
                "mean": mean(col),
                "sd": math.sqrt(var),
                "corrected_item_total_correlation": correlation(col, rest),
                "alpha_if_deleted": alpha(k - 1, var_sum - var, variance(rest)),
            }
        )
    correlations = [[correlation(a, b) for b in columns] for a in columns]
    result["inter_item_correlations"] = correlations
    if all(variances):
        factor = _factor(correlations)
        result["mcdonald_omega"] = factor.pop("mcdonald_omega", None)
        result["dimensionality"] = factor
    else:
        result["dimensionality"] = {"status": "constant_item"}
    return result
