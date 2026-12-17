"""The Rule class defines a rule for determining the next question presented to an agent.

The key component is an expression specifiying the logic of the rule, which can include any combination of logical operators ('and', 'or', 'not'), e.g.:

.. code-block:: python

    "{{ q1.answer }} == 'yes' or {{ q2.answer }} == 'no'"

The expression must be about questions "before" the current question.

Only one rule should apply at each priority level.
If multiple rules apply, the one with the highest priority is used.
If there are conflicting rules, an exception is raised.

If no rule is specified, the next question is given as the default.
When a question is added with index, it is always given a rule the next question is index + 1, but
with a low (-1) priority.
"""

import ast
import random
from functools import lru_cache
from typing import Any, Union
from collections import defaultdict


# from rich import print
from simpleeval import EvalWithCompoundTypes

from ..exceptions import SurveyError
from ..exceptions import (
    SurveyRuleCannotEvaluateError,
    SurveyRuleRefersToFutureStateError,
    SurveyRuleReferenceInRuleToUnknownQuestionError,
    SurveyRuleSendsYouBackwardsError,
    SurveyRuleSkipLogicSyntaxError,
)

from ..base import EndOfSurvey
from ...utilities import extract_variable_names, remove_edsl_version


@lru_cache(maxsize=256)
def _routing_template(expression):
    """Share compiled sandboxed templates across repeated page guards.

    Each evaluation supplies a fresh render context. Caching a result would
    retain participant data and get edits and random draws wrong.
    """
    from ...utilities.jinja import safe_template

    return safe_template(expression)


class QuestionIndex:
    def __set_name__(self, owner, name):
        self.name = f"_{name}"

    def __get__(self, obj, objtype=None):
        return getattr(obj, self.name)

    def __set__(self, obj, value):
        if not isinstance(value, (int, EndOfSurvey.__class__)):
            raise SurveyError(f"{self.name} must be an integer or EndOfSurvey")
        if self.name == "_next_q" and isinstance(value, int):
            current_q = getattr(obj, "_current_q")
            if value <= current_q:
                raise SurveyError("next_q must be greater than current_q")
        setattr(obj, self.name, value)


class Rule:
    """The Rule class defines a "rule" for determining the next question present."""

    current_q = QuestionIndex()
    next_q = QuestionIndex()

    def __init__(
        self,
        current_q: int,
        expression: str,
        next_q: Union[int, EndOfSurvey.__class__],
        question_name_to_index: dict[str, int],
        priority: int,
        before_rule: bool = False,
        block_exit: bool = False,
        prior_answers: tuple[str, ...] = (),
    ):
        """Represent a rule for determining the next question presented to an agent.

        Questions are represented by int indices.

        :param current_q: The question at which the rule is potentially applied.
        :param expression: A string that evaluates to true or false. If true, then next_q is next.
        :param next_q: The next question if the expression is true.
        :param question_name_to_index: A dictionary mapping question names to indices.
        :param priority: An integer that determines which rule is applied, if multiple rules apply.
        """
        self.current_q = current_q
        self.expression = expression
        self.next_q = next_q
        self.question_name_to_index = question_name_to_index
        self.priority = priority
        self.before_rule = before_rule
        self.block_exit = block_exit
        if not isinstance(prior_answers, (list, tuple)) or not all(isinstance(n, str) for n in prior_answers):
            raise SurveyError("prior_answers must be a sequence of question names.")
        self.prior_answers = tuple(dict.fromkeys(prior_answers))

        if not self.next_q == EndOfSurvey:
            if self.next_q <= self.current_q:
                raise SurveyRuleSendsYouBackwardsError

        if not self.next_q == EndOfSurvey and self.current_q > self.next_q:
            raise SurveyRuleSendsYouBackwardsError(
                f"current_q: {self.current_q}, next_q: {self.next_q}"
            )

        # Cache AST trees and extracted variables by expression string
        if not hasattr(Rule, "_expression_cache"):
            Rule._expression_cache = {}

        if self.expression in Rule._expression_cache:
            # Use cached AST and extracted names
            self.ast_tree, extracted_question_names = Rule._expression_cache[
                self.expression
            ]
        else:
            # Parse and extract for the first time
            try:
                self.ast_tree = ast.parse(self.expression)
            except SyntaxError:
                raise SurveyRuleSkipLogicSyntaxError(
                    f"The expression {self.expression} is not valid Python syntax."
                )

            extracted_question_names = extract_variable_names(self.ast_tree)
            # Jinja renders references inside Python string literals too. Python's
            # AST alone treats these as constants and misses their dependencies.
            if any(isinstance(node, ast.Constant) and isinstance(node.value, str)
                   and "{{" in node.value for node in ast.walk(self.ast_tree)):
                from jinja2.meta import find_undeclared_variables
                from ...utilities.jinja import make_environment

                template = make_environment().parse(self.expression)
                embedded = find_undeclared_variables(template)
                extracted_question_names.extend(sorted(embedded - set(extracted_question_names)))

            # Cache for future use
            Rule._expression_cache[self.expression] = (
                self.ast_tree,
                extracted_question_names,
            )

        # make sure all the variables in the expression are known questions
        context_names = {"agent", "persona", "scenario"}
        invalid_question_names = [
            q
            for q in extracted_question_names
            if q not in question_name_to_index and q not in context_names
        ]
        if invalid_question_names:
            available_questions = list(question_name_to_index.keys())
            raise SurveyRuleReferenceInRuleToUnknownQuestionError(
                f"Rule expression references unknown question name(s): {invalid_question_names}. "
                f"Available question names in this survey: {available_questions}. "
                f"Rule expression: '{expression}'"
            )

        # Store extracted question names for minimal serialization
        self._extracted_question_names = extracted_question_names

        # get the indices of the questions mentioned in the expression
        self.named_questions_by_index = [
            question_name_to_index[q]
            for q in extracted_question_names
            if q in question_name_to_index
        ]

        if self.prior_answers:
            from ..block_order import _guarded_answer, skips_only_itself

            if not skips_only_itself(self) or self.block_exit:
                raise SurveyError("prior_answers applies only to skipping the current question.")
            for name in self.prior_answers:
                if (
                    name not in question_name_to_index or question_name_to_index[name] >= current_q
                    or not _guarded_answer(self, name)
                ):
                    raise SurveyError(
                        f"prior_answers needs a guarded read of an earlier question {name!r}. "
                        "Use {{ name.answer if name else None }} for every read."
                    )

        # A rule should only refer to questions that have already been asked.
        # so the named questions in the expression should not be higher than the current question
        if self.named_questions_by_index:
            if max(self.named_questions_by_index) > self.current_q:
                print(
                    "A rule refers to a future question, the answer to which would not be available here."
                )
                raise SurveyRuleRefersToFutureStateError

        if not self._is_jinja2_expression() and (
            referenced_questions := self._prior_question_is_in_expression()
        ):
            import warnings

            old_expression = self.expression
            self.expression = self._convert_legacy_expression(referenced_questions)
            warnings.warn(
                f"This uses the old syntax! Converting to Jinja2 style with {{ }}.\nOld expression: {old_expression}\nNew expression: {self.expression}"
            )

    def _checks(self):
        pass

    def to_dict(self, add_edsl_version=True, include_question_name_to_index=True):
        """Convert the rule to a dictionary for serialization.

        >>> r = Rule.example()
        >>> r.to_dict()
        {'current_q': 1, 'expression': "{{ q1.answer }} == 'yes'", 'next_q': 2, 'priority': 0, 'question_name_to_index': {'q1': 1}, 'before_rule': False}

        >>> r.to_dict(include_question_name_to_index=False)
        {'current_q': 1, 'expression': "{{ q1.answer }} == 'yes'", 'next_q': 2, 'priority': 0, 'before_rule': False}
        """
        result = {
            "current_q": self.current_q,
            "expression": self.expression,
            "next_q": "EndOfSurvey" if self.next_q == EndOfSurvey else self.next_q,
            "priority": self.priority,
        }
        if include_question_name_to_index:
            result["question_name_to_index"] = self.question_name_to_index
        result["before_rule"] = self.before_rule
        if self.block_exit:
            result["block_exit"] = True
        if self.prior_answers:
            result["prior_answers"] = list(self.prior_answers)
        return result

    @classmethod
    @remove_edsl_version
    def from_dict(self, rule_dict):
        """Create a rule from a dictionary."""
        if rule_dict["next_q"] == "EndOfSurvey":
            rule_dict["next_q"] = EndOfSurvey

        if "before_rule" not in rule_dict:
            rule_dict["before_rule"] = False

        # Handle backwards compatibility for older serialized rules
        # that may not have question_name_to_index
        if "question_name_to_index" not in rule_dict:
            rule_dict["question_name_to_index"] = {}

        return Rule(
            current_q=rule_dict["current_q"],
            expression=rule_dict["expression"],
            next_q=rule_dict["next_q"],
            priority=rule_dict["priority"],
            question_name_to_index=rule_dict["question_name_to_index"],
            before_rule=rule_dict["before_rule"],
            block_exit=rule_dict.get("block_exit", False),
            prior_answers=rule_dict.get("prior_answers", ()),
        )

    def __repr__(self):
        """Pretty-print the rule."""
        return f'Rule(current_q={self.current_q}, expression="{self.expression}", next_q={self.next_q}, priority={self.priority}, question_name_to_index={self.question_name_to_index}, before_rule={self.before_rule})'

    def __str__(self):
        """Return a string representation of the rule."""
        return self.__repr__()

    @property
    def question_index_to_name(self):
        """Reverse the dictionary do we can look up questions by name.

        >>> r = Rule.example()
        >>> r.question_index_to_name
        {1: 'q1'}

        """
        return {v: k for k, v in self.question_name_to_index.items()}

    def show_ast_tree(self):
        """Pretty-print the AST tree to the terminal.

        >>> r = Rule.example()
        >>> r.show_ast_tree()
        Module(...)
        """
        print(
            ast.dump(
                self.ast_tree, annotate_fields=True, indent=4, include_attributes=True
            )
        )

    def _prior_question_is_in_expression(self) -> set:
        """Find question references, excluding literals and called function names."""
        return set(self._extracted_question_names).intersection(
            self.question_name_to_index
        )

    def _convert_legacy_expression(self, referenced_questions: set[str]) -> str:
        """Wrap exact AST source spans without modifying the cached tree or literals."""
        references = []

        def visit(node):
            if isinstance(node, ast.Call):
                # Match extract_variable_names: the called function is not a
                # question reference, even when a question has the same name.
                for argument in node.args:
                    visit(argument)
                for keyword in node.keywords:
                    visit(keyword.value)
            elif (
                isinstance(node, ast.Attribute)
                and node.attr == "answer"
                and isinstance(node.value, ast.Name)
                and node.value.id in referenced_questions
            ):
                references.append((node, node.value.id))
            elif isinstance(node, ast.Name) and node.id in referenced_questions:
                references.append((node, node.id))
            else:
                for child in ast.iter_child_nodes(node):
                    visit(child)

        visit(self.ast_tree)

        # AST column offsets count UTF-8 bytes, not characters. Work in bytes so
        # non-ASCII literals before a reference do not shift its replacement.
        source = self.expression.encode("utf-8")
        line_offsets = [0]
        for line in source.splitlines(keepends=True):
            line_offsets.append(line_offsets[-1] + len(line))
        replacements = [
            (
                line_offsets[node.lineno - 1] + node.col_offset,
                line_offsets[node.end_lineno - 1] + node.end_col_offset,
                f"{{{{ {name}.answer }}}}".encode("utf-8"),
            )
            for node, name in references
        ]
        # Work backwards so inserted text is never revisited or shifts a span.
        for start, end, replacement in sorted(replacements, reverse=True):
            source = source[:start] + replacement + source[end:]
        return source.decode("utf-8")

    def _is_jinja2_expression(self):
        """Check if the expression is a Jinja2 expression."""
        return "{{" in self.expression and "}}" in self.expression

    def evaluate(self, current_info_env: dict[int, Any]):
        """Compute the value of the expression, given a dictionary of known questions answers.

        :param current_info_env: A dictionary mapping question, scenario, and agent names to their values.

        If the expression cannot be evaluated, it raises a CannotEvaluate exception.

        >>> r = Rule.example()
        >>> r.evaluate({'q1.answer' : 'yes'})
        True
        >>> r.evaluate({'q1.answer' : 'no'})
        False

        >>> r = Rule.example(jinja2=True)
        >>> r.evaluate({'q1.answer' : 'yes'})
        True

        >>> r = Rule.example(jinja2=True)
        >>> r.evaluate({'q1.answer' : 'This is q1'})
        False

        >>> import warnings
        >>> with warnings.catch_warnings(record=True) as w:
        ...     expression = "q1 == 'yes'"
        ...     r = Rule(current_q=1, expression=expression, next_q=2, question_name_to_index={"q1": 1}, priority=0)
        ...     result = r.evaluate({'q1.answer' : 'yes'})
        ...     assert len(w) == 1  # Verify warning was issued
        ...     assert result == True
        """
        from ..._persona_aliases import add_persona_alias

        def jinja_ize_dictionary(dictionary):
            """Convert a dictionary to a Jinja2 dictionary.

            Keys must be either:
            - 'agent'
            - 'scenario'
            - A valid question name from question_name_to_index

            For question keys, the value is wrapped in an 'answer' subdictionary.

            Examples:
            >>> d = jinja_ize_dictionary({'q1': 'yes'}, {'q1': 1})
            >>> d['q1']['answer']
            'yes'

            >>> d = jinja_ize_dictionary({'agent': 'friendly'}, {'q1': 1})
            >>> d['agent']
            'friendly'
            """
            jinja_dict = defaultdict(dict)

            def format_value_for_python(value):
                """Format a value for safe use in Python expressions."""
                if isinstance(value, str):
                    # Use repr() to properly escape strings for Python
                    return repr(value)
                else:
                    # For non-strings, return as-is (numbers, booleans, etc.)
                    return value

            for key, value in dictionary.items():
                # Scenario and agent values are rendered RAW so the documented
                # quoting pattern works:
                #     "'{{ scenario.x }}' == 'BC'"   (outer quotes in template)
                # `add_rule` validation only accepts the outer-quote form for
                # scenario/agent references (without them it treats "scenario"
                # as an unknown question name). If we repr()'d the value here,
                # the template would render to "''BC'' == 'BC'" which is
                # invalid Python.
                if "agent." in key:
                    jinja_dict["agent"][key.split(".")[1]] = value
                    continue

                if "scenario." in key:
                    jinja_dict["scenario"][key.split(".")[1]] = value
                    continue

                # Question answers use the bare-template form ({{ q1.answer }})
                # and rely on repr() to add Python string quoting around string
                # values so the rendered expression is valid Python.
                formatted_value = format_value_for_python(value)

                # O(1) lookup instead of O(n) scan over all question names
                if key in self.question_name_to_index:
                    jinja_dict[key]["answer"] = formatted_value
                elif "." in key:
                    passed_name, value_type = key.split(".", 1)
                    if passed_name in self.question_name_to_index:
                        jinja_dict[passed_name][value_type] = formatted_value

            if "persona" not in self.question_name_to_index:
                add_persona_alias(jinja_dict)
            return jinja_dict

        def substitute_in_answers(expression, current_info_env):
            """Take the dictionary of answers and substitute them into the expression."""

            if "{{" in expression and "}}" in expression:
                # For Jinja2 templates, use the original values without pre-processing
                template_expression = _routing_template(self.expression)
                jinja_dict = jinja_ize_dictionary(current_info_env)
                to_evaluate = template_expression.render(jinja_dict)
            else:
                # Question references were converted to Jinja in __init__.
                # Constant expressions and function calls need no substitution.
                to_evaluate = expression

            return to_evaluate

        # breakpoint()

        try:
            to_evaluate = substitute_in_answers(self.expression, current_info_env)
        except Exception as e:
            msg = f"""Exception in evaluation: {e}. The expression is: {self.expression}. The current info env trying to substitute in is: {current_info_env}. Template rendering failed before substitution could complete."""
            raise SurveyRuleCannotEvaluateError(msg)

        random_functions = {
            "randint": random.randint,
            "choice": random.choice,
            "random": random.random,
            "uniform": random.uniform,
            # Add any other random functions you want to allow
        }

        try:
            return EvalWithCompoundTypes(functions=random_functions).eval(to_evaluate)
        except Exception as e:
            msg = f"""Exception in evaluation: {e}. The expression is: {self.expression}. The current info env trying to substitute in is: {current_info_env}. After the substition, the expression was: {to_evaluate}."""
            raise SurveyRuleCannotEvaluateError(msg)

    @classmethod
    def example(cls, jinja2=False, bad=False):
        if jinja2:
            # a rule written in jinja2 style with {{ }}
            expression = "{{ q1.answer }} == 'yes'"
        else:
            expression = "{{ q1.answer }} == 'yes'"

        if bad and jinja2:
            # a rule written in jinja2 style with {{ }} but with a 'bad' expression
            expression = "{{ q1 }} == 'This is q1'"

        if bad and not jinja2:
            expression = "{{ q1.answer }} == 'This is q1'"

        r = Rule(
            current_q=1,
            expression=expression,
            next_q=2,
            question_name_to_index={"q1": 1},
            priority=0,
        )
        return r


if __name__ == "__main__":
    import doctest

    doctest.testmod(optionflags=doctest.ELLIPSIS)
