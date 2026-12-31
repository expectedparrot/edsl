"""Bind a displayed-choice loop to the draw made on its source page."""

from dataclasses import replace
from html import unescape
import json
import re

from .choices import choice_subset
from .piping import pipe_field_labels
from .questions import labels


_FIELD = re.compile(r"\$\{e://Field/([^{}]+)\}")


def field_sample(compiler, q, raw):
    """Check the full field domain before sampling. IDs remain the allocator keys."""
    if (raw.get("QuestionType") != "MC" or q.type != "single_choice"
            or not q.choices or not raw.get("Randomization") or compiler.scripted
            or not compiler.closed_inventory or q.id in compiler.duplicate_qids):
        return None
    texts = labels(q.choices)
    fields = {k for text in texts for k in _FIELD.findall(text)}
    if not fields or any(
        key not in compiler.positioned_fields or key in compiler.stimulus_fields
        or key not in compiler.fields or not compiler.guaranteed_field_domains.get(key)
        or any(not isinstance(v, str) or re.search(r"[<>{}]", unescape(v))
               for v in compiler.guaranteed_field_domains[key])
        for key in fields
    ):
        return None
    if any(re.search(r"[<>{}]", _FIELD.sub("", unescape(t))) for t in texts):
        return None
    bound = pipe_field_labels(
        q.choices, compiler.fields, compiler.guaranteed_field_domains, compiler.assigned_rows
    )
    if bound is q.choices:
        return None
    # These labels are not static answer keys. Only a displayed-choice
    # loop can depend on this driver, and it reads the allocator itself.
    wanted = f"q://{q.id}/ChoiceGroup/DisplayedChoices"
    found = False
    for block in compiler.source.blocks:
        options = block.raw.get("Options")
        spec = options.get("LoopingOptions") if isinstance(options, dict) else None
        raw_block = block.raw
        if isinstance(spec, dict) and spec.get("QID") == q.id:
            if options.get("Looping") != "Question" or not (
                spec.get("Locator") == spec.get("ChoiceGroupLocator") == wanted
            ):
                return None
            found = True
            remaining = {k: v for k, v in spec.items() if k not in ("Locator", "ChoiceGroupLocator")}
            raw_block = dict(block.raw, Options=dict(options, LoopingOptions=remaining))
        if f"q://{q.id}/" in json.dumps(raw_block):
            return None
    if not found or any(
        f"q://{q.id}/" in json.dumps(value)
        for value in (compiler.source.flow.raw, *compiler.raw.values())
    ):
        return None
    # Layout checks concern IDs, slots and hidden choices. Label
    # distinctness has already been proved over every guaranteed value.
    bank = replace(q, choices=[replace(c, text=c.id) for c in q.choices])
    subset = choice_subset(bank, raw)
    if (
        subset and subset.balanced and subset.count == 1 and len(subset.ids) == len(texts)
        and all(re.fullmatch(r"[1-9][0-9]*", cid) for cid in subset.ids)
    ):
        return subset, {k: compiler.fields[k][0] for k in sorted(fields)}


def option_lookup(pool, fields):
    """Generate one expression, without re-evaluating field contents as templates."""
    def literal(text):
        return json.dumps(text, ensure_ascii=False).replace("'", r"\u0027").replace(r'\"', r"\u0022")

    def value(text):
        return " ~ ".join(
            f"({fields[part]}.answer | verbatim)" if i % 2 else literal(part)
            for i, part in enumerate(_FIELD.split(text))
        )

    return "{" + ", ".join(literal(cid) + ": " + value(text) for cid, text in pool.items()) + "}"


def displayed_draw(compiler, node, spec):
    """Require a single earlier visit and an unsampled visit to the driver page."""
    qid = spec.get("QID")
    if (not isinstance(qid, str) or spec.get("Locator") != f"q://{qid}/ChoiceGroup/DisplayedChoices"
            or spec.get("ChoiceGroupLocator") != spec["Locator"]
            or spec.get("Randomization", "None") != "None" or compiler.scripted
            or not compiler.closed_inventory or compiler.question_placements[qid] != 1
            or qid in compiler.duplicate_qids):
        return None
    plans = [a for a in compiler.assignments if a.get("kind") == "balanced_choice_subset"
             and a.get("source_id") == qid and a["sample_size"] == 1]
    if len(plans) != 1:
        return None
    plan, = plans
    earlier = compiler.preceding_blocks.get((node.block_id, node.id), ())
    owners = [block for block, fid, _, rows, eligibility, _ in compiler.occurrences
              if fid == plan["flow_id"] and block.id in earlier and qid in rows and qid not in eligibility]
    if len(owners) != 1:
        return None
    local = compiler.branch_answers.get(qid)
    branch = compiler.active_answer_branch
    exposure = compiler.flow_exposures.get(qid)
    unconditional = qid in compiler.earlier_answers and (
        (exposure and not exposure[0]) or qid in compiler.shuffled_sources
    )
    if (not unconditional and not (
            branch and local and local[0] == compiler.referenced[qid]
            and any(node is child for child in branch.children))):
        return None
    source = compiler.raw[qid]
    if any(source.get(k) for k in ("DisplayLogic", "InPageDisplayLogic", "QuestionJS", "SkipLogic")):
        return None
    choices = compiler.questions[qid].choices
    table = spec.get("Static")
    values = dict(zip((c.id for c in choices), labels(choices)))
    if (not isinstance(table, dict) or set(table) != set(values)
            or any(not re.fullmatch(r"[1-9][0-9]*", cid) for cid in values)
            or plan["alternatives"] != values
            or any(not isinstance(row, dict) or "1" in row for row in table.values())
            or any(compiler.fields.get(key, (None,))[0] != reader
                   for key, reader in plan.get("label_fields", {}).items())):
        return None
    return plan
