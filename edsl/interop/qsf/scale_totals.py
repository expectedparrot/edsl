"""Review conflicting total settings without importing any respondent records."""

from collections import Counter
from copy import deepcopy
import csv
from hashlib import sha256
import json
from pathlib import Path
import re

from .numeric_rows import independent_scales
from .piping import expand_prompt, prompt_sources, static_prompt


def _independent(raw):
    settings = raw["Validation"]["Settings"].copy()
    del settings["ChoiceTotal"]
    settings["Type"] = "None"
    return dict(raw, Validation={"Settings": settings})


def _candidate(raw, bank):
    if raw.get("QuestionType") != "CS" or raw.get("Selector") not in ("HBAR", "HSLIDER"):
        return
    validation = raw.get("Validation")
    if not isinstance(validation, dict) or set(validation) != {"Settings"}:
        return
    settings = validation["Settings"]
    if not isinstance(settings, dict) or settings.get("Type") != "ChoicesTotal":
        return
    value = settings.get("ChoiceTotal")
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,15}(?:, +[0-9]{1,15})+", value):
        return
    # A copied stem is safe only when every definition is static and unique.
    text = raw.get("QuestionText")
    if not isinstance(text, str):
        return
    sources = {}
    for key in prompt_sources(text):
        if key not in bank or not (stem := static_prompt(bank[key])):
            return
        sources[key] = stem
    revised = dict(_independent(raw), QuestionText=expand_prompt(text, sources))
    if independent_scales(revised):
        return revised


def _budget(qid, candidate, total):
    """Represent the confirmed feasible allocations using native whole-unit sliders."""
    from .questions import budget_slider_positions

    config = candidate["Configuration"].copy()
    maximum = config.get("CSSliderMax")
    if (type(maximum) not in (int, float) or not total <= maximum <= 2**53 - 1
            or type(config.get("CSSliderMin")) not in (int, float)
            or config.get("SnapToGrid") or config.get("ShowValue", True) is not True
            or (config.get("CustomStart") and maximum != total)):
        raise ValueError(f"{qid} scale_totals cannot preserve the range, step or starts")
    # Nonnegative allocations cannot exceed the whole budget. Disabled
    # positions from a previous edit are not defaults.
    config.update(CSSliderMax=total, ShowValue=True, CustomStart=config.get("CustomStart", False))
    if not config["CustomStart"]:
        config.pop("SliderStartPositions", None)
    for key in ("SnapToGrid", "CenterLabels"):
        config.pop(key, None)
    settings = dict(candidate["Validation"]["Settings"], Type="ChoicesTotal", ChoiceTotal=str(total))
    revised = dict(candidate, Selector="HSLIDER", Configuration=config, Validation={"Settings": settings})
    revised.pop("Labels", None)
    if budget_slider_positions(revised, total) is None:
        raise ValueError(f"{qid} scale_totals needs whole-unit budget sliders with a zero minimum")
    return revised


def bind_scale_totals(data, supplied, evidence):
    """Only an explicit decision may resolve an ambiguous sum constraint."""
    if supplied is not None and (not isinstance(supplied, dict) or not supplied):
        raise ValueError("scale_totals must map question IDs to confirmed records")
    elements = data["SurveyElements"]
    items = [e for e in elements if e["Element"] == "SQ"]
    if not supplied and evidence is None and not any(
        e["Payload"].get("QuestionType") == "CS" and e["Payload"].get("Selector") in ("HBAR", "HSLIDER")
        for e in items
    ):
        return data, {}, {}
    counts = Counter(e["Payload"].get("QuestionID", e.get("PrimaryAttribute")) for e in items)
    primary = Counter(e.get("PrimaryAttribute") for e in items)
    bank = {
        e["PrimaryAttribute"]: e["Payload"] for e in items
        if isinstance(e.get("PrimaryAttribute"), str)
        and counts[e["PrimaryAttribute"]] == primary[e["PrimaryAttribute"]] == 1
        and e["Payload"].get("QuestionID") == e["PrimaryAttribute"]
    }
    manifest, candidates = {}, {}
    for qid, raw in bank.items():
        revised = _candidate(raw, bank)
        if not revised:
            continue
        candidates[qid] = revised
        digest = sha256(json.dumps([raw, revised], sort_keys=True).encode()).hexdigest()
        manifest[qid] = {
            "survey_id": (data.get("SurveyEntry") or {}).get("SurveyID"),
            "question_sha256": digest, "row_ids": list(map(str, raw["ChoiceOrder"])),
            "source_total": raw["Validation"]["Settings"]["ChoiceTotal"], "independent": None,
        }
    stats = _review(manifest, bank, evidence) if evidence is not None else {}
    if not supplied:
        return data, manifest, stats
    for qid, entry in supplied.items():
        original = manifest.get(qid)
        error = f"{qid} needs the original scale_totals record and a confirmed decision"
        if not original or not isinstance(entry, dict):
            raise ValueError(error)
        if entry.get("independent") is True and dict(entry, independent=None) == original:
            manifest[qid] = entry.copy()
            continue
        total = entry.get("total")
        choices = re.split(r", +", original["source_total"])
        if (type(total) is not int or str(total) not in choices
                or len(set(choices)) != len(choices) or any(v.startswith("0") for v in choices)
                or entry.get("independent") is not False
                or entry != dict(original, independent=False, total=total)):
            raise ValueError(error)
        if qid in stats and stats[qid]["matching"][str(total)] != stats[qid]["complete"]:
            raise ValueError(f"{qid} scale_totals conflicts with complete rows in scale_total_evidence")
        candidates[qid] = _budget(qid, candidates[qid], total)
        manifest[qid] = entry.copy()
    updated = deepcopy(data)
    for element in updated["SurveyElements"]:
        if element["Element"] == "SQ" and element.get("PrimaryAttribute") in supplied:
            element["Payload"] = deepcopy(candidates[element["PrimaryAttribute"]])
    return updated, manifest, stats


def _review(manifest, bank, path):
    """Match the original Qualtrics ImportId row, never a display tag alone."""
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        header = next(reader, [])
        descriptions = next(reader, [])
        ids = next(reader, [])
        if not header or len(ids) != len(header) or len(descriptions) != len(header):
            raise ValueError("Expected a Qualtrics CSV with three header rows")
        imports = []
        for cell in ids:
            try:
                meta = json.loads(cell)
            except ValueError:
                meta = None
            imports.append(meta.get("ImportId") if isinstance(meta, dict) else None)
        columns = {}
        for qid, entry in manifest.items():
            tag = bank[qid].get("DataExportTag")
            if not tag:
                continue
            config = bank[qid]["Configuration"]
            if (str(config.get("NumDecimals", 0)) != "0" or config.get("SnapToGrid")
                    or not all(type(config.get(k)) in (int, float) for k in ("CSSliderMin", "CSSliderMax"))):
                continue
            keys = [f"{qid}_{k}" for k in entry["row_ids"]]
            if not any(key in imports for key in keys):
                continue
            if {k for k in imports if isinstance(k, str) and k.startswith(qid + "_")} != set(keys):
                raise ValueError(f"{qid} has unexpected scale ImportIds")
            indexes = []
            for key, row_id in zip(keys, entry["row_ids"]):
                label = f"{tag}_{row_id}"
                if imports.count(key) != 1 or header.count(label) != 1 or imports.index(key) != header.index(label):
                    raise ValueError(f"{qid} needs unique matching scale columns and ImportIds")
                indexes.append(imports.index(key))
            columns[qid] = indexes
        if not columns:
            raise ValueError("No ambiguous scale matched the CSV ImportIds")
        summaries = {}
        for qid in columns:
            totals = manifest[qid]["source_total"].split(", ")
            summaries[qid] = dict(complete=0, incomplete=0, matching={str(int(t)): 0 for t in totals}, other=0)
        for row in reader:
            if not row:
                continue
            if len(row) != len(header):
                raise ValueError("Inconsistent scale evidence CSV row length")
            for qid, indexes in columns.items():
                summary = summaries[qid]
                values = [row[i].strip() for i in indexes]
                if not all(values):
                    summary["incomplete"] += 1
                    continue
                if not all(re.fullmatch(r"[0-9]{1,15}", v) for v in values):
                    raise ValueError(f"{qid} needs whole nonnegative scale values")
                config = bank[qid]["Configuration"]
                if any(not float(config["CSSliderMin"]) <= int(v) <= float(config["CSSliderMax"])
                       for v in values):
                    raise ValueError(f"{qid} contains out-of-range scale values")
                total = str(sum(map(int, values)))
                summary["complete"] += 1
                if total in summary["matching"]:
                    summary["matching"][total] += 1
                else:
                    summary["other"] += 1
    return summaries
