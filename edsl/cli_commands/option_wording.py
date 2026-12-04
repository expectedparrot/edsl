"""Locate Jinja comparisons that may need review after a choice label changes."""

from jinja2 import TemplateSyntaxError, nodes

from edsl.utilities.jinja import make_environment


def _reads_answer(expression, name):
    for node in (expression, *expression.find_all((nodes.Getattr, nodes.Getitem))):
        if isinstance(node, nodes.Getattr):
            key = node.attr
        elif isinstance(node, nodes.Getitem) and isinstance(node.arg, nodes.Const):
            key = node.arg.value
        else:
            continue
        if key == "answer" and isinstance(node.node, nodes.Name) and node.node.name == name:
            return True
    return False


def _contains_label(expression, label):
    return any(isinstance(node, nodes.Const) and node.value == label
               for node in (expression, *expression.find_all(nodes.Const)))


def _visible_templates(item):
    for field in ("question_text", "text", "question_options"):
        value = item.get(field)
        if isinstance(value, str):
            yield field, value
        elif isinstance(value, list):
            for i, option in enumerate(value):
                if isinstance(option, str):
                    yield f"{field}[{i}]", option


def option_wording_reviews(items, question, label):
    """Identify fields and lines, preserving authored templates for the editor."""
    env = make_environment()
    findings = []
    for item in items:
        for field, text in _visible_templates(item):
            if "{{" not in text and "{%" not in text:
                continue
            location = {"item": item.get("question_name") or item.get("name"), "field": field}
            try:
                template = env.parse(text)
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
                    elif ((isinstance(left, nodes.Name) and left.name in aliases and _contains_label(right, label))
                          or (isinstance(right, nodes.Name) and right.name in aliases and _contains_label(left, label))):
                        findings_by_line.setdefault(comparison.lineno, "possible_alias_comparison")
                    left = right
            findings.extend({**location, "line": line, "reason": reason}
                            for line, reason in sorted(findings_by_line.items()))
    return findings
