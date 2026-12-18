"""Locate Jinja comparisons that may need review after a choice label changes."""

from collections import Counter

from jinja2 import TemplateSyntaxError, nodes

from edsl.utilities.jinja import make_environment


def _direct_answer(node, name):
    if isinstance(node, nodes.Getattr):
        key = node.attr
    elif isinstance(node, nodes.Getitem) and isinstance(node.arg, nodes.Const):
        key = node.arg.value
    else:
        return False
    return key == "answer" and isinstance(node.node, nodes.Name) and node.node.name == name


def _reads_answer(expression, name):
    return any(_direct_answer(node, name) for node in
               (expression, *expression.find_all((nodes.Getattr, nodes.Getitem))))


def _reads_alias(expression, aliases):
    return any(isinstance(node, nodes.Name) and node.name in aliases
               for node in (expression, *expression.find_all(nodes.Name)))


def _contains_label(expression, label):
    return any(isinstance(node, nodes.Const) and node.value == label
               for node in (expression, *expression.find_all(nodes.Const)))


def _editable_literals(template, question, label, checkbox):
    """Only direct comparisons on an unshadowed answer or a single top-level alias."""
    bindings = Counter(node.name for node in template.find_all(nodes.Name) if node.ctx != "load")
    if question in bindings or any(template.find_all((nodes.Import, nodes.FromImport, nodes.Macro,
                                                       nodes.Extends, nodes.Block, nodes.CallBlock))):
        return
    aliases = set()

    def is_answer(node):
        return _direct_answer(node, question) or isinstance(node, nodes.Name) and node.name in aliases

    for statement in template.body:
        for comparison in statement.find_all(nodes.Compare):
            if len(comparison.ops) != 1:
                continue
            operand, = comparison.ops
            left, right = comparison.expr, operand.expr
            candidates = []
            if operand.op in ("eq", "ne"):
                if is_answer(left):
                    candidates = [right]
                elif is_answer(right):
                    candidates = [left]
            elif operand.op in ("in", "notin"):
                if is_answer(left) and isinstance(right, (nodes.List, nodes.Tuple)):
                    candidates = right.items
                elif checkbox and is_answer(right):
                    candidates = [left]
            for candidate in candidates:
                if isinstance(candidate, nodes.Const) and candidate.value == label:
                    yield candidate
        if (isinstance(statement, nodes.Assign) and isinstance(statement.target, nodes.Name)
                and bindings[statement.target.name] == 1 and _direct_answer(statement.node, question)):
            aliases.add(statement.target.name)


def _rewrite(env, text, template, question, old, new, checkbox):
    targets = set(map(id, _editable_literals(template, question, old, checkbox)))
    if not targets:
        return text, []
    # Jinja's tree has line numbers but no column spans. Mark matching string
    # tokens in a throwaway parse to locate their exact source ranges. Give up
    # if lexer normalization (e.g. whitespace trimming) obscures an offset.
    pos = 0
    parts = []
    spans = {}
    for _, kind, raw in env.lex(text):
        if not text.startswith(raw, pos):
            return text, []
        value = raw
        if kind == "string":
            marker = f"__edsl_choice_{pos}__"
            spans[marker] = (pos, pos + len(raw))
            value = repr(marker)
        parts.append(value)
        pos += len(raw)
    try:
        marked = env.parse("".join(parts) + text[pos:])
    except TemplateSyntaxError:
        return text, []
    literals = list(template.find_all(nodes.Const))
    marked_literals = list(marked.find_all(nodes.Const))
    if len(literals) != len(marked_literals):
        return text, []
    edits = []
    for original, tagged in zip(literals, marked_literals):
        if id(original) in targets and isinstance(tagged.value, str) and tagged.value in spans:
            edits.append((*spans[tagged.value], original.lineno))
            original.value = new
    result = text
    for start, end, _ in sorted(edits, reverse=True):
        result = result[:start] + repr(new) + result[end:]
    # Prove the resulting template has exactly the intended semantic changes.
    try:
        actual = env.parse(result)
    except TemplateSyntaxError:
        return text, []
    if actual != template:
        return text, []
    return result, sorted({line for _, _, line in edits})


def _visible_templates(item):
    for field in ("question_text", "text", "question_options"):
        value = item.get(field)
        if isinstance(value, str):
            yield field, None, value
        elif isinstance(value, list):
            for i, option in enumerate(value):
                if isinstance(option, str):
                    yield field, i, option


def rename_option_wording(items, question, label, new, *, checkbox):
    """Edit verified comparison literals and report comparisons still needing review."""
    env = make_environment()
    changes, findings = [], []
    for item in items:
        for field, index, text in _visible_templates(item):
            if "{{" not in text and "{%" not in text:
                continue
            location = {"item": item.get("question_name") or item.get("name"), "field": field if index is None else f"{field}[{index}]"}
            try:
                template = env.parse(text)
                rewritten, lines = _rewrite(env, text, template, question, label, new, checkbox)
                if lines:
                    if index is None:
                        item[field] = rewritten
                    else:
                        item[field][index] = rewritten
                    changes.extend({**location, "line": line} for line in lines)
                # The trial rewrite uses its own expected syntax tree. Inspect
                # the actual saved source when identifying outstanding checks.
                template = env.parse(rewritten)
            except TemplateSyntaxError as exc:
                findings.append({**location, "line": exc.lineno, "reason": "template_syntax_error"})
                continue
            # A local template variable can hold the earlier answer. Assignments
            # may be scoped or overwritten, so report such matches for review.
            aliases = {
                node.target.name for node in template.find_all(nodes.Assign)
                if isinstance(node.target, nodes.Name) and _reads_answer(node.node, question)
            }
            findings_by_line = {}
            for comparison in template.find_all(nodes.Compare):
                left = comparison.expr
                for operand in comparison.ops:
                    right = operand.expr
                    if ((_reads_answer(left, question) and _contains_label(right, label))
                            or (_reads_answer(right, question) and _contains_label(left, label))):
                        findings_by_line[comparison.lineno] = "answer_label_comparison"
                    elif ((_reads_alias(left, aliases) and _contains_label(right, label))
                          or (_reads_alias(right, aliases) and _contains_label(left, label))):
                        findings_by_line.setdefault(comparison.lineno, "possible_alias_comparison")
                    left = right
            findings.extend({**location, "line": line, "reason": reason}
                            for line, reason in sorted(findings_by_line.items()))
    return changes, findings
