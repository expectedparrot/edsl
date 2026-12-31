"""Editable free-text starts, with one typed source for each default."""

from dataclasses import replace
import re

from .treatment import _SYSTEM_FIELDS, contact_fields, known_field_writers


def _scenario_input(compiler, field, flow_id):
    """A single root recipient declaration, or an unshadowed contact input."""
    root = compiler.execution_flow
    # A later authenticator or service cannot change a start already served.
    # Only truncate at a unique direct page. Keep nested shuffles intact.
    direct = [i for i, child in enumerate(root.children) if child.id == flow_id]
    if flow_id and len(direct) == 1 and root.children[direct[0]].type in ("block", "standard"):
        root = replace(root, children=root.children[:direct[0]])
    folded = field.casefold()
    if not compiler.writer_spellings[folded]:
        return bool(contact_fields(compiler.execution_flow, {field}))
    if (
        compiler.writer_spellings[folded] != 1 or folded in _SYSTEM_FIELDS
        or folded.startswith(("_", "q_", "qsf_"))
        or not known_field_writers(root, protected={folded})
    ):
        return False
    return any(
        isinstance(entry, dict) and entry.get("Type") == "Recipient"
        and entry.get("Field") == field and entry.get("Value") in (None, "")
        for node in root.children if node.type == "embedded_data"
        for entry in node.raw.get("EmbeddedData") or ()
    )


def _resolve(compiler, setting, answers, flow_id):
    if not isinstance(setting, dict) or set(setting) != {"TEXT"}:
        return None
    payload = setting["TEXT"]
    if not isinstance(payload, dict) or set(payload) != {"Text"}:
        return None
    text = payload["Text"]
    if not isinstance(text, str) or not text:
        return None
    answer = re.fullmatch(r"\$\{q://(QID[0-9]+)/ChoiceTextEntryValue(?:/([0-9]+))?\}", text)
    if answer:
        name = answers.get((answer[1], "ChoiceTextEntryValue", answer[2]))
        if isinstance(name, str) and any(
            item.question_name == name and item.question_type == "free_text"
            for item in compiler.items
        ):
            return {"source": "answer", "value": name}
        return None
    embedded = re.fullmatch(r"\$\{e://Field/([^{}]+)\}", text)
    if embedded:
        field = compiler.field_key(embedded[1])
        if field in compiler.positioned_fields:
            name = compiler.positioned_fields[field]
            if any(item.question_name == name and item.question_type == "compute"
                   and item.result_type in ("text", "auto") for item in compiler.items):
                return {"source": "answer", "value": name}
            return None
        if _scenario_input(compiler, field, flow_id):
            return {"source": "scenario", "value": field}
        return None
    if re.search(r"\$[a-zA-Z]*\{|\{[{%#]|<[a-zA-Z/!]", text):
        return None
    return {"source": "literal", "value": text}


def text_prefills(compiler, question, raw, items, answers, flow_id):
    """Resolve a whole form or leave its defaults for review. IDs follow ChoiceOrder."""
    defaults = raw.get("DefaultChoices")
    if not isinstance(defaults, dict) or not defaults or any(
        raw.get(k) for k in ("DynamicChoices", "DynamicChoicesData", "CarryForwardChoices")
    ):
        return None
    if raw.get("Selector") == "FORM":
        ids = [c.id for c in question.choices]
        if (
            not isinstance(raw.get("Choices"), dict) or not isinstance(raw.get("ChoiceOrder"), list)
            or len(ids) != len(items) or len(ids) != len(raw["Choices"])
            or ids != list(map(str, raw["ChoiceOrder"])) or set(ids) != set(raw["Choices"])
            or not defaults.keys() <= set(ids)
        ):
            return None
        targets = [(item, defaults[k]) for k, item in zip(ids, items) if k in defaults]
    elif raw.get("Selector") in ("SL", "ML", "ESTB") and len(items) == 1:
        targets = [(items[0], defaults)]
    else:
        return None

    result = {}
    for item, setting in targets:
        if item.question_type not in ("free_text", "numerical"):
            return None
        prefill = _resolve(compiler, setting, answers, flow_id)
        if not prefill or (item.question_type == "numerical" and (
            prefill["source"] != "literal" or not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", prefill["value"])
        )):
            return None
        result[item.question_name] = {"initial_text": prefill}
    return result
