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
"""

from typing import Any, Iterable, Optional

from .base import EndOfSurvey


class OrderedRoute:
    """The route through ``survey`` for one respondent's order of questions."""

    def __init__(
        self,
        survey,
        order: Optional[Iterable[str]] = None,
        unselected: Iterable[str] = (),
    ):
        self.survey = survey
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

    def _env(self, answers: dict[str, Any]) -> dict[str, Any]:
        env = {f"{name}.answer": None for name in self.unselected}
        env.update(answers)
        return env

    def _land(self, target) -> Optional[int]:
        """Position in this order of a jump target, or None for the end."""
        if target == EndOfSurvey or not isinstance(target, int):
            return None
        for name in self.names[target:]:
            if name in self.position:
                return self.position[name]
        return None

    def _settle(self, position: Optional[int], env) -> Optional[str]:
        """The first question at or after ``position`` whose before-rules let it be asked."""
        for _ in range(self._limit):
            if position is None or position >= len(self.order):
                return None
            name = self.order[position]
            index = self.written[name]
            target = None
            for rule in self.rules.applicable_rules(index, before_rule=True):
                try:
                    if rule.evaluate(env):
                        target = rule.next_q
                        break
                except Exception:
                    continue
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
        except Exception:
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
