"""Categorical comparisons over recorded answers. Missing values are never labels."""

from collections import Counter
from itertools import combinations
from math import fsum, isfinite

from edsl._persona_aliases import stored_column_name

from .analysis_fields import fields, key_columns, scalar_key
from .completion_summary import _answer_present
from .weighting import weight_value


def _ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def _rating(value):
    return scalar_key(value) if _answer_present(value) else None


def _keys(row):
    return tuple(scalar_key(value) for value in row)


def _index(results, columns, on):
    indexed = {}
    for values in fields(results, [*on, *columns]):
        key = _keys(values[: len(on)])
        if key in indexed:
            raise ValueError(
                f"Duplicate matching key. Choose columns identifying one observation per source: {on}."
            )
        indexed[key] = values[len(on) :]
    return indexed


def _classification_report(matrix):
    """The union of observed labels defines the class universe."""
    actual, predicted = Counter(), Counter()
    for (truth, guess), count in matrix.items():
        actual[truth] += count
        predicted[guess] += count
    total = sum(actual.values())
    labels = list(dict.fromkeys([*actual, *predicted]))
    per_class = []
    for label in labels:
        tp = matrix[label, label]
        fn = actual[label] - tp
        fp = predicted[label] - tp
        per_class.append(
            {
                "label": label[1],
                "support": actual[label],
                "predicted_support": predicted[label],
                "tp": tp,
                "fp": fp,
                "fn": fn,
                "tn": max(0, total - tp - fp - fn),
                "precision": _ratio(tp, tp + fp),
                "recall": _ratio(tp, tp + fn),
                "f1": _ratio(tp, tp + (fp + fn) / 2),
            }
        )
    accuracy = _ratio(sum(row["tp"] for row in per_class), total)
    averages = {"macro": {}, "weighted": {}, "micro": {}}
    for metric in ("precision", "recall", "f1"):
        defined = [row for row in per_class if row[metric] is not None]
        averages["macro"][metric] = _ratio(
            fsum(row[metric] for row in defined), len(defined)
        )
        averages["weighted"][metric] = _ratio(
            fsum(row[metric] * row["support"] for row in defined),
            fsum(row["support"] for row in defined),
        )
        averages["micro"][metric] = accuracy
    return {
        "accuracy": accuracy,
        "per_class": per_class,
        "averages": averages,
        "confusion_matrix": [
            {"reference": truth[1], "prediction": guess[1], "count": n}
            for (truth, guess), n in matrix.items()
        ],
    }


def classification(results, reference, prediction, *, against=None, on=(), weight=None):
    """Align by explicit keys across files or by interview within one Results."""
    if not reference or not prediction:
        raise ValueError("Supply both a reference and a prediction column.")
    predicted = [prediction] + ([weight] if weight else [])
    if against is None:
        if on:
            raise ValueError("Matching keys require a separate reference source.")
        pairs = fields(results, [reference, *predicted])
        unmatched_predictions = unmatched_references = 0
        on = ()
    else:
        on = key_columns(on)
        keys = set(map(stored_column_name, on))
        if keys.intersection(map(stored_column_name, (reference, prediction))):
            raise ValueError("Match on identifiers, not on the labels being compared.")
        left = _index(results, predicted, on)
        right = _index(against, [reference], on)
        unmatched_predictions = len(left.keys() - right.keys())
        unmatched_references = len(right.keys() - left.keys())
        pairs = ((*right[key], *values) for key, values in left.items() if key in right)
    matrix, weighted = Counter(), Counter()
    matched = missing_reference = missing_prediction = 0
    for truth, guess, *weights in pairs:
        matched += 1
        truth, guess = _rating(truth), _rating(guess)
        missing_reference += truth is None
        missing_prediction += guess is None
        if truth is None or guess is None:
            continue
        matrix[truth, guess] += 1
        if weight:
            w = weight_value(weights[0])
            if w:
                weighted[truth, guess] += w
    n = sum(matrix.values())
    report = {
        "reference": reference,
        "prediction": prediction,
        "on": list(on),
        "matched": matched,
        "prediction_rows": matched + unmatched_predictions,
        "reference_rows": matched + unmatched_references,
        "reference_coverage": _ratio(n, matched + unmatched_references),
        "n": n,
        "missing_reference": missing_reference,
        "missing_prediction": missing_prediction,
        "incomplete_pairs": matched - n,
        "unmatched_predictions": unmatched_predictions,
        "unmatched_references": unmatched_references,
        **_classification_report(matrix),
    }
    if weight:
        total = fsum(weighted.values())
        if not isfinite(total) or (n and not total):
            raise ValueError("Complete pairs must have positive finite total weight.")
        report.update(
            weight=weight, weight_sum=total, weighted=_classification_report(weighted)
        )
    return report


def _pairwise(rows, left, right):
    pairs = [
        (row[left], row[right])
        for row in rows
        if row[left] is not None and row[right] is not None
    ]
    n = len(pairs)
    same = sum(a == b for a, b in pairs)
    a_counts = Counter(a for a, b in pairs)
    b_counts = Counter(b for a, b in pairs)
    chance = sum(count * b_counts[label] for label, count in a_counts.items())
    return {
        "n": n,
        "excluded": len(rows) - n,
        "agreements": same,
        "agreement": _ratio(same, n),
        "cohen_kappa": _ratio(same * n - chance, n * n - chance),
    }


def _panel(results, rating, rater, on):
    """Pivot one row per item and rater. Reject accidental repeat judgments."""
    on = key_columns(on)
    if not rating or not rater:
        raise ValueError("Supply distinct item, rater and rating fields.")
    key_columns((*on, rater, rating))
    panel = {}
    raters = {}
    for *identity, person, value in fields(results, [*on, rater, rating]):
        key = _keys(identity)
        coder = scalar_key(person)
        raters[coder] = person
        votes = panel.setdefault(key, {})
        if coder in votes:
            raise ValueError(
                "Duplicate rating for one item and rater. Include iteration or other matching columns."
            )
        votes[coder] = _rating(value)
    rows = [tuple(votes.get(coder) for coder in raters) for votes in panel.values()]
    absent = len(rows) * len(raters) - len(results)
    return list(raters.values()), rows, absent, list(on)


def agreement(results, columns=(), *, rating=None, rater=None, on=()):
    """Pairwise deletion for Cohen's kappa. Complete panels for Fleiss' kappa."""
    if columns:
        if rating or rater or on:
            raise ValueError(
                "Choose separate rating columns or long-format item and rater fields."
            )
        names = list(key_columns(columns))
        rows = [tuple(map(_rating, values)) for values in fields(results, names)]
        absent = 0
    else:
        names, rows, absent, on = _panel(results, rating, rater, on)
    k = len(names)
    if k < 2:
        raise ValueError("Agreement requires at least two distinct raters.")
    pairs = [
        {"left": names[i], "right": names[j], **_pairwise(rows, i, j)}
        for i, j in combinations(range(k), 2)
    ]
    pooled = Counter()
    complete = identical = matching_pairs = 0
    for row in rows:
        if None in row:
            continue
        votes = Counter(row)
        pooled.update(votes)
        complete += 1
        identical += len(votes) == 1
        matching_pairs += sum(count * (count - 1) for count in votes.values())
    observed = _ratio(matching_pairs, complete * k * (k - 1))
    chance = _ratio(sum(v * v for v in pooled.values()), (complete * k) ** 2)
    fleiss = None if not complete else _ratio(observed - chance, 1 - chance)
    return {
        "raters": names,
        "on": list(on),
        "items": len(rows),
        "complete_items": complete,
        "absent_ratings": absent,
        "blank_ratings": sum(row.count(None) for row in rows) - absent,
        "unanimous_items": identical,
        "observed_agreement": observed,
        "fleiss_kappa": fleiss,
        "pairwise": pairs,
    }
