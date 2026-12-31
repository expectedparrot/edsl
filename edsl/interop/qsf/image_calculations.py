"""Coordinate calculations after fixed image pages and their conditional retries."""

import re
from collections import defaultdict

from ...questions import QuestionCompute
from .field_math import calculation
from .questions import make_name
from .treatment import numeric_field_predicate


def latest_test(visits, compile_test):
    """Use the last reached visit, even if a skipped page has a stale answer."""
    result = None
    for skip, source in visits:
        match = compile_test(source)
        if not match:
            return None
        if not skip:
            result = match
        elif result is None:
            result = f"(not ({skip}) and ({match}))"
        else:
            result = f"((not ({skip}) and ({match})) or (({skip}) and ({result})))"
        if len(result) > 32000:
            return None
    return result


class ImageCalculations:
    def __init__(self):
        self.writes = defaultdict(list)
        self.choices = defaultdict(list)
        self.branches = set()

    def bind(self, compiler, node, guard=None):
        if (
            node.type != "embedded_data" or not compiler.closed_inventory
            or not compiler.literal_writes or node.children
            or node.raw.keys() - {"Type", "FlowID", "EmbeddedData"}
        ):
            return False
        branch = compiler.active_answer_branch
        if guard and not any(branch is child for child in compiler.execution_flow.children):
            return False
        rows = node.raw.get("EmbeddedData")
        if not isinstance(rows, list) or not rows:
            return False
        values = {}
        for row in rows:
            if not isinstance(row, dict):
                return False
            key = row.get("Field")
            if (
                row.keys() - {"Field", "Type", "Description", "VariableType", "Value"}
                or row.get("Type") != "Custom" or row.get("VariableType") not in (None, "Nominal", "Number")
                or not isinstance(key, str) or not re.fullmatch(r"[A-Za-z_]\w*", key)
                or key in values or compiler.writer_spellings[key.casefold()] != compiler.writers[key]
                or not isinstance(row.get("Value"), str) or "/ChoiceNumericEntryValue/" not in row["Value"]
            ):
                return False
            values[key] = row["Value"]
        if not values:
            return False
        compiled = {k: calculation(compiler, v, values, points=True) for k, v in values.items()}
        if not all(compiled.values()):
            return False
        start = len(compiler.items)
        fields, operands = {}, {}
        for key, (expression, inputs, _) in compiled.items():
            name = make_name(f"qsf_{key}", node.id, compiler.names)
            compiler.items.append(QuestionCompute(question_name=name, question_text=expression))
            if guard:
                compiler.rules.append((name, guard))
            self.writes[key].append((guard, name))
            fields[key], operands[key] = name, inputs
        compiler.field_windows.append((start, len(compiler.items) - 1))
        plan = dict(kind="image_calculation", flow_id=node.id, fields=fields, operands=operands)
        if branch:
            self.branches.add(id(branch))
            plan.update(branch_flow_id=branch.id, skip_if=guard)
        compiler.assignments.append(plan)
        return True

    def field_test(self, compiler, key, test):
        visits = self.writes[key]
        if len(visits) == compiler.writers[key]:
            return latest_test(visits, lambda name: numeric_field_predicate(test, name, optional=True))

    def remember(self, compiler, branch, guard):
        if id(branch) in self.branches:
            for qid, (index, answer) in compiler.branch_answers.items():
                if index == compiler.referenced[qid] and answer[1][0].question_type == "multiple_choice":
                    self.choices[qid].append((guard, answer))

    def choice_test(self, compiler, qid, test):
        visits = self.choices.get(qid)
        if visits and len(visits) == compiler.referenced[qid] == compiler.question_placements[qid]:
            return latest_test(visits, lambda source: compiler.answer_test(test, source, allow_missing=True))
