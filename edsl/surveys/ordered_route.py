"""Follow a survey's rules through one respondent's order of questions.

Rules name questions by their written position. A respondent whose blocks were
shuffled, or whose sample left questions out, meets those questions in another
order. This walks the rules in that order:

- A skip rule passes over its own question and goes on to the next one the
  respondent sees.
- A stop rule ends the interview, so nothing after it in this order is asked.
- A jump goes to its target. If the target was left out by sampling, it lands
  on the next question asked after it in written order.

A question left out by sampling is never asked, and a condition that reads it
sees no answer (None).

A rule that reads an answer not given yet doesn't fire. Any other error in a
rule is raised, as in the survey's own navigation, unless ``strict=False``.
"""

from functools import cached_property
from typing import Any, Iterable, Optional

from .base import EndOfSurvey
from .exceptions import (
    SurveyRuleCannotEvaluateError,
    SurveyRuleCollectionHasNoRulesAtNodeError,
)


class OrderedRoute:
    """The route through ``survey`` for one respondent's order of questions."""

    def __init__(
        self,
        survey,
        order: Optional[Iterable[str]] = None,
        unselected: Iterable[str] = (),
        strict: bool = True,
    ):
        self.survey = survey
        self.strict = strict
        self.rules = survey.rule_collection
        self.names = list(survey.question_names)
        self.written = {name: index for index, name in enumerate(self.names)}
        self.unselected = set(unselected)
        self.order = [
            name
            for name in (order if order else self.names)
            if name not in self.unselected
        ]
        self.position = {name: index for index, name in enumerate(self.order)}
        self._limit = 2 * len(self.names) + 2
        self.block_entries = {}
        exits = {}
        for block in getattr(survey, "_question_order", {}).get("blocks", []):
            if block["method"] != "permute":
                continue
            members = block["questions"]
            shown = sorted((n for n in members if n in self.position), key=self.position.get)
            if shown:
                self.block_entries[self.written[members[0]]] = self.position[shown[0]]
                if shown[-1] != members[-1]:
                    exits[self.written[members[-1]]] = self.written[shown[-1]]
        # Move only explicitly declared exit rules. Ordinary rules still belong
        # to the named question, even if its position in the block changes.
        if exits and any(r.block_exit for r in self.rules.non_default_rules):
            from copy import copy
            from .rules.rule_collection import RuleCollection

            rules = []
            for rule in self.rules:
                if rule.block_exit and rule.current_q in exits:
                    rule = copy(rule)
                    rule.current_q = exits[rule.current_q]
                rules.append(rule)
            self.rules = RuleCollection(
                rules=rules, num_questions=len(self.names),
                question_name_to_index=self.rules.question_name_to_index,
            )

    def _env(self, answers: dict[str, Any]) -> dict[str, Any]:
        env = {f"{name}.answer": None for name in self.unselected}
        env.update(answers)
        return env

    def _fires(self, rule, env) -> bool:
        """Whether a rule's condition holds. A missing answer means it doesn't."""
        if rule.prior_answers:
            # Replays and Back can supply a complete response, including answers
            # which did not exist when the respondent first reached this rule.
            current = self.position[self.names[rule.current_q]]
            hidden = {n for n in rule.prior_answers if self.position.get(n, current) >= current}
            if hidden:
                env = {k: v for k, v in env.items() if k.partition(".")[0] not in hidden}
        try:
            return bool(rule.evaluate(env))
        except SurveyRuleCannotEvaluateError as exc:
            if "is undefined" in str(exc) or not self.strict:
                return False
            raise
        except Exception:
            if self.strict:
                raise
            return False

    def _land(self, target) -> Optional[int]:
        """Position in this order of a jump target, or None for the end."""
        if target == EndOfSurvey or not isinstance(target, int):
            return None
        if target in self.block_entries:
            return self.block_entries[target]
        for name in self.names[target:]:
            if name in self.position:
                return self.position[name]
        return None

    def _settle(self, position: Optional[int], env, *, within=None) -> Optional[str]:
        """The first question at or after ``position`` whose before-rules let it be asked."""
        for _ in range(self._limit):
            if position is None or position >= len(self.order):
                return None
            name = self.order[position]
            if within is not None and name not in within:
                return None
            index = self.written[name]
            target = None
            for rule in self.rules.applicable_rules(index, before_rule=True):
                if self._fires(rule, env):
                    target = rule.next_q
                    break
            if target is None:
                return name
            if target == EndOfSurvey:
                return None
            position = position + 1 if target == index + 1 else self._land(target)
        return None

    def first(self, answers: dict[str, Any]) -> Optional[str]:
        """The first question asked, or None if the interview asks nothing."""
        return self._settle(0, self._env(answers))

    def next(self, current: str, answers: dict[str, Any]) -> Optional[str]:
        """The question asked after ``current``, or None at the end."""
        env = self._env(answers)
        index = self.written[current]
        try:
            chosen = self.rules.next_question(index, env)
            target = chosen.next_q if chosen.priority > -1 else index + 1
        except SurveyRuleCollectionHasNoRulesAtNodeError:
            target = index + 1
        except Exception:
            if self.strict:
                raise
            target = index + 1
        if target == EndOfSurvey:
            return None
        if target == index + 1:
            position = self.position[current] + 1
        else:
            position = self._land(target)
        return self._settle(position, env)

    def reaches(self, name: str, answers: dict[str, Any]) -> bool:
        """Whether the respondent is asked ``name``, given the answers so far."""
        if name not in self.position:
            return False
        goal = self.position[name]
        current = self.first(answers)
        for _ in range(self._limit):
            if current is None:
                return False
            if current == name:
                return True
            if self.position[current] > goal:
                return False
            current = self.next(current, answers)
        return True


class RespondentSequence:
    """One respondent's questions and instructions, for navigation in Humanize.

    Instructions keep their written slots; the question slots are filled in the
    respondent's order, without the questions sampling left out. EDSL refuses
    instructions inside a shuffled region, so an instruction just before it
    shows before whichever question comes first for this respondent. Every
    decision about which question comes next is made by ``OrderedRoute``.
    """

    def __init__(self, survey, order=None, unselected=()):
        from .exceptions import SurveyError

        unselected = list(unselected or ())
        names = survey.question_names
        known = set(names)
        omitted = set(unselected)
        unknown = [name for name in unselected if name not in known]
        if unknown:
            raise SurveyError(f"unselected names unknown questions: {unknown}.")
        if order is not None:
            asked = [name for name in order if name not in omitted]
            expected = [name for name in names if name not in omitted]
            if sorted(asked) != sorted(expected):
                raise SurveyError(
                    "order must list every question once, in the order this "
                    "respondent sees them."
                )
        self.survey = survey
        self.route = OrderedRoute(survey, order, unselected)
        shown = iter(self.route.order)
        self.items = []
        for item in survey._recombined_questions_and_instructions():
            name = getattr(item, "question_name", None)
            if name is None:
                self.items.append(item)
            elif name not in self.route.unselected:
                self.items.append(survey._get_question_by_name(next(shown)))
        self.slot = {self.key(item): index for index, item in enumerate(self.items)}

    @staticmethod
    def key(item):
        return getattr(item, "question_name", None) or item.name

    def question(self, name):
        return EndOfSurvey if name is None else self.survey._get_question_by_name(name)

    def resolve(self, item):
        """The question or instruction named or given as ``item``."""
        from .exceptions import SurveyError

        if item is None:
            return None
        name = item if isinstance(item, str) else self.key(item)
        if name not in self.slot:
            raise SurveyError(f"Item name {name} not found in this respondent's survey.")
        return self.items[self.slot[name]]

    def is_question(self, item):
        return hasattr(item, "question_name")

    def next_item(self, current, answers):
        """The next question or instruction after ``current``."""
        answers = answers or {}
        current = self.resolve(current)
        if current is None:
            position = -1
            target = self.route.first(answers)
        elif self.is_question(current):
            position = self.slot[current.question_name]
            target = self.route.next(current.question_name, answers)
        else:
            # An instruction can sit inside a jump. Resume from the last
            # question answered before it, and land at or after the instruction.
            position = self.slot[current.name]
            previous = next(
                (
                    item.question_name
                    for item in reversed(self.items[:position])
                    if self.is_question(item)
                    and f"{item.question_name}.answer" in answers
                ),
                None,
            )
            target = (
                self.route.next(previous, answers)
                if previous is not None
                else self.route.first(answers)
            )
            while target is not None and self.slot[target] < position:
                target = self.route.next(target, answers)

        # Show instructions on the way to the next question. At the end only an
        # instruction directly after the current item belongs to this sequence.
        if target is None:
            following = self.items[position + 1 : position + 2]
        else:
            following = self.items[position + 1 : self.slot[target]]
        for item in following:
            if not self.is_question(item):
                return item
        return self.question(target)

    def _settle_from(self, name_or_none, answers):
        """The first question asked at or after a question's place in this order."""
        if name_or_none is None:
            return None
        env = self.route._env(answers)
        return self.route._settle(self.route.position[name_or_none], env)

    @cached_property
    def _page_layout(self):
        """Group membership belongs to the saved order and never reads answers."""
        survey = self.survey
        groups = survey.question_groups
        indices = survey.question_page_indices(self.route.order)
        members = {
            group: [n for n in self.route.order if start <= indices[n] <= end]
            for group, (start, end) in groups.items()
        }
        group_of = {n: group for group, page in members.items() for n in page}

        return members, group_of

    def _must_reach_last(self, page):
        """From any entry on this page, does the route run through its last item?"""
        route = self.route
        for left, right in zip(page, page[1:]):
            if route.position[right] != route.position[left] + 1:
                return False
            if route.rules.applicable_rules(route.written[right], before_rule=True):
                return False
            if any(
                rule.priority > -1 or rule.expression != "True"
                for rule in route.rules.applicable_rules(route.written[left])
            ):
                return False
        return bool(page)

    def next_page(
        self, current_group, answers, include_instructions=True, *, current_group_reached=False
    ):
        """Return the next page in this attempt's order.

        A forward walk can set current_group_reached when this sequence
        just returned that page with the same answers. A page without
        internal branches must reach its last question regardless of where
        it was entered. Still evaluate the exit from that question. An
        arbitrary resume or a change of answers needs the ordinary check.
        """
        from .exceptions import SurveyError

        answers = answers or {}
        members, group_of = self._page_layout
        if current_group is None:
            start = 0
            target = self.route.first(answers)
        else:
            if current_group not in members:
                raise SurveyError(f"Group name {current_group!r} not found in survey.")
            page = members[current_group]
            reached = (
                page if current_group_reached and self._must_reach_last(page)
                else [n for n in page if self.route.reaches(n, answers)]
            )
            last = reached[-1] if reached else (page[-1] if page else None)
            if last is None:
                start, target = 0, self.route.first(answers)
            else:
                start = self.slot[last] + 1
                target = self.route.next(last, answers) if reached else self._after(page, answers)

        while target is not None:
            group = group_of.get(target)
            if group is None:
                # Page mode shows grouped questions only.
                target = self.route.next(target, answers)
                continue
            page = members[group]
            visible = []
            page_names = set(page)
            env = self.route._env(answers)
            question = target
            while question is not None and group_of.get(question) == group:
                visible.append(question)
                position = self.route.position[question] + 1
                # The current page may still need to compute an assignment
                # before any condition on the next page can be evaluated.
                question = self.route._settle(position, env, within=page_names)
            if visible:
                end = self.slot[page[-1]]
                items = []
                for item in self.items[start : end + 1]:
                    if self.is_question(item):
                        if item.question_name in visible:
                            items.append(item)
                    elif include_instructions:
                        items.append(item)
                return {
                    "group_name": group,
                    "items": items,
                    "question_names": visible,
                    "is_end": False,
                }
            target = self._after(page, answers)

        return {
            "group_name": None,
            "items": [EndOfSurvey],
            "question_names": [],
            "is_end": True,
        }

    def _after(self, page, answers):
        """The first question asked after the last slot of a page."""
        position = self.route.position[page[-1]] + 1
        if position >= len(self.route.order):
            return None
        return self._settle_from(self.route.order[position], answers)
