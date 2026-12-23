"""Mean-one raking and weight diagnostics for offline Results analysis."""

import math

from edsl._persona_aliases import stored_column_name

from .analysis_fields import fields, scalar_key
from .completion_summary import _answer_present


def weight_value(value):
    try:
        if isinstance(value, bool):
            raise ValueError
        weight = float(value)
        if not math.isfinite(weight) or weight < 0:
            raise ValueError
        return weight
    except (TypeError, ValueError, OverflowError):
        raise ValueError("Weights must be finite nonnegative numbers.") from None


def positive(value, label):
    try:
        number = weight_value(value)
        if number <= 0:
            raise ValueError
    except ValueError:
        raise ValueError(f"{label} must be positive and finite.") from None
    return number


def calibration_cells(rows, targets, *, require_support=True):
    margins = {}
    for target in targets:
        name, category = target["variable"], target["category"]
        key = scalar_key(category)
        if not name or name not in rows[0]:
            raise ValueError(
                f"Unknown margin {name!r} or empty target category. Prepare matching columns first."
            )
        groups = margins.setdefault(name, {})
        if key in groups:
            raise ValueError(f"Duplicate target for {name}={category!r}.")
        groups[key] = (positive(target["target_share"], "Target share"), [])
    cells = []
    for name, groups in margins.items():
        total = math.fsum(share for share, _ in groups.values())
        if not math.isclose(total, 1, rel_tol=0, abs_tol=1e-8):
            raise ValueError(f"Target shares for {name} sum to {total:g}, expected 1.")
        for i, row in enumerate(rows):
            category = row.get(name)
            key = scalar_key(category)
            if key not in groups:
                raise ValueError(
                    f"No target for {name}={category!r}. Explicitly handle missing or collapsed categories."
                )
            groups[key][1].append(i)
        for (_, category), (share, indices) in groups.items():
            if require_support and not indices:
                raise ValueError(
                    f"No respondents support {name}={category!r}. Reconsider the margin or pool categories."
                )
            cells.append((name, category, share / total, indices))
    return cells


def rescale(weights, indices, target, cap):
    """Scale proportionally to the requested total, redistributing excess at the bound."""
    active = indices
    while active:
        total = math.fsum(weights[i] for i in active)
        if not total:
            raise ValueError(
                "A calibration cell lost all weight. Check joint support and targets."
            )
        scaled = [target * (weights[i] / total) for i in active]
        remaining = []
        for i, value in zip(active, scaled):
            if value > cap:
                weights[i] = cap
            else:
                weights[i] = value
                remaining.append(i)
        if len(remaining) == len(active):
            break
        target -= cap * (len(active) - len(remaining))
        active = remaining


def shares(weights, cells):
    total = math.fsum(weights)
    return [
        math.fsum(weights[i] for i in indices) / total for _, _, _, indices in cells
    ]


def calibrate(start, cells, cap):
    weights = start.copy()
    size = len(weights)
    for iteration in range(1, 501):
        for _, _, share, indices in cells:
            rescale(weights, indices, size * share, cap)
        if all(
            abs(actual - cell[2]) <= 1e-8
            for actual, cell in zip(shares(weights, cells), cells)
        ):
            return weights, iteration
    return None, iteration


def diagnostics(weights, cells=()):
    size = len(weights)
    total = math.fsum(weights)
    if not total:
        raise ValueError("Weights must have a positive total.")
    effective_n = 1 / math.fsum((w / total) ** 2 for w in weights)
    result = {
        "n": size,
        "weight_sum": total,
        "min": min(weights),
        "max": max(weights),
        "zero_weights": weights.count(0),
        "max_to_mean": max(weights) / total * size,
        "effective_n": effective_n,
        "kish_design_effect": size / effective_n,
    }
    if cells:
        worst_error = max(
            abs(actual - cell[2]) for actual, cell in zip(shares(weights, cells), cells)
        )
        result["max_margin_error_pp"] = 100 * worst_error
    return result


def weight_summary(results, weight, column=None):
    weights = []
    observed = []
    for w, *values in fields(results, [weight] + ([column] if column else [])):
        w = weight_value(w)
        weights.append(w)
        if values and _answer_present(values[0]):
            value = values[0]
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError(
                    f"{column} must contain finite numeric values or blanks."
                )
            observed.append((w, value))
    report = diagnostics(weights)
    report["weight"] = weight
    if column:
        base = math.fsum(w for w, _ in observed)
        report.update(
            column=column,
            answered=len(observed),
            answered_weight=base,
            weighted_mean=(
                math.fsum((w / base) * x for w, x in observed) if base else None
            ),
            answered_effective_n=(
                diagnostics([w for w, _ in observed])["effective_n"] if base else None
            ),
        )
    return report


def fit(rows, targets, *, id_field, cap, base_weight=None, holdout=()):
    """Return the two weight vectors in input order plus a diagnostic report."""
    if not rows or not targets:
        raise ValueError("Supply respondents and at least one target margin.")
    if type(cap) not in (float, int) or not math.isfinite(cap) or cap < 1:
        raise ValueError("Supply a finite cap of at least 1.")
    if id_field in {"unbounded_weight", "bounded_weight"}:
        raise ValueError("The ID header conflicts with an output weight column.")
    ids = [str(scalar_key(row.get(id_field))[1]) for row in rows]
    if len(ids) != len(set(ids)):
        raise ValueError("Respondent IDs must be nonempty and unique.")
    if {t["variable"] for t in targets} & {t["variable"] for t in holdout}:
        raise ValueError("Holdout margins must be distinct from fitted margins.")
    cells = calibration_cells(rows, targets)
    audit_cells = calibration_cells(rows, holdout, require_support=False)
    start = [
        positive(row[base_weight], base_weight) if base_weight else 1 for row in rows
    ]
    unbounded, unbounded_sweeps = calibrate(start, cells, math.inf)
    if unbounded is None:
        raise ValueError(
            "Unbounded raking failed to converge in 500 sweeps. Check joint support and targets."
        )
    size = len(rows)
    warnings = []
    conflicts = [
        {
            "variable": name,
            "category": category,
            "target_share": share,
            "max_possible_share": len(indices) * cap / size,
        }
        for name, category, share, indices in cells
        if share * size > cap * len(indices) + 1e-10
    ]
    bounded = None
    bounded_sweeps = 0
    if not conflicts:
        bounded, bounded_sweeps = calibrate(unbounded, cells, cap)
    if bounded is None:
        bounded = unbounded.copy()
        rescale(bounded, list(range(size)), size, cap)
        method = "trim_and_redistribute"
        warnings.append(
            "The cap precludes one or more targets."
            if conflicts
            else "Bounded raking failed to converge in 500 sweeps."
        )
        warnings.append(
            "Reporting mean-one trimmed weights and their remaining margin errors."
        )
    else:
        method = "bounded_raking"
    report = {
        "respondents": size,
        "cap_multiple": cap,
        "bounded_method": method,
        "cap_conflicts": conflicts,
        "unbounded": diagnostics(unbounded, cells),
        "bounded": diagnostics(bounded, cells),
        "unbounded_sweeps": unbounded_sweeps,
        "bounded_sweeps": bounded_sweeps,
        "warnings": warnings,
        "base": diagnostics(start, cells),
    }
    for label, subset in [("margins", cells), ("holdout", audit_cells)]:
        report[label] = []
        for cell, base, before, after in zip(
            subset,
            shares(start, subset),
            shares(unbounded, subset),
            shares(bounded, subset),
        ):
            name, category, target, indices = cell
            report[label].append(
                {
                    "variable": name,
                    "category": category,
                    "count": len(indices),
                    "target_share": target,
                    "unweighted_share": len(indices) / size,
                    "base_weighted_share": base,
                    "unbounded_share": before,
                    "bounded_share": after,
                    "bounded_error_pp": 100 * (after - target),
                }
            )
    return unbounded, bounded, report


def rake(results, targets, *, id_field, cap, base_weight=None, holdout=()):
    targets, holdout = list(targets), list(holdout)
    if any(
        not isinstance(t, dict)
        or not {"variable", "category", "target_share"} <= t.keys()
        or not isinstance(t["variable"], str)
        for t in targets + holdout
    ):
        raise ValueError("Each target requires variable, category and target_share.")
    fitted = {stored_column_name(t["variable"]) for t in targets}
    if any(stored_column_name(t["variable"]) in fitted for t in holdout):
        raise ValueError("Holdout margins must be distinct from fitted margins.")
    columns = list(
        dict.fromkeys(
            [id_field]
            + ([base_weight] if base_weight else [])
            + [t["variable"] for t in targets + holdout]
        )
    )
    rows = [dict(zip(columns, row)) for row in fields(results, columns)]
    unbounded, bounded, report = fit(
        rows,
        targets,
        id_field=id_field,
        cap=cap,
        base_weight=base_weight,
        holdout=holdout,
    )
    weighted = results.with_metadata_columns(
        unbounded_weight=unbounded, bounded_weight=bounded
    )
    return weighted, report
