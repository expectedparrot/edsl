"""Attach explicitly supplied Qualtrics library blocks before parsing the host flow."""

from collections import defaultdict
from copy import deepcopy


def _index(data):
    blocks = defaultdict(list)
    questions = defaultdict(list)
    for element in data["SurveyElements"]:
        payload = element.get("Payload")
        if element["Element"] == "BL":
            for block in payload.values() if isinstance(payload, dict) else payload:
                blocks[block["ID"]].append(block)
        elif element["Element"] == "SQ":
            # Neither identifier may be silently reused when a damaged
            # record disagrees with its own primary attribute.
            for key in {payload.get("QuestionID"), element.get("PrimaryAttribute")} - {None}:
                questions[key].append(element)
    return blocks, questions


def attach_library_blocks(data, bindings, load):
    """Copy only the chosen blocks and their SQ definitions, never the donor flow."""
    if bindings is None:
        return data, {}
    if not isinstance(bindings, dict):
        raise ValueError("library_blocks must map a local block ID to (source, block ID)")
    if not bindings:
        return data, {}
    host = deepcopy(data)
    blocks, questions = _index(host)
    used = set(questions)
    used.update(el.get("QuestionID") for entries in blocks.values() for block in entries
                for el in (block.get("BlockElements") or []))
    receipts = {}
    for local, binding in bindings.items():
        if (not isinstance(local, str) or len(blocks.get(local, [])) != 1
                or not isinstance(binding, (tuple, list)) or len(binding) != 2
                or not isinstance(binding[1], str)):
            raise ValueError("Expected a unique local library block ID and (source, block ID)")
        target, = blocks[local]
        if (target.get("SubType") != "Reference" or not target.get("LibraryID")
                or not target.get("ReferencedBlockID") or target.get("BlockElements")
                or target.get("Type") not in ("Standard", "Default")):
            raise ValueError(f"{local} must be an empty library block reference")
        source, donor_id = binding
        donors, bank = _index(load(source))
        if len(donors.get(donor_id, [])) != 1:
            raise ValueError(f"Expected one definition of the supplied block {donor_id}")
        donor = donors[donor_id][0]
        elements = donor.get("BlockElements")
        if (donor.get("Type") not in ("Standard", "Default") or donor.get("ReferencedBlockID")
                or donor.get("SubType") == "Reference" or not isinstance(elements, list)
                or not elements or any(e.get("Type") not in ("Question", "Page Break") for e in elements)):
            raise ValueError(f"Expected a local question block for {donor_id}")
        ids = [e.get("QuestionID") for e in elements if e["Type"] == "Question"]
        if not ids or not all(isinstance(key, str) and key for key in ids):
            raise ValueError(f"Missing question IDs in {donor_id}")
        for key in dict.fromkeys(ids):
            if key in used or len(bank.get(key, [])) != 1:
                raise ValueError(f"Missing, duplicate or conflicting library question {key}")
            entry, = bank[key]
            if entry.get("PrimaryAttribute") != key or entry["Payload"].get("QuestionID") != key:
                raise ValueError(f"Inconsistent library question ID {key}")
            host["SurveyElements"].append(deepcopy(entry))
            used.add(key)
        options = deepcopy(donor.get("Options") or {})
        for key, value in (target.get("Options") or {}).items():
            if key in options and options[key] != value and key not in ("BlockLocking", "BlockVisibility"):
                raise ValueError(f"Conflicting {key} settings on library block {local}")
            options[key] = value
        receipts[local] = {
            "library_id": target.pop("LibraryID"),
            "referenced_block_id": target.pop("ReferencedBlockID"),
            "source_block_id": donor_id,
            "question_ids": ids,
        }
        del target["SubType"]
        target["BlockElements"] = deepcopy(elements)
        if options:
            target["Options"] = options
    return host, receipts
