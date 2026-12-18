"""Summarize recorded display sequences without saving respondent records."""

from collections import Counter, defaultdict
import re

from .choice_layouts import _ids
from .matrix_coverage import _import_id


def _candidates(questions, layouts, tags, qids):
    for raw in questions:
        key = raw.get("QuestionID")
        tag = str(raw.get("DataExportTag") or "").casefold()
        if not key or not tag or tags[tag] != 1 or qids[key] != 1:
            continue
        if raw.get("QuestionType") not in ("MC", "Matrix") or any(raw.get(field) for field in (
            "DynamicChoices", "DynamicChoicesData", "ChoiceDisplayLogic", "CarryForwardChoices"
        )):
            continue
        policy = raw.get("Randomization")
        if not isinstance(policy, dict):
            continue
        if policy.get("EvenPresentation") or policy.get("ConsistentScaleReversal"):
            continue
        if key not in layouts and (
            policy.get("Type") != "All" or any(v for k, v in policy.items() if k != "Type")
        ):
            continue
        ids = _ids(raw.get("ChoiceOrder"))
        if (ids and len(ids) >= 2 and all(i.isdecimal() for i in ids)
                and isinstance(raw.get("Choices"), dict) and sorted(raw["Choices"]) == sorted(ids)):
            yield key, tag, ids


def csv_sequences(questions, layouts, tags, qids, headers, reader):
    """Only use columns whose export tag and exact Qualtrics ImportId agree."""
    fields = {}
    expected = {}
    for key, tag, ids in _candidates(questions, layouts, tags, qids):
        name = tag + "_do"
        if name not in headers:
            continue
        if headers.count(name) != 1 or any(h.startswith(name + "_") for h in headers):
            raise ValueError(f"{key} has ambiguous display order fields")
        fields[key, ""] = headers.index(name)
        expected[key] = ids
    if not layouts.keys() & expected.keys():
        return None
    labels, metadata = next(reader, []), next(reader, [])
    if len(labels) != len(headers) or len(metadata) != len(headers):
        raise ValueError("Expected three Qualtrics display order header rows")
    imports = [_import_id(value) for value in metadata]
    for (key, _), index in fields.items():
        wanted = key + "_DO"
        if imports[index] != wanted or imports.count(wanted) != 1:
            raise ValueError(f"{key} display order ImportId is missing, duplicated or mismatched")

    def records():
        for row in reader:
            if not row:
                continue
            if len(row) != len(headers):
                raise ValueError("Inconsistent display order CSV row length")
            yield {k: row[i] for k, i in fields.items()}

    return _summarize(records(), fields, expected, layouts, "qualtrics_csv")


def sav_sequences(questions, layouts, tags, qids, path):
    """Read only named display fields from a legacy SPSS release."""
    try:
        import pyreadstat
    except ImportError:
        raise ValueError("Reading SPSS order evidence requires pyreadstat") from None

    headers = pyreadstat.read_sav(str(path), metadataonly=True)[1].column_names
    fields = {}
    expected = {}
    for key, tag, ids in _candidates(questions, layouts, tags, qids):
        pattern = re.compile(r"do_q_" + re.escape(tag) + r"pt([1-9][0-9]*)")
        for name in headers:
            match = pattern.fullmatch(name.casefold())
            if match:
                part = match[1]
                if (key, part) in fields or tag + "pt" + part in tags:
                    raise ValueError(f"{key} has ambiguous display order parts")
                fields[key, part] = name
                expected[key] = ids
    if not layouts.keys() & expected.keys():
        raise ValueError("No matching DO_Q_<tag>Pt<number> SPSS display order fields")
    columns, _ = pyreadstat.read_sav(
        str(path), usecols=list(fields.values()), output_format="dict", disable_datetime_conversion=True
    )
    vectors = (columns[name] for name in fields.values())
    records = (dict(zip(fields, row)) for row in zip(*vectors, strict=True))
    return _summarize(records, fields, expected, layouts, "spss_parts")


def _summarize(records, fields, expected, layouts, source):
    """Check that a known shuffle varies in the same export or wave."""
    targets = [field for field in fields if field[0] in layouts]
    controls = defaultdict(list)
    for key, part in fields:
        if key not in layouts:
            controls[part].append(key)
    totals = {field: Counter() for field in targets}
    joint = defaultdict(Counter)
    samples = defaultdict(Counter)
    invalid_controls = set()
    for row in records:
        observed = {}
        for field, value in row.items():
            key, part = field
            if value is None or isinstance(value, str) and not value.strip():
                continue
            order = value.strip().split("|") if isinstance(value, str) else []
            if sorted(order) != sorted(expected[key]):
                if key in layouts:
                    raise ValueError(f"{key} display order must contain each choice ID exactly once")
                invalid_controls.add(field)
                continue
            observed[field] = tuple(order)
            if key not in layouts:
                samples[field][tuple(order)] += 1
        for field in targets:
            key, part = field
            order = observed.get(field)
            totals[field][order] += 1
            if order is not None:
                for other in controls[part]:
                    if (other, part) in observed:
                        joint[field, other][observed[other, part]] += 1

    evidence, proposals = {}, {}
    for field, counts in totals.items():
        key, part = field
        ids = expected[key]
        blank = counts.pop(None, 0)
        size = sum(counts.values())
        declared = counts[tuple(ids)]
        supplied = layouts[key]["randomization"] or {}
        if supplied.get("Type") == "None" and declared != size:
            raise ValueError(f"{key} recorded order contradicts the supplied fixed layout")
        comparison = None
        for other in controls[part]:
            paired = joint[field, other]
            sample = paired if source == "qualtrics_csv" else samples[other, part]
            n = sum(sample.values())
            if ((other, part) not in invalid_controls and len(sample) >= 2
                    and (comparison is None or n > comparison["observations"])):
                comparison = dict(question_id=other, observations=n,
                                  joint_observations=sum(paired.values()), distinct_orders=len(sample))
        item = evidence.setdefault(key, dict(source=source, parts={}))
        item["parts"][part or "all"] = dict(
            observations=size, declared=declared, distinct_orders=len(counts),
            blank=blank, comparison=comparison,
        )
    # A later wave on a comparison or a second target can expose a missing
    # last wave even when a particular target's part numbers are contiguous.
    waves = {part for _, part in fields}
    for key, item in evidence.items():
        parts = item["parts"]
        if source == "spss_parts" and (
            len(parts) < 2 or set(parts) != waves or waves != {str(i + 1) for i in range(len(parts))}
        ):
            continue
        if layouts[key]["randomization"] is None and all(
            p["observations"] == p["declared"] >= 30 and p["comparison"]
            and p["comparison"]["observations"] >= 30 for p in parts.values()
        ):
            proposals[key] = dict(choice_ids=expected[key], randomization={"Type": "None"})
    return evidence, proposals
