"""Translate decimal calculations between fixed-total pages into native computes."""

from decimal import Decimal
from dataclasses import replace
import re

from ...questions import QuestionCompute
from .logic import boolean_expression
from .questions import display, make_name
from .treatment import random_integer_fields, supported_field_metadata, writer_counts


_NUMBER = r"(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,8})?|\.[0-9]{1,8}"
_FIELD = r"\$\{e://Field/([A-Za-z][A-Za-z0-9_.]*)\}"
_ENTRY = r"q://(QID\w+)/ChoiceNumericEntryValue/([0-9]+)"
_TOKEN = re.compile(rf"(?P<number>{_NUMBER})|{_FIELD}|\$\{{{_ENTRY}\}}|round|[-+*/(),]")
_INLINE = re.compile(r"\$e\{(?:[^{}]|\$\{[^{}]+\})*\}")
_KEY = re.compile(r"[A-Za-z][A-Za-z0-9_.]{0,99}")


class Unsupported(ValueError):
    """The arithmetic or one of its source bindings cannot be established."""


class Expression:
    """Parse a bounded decimal grammar. Only compiler-generated terms enter Jinja."""

    def __init__(self, fields, entry, constants):
        self.constants = constants
        self.fields = fields
        self.entry = entry

    def compile(self, value):
        if not value.startswith("$e{") or not value.endswith("}") or len(value) > 2048:
            raise Unsupported
        text = value[3:-1].strip()
        tokens = []
        while text:
            token = _TOKEN.match(text)
            if not token or len(tokens) >= 96:
                raise Unsupported
            tokens.append(token)
            text = text[token.end() :].lstrip()
        self.tokens = list(reversed(tokens))
        result = self.sum()
        if self.tokens:
            raise Unsupported
        return result

    def take(self, value):
        if self.tokens and self.tokens[-1][0] == value:
            self.tokens.pop()
            return True
        return False

    def require(self, value):
        if not self.take(value):
            raise Unsupported

    def sum(self, *, rounded=False):
        left = self.product()
        if rounded and self.take("/"):
            if not self.tokens:
                raise Unsupported
            token = self.tokens[-1]
            divisor = self.atom()
            value = token["number"] or self.constants.get(divisor)
            if not value or Decimal(value) <= 0:
                raise Unsupported
            return left, divisor
        while self.tokens and self.tokens[-1][0] in ("+", "-"):
            op = self.tokens.pop()[0]
            right = self.product()
            if op == "+":
                left = f"([{left}, {right}] | answer_sum)"
            else:
                left = f"({right} | answer_scale(1, {left}))"
        return (left, "1") if rounded else left

    def product(self):
        left = self.atom()
        while self.take("*"):
            left = f"({left} | answer_scale({self.atom()}))"
        return left

    def atom(self):
        if self.take("("):
            term = self.sum()
            self.require(")")
            return term
        if self.take("round"):
            self.require("(")
            # A quotient must be rounded explicitly. Only a single numerator
            # term (possibly a parenthesized sum) may precede division.
            term, divisor = self.sum(rounded=True)
            self.require(",")
            if not self.tokens or not re.fullmatch("[0-8]", self.tokens[-1][0]):
                raise Unsupported
            places = self.tokens.pop()[0]
            self.require(")")
            return f"({term} | answer_scale(1, none, {divisor}, {places}))"
        if not self.tokens:
            raise Unsupported
        token = self.tokens.pop()
        if token["number"]:
            return repr(token[0])
        if token[2] in self.fields:
            return self.fields[token[2]]
        if token[3]:
            return self.entry(token[3], token[4])
        raise Unsupported


def _entry_source(compiler, qid, cid):
    source = compiler.earlier_answers.get(qid)
    if not source or len(source[1]) != 1 or compiler.question_placements[qid] != 1:
        raise Unsupported
    question, (item,) = source
    if (
        item.question_type != "budget"
        or item.question_name in compiler.shuffled_questions
    ):
        raise Unsupported
    ids = [c.id for c in question.choices]
    if (
        len(ids) != len(set(ids))
        or cid not in ids
        or len(ids) != len(item.question_options)
    ):
        raise Unsupported
    index = ids.index(cid)
    key = item.question_options[index]
    if key != "choice_" + cid or not cid.isascii() or not cid.isdecimal():
        raise Unsupported
    name = item.question_name
    return f"({name}.answer | budget_amount('{key}', {index}) if {name} is defined else '')"


def _predicate(test, parser, contacts, used, blanks):
    if (
        test.get("Type") != "Expression"
        or test.keys()
        - {
            "Type",
            "QuestionID",
            "LogicType",
            "LeftOperand",
            "RightOperand",
            "ChoiceLocator",
            "QuestionIDFromLocator",
            "QuestionIsInLoop",
            "Operator",
            "Description",
            "Conjunction",
            "Conjuction",
            "_HiddenExpression",
        }
        or test.get("_HiddenExpression") not in (None, False)
    ):
        return None
    key = test.get("LeftOperand")
    if not isinstance(key, str):
        return None
    if test.get("LogicType") == "Question":
        match = re.fullmatch(_ENTRY, key)
        if (
            not match
            or test.get("ChoiceLocator") != key
            or test.get("QuestionID") != match[1]
            or test.get("QuestionIsInLoop") not in (None, "no")
            or test.get("QuestionIDFromLocator", match[1]) != match[1]
        ):
            return None
        left = parser.entry(*match.groups())
    elif test.get("LogicType") == "EmbeddedField" and key in parser.fields:
        left = parser.fields[key]
    elif (
        test.get("LogicType") == "EmbeddedField" and key in contacts
        and test.get("Operator") in ("LessThan", "LessThanOrEqual", "GreaterThan", "GreaterThanOrEqual")
    ):
        # Contact text is an operand for an ordered comparison only. Do not
        # make it a constant, arithmetic input, or alias of a similar key.
        used[key] = contacts[key]
        left = contacts[key] + ".answer"
    else:
        return None
    op, right = test.get("Operator"), test.get("RightOperand")
    if op in ("Empty", "NotEmpty") and right in (None, ""):
        return f"({left} {'==' if op == 'Empty' else '!='} '')"
    if not isinstance(op, str):
        return None
    symbol = {
        "LessThan": "<",
        "GreaterThan": ">",
        "LessThanOrEqual": "<=",
        "GreaterThanOrEqual": ">=",
        "EqualTo": "==",
        "NotEqualTo": "!=",
    }.get(op)
    if not symbol or not isinstance(right, str):
        return None
    if (
        right == "" and symbol in ("<", "<=", ">", ">=")
        and test.get("LogicType") == "EmbeddedField" and key in parser.fields
    ):
        # Like a formula yielding no number, an explicitly empty threshold
        # cannot satisfy an ordered comparison. Keep this leaf in the group
        # so a separate OR term can still trigger the update.
        blanks.append({"field": key, "operator": op, "right_operand": right})
        return "false"
    rhs = repr(right) if re.fullmatch(_NUMBER, right) else parser.compile(right)
    difference = f"({rhs} | answer_scale(1, {left}))"
    return f"({difference} != '' and ({difference} | float) {symbol} 0)"


def _is_budget_calculation(node, raw):
    if node.type != "embedded_data":
        return False
    for entry in node.raw.get("EmbeddedData") or []:
        value = entry.get("Value") if isinstance(entry, dict) else None
        if not isinstance(value, str) or not value.startswith("$e{"):
            continue
        for qid, _ in re.findall(_ENTRY, value):
            q = raw.get(qid, {})
            validation = q.get("Validation")
            settings = (
                validation.get("Settings") if isinstance(validation, dict) else None
            )
            if (
                q.get("QuestionType") == "CS"
                and q.get("SubSelector") == "TX"
                and isinstance(settings, dict)
                and settings.get("Type") == "ChoicesTotal"
                and re.fullmatch(_FIELD, str(settings.get("ChoiceTotal")))
            ):
                return True
    return False


class BudgetMath:
    """Version direct numeric writes and their single-action branches in flow order."""

    def __init__(self, compiler, children):
        self.compiler = compiler
        self.active = set()
        self.invalid = set()
        self.constants = {}
        self.enabled = (
            compiler.literal_writes
            and not compiler.scripted
            and any(_is_budget_calculation(child, compiler.raw) for child in children)
        )
        if self.enabled:
            self.eligible = writer_counts_from_root(children, compiler.writers)

    def fields(self):
        c = self.compiler
        return {
            key: name + ".answer"
            for key, (name, domain) in c.fields.items()
            if key not in self.invalid
            and (
                key in self.active
                or (
                    c.writers[key] == 1
                    and len(domain) == 1
                    and c.guaranteed_field_domains.get(key) == domain
                    and isinstance(next(iter(domain)), str)
                    and re.fullmatch(_NUMBER, next(iter(domain)))
                )
            )
        }

    def visit(self, node):
        if not self.enabled:
            return False
        branch = node.type == "branch" and len(node.children) == 1
        action = node.children[0] if branch else node
        if action.type != "embedded_data":
            return False
        writes = writer_counts(action)
        if not writes or not (
            self.active.intersection(writes)
            or any(
                isinstance(e, dict) and str(e.get("Value")).startswith("$e{")
                for e in action.raw.get("EmbeddedData") or []
            )
        ):
            return False
        try:
            self.bind(action, node if branch else None)
        except Unsupported:
            # A rejected later write must not leave its predecessor available
            # for downstream calculations or tests.
            for key in writes:
                self.active.discard(key)
                self.invalid.add(key)
                for bank in (
                    self.compiler.fields,
                    self.compiler.positioned_fields,
                    self.compiler.numeric_fields,
                    self.compiler.guaranteed_field_domains,
                ):
                    bank.pop(key, None)
            return False
        return True

    def bind(self, action, branch):
        c = self.compiler
        entries = action.raw.get("EmbeddedData")
        if (
            not isinstance(entries, list)
            or not action.id
            or action.children
            or action.raw.keys()
            - {"FlowID", "Description", "EmbeddedData", "Type", "Options"}
            or action.raw.get("Options")
            not in (None, {"VarTypes": "Yes"}, {"VarTypes": ""})
            or branch
            and (
                not branch.id
                or branch.raw.keys()
                - {"FlowID", "Type", "Description", "BranchLogic", "Flow"}
                or len(entries) != 1
            )
        ):
            raise Unsupported
        before = self.fields()
        constants = self.constants.copy()
        parser = Expression(
            dict(before), lambda qid, cid: _entry_source(c, qid, cid), constants
        )
        condition = None
        used = {}
        blanks = []
        if branch:
            contacts = {
                key: name
                for a in c.assignments
                if a.get("kind") in ("contact_scenario_input", "recipient_scenario_input")
                for key, name in a["fields"].items()
                if key in c.fields and c.fields[key][0] == name
                and key not in self.invalid and c.writer_spellings[key.casefold()] <= 1
            }
            condition = boolean_expression(
                branch.branch_logic, lambda t: _predicate(t, parser, contacts, used, blanks)
            )
            if not condition:
                raise Unsupported
        names = c.names.copy()
        items, outputs, literals, draws = [], {}, {}, []
        for e in entries:
            if not isinstance(e, dict) or not supported_field_metadata(e):
                raise Unsupported
            key, value = e.get("Field"), e.get("Value")
            if (
                not isinstance(key, str)
                or not _KEY.fullmatch(key)
                or key not in self.eligible
                or key in outputs
                or key in self.invalid
                or key in {"scenario", "agent", "model", "shared_state"}
                or e.get("Type") != "Custom"
                or e.get("VariableType") not in (None, "String", "Nominal")
                or e.get("AnalyzeText") not in (None, False)
                or e.get("DataVisibility")
                or not isinstance(value, str)
                or (branch and key not in self.active)
            ):
                raise Unsupported
            if value.startswith("${rand://") and not branch:
                piece = replace(action, raw={**action.raw, "EmbeddedData": [e]})
                draw = random_integer_fields(piece, c.writers)
                if not draw:
                    raise Unsupported
                draws.append((piece, draw))
                continue
            if re.fullmatch(_NUMBER, value):
                expression = repr(value)
                if not branch:
                    literals[key] = value
            else:
                expression = parser.compile(value)
            if branch:
                expression = f"({expression}) if ({condition}) else {before[key]}"
            name = make_name("qsf_" + key, action.id, names)
            outputs[key] = name
            items.append(
                QuestionCompute(
                    question_name=name,
                    question_text="{{ " + expression + " }}",
                    result_type="text" if key in literals else "auto",
                )
            )
            parser.fields[key] = name + ".answer"
            # Only prove divisors from unconditional, previously known values.
            # Keep the runtime compute even when its result is already known.
            dependencies = set(re.findall(r"\b(\w+)\.answer", expression))
            if not branch and all(n + ".answer" in constants for n in dependencies):
                context = {
                    n: {"answer": constants[n + ".answer"]} for n in dependencies
                }
                result = str(items[-1].answer_question_directly(context)["answer"])
                if re.fullmatch(_NUMBER, result):
                    constants[parser.fields[key]] = result
        if not items:
            raise Unsupported
        self.constants = constants
        c.names.update(outputs.values())
        for piece, draw in draws:
            c.bind_random_integer_fields(piece, draw)
        for item in items:
            pos = len(c.items)
            c.items.append(item)
            c.field_windows.append((pos, pos))
        for key, name in outputs.items():
            c.guaranteed_field_domains.pop(key, None)
            c.numeric_fields.pop(key, None)
            domain = set()
            if key in literals:
                domain = {literals[key]}
                c.guaranteed_field_domains[key] = domain
            else:
                c.numeric_fields[key] = name
            c.fields[key] = name, domain
            c.positioned_fields[key] = name
            self.active.add(key)
        if blanks:
            c.report(
                branch.id, "BlankBudgetThreshold",
                "An ordered comparison with an explicitly blank threshold evaluates to false. "
                "Confirm the source value before launch.",
                category="question_content",
            )
        c.assignments.append(
            dict(
                kind="budget_calculation",
                **({"blank_thresholds": blanks} if blanks else {}),
                flow_id=action.id,
                fields=outputs,
                **({"comparison_inputs": used} if used else {}),
                **({"branch_flow_id": branch.id} if branch else {}),
            )
        )


def writer_counts_from_root(children, writers):
    """Every write must be at the root or in one of its single-action branches."""
    from collections import Counter

    counts = Counter()
    spellings = Counter()
    for key in writers:
        spellings[key.casefold()] += 1
    for node in children:
        if node.type == "branch" and len(node.children) == 1:
            node = node.children[0]
        if node.type == "embedded_data" and not node.children:
            counts.update(writer_counts(node))
    return {
        k for k in counts if counts[k] == writers[k] and spellings[k.casefold()] == 1
    }


def _render(text, parser):
    def field(match):
        if match[1] not in parser.fields:
            raise Unsupported
        return "{{ " + parser.fields[match[1]] + " }}"

    if any(tag in text for tag in ("{{", "{%", "{#")):
        raise Unsupported
    rendered = _INLINE.sub(lambda m: "{{ " + parser.compile(m[0]) + " }}", text)
    rendered = re.sub(_FIELD, field, rendered)
    if re.search(r"\$e\{|\$\{(?!\{)", rendered):
        raise Unsupported
    return rendered


def _table(text):
    """Retain row boundaries in a simple static rectangular table."""
    match = re.fullmatch(
        r'(.*?)<table(?: class="UserTable")?>(.*?)</table>\s*', text, re.S
    )
    if not match:
        raise Unsupported
    body = re.sub(r"</?tbody>", "", match[2])
    parts = re.split(r"<tr>(.*?)</tr>", body, flags=re.S)
    if len(parts) < 5 or any(t.strip() for t in parts[::2]):
        raise Unsupported
    rows = []
    for part in parts[1::2]:
        cols = re.split(r"<td>(.*?)</td>", part, flags=re.S)
        if len(cols) < 5 or any(t.strip() for t in cols[::2]):
            raise Unsupported
        cells = [display(cell) for cell in cols[1::2]]
        if any("|" in cell or "\n" in cell for cell in cells) or (
            rows and len(cells) != len(rows[0])
        ):
            raise Unsupported
        rows.append(cells)
    rows.insert(1, ["---"] * len(rows[0]))
    return (
        display(match[1])
        + "\n\n"
        + "\n".join("| " + " | ".join(row) + " |" for row in rows)
    )


def calculated_content(program, q, raw):
    """Resolve the total only from a fixed field and keep option identity across pages."""
    if not program or not program.enabled or not program.active:
        return None
    c = program.compiler
    parser = Expression(
        program.fields(), lambda qid, cid: _entry_source(c, qid, cid), program.constants
    )
    try:
        if raw.get("QuestionType") == "DB" and raw.get("Selector") == "TB":
            if "$e{" not in q.raw_text or re.search(
                r'<(?!/?(?:div|tbody|tr|td|table|span)>|table class="UserTable">'
                r'|span style="line-height: [0-9.]+px;">)',
                q.raw_text,
            ):
                return None
            text = _table(q.raw_text) if "<table" in q.raw_text else display(q.raw_text)
            return replace(q, raw_text=_render(text, parser)), raw, None
        if (
            raw.get("QuestionType") != "CS"
            or raw.get("SubSelector") != "TX"
            or raw.get("Selector") not in ("VR", "HR", "VRTL", "HRTL")
            or not q.validation
            or q.validation.type != "ChoicesTotal"
            or raw.get("Randomization")
            or raw.get("ChoiceRandomization")
            or raw.get("AnswerRandomization")
            or raw.get("QuestionJS")
            or not isinstance(raw.get("Choices"), dict)
            or not q.choices
            or any(
                not isinstance(v, dict) or v.keys() - {"Display"}
                for v in raw["Choices"].values()
            )
            or [x.id for x in q.choices] != list(map(str, raw.get("ChoiceOrder") or []))
            or len(q.choices) != len(raw["Choices"])
        ):
            return None
        settings = q.validation.raw
        match = re.fullmatch(_FIELD, str(settings.get("ChoiceTotal")))
        if not match or match[1] not in parser.fields:
            return None
        domain = c.guaranteed_field_domains.get(match[1])
        if (
            not domain
            or len(domain) != 1
            or not isinstance(next(iter(domain)), str)
            or not re.fullmatch(r"[1-9][0-9]{0,11}", next(iter(domain)))
        ):
            return None
        labels = {}
        for choice in q.choices:
            if (
                not isinstance(choice.text, str)
                or not re.fullmatch("[0-9]+", choice.id)
                or re.search(r"<(?!hr\s*/?>)", choice.text, re.I)
            ):
                return None
            label = _render(display(choice.text), parser)
            if not label:
                return None
            labels["choice_" + choice.id] = label
        if len(labels) != len(q.choices):
            return None
        updated = dict(settings, ChoiceTotal=next(iter(domain)))
        normalized = dict(raw)
        axis = raw.get("Labels")
        if isinstance(axis, dict) and all(
            isinstance(key, str) and value == {"Display": "Click to write Label " + key}
            for key, value in axis.items()
        ):
            normalized.pop("Labels")
        return (
            replace(q, validation=replace(q.validation, raw=updated)),
            normalized,
            labels,
        )
    except Unsupported:
        return None
