"""Small authoring notation compiled to data-only WorkflowExpressions.

Python's parser supplies syntax nodes only. Nothing is evaluated as Python;
attributes, arbitrary calls, comprehensions and executable code are rejected.
"""

import ast
import json
from .definition import WorkflowExpression as E


def format_expression(expression):
    """Readable scoring formulas; unsupported syntax keeps its full definition."""
    if not isinstance(expression, E):
        return json.dumps(expression, ensure_ascii=False)
    op, args, options = expression.op, expression.args, expression.options
    if op == "literal" and not options:
        return json.dumps(args[0], ensure_ascii=False)
    symbols = {
        "add": "+",
        "subtract": "-",
        "multiply": "*",
        "divide": "/",
        "equals": "==",
        "at_most": "<=",
        "at_least": ">=",
    }
    if op in symbols and not options:
        return (
            f"({format_expression(args[0])} {symbols[op]} {format_expression(args[1])})"
        )
    if op in {"step_answer", "step_outputs"} and set(options) == {
        "step_name",
        "question_name",
    }:
        name = "answer" if op == "step_answer" else "answers"
        return f'{name}({json.dumps(options["step_name"])}, {json.dumps(options["question_name"])})'
    if op == "submission_value" and not options:
        return "value"
    if op == "map_submissions" and set(options) == {"question_name"}:
        source = args[0]
        if (
            isinstance(source, E)
            and source.op == "step_submissions"
            and set(source.options) == {"step_name"}
        ):
            return f'map_answers({json.dumps(source.options["step_name"])}, {json.dumps(options["question_name"])}, {format_expression(args[1])})'
    functions = {
        "sum",
        "mean",
        "median",
        "minimum",
        "maximum",
        "range",
        "all_equal",
        "count_value",
        "if_else",
        "length",
        "contains",
        "absolute",
    }
    if op in functions and not options:
        return (
            ("abs" if op == "absolute" else op)
            + "("
            + ", ".join(format_expression(a) for a in args)
            + ")"
        )
    return json.dumps(expression.to_dict(), ensure_ascii=False)


def parse_expression(text):
    def strings(nodes, count):
        if len(nodes) != count or any(
            not isinstance(n, ast.Constant) or not isinstance(n.value, str)
            for n in nodes
        ):
            raise ValueError("Source names must be quoted strings")
        return [n.value for n in nodes]

    def convert(node, mapped=False):
        if isinstance(node, ast.Constant) and type(node.value) in (
            int,
            float,
            str,
            bool,
        ):
            return E("literal", (node.value,))
        if isinstance(node, ast.Name) and node.id == "value" and mapped:
            return E("submission_value")
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return E("subtract", (0, convert(node.operand, mapped)))
        binary = {
            ast.Add: "add",
            ast.Sub: "subtract",
            ast.Mult: "multiply",
            ast.Div: "divide",
        }
        if isinstance(node, ast.BinOp) and type(node.op) in binary:
            return E(
                binary[type(node.op)],
                (convert(node.left, mapped), convert(node.right, mapped)),
            )
        comparisons = {ast.Eq: "equals", ast.LtE: "at_most", ast.GtE: "at_least"}
        if (
            isinstance(node, ast.Compare)
            and len(node.ops) == 1
            and type(node.ops[0]) in comparisons
        ):
            return E(
                comparisons[type(node.ops[0])],
                (convert(node.left, mapped), convert(node.comparators[0], mapped)),
            )
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and not node.keywords
        ):
            name = node.func.id
            if name in {"answer", "answers"}:
                step, question = strings(node.args, 2)
                return E(
                    "step_answer" if name == "answer" else "step_outputs",
                    options={"step_name": step, "question_name": question},
                )
            if name == "map_answers" and len(node.args) == 3 and not mapped:
                step, question = strings(node.args[:2], 2)
                return E(
                    "map_submissions",
                    (
                        E("step_submissions", options={"step_name": step}),
                        convert(node.args[2], True),
                    ),
                    {"question_name": question},
                )
            functions = {
                n: n
                for n in (
                    "sum",
                    "mean",
                    "median",
                    "minimum",
                    "maximum",
                    "range",
                    "all_equal",
                    "count_value",
                    "if_else",
                    "length",
                    "contains",
                )
            }
            functions["abs"] = "absolute"
            if name in functions:
                return E(functions[name], tuple(convert(n, mapped) for n in node.args))
        raise ValueError(
            f"Unsupported expression syntax: {ast.dump(node, include_attributes=False)}"
        )

    if len(text) > 10000:
        raise ValueError("Expression exceeds 10000 characters")
    try:
        return convert(ast.parse(text, mode="eval").body)
    except (SyntaxError, RecursionError) as exc:
        raise ValueError("Invalid expression syntax") from exc
