import math

from typing import Union, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from ..questions import QuestionBase
    from .survey import Survey
    from ..instructions import Instruction, ChangeInstruction

from .exceptions import (
    SurveyError, SurveyCreationError, SurveyRoutingDependencyError, SurveySamplingCapacityError,
)
from .rules.rule import Rule
from .base import RulePriority, EndOfSurvey


class EditSurvey:
    def __init__(self, survey):
        self.survey = survey

    def move_question(self, identifier: Union[str, int], new_index: int) -> "Survey":
        if isinstance(identifier, str):
            if identifier not in self.survey.question_names:
                raise SurveyError(
                    f"Question name '{identifier}' does not exist in the survey."
                )
            index = self.survey.question_name_to_index[identifier]
        elif isinstance(identifier, int):
            if identifier < 0 or identifier >= len(self.survey.questions):
                raise SurveyError(f"Index {identifier} is out of range.")
            index = identifier
        else:
            raise SurveyError(
                "Identifier must be either a string (question name) or an integer (question index)."
            )

        survey = self.survey
        size = len(survey.questions)
        if not isinstance(new_index, int) or not 0 <= new_index < size:
            raise SurveyCreationError(
                f"Destination index must be between 0 and {size - 1}."
            )
        if index == new_index:
            return survey

        # Stage the new order. Constructing it also checks forward piping references.
        from .survey import Survey

        questions = list(survey.questions)
        questions.insert(new_index, questions.pop(index))
        sequence = []
        for q in questions:
            name = q.question_name
            sequence.extend(survey._state_before_writes.get(name, ()))
            sequence.extend(survey._state_reads.get(name, ()))
            sequence.append(q)
            sequence.extend(survey._state_writes.get(name, ()))
        proposed = Survey(sequence)
        positions = proposed.question_name_to_index
        for name, (start, end) in survey.question_groups.items():
            indices = [positions[q] for q in survey.question_names[start : end + 1]]
            if max(indices) - min(indices) + 1 != len(indices):
                raise SurveyError(
                    f"Move would split question group {name!r}. Keep its members together."
                )
            proposed.question_groups[name] = (min(indices), max(indices))

        for focal, memories in survey.memory_plan.items():
            for prior in memories:
                if positions[prior] >= positions[focal]:
                    raise SurveyError(
                        f"Question {focal!r} remembers {prior!r}. Place {prior!r} first."
                    )
        proposed.memory_plan.data = survey.memory_plan.data.copy()
        self._restore_moved_rules(proposed)
        for name, (start, end) in proposed.question_groups.items():
            proposed._validate_group_dependencies(start, end, name)

        # Instructions stay at their boundaries between numbered questions.
        proposed._pseudo_indices.update(
            {
                name: survey._pseudo_indices[name]
                for name in survey._instruction_names_to_instructions
            }
        )
        proposed._instruction_names_to_instructions = (
            survey._instruction_names_to_instructions
        )
        sampling = survey.question_sampling
        if sampling:
            sampling["eligible_questions"].sort(key=positions.__getitem__)
            proposed._validate_question_sampling(sampling)
        order = survey.question_order
        if order["blocks"]:
            for block in order["blocks"]:
                block["questions"].sort(key=positions.__getitem__)
            proposed._validate_question_order(order)

        # Only commit after all validation. Retain question objects, git metadata,
        # and other survey state that has no positional representation.
        survey._questions = questions
        survey._pseudo_indices = proposed._pseudo_indices
        survey._cached_question_names = proposed.question_names
        survey._cached_qname_to_index = positions
        survey._cached_qname_to_q = proposed.question_names_to_questions()
        survey._cached_instruction_collection = None
        survey.rule_collection = proposed.rule_collection
        survey.question_groups = proposed.question_groups
        survey.memory_plan.survey_question_names = proposed.question_names.copy()
        survey.memory_plan.question_texts = proposed.memory_plan.question_texts
        survey._question_sampling = sampling
        survey._question_order = order
        return survey

    def _restore_moved_rules(self, proposed: "Survey") -> None:
        old_names = self.survey.question_names
        positions = proposed.question_name_to_index
        for rule in self.survey.rule_collection.non_default_rules:
            source = old_names[rule.current_q]
            current = positions[source]
            target = rule.next_q
            # add_skip_rule encodes "skip this question" as its immediate successor.
            if rule.before_rule and target == rule.current_q + 1:
                target = current + 1
            elif isinstance(target, int) and target < len(old_names):
                target_name = old_names[target]
                target = positions[target_name]
                if target <= current:
                    raise SurveyError(
                        f"Rule at {source!r} jumps to {target_name!r}. Place {target_name!r} after {source!r}."
                    )
            for name in rule._extracted_question_names:
                if name in positions and positions[name] > current:
                    raise SurveyError(
                        f"Rule at {source!r} reads {name!r}. Place {name!r} first."
                    )
            proposed.rule_collection.add_rule(
                Rule(
                    current_q=current,
                    expression=rule.expression,
                    next_q=target,
                    question_name_to_index=positions,
                    priority=rule.priority,
                    before_rule=rule.before_rule,
                    block_exit=rule.block_exit,
                    prior_answers=rule.prior_answers,
                )
            )

    def add_question(
        self, question: "QuestionBase", index: Optional[int] = None
    ) -> "Survey":
        """
        Add a question to survey.

        :param question: The question to add to the survey.
        :param question_name: The name of the question. If not provided, the question name is used.

        The question is appended at the end of the self.questions list
        A default rule is created that the next index is the next question.

        >>> from edsl import QuestionMultipleChoice, Survey
        >>> q = QuestionMultipleChoice(question_text = "Do you like school?", question_options=["yes", "no"], question_name="q0")
        >>> s = Survey().add_question(q)

        # Adding a question with a duplicate name would raise SurveyCreationError
        """
        if question.question_name in self.survey.question_names:
            raise SurveyCreationError(
                f"""Question name '{question.question_name}' already exists in survey. Existing names are {self.survey.question_names}."""
            )

        if index is None:
            index = len(self.survey.questions)

        if index > len(self.survey.questions):
            raise SurveyCreationError(
                f"Index {index} is greater than the number of questions in the survey."
            )
        if index < 0:
            raise SurveyCreationError(f"Index {index} is less than 0.")

        plan = getattr(self.survey, "_question_order", {})
        for policy in plan.get("block_order", []):
            positions = [
                self.survey.question_name_to_index[q]
                for block in plan["blocks"]
                if block["name"] in policy["blocks"]
                for q in block["questions"]
            ]
            if min(positions) < index <= max(positions):
                raise SurveyError(
                    "Inserting a question here would split block order "
                    f"{policy['name']!r}."
                )

        interior_insertion = index != len(self.survey.questions)

        # index = len(self.survey.questions)
        # TODO: This is a bit ugly because the user
        # doesn't "know" about _questions - it's generated by the
        # descriptor.
        self.survey._questions.insert(index, question)
        self.survey.rule_collection.num_questions = len(self.survey._questions)

        # Invalidate cached question name lookups
        for attr in (
            "_cached_question_names",
            "_cached_qname_to_q",
            "_cached_qname_to_index",
        ):
            if hasattr(self.survey, attr):
                delattr(self.survey, attr)

        if interior_insertion:
            for question_name, old_index in self.survey._pseudo_indices.items():
                if old_index >= index:
                    self.survey._pseudo_indices[question_name] = old_index + 1

        self.survey._pseudo_indices[question.question_name] = index

        if interior_insertion:
            for rule in self.survey.rule_collection:
                if rule.current_q >= index:
                    rule.current_q += 1
                if rule.priority == RulePriority.DEFAULT.value:
                    # Default navigation always visits the next question in order.
                    rule.next_q = rule.current_q + 1
                elif isinstance(rule.next_q, int) and rule.next_q >= index:
                    rule.next_q += 1
            for group, (start, end) in self.survey.question_groups.items():
                self.survey.question_groups[group] = (
                    start + int(index <= start), end + int(index <= end)
                )

        # add a new rule
        self.survey.rule_collection.add_rule(
            Rule(
                current_q=index,
                expression="True",
                next_q=index + 1,
                question_name_to_index=self.survey.question_name_to_index,
                priority=RulePriority.DEFAULT.value,
            )
        )

        # a question might be added before the memory plan is created
        # it's ok because the memory plan will be updated when it is created
        if hasattr(self.survey, "memory_plan"):
            self.survey.memory_plan.add_question(question, index=index)

        return self.survey

    def _rules_after_deletion(self, index: int):
        from .rules import RuleCollection

        names = self.survey.question_names
        removed = names[index]
        surviving = [rule for rule in self.survey.rule_collection if rule.current_q != index]
        affected = [
            {"question": names[rule.current_q], "when": "before" if rule.before_rule else "after",
             "expression": rule.expression}
            for rule in surviving if removed in rule._extracted_question_names
        ]
        if affected:
            raise SurveyRoutingDependencyError(removed, affected)

        positions = {name: i for i, name in enumerate(names[:index] + names[index + 1:])}
        rules = []
        for rule in surviving:
            target = rule.next_q
            if isinstance(target, int):
                target -= int(target > index)
                if target == index == len(positions):
                    target = EndOfSurvey
            rules.append(Rule(
                current_q=positions[names[rule.current_q]],
                expression=rule.expression,
                next_q=target,
                question_name_to_index=positions,
                priority=rule.priority,
                before_rule=rule.before_rule,
                block_exit=rule.block_exit,
                prior_answers=rule.prior_answers,
            ))
        return RuleCollection(num_questions=len(positions), rules=rules, question_name_to_index=positions)

    def _remove_randomization_target(self, name: str) -> None:
        survey = self.survey
        order = survey.question_order
        moving = {
            block for policy in order.get("block_order", []) for block in policy["blocks"]
        }
        for block in order["blocks"]:
            if block["name"] in moving and block["questions"] == [name]:
                raise SurveyError(
                    f"Deleting {name!r} would empty whole block {block['name']!r}."
                )
        sampling = survey.question_sampling
        if sampling and name in sampling["eligible_questions"]:
            sampling["eligible_questions"].remove(name)
            remaining = len(sampling["eligible_questions"])
            size = sampling["sample_size"]
            if remaining < size:
                raise SurveySamplingCapacityError(name, remaining, size)
            if name in sampling["required_questions"]:
                sampling["required_questions"].remove(name)
            survey._question_sampling = sampling

        for block in order["blocks"]:
            if name in block["questions"]:
                block["questions"].remove(name)
            if block["name"] in moving and len(block["questions"]) == 1:
                block["method"] = "fixed"
        order["blocks"] = [
            b
            for b in order["blocks"]
            if b["name"] in moving or len(b["questions"]) >= 2
        ]
        survey._question_order = order

        if name in survey.questions_to_randomize:
            survey.questions_to_randomize = [q for q in survey.questions_to_randomize if q != name]
        if name in survey.options_to_pin:
            survey.options_to_pin = {q: pins for q, pins in survey.options_to_pin.items() if q != name}

        scale_policy = survey.scale_direction_randomization
        if scale_policy and name in scale_policy["questions"]:
            scale_policy["questions"].remove(name)
            survey._scale_direction_randomization = scale_policy if scale_policy["questions"] else None

    def delete_question(self, identifier: Union[str, int]) -> "Survey":
        """
        Delete a question from the survey.

        :param identifier: The name or index of the question to delete.
        :return: The updated Survey object.

        >>> from edsl import QuestionMultipleChoice, Survey
        >>> q1 = QuestionMultipleChoice(question_text="Q1", question_options=["A", "B"], question_name="q1")
        >>> q2 = QuestionMultipleChoice(question_text="Q2", question_options=["C", "D"], question_name="q2")
        >>> s = Survey().add_question(q1).add_question(q2)
        >>> _ = s.delete_question("q1")
        >>> len(s.questions)
        1
        >>> _ = s.delete_question(0)
        >>> len(s.questions)
        0
        """
        if isinstance(identifier, str):
            if identifier not in self.survey.question_names:
                raise SurveyError(
                    f"Question name '{identifier}' does not exist in the survey."
                )
            index = self.survey.question_name_to_index[identifier]
        elif isinstance(identifier, int):
            if identifier < 0 or identifier >= len(self.survey.questions):
                raise SurveyError(f"Index {identifier} is out of range.")
            index = identifier
        else:
            raise SurveyError(
                "Identifier must be either a string (question name) or an integer (question index)."
            )

        deleted_question = self.survey._questions[index]
        remaining_rules = self._rules_after_deletion(index)
        self._remove_randomization_target(deleted_question.question_name)
        self.survey._questions.pop(index)
        del self.survey._pseudo_indices[deleted_question.question_name]

        # Invalidate cached question name lookups
        for attr in (
            "_cached_question_names",
            "_cached_qname_to_q",
            "_cached_qname_to_index",
        ):
            if hasattr(self.survey, attr):
                delattr(self.survey, attr)

        # Update indices
        for question_name, old_index in self.survey._pseudo_indices.items():
            if old_index > index:
                self.survey._pseudo_indices[question_name] = old_index - 1

        # Group bounds are inclusive. Later groups shift and containing groups shrink.
        self.survey.question_groups = {
            name: (start - int(index < start), end - int(index <= end))
            for name, (start, end) in self.survey.question_groups.items()
            if not start == index == end
        }

        self.survey.rule_collection = remaining_rules

        # Update memory plan if it exists
        if hasattr(self.survey, "memory_plan"):
            self.survey.memory_plan.remove_question(deleted_question.question_name)

        return self.survey

    def add_instruction(
        self, instruction: Union["Instruction", "ChangeInstruction"]
    ) -> "Survey":
        """
        Add an instruction to the survey.

        :param instruction: The instruction to add to the survey.

        >>> from edsl import Instruction
        >>> from edsl.surveys import Survey
        >>> i = Instruction(text="Pay attention to the following questions.", name="intro")
        >>> s = Survey().add_instruction(i)
        >>> s._instruction_names_to_instructions
        {'intro': Instruction(name="intro", text="Pay attention to the following questions.")}
        >>> s._pseudo_indices
        {'intro': -0.5}
        """

        if instruction.name in self.survey._instruction_names_to_instructions:
            raise SurveyCreationError(
                f"""Instruction name '{instruction.name}' already exists in survey. Existing names are {self.survey._instruction_names_to_instructions.keys()}."""
            )
        self.survey._instruction_names_to_instructions[instruction.name] = instruction

        # was the last thing added an instruction or a question?
        if self.survey._pseudo_indices.last_item_was_instruction:
            pseudo_index = (
                self.survey._pseudo_indices.max_pseudo_index
                + (
                    math.ceil(self.survey._pseudo_indices.max_pseudo_index)
                    - self.survey._pseudo_indices.max_pseudo_index
                )
                / 2
            )
        else:
            pseudo_index = self.survey._pseudo_indices.max_pseudo_index + 1.0 / 2.0
        self.survey._pseudo_indices[instruction.name] = pseudo_index

        return self.survey


if __name__ == "__main__":
    import doctest

    doctest.testmod()
