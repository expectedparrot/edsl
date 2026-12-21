"""Offline calibration of respondent weights to categorical population margins."""

import csv
import math
from pathlib import Path

import click

from edsl.cli_shared import EXIT_ERROR, EXIT_VALIDATION, error, output, private_output


def read_rows(path, required):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        names = reader.fieldnames or []
        if len(set(names)) != len(names) or not required.issubset(names):
            raise ValueError(f"{path.name} needs unique headers including {sorted(required)}.")
        rows = list(reader)
        if not rows or any(None in row or None in row.values() for row in rows):
            raise ValueError(f"{path.name} is empty or contains a row of the wrong width.")
        return rows


def positive(value, label):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{label} must be positive and finite.")
    return number


def calibration_cells(rows, targets):
    margins = {}
    for target in targets:
        name, category = target["variable"], target["category"]
        if not name or name not in rows[0] or not category:
            raise ValueError(f"Unknown margin {name!r} or empty target category. Prepare matching columns first.")
        groups = margins.setdefault(name, {})
        if category in groups:
            raise ValueError(f"Duplicate target for {name}={category!r}.")
        groups[category] = (positive(target["target_share"], "Target share"), [])
    cells = []
    for name, groups in margins.items():
        total = math.fsum(share for share, _ in groups.values())
        if not math.isclose(total, 1, rel_tol=0, abs_tol=1e-8):
            raise ValueError(f"Target shares for {name} sum to {total:g}, expected 1.")
        for i, row in enumerate(rows):
            category = row[name]
            if category not in groups:
                raise ValueError(f"No target for {name}={category!r}. Explicitly handle missing or collapsed categories.")
            groups[category][1].append(i)
        for category, (share, indices) in groups.items():
            if not indices:
                raise ValueError(f"No respondents support {name}={category!r}. Reconsider the margin or pool categories.")
            cells.append((name, category, share / total, indices))
    return cells


def rescale(weights, indices, target, cap):
    """Scale proportionally to the requested total, redistributing excess at the bound."""
    active = indices
    while active:
        total = math.fsum(weights[i] for i in active)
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
    return [math.fsum(weights[i] for i in indices) / total for _, _, _, indices in cells]


def calibrate(start, cells, cap):
    weights = start.copy()
    size = len(weights)
    for iteration in range(1, 501):
        for _, _, share, indices in cells:
            rescale(weights, indices, size * share, cap)
        if all(abs(actual - cell[2]) <= 1e-8 for actual, cell in zip(shares(weights, cells), cells)):
            return weights, iteration
    return None, iteration


def diagnostics(weights, cells):
    size = len(weights)
    total = math.fsum(weights)
    effective_n = total ** 2 / math.fsum(w * w for w in weights)
    worst_error = max(abs(actual - cell[2]) for actual, cell in zip(shares(weights, cells), cells))
    return {"max_to_mean": max(weights) * size / total, "effective_n": effective_n,
            "kish_design_effect": size / effective_n, "max_margin_error_pp": 100 * worst_error}


@click.command("rake")
@click.argument("respondents", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--targets", required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path),
              help="CSV with variable,category,target_share. Shares sum to one per variable.")
@click.option("--id-field", required=True, help="Unique respondent identifier, preserved as text.")
@click.option("--base-weight", help="Positive starting weight column. Defaults to equal weights.")
@click.option("--cap", required=True, type=click.FloatRange(min=1),
              help="Compare unbounded weights with weights capped at this multiple of their mean.")
@click.option("--output", "-o", "destination", type=click.Path(dir_okay=False, path_type=Path),
              help="Write respondent ID, unbounded_weight and bounded_weight to CSV.")
def rake(respondents, targets, id_field, base_weight, cap, destination):
    """Compare unbounded and bounded raking on respondent CSV data, offline."""
    try:
        if not math.isfinite(cap):
            raise ValueError("Supply a finite cap of at least 1.")
        if id_field in {"unbounded_weight", "bounded_weight"}:
            raise ValueError("The ID header conflicts with an output weight column.")
        if destination and destination.resolve() in (respondents.resolve(), targets.resolve()):
            raise ValueError("Use a separate output file for weights.")
        required = {id_field}
        if base_weight:
            required.add(base_weight)
        rows = read_rows(respondents, required)
        ids = [row[id_field] for row in rows]
        if not all(ids) or len(ids) != len(set(ids)):
            raise ValueError("Respondent IDs must be nonempty and unique.")
        cells = calibration_cells(rows, read_rows(targets, {"variable", "category", "target_share"}))
        start = [positive(row[base_weight], base_weight) if base_weight else 1 for row in rows]
        unbounded, _ = calibrate(start, cells, math.inf)
        if unbounded is None:
            raise ValueError("Unbounded raking failed to converge in 500 sweeps. Check joint support and targets.")
        size = len(rows)
        warnings = []
        conflicts = [{"variable": name, "category": category, "target_share": share,
                      "max_possible_share": len(indices) * cap / size}
                     for name, category, share, indices in cells if share * size > cap * len(indices) + 1e-10]
        bounded = None
        if not conflicts:
            bounded, _ = calibrate(unbounded, cells, cap)
        if bounded is None:
            bounded = unbounded.copy()
            rescale(bounded, list(range(size)), size, cap)
            method = "trim_and_redistribute"
            warnings.append("The cap precludes one or more targets." if conflicts else
                            "Bounded raking failed to converge in 500 sweeps.")
            warnings.append("Reporting mean-one trimmed weights and their remaining margin errors.")
        else:
            method = "bounded_raking"
        report = {"respondents": size, "cap_multiple": cap, "bounded_method": method,
                  "cap_conflicts": conflicts, "unbounded": diagnostics(unbounded, cells),
                  "bounded": diagnostics(bounded, cells), "margins": []}
        for cell, base, before, after in zip(cells, shares(start, cells), shares(unbounded, cells), shares(bounded, cells)):
            name, category, target, indices = cell
            report["margins"].append({"variable": name, "category": category, "count": len(indices),
                                      "target_share": target, "unweighted_share": len(indices) / size,
                                      "base_weighted_share": base, "unbounded_share": before, "bounded_share": after})
        if destination:
            with private_output(destination) as temp, temp.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow([id_field, "unbounded_weight", "bounded_weight"])
                writer.writerows(zip(ids, unbounded, bounded))
            report["saved"] = {"path": str(destination)}
        output(report, warnings=warnings)
    except (ValueError, ArithmeticError, csv.Error) as exc:
        error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
    except OSError as exc:
        error("FILE_ERROR", str(exc), exit_code=EXIT_ERROR)
