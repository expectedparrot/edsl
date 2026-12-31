from __future__ import annotations
import copy
import itertools
import random
from typing import Optional, List, Callable, TYPE_CHECKING, Union
from jinja2 import Environment, meta
from jinja2.exceptions import SecurityError
from .._persona_aliases import add_persona_alias
from ..utilities.jinja import (
    make_environment,
    make_native_environment,
    require_sandbox,
)

if TYPE_CHECKING:
    from .question_base import QuestionBase
    from ..scenarios import ScenarioList


class TemplateRenderer:
    """Helper class for rendering Jinja2 templates with nested variable support.

    This class handles the rendering of template strings, supporting nested templates
    up to a maximum nesting level to prevent infinite recursion.
    """

    def __init__(self, max_nesting: int = 10, jinja_env: Optional[Environment] = None):
        """Initialize the template renderer.

        Args:
            max_nesting: Maximum allowed nesting levels for template rendering
            jinja_env: Optional Jinja2 Environment to use for rendering
        """
        self.max_nesting = max_nesting
        self.jinja_env = (
            require_sandbox(jinja_env) if jinja_env is not None else make_environment()
        )

    @staticmethod
    def has_jinja_syntax(template_str: str) -> bool:
        """Check if the template string contains any Jinja2 syntax.

        Args:
            template_str: The template string to check

        Returns:
            True if there is Jinja2 syntax (variables, expressions, statements), False otherwise
        """
        if not isinstance(template_str, str):
            return False
        # Check for Jinja2 delimiters
        return "{{" in template_str or "{%" in template_str or "{#" in template_str

    def has_unrendered_variables(self, template_str: str) -> bool:
        """Check if the template string has any unrendered variables.

        Args:
            template_str: The template string to check

        Returns:
            True if there are unrendered variables, False otherwise
        """
        if not isinstance(template_str, str):
            return False
        ast = self.jinja_env.parse(template_str)
        return bool(meta.find_undeclared_variables(ast))

    def render_string(
        self, value: str, replacement_dict: dict, exception_class: type = Exception
    ) -> str:
        """Render a template string with the replacement dictionary.

        Handles nested template variables by recursively rendering until all
        variables are resolved or max nesting is reached.

        Args:
            value: The template string to render
            replacement_dict: Dictionary of values to substitute
            exception_class: Exception class to raise on max nesting exceeded

        Returns:
            The rendered string

        Raises:
            exception_class: If template nesting exceeds max_nesting levels
        """
        if value is None or not isinstance(value, str):
            return value

        try:
            result = value
            nesting_count = 0

            # Render at least once if there's any Jinja2 syntax, then continue while there are unrendered variables
            should_render = self.has_jinja_syntax(result)

            if not should_render:
                return result
            from ..utilities.verbatim import CONTEXT_KEY, VerbatimFragments

            fragments = VerbatimFragments()
            while should_render:
                if nesting_count >= self.max_nesting:
                    raise exception_class(
                        f"Template rendering exceeded {self.max_nesting} levels of nesting. "
                        f"Current value: {result}"
                    )

                template = self.jinja_env.from_string(result)
                new_result = template.render(replacement_dict, **{CONTEXT_KEY: fragments})
                if new_result == result:  # Break if no changes made
                    break
                result = new_result
                nesting_count += 1

                # After first render, only continue if there are unrendered variables
                should_render = self.has_unrendered_variables(result)

            return fragments.restore(result)
        except SecurityError:
            raise
        except exception_class:  # type: ignore[misc]
            raise
        except Exception:
            import warnings

            warnings.warn("Failed to render string: " + value)
            return value


class QuestionBaseGenMixin:
    """Mixin for QuestionBase.

    This mostly has functions that are used to generate new questions from existing ones.

    """

    # Maximum allowed nesting levels for template rendering
    MAX_NESTING = 10

    def copy(self) -> QuestionBase:
        """Return a deep copy of the question.

        >>> from edsl.questions import QuestionFreeText
        >>> q = QuestionFreeText(question_name = "color", question_text = "What is your favorite color?")
        >>> q2 = q.copy()
        >>> q2.question_name
        'color'

        """
        return copy.deepcopy(self)

    def option_permutations(self) -> list[QuestionBase]:
        """Return a list of questions with all possible permutations of the options.

        >>> from edsl.questions import QuestionMultipleChoice as Q
        >>> len(Q.example().option_permutations())
        24
        """

        if not hasattr(self, "question_options"):
            return [self]

        questions = []
        for index, permutation in enumerate(
            itertools.permutations(self.question_options)
        ):
            question = copy.deepcopy(self)
            question.question_options = list(permutation)
            question.question_name = f"{self.question_name}_{index}"
            questions.append(question)
        return questions

    def draw(
        self,
        random_seed: Optional[int] = None,
        random_instance: Optional["random.Random"] = None,
        pin_options: Optional[List] = None,
    ) -> "QuestionBase":
        """Return a new question with a randomly selected permutation of the options.

        If the question has no options, returns a copy of the original question.

        Args:
            random_seed: Optional seed for reproducible randomization
            random_instance: Optional random.Random instance for randomization.
                If both random_seed and random_instance are provided, random_instance takes precedence.
            pin_options: Optional list of option values that should remain at their
                original positions and not be shuffled.

        >>> from edsl.questions import QuestionMultipleChoice as Q
        >>> q = Q.example()
        >>> drawn = q.draw()
        >>> len(drawn.question_options) == len(q.question_options)
        True
        >>> q is drawn
        False
        """

        if not hasattr(self, "question_options"):
            return copy.deepcopy(self)

        # Dynamic options are rendered from prior answers at interview time,
        # e.g. ``{{ available_options.answer }}``. Before those answers exist,
        # the value is a template string rather than an option collection.
        # Sampling it here would shuffle individual characters and create an
        # invalid question, so preserve it for runtime rendering.
        if not isinstance(self.question_options, list):
            return copy.deepcopy(self)

        # Use provided random instance or create one with seed
        if random_instance is not None:
            rng = random_instance
        elif random_seed is not None:
            rng = random.Random(random_seed)
        else:
            rng = random

        question = copy.deepcopy(self)

        if pin_options:
            # Record positions of pinned options
            pinned = {
                i: v for i, v in enumerate(self.question_options) if v in pin_options
            }
            # Collect non-pinned options
            non_pinned = [v for v in self.question_options if v not in pin_options]
            # Shuffle only non-pinned options
            non_pinned = list(rng.sample(non_pinned, len(non_pinned)))
            # Reconstruct full list with pinned options at their original indices
            result = [None] * len(self.question_options)
            for idx, val in pinned.items():
                result[idx] = val
            non_pinned_iter = iter(non_pinned)
            for i in range(len(result)):
                if result[i] is None:
                    result[i] = next(non_pinned_iter)
            question.question_options = result
        else:
            question.question_options = list(
                rng.sample(self.question_options, len(self.question_options))
            )

        return question

    def loop(
        self, scenario_list: ScenarioList, loop_processor: Optional[Callable] = None
    ) -> List[QuestionBase]:
        """Return a list of questions with the question name modified for each scenario.

        Args:
            scenario_list: The list of scenarios to loop through.
            loop_processor: Optional callable that takes a question and returns a processor
                with a process_templates method. If None, uses LoopProcessor.

        >>> from edsl.questions import QuestionFreeText
        >>> from edsl.scenarios import ScenarioList
        >>> q = QuestionFreeText(question_text = "What are your thoughts on: {{ subject}}?", question_name = "base_{{subject}}")
        >>> len(q.loop(ScenarioList.from_list("subject", ["Math", "Economics", "Chemistry"])))
        3
        """
        if loop_processor is None:
            from edsl.questions.loop_processor import LoopProcessor

            loop_processor = LoopProcessor

        lp = loop_processor(self)
        return lp.process_templates(scenario_list)

    def skip_when(self, expression: str) -> "QuestionBase":
        """Skip this question, per loop iteration, when ``expression`` is truthy.

        Only meaningful when this question is used as an ``ask`` entry in
        ``Survey.loop_over``. During a run, ``expression`` is evaluated once
        **per loop iteration** against that iteration's merged answers; when it is
        truthy, this question is skipped for that iteration (its answer is
        ``None``). The expression may reference:

        - block-local answers by their base name, e.g. ``{{ used_recently.answer }}``
          (an earlier question in the same iteration);
        - outer survey answers by their real name, e.g. ``{{ products.answer }}``;
        - the current item / index via ``{{ scenario.<item> }}`` and
          ``{{ scenario.loop_index }}``.

        Block-out jumps (skipping *to* a question outside the block) are not
        supported: the rule only decides whether *this* question runs.

        Returns:
            self (for chaining).

        >>> from edsl.questions import QuestionFreeText
        >>> q = QuestionFreeText(question_name="head", question_text="Who heads {{ item }}?")
        >>> q.skip_when("{{ scenario.loop_index }} == 0")._loop_skip_rule
        '{{ scenario.loop_index }} == 0'
        """
        self._loop_skip_rule = expression
        return self

    #: Sentinel jump target for ``jump_when`` meaning "skip the rest of this
    #: item's block and move on to the next item" (scoped to the loop block).
    NEXT_ITEM = "next_item"

    #: Deprecated alias for :attr:`NEXT_ITEM`.
    END_OF_LOOP = "next_item"

    def jump_when(self, expression: str, to: str) -> "QuestionBase":
        """Jump forward in the loop block, per iteration, when ``expression`` is truthy.

        Only meaningful when this question is an ``ask`` entry in
        ``Survey.loop_over``. After this question is answered in a given
        iteration, ``expression`` is evaluated against that iteration's merged
        answers; when truthy, navigation jumps **forward within the block**,
        skipping every block question between this one and ``to``.

        Args:
            expression: A Jinja/eval condition (same context as
                ``skip_when``: block-local answers by base name, outer
                answers by real name, ``{{ scenario.<item> }}`` /
                ``{{ scenario.loop_index }}``).
            to: The ``question_name`` of a *later* question in the same block to
                jump to, or ``QuestionBase.NEXT_ITEM`` to skip the rest of this
                item's block and move on to the next item.

        Jumping to an earlier block question (backward loop) or to a question
        outside the block (the main survey flow) is not supported.

        Returns:
            self (for chaining).

        >>> from edsl.questions import QuestionFreeText
        >>> q = QuestionFreeText(question_name="q1", question_text="{{ item }}?")
        >>> q.jump_when("{{ q1.answer }} == 'no'", to="q3")._loop_jump_rules
        [("{{ q1.answer }} == 'no'", 'q3')]
        """
        if not hasattr(self, "_loop_jump_rules") or self._loop_jump_rules is None:
            self._loop_jump_rules = []
        self._loop_jump_rules.append((expression, to))
        return self

    def with_loop_skip(self, expression: str) -> "QuestionBase":
        """Deprecated alias for :meth:`skip_when`."""
        import warnings

        warnings.warn(
            "with_loop_skip() is deprecated; use skip_when().",
            DeprecationWarning,
            stacklevel=2,
        )
        return self.skip_when(expression)

    def with_loop_jump(self, expression: str, target: str) -> "QuestionBase":
        """Deprecated alias for :meth:`jump_when` (``target=`` is now ``to=``)."""
        import warnings

        warnings.warn(
            "with_loop_jump() is deprecated; use jump_when(expr, to=...).",
            DeprecationWarning,
            stacklevel=2,
        )
        return self.jump_when(expression, to=target)

    class MaxTemplateNestingExceeded(Exception):
        """Raised when template rendering exceeds maximum allowed nesting level."""

        pass

    def render(
        self,
        replacement_dict: dict,
        return_dict: bool = False,
        jinja_env: Optional[Environment] = None,
        max_nesting: Optional[int] = None,
        template_renderer: Optional[TemplateRenderer] = None,
    ) -> Union["QuestionBase", dict]:
        """Render the question components as jinja2 templates with the replacement dictionary.
        Handles nested template variables by recursively rendering until all variables are resolved.

        Args:
            replacement_dict: Dictionary of values to substitute in templates
            return_dict: If True, return a dict instead of QuestionBase instance
            jinja_env: Optional Jinja2 Environment to use for rendering
            max_nesting: Optional maximum nesting level (defaults to self.MAX_NESTING)
            template_renderer: Optional TemplateRenderer instance to use

        Raises:
            MaxTemplateNestingExceeded: If template nesting exceeds MAX_NESTING levels

        >>> from edsl.questions import QuestionFreeText
        >>> q = QuestionFreeText(question_name = "color", question_text = "What is your favorite {{ thing }}?")
        >>> q.render({"thing": "color"})
        Question('free_text', question_name = \"""color\""", question_text = \"""What is your favorite color?\""")

        >>> from edsl.questions import QuestionMultipleChoice
        >>> q = QuestionMultipleChoice(question_name = "color", question_text = "What is your favorite {{ thing }}?", question_options = ["red", "blue", "green"])
        >>> from edsl.scenarios import Scenario
        >>> q.render(Scenario({"thing": "color"})).data
        {'question_name': 'color', 'question_text': 'What is your favorite color?', 'question_options': ['red', 'blue', 'green']}

        >>> from edsl.questions import QuestionMultipleChoice
        >>> q = QuestionMultipleChoice(question_name = "color", question_text = "What is your favorite {{ thing }}?", question_options = ["red", "blue", "green"])
        >>> q.render({"thing": 1}).data
        {'question_name': 'color', 'question_text': 'What is your favorite 1?', 'question_options': ['red', 'blue', 'green']}


        >>> from edsl.questions import QuestionMultipleChoice
        >>> from edsl.scenarios import Scenario
        >>> q = QuestionMultipleChoice(question_name = "color", question_text = "What is your favorite {{ thing }}?", question_options = ["red", "blue", "green"])
        >>> q.render(Scenario({"thing": "color of {{ object }}", "object":"water"})).data
        {'question_name': 'color', 'question_text': 'What is your favorite color of water?', 'question_options': ['red', 'blue', 'green']}


        >>> from edsl.questions import QuestionFreeText
        >>> q = QuestionFreeText(question_name = "infinite", question_text = "This has {{ a }}")
        >>> q.render({"a": "{{ b }}", "b": "{{ a }}"}) # doctest: +IGNORE_EXCEPTION_DETAIL
        Traceback (most recent call last):
            ...
        edsl.questions.question_base_gen_mixin.QuestionBaseGenMixin.MaxTemplateNestingExceeded:...

        >>> from edsl.questions import QuestionFreeText
        >>> q = QuestionFreeText(question_name = "all_data", question_text = "Scenario data: {{ scenario }}")
        >>> result = q.render({"name": "Alice", "age": 30})
        >>> "Alice" in result.question_text and "30" in result.question_text
        True

        >>> from edsl.questions import QuestionFreeText
        >>> q = QuestionFreeText(question_name = "mixed", question_text = "Name: {{ scenario.name }}, All: {{ scenario }}")
        >>> result = q.render({"name": "Bob", "city": "NYC"})
        >>> "Name: Bob" in result.question_text and "city" in result.question_text
        True
        """
        from ..scenarios import Scenario

        # Prepare replacement dict
        strings_only_replacement_dict = {
            k: v for k, v in replacement_dict.items() if not isinstance(v, Scenario)
        }

        # Create a shallow copy for the "scenario" key to avoid infinite recursion
        # This allows both {{ scenario.x }} and {{ scenario }} to work
        # {{ scenario.x }} accesses keys, {{ scenario }} converts to string
        # Filter out keys starting with underscore (private/internal keys)
        # Prompt construction supplies an explicit scenario namespace. Preserve
        # it when question fields (such as prices) share scenario variable names.
        from collections.abc import Mapping

        scenario_values = replacement_dict.get("scenario")
        if not isinstance(scenario_values, Mapping):
            scenario_values = strings_only_replacement_dict
        scenario_dict_for_template = {
            k: v
            for k, v in scenario_values.items()
            if not k.startswith("_")
        }
        strings_only_replacement_dict["scenario"] = scenario_dict_for_template
        add_persona_alias(strings_only_replacement_dict)

        # Create or use provided template renderer
        if template_renderer is None:
            if max_nesting is None:
                max_nesting = self.MAX_NESTING
            template_renderer = TemplateRenderer(
                max_nesting=max_nesting, jinja_env=jinja_env
            )

        # Create render function that uses the template renderer
        def render_string(value: str) -> str:
            return template_renderer.render_string(  # type: ignore[union-attr]
                value,
                strings_only_replacement_dict,
                exception_class=self.MaxTemplateNestingExceeded,
            )

        def render_native(value: str):
            native_env = make_native_environment(template_renderer.jinja_env)
            return native_env.from_string(value).render(strings_only_replacement_dict)

        if self.question_type == "drawing":
            rendered_dict = self._apply_function_dict(
                render_string, ["question_name", "question_type", *self.geometry_fields]
            )
            rendered_dict.update(self._render_geometry(render_native, render_string))
        else:
            rendered_dict = self._apply_function_dict(render_string)

        if rendered_dict.get("option_content"):
            from .option_content import resolve_numeric_parts

            rendered_dict["option_content"] = resolve_numeric_parts(
                rendered_dict["option_content"], replacement_dict
            )

        original_question_options = self.data.get("question_options")
        if isinstance(original_question_options, str):
            try:
                native_question_options = render_native(original_question_options)
                if isinstance(native_question_options, tuple):
                    native_question_options = list(native_question_options)
                if isinstance(native_question_options, list):
                    rendered_dict["question_options"] = native_question_options
            except SecurityError:
                raise
            except Exception:
                pass

        if (self.question_type == "multiple_choice" and isinstance(original_question_options, str)
                and rendered_dict.get("option_content")):
            from .exceptions import QuestionValueError

            keys = rendered_dict["question_options"]
            content = rendered_dict["option_content"]
            if (not isinstance(keys, list) or not keys
                    or any(not isinstance(key, str) or key not in content for key in keys)
                    or len(set(keys)) != len(keys)):
                raise QuestionValueError("Expected a nonempty selection of distinct option_content keys.")
            rendered_dict["option_content"] = {key: content[key] for key in keys}

        if self.question_type == "checkbox_with_other" and self.inline_other and isinstance(original_question_options, str):
            # A raw serving dictionary bypasses constructor validation too.
            resolved = rendered_dict.get("question_options")
            if not isinstance(resolved, list) or self.other_option_text not in resolved:
                raise ValueError("Resolved checkbox choices must include the inline write-in.")

        if self.question_type in ("multiple_choice", "checkbox", "rank") and rendered_dict.get("option_labels"):
            # A piped list can select a subset of the authored keys. A
            # respondent must never receive labels belonging to hidden keys.
            keys = rendered_dict["question_options"]
            if isinstance(keys, list):
                labels = rendered_dict["option_labels"]
                if any(not isinstance(key, str) or key not in labels for key in keys):
                    from .exceptions import QuestionValueError

                    raise QuestionValueError("A displayed option is missing its label.")
                rendered_dict["option_labels"] = {key: labels[key] for key in keys}

        if (self.question_type == "matrix" and rendered_dict.get("column_labels")
                and isinstance(rendered_dict.get("question_options"), list)):
            from .question_matrix import visible_column_labels

            rendered_dict["column_labels"] = visible_column_labels(
                rendered_dict["question_options"], rendered_dict["column_labels"]
            )

        if self.question_type == "checkbox_matrix" and rendered_dict.get("column_labels"):
            from .question_checkbox_matrix import resolve_column_bank

            resolve_column_bank(rendered_dict)

        original_question_items = self.data.get("question_items")
        if isinstance(original_question_items, str):
            try:
                native_question_items = render_native(original_question_items)
                if isinstance(native_question_items, tuple):
                    native_question_items = list(native_question_items)
                if isinstance(native_question_items, list):
                    rendered_dict["question_items"] = native_question_items
            except SecurityError:
                raise
            except Exception:
                pass

        if self.question_type in ("matrix", "checkbox_matrix"):
            from .matrix_labels import keep_visible_labels

            keep_visible_labels(rendered_dict)
        elif self.question_type == "side_by_side" and rendered_dict.get("item_labels"):
            rows = rendered_dict.get("question_items")
            if isinstance(rows, list):
                from .question_matrix import visible_item_labels

                rendered_dict["item_labels"] = visible_item_labels(
                    rows, rendered_dict["item_labels"]
                )

        # Numerical bounds must retain their native type after template
        # substitution. The regular string renderer intentionally returns text,
        # but question descriptors reject resolved values such as "12".
        for key in ("min_value", "max_value"):
            original_value = self.data.get(key)
            if isinstance(original_value, str):
                try:
                    native_value = render_native(original_value)
                    if isinstance(native_value, (int, float)) or native_value is None:
                        rendered_dict[key] = native_value
                except Exception:
                    pass

        original_prices = self.data.get("prices")
        if isinstance(original_prices, str):
            try:
                native_prices = render_native(original_prices)
                if isinstance(native_prices, tuple):
                    native_prices = list(native_prices)
                if isinstance(native_prices, list):
                    try:
                        rendered_dict["prices"] = [
                            float(price) for price in native_prices
                        ]
                    except (TypeError, ValueError) as exc:
                        from .exceptions import QuestionCreationValidationError

                        raise QuestionCreationValidationError(
                            "QuestionDemand prices must resolve to a list of numbers."
                        ) from exc
            except SecurityError:
                raise
            except Exception:
                pass
        if return_dict:
            return rendered_dict
        else:
            from .question_base import QuestionBase

            return QuestionBase.from_dict(rendered_dict)

    def apply_function(
        self, func: Callable, exclude_components: Optional[List[str]] = None
    ) -> QuestionBase:
        from .question_base import QuestionBase

        d = self._apply_function_dict(func, exclude_components)
        return QuestionBase.from_dict(d)

    def _apply_function_dict(
        self, func: Callable, exclude_components: Optional[List[str]] = None
    ) -> dict:
        """Apply a function to the question parts, excluding certain components.

        :param func: The function to apply to the question parts.
        :param exclude_components: The components to exclude from the function application.

        >>> from edsl.questions import QuestionFreeText
        >>> q = QuestionFreeText(question_name = "color", question_text = "What is your favorite color?")
        >>> shouting = lambda x: x.upper()
        >>> q.apply_function(shouting)
        Question('free_text', question_name = \"""color\""", question_text = \"""WHAT IS YOUR FAVORITE COLOR?\""")

        >>> q.apply_function(shouting, exclude_components = ["question_type"])
        Question('free_text', question_name = \"""COLOR\""", question_text = \"""WHAT IS YOUR FAVORITE COLOR?\""")

        """

        if exclude_components is None:
            exclude_components = ["question_name", "question_type"]

        d = copy.deepcopy(self.to_dict(add_edsl_version=False))
        # The keys of labeled matrix rows and columns are identifiers, not display text.
        keys = set()
        if d.get("item_labels") or d.get("cell_labels"):
            keys.add("question_items")
        if d.get("column_labels") or d.get("cell_labels"):
            keys.add("question_options")
        for key, value in d.items():
            if key in exclude_components or key in ("permissive", "choice_fields"):
                continue
            if key == "scale_labels" and isinstance(value, list):
                d[key] = [
                    func(label) if isinstance(label, str) else [func(part) for part in label]
                    for label in value
                ]
                continue
            if key in keys and isinstance(value, list):
                continue
            if key == "cell_labels":
                d[key] = {
                    row: {column: func(label) for column, label in cells.items()}
                    for row, cells in value.items()
                }
                continue
            if isinstance(value, dict):
                for k, v in value.items():
                    value[k] = func(v)
                d[key] = value
                continue
            if isinstance(value, list):
                value = [func(v) for v in value]
                d[key] = value
                continue
            d[key] = func(value)
        if "choice_fields" in d and "choice_fields" not in exclude_components:
            # The rules belong to options. Reuse each transformed label, including
            # when the template itself draws a random value.
            fields = d["choice_fields"]
            d["choice_fields"] = {
                label: fields[original]
                for original, label in zip(self.question_options, d["question_options"])
                if original in fields
            }
        return d


if __name__ == "__main__":
    import doctest

    doctest.testmod(optionflags=doctest.ELLIPSIS)
