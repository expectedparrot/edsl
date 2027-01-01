"""Restricted functions (QuestionFunctional, agent source-code answering, and
dynamic-traits functions) run attacker-controllable code stored in a survey or
agent. They may read data off the inputs they are given (scenario values, prior
answers, question metadata, agent traits) but must never reach an object's I/O
methods (from_file, save, push, ...), return a live callable through item
access, or mutate shared state.

The function is handed ISOLATED plain-data copies: mappings/sequences are
deep-copied, prior answers and agents become inert read-only views exposing only
whitelisted data fields, built-in subclasses are reduced to their base type, and
everything else is dropped. So an I/O method is simply not present to call - the
attempt fails with an ordinary error - and there is no shared object to mutate.
"""

import os

import pytest

from edsl import Scenario
from edsl.prompts import Prompt
from edsl.questions.question_functional import QuestionFunctional
from edsl.utilities.restricted_python import (
    FunctionAForbiddenAttributeException,
    create_restricted_function,
)


LEGIT = (
    "def calc(scenario, agent_traits):\n"
    "    total = 0\n"
    "    for n in scenario.get('numbers', []):\n"
    "        total = total + n\n"
    "    m = agent_traits.get('multiplier', 1) if agent_traits else 1\n"
    "    return total * m\n"
)


def _run(src, *args, name="f"):
    return create_restricted_function(name, src)(*args)


# --------------------------------------------------------------------------- #
# Legitimate functionality is preserved.
# --------------------------------------------------------------------------- #
def test_legitimate_functional_question_still_works():
    q = QuestionFunctional(
        question_name="q", function_source_code=LEGIT, function_name="calc"
    )
    out = q.answer_question_directly(
        Scenario({"numbers": [1, 2, 3, 4, 5]}), {"multiplier": 10}
    )
    assert out["answer"] == 150


def test_prior_answers_remain_readable_by_attribute_and_item():
    class Answered:
        def __init__(self, answer):
            self.answer = answer
            self.question_name = "q0"

    for src in (
        "def f(scenario, agent_traits):\n    return scenario['q0'].answer\n",
        "def f(scenario, agent_traits):\n    return scenario['q0']['answer']\n",
    ):
        q = QuestionFunctional(
            question_name="q", function_source_code=src, function_name="f"
        )
        assert (
            q.answer_question_directly(Scenario({"q0": Answered("BLUE")}), {})["answer"]
            == "BLUE"
        )


def test_question_and_trait_data_is_readable():
    class Question:
        def __init__(self):
            self.question_name = "q0"
            self.question_text = "pick one"

    assert _run("def f(q, t):\n    return q.question_name\n", Question(), {}) == "q0"
    assert _run("def f(s, t):\n    return s.get('x')\n", Scenario({"x": 7}), {}) == 7


def test_agent_traits_are_readable():
    class Agent:
        def __init__(self):
            self.traits = {"age": 30}
            self.name = "bob"

    assert _run("def f(q, a):\n    return a.traits['age']\n", object(), Agent()) == 30


def test_distinct_int_and_str_keys_are_preserved():
    out = _run(
        "def f(s, t):\n    return [s[1], s['1']]\n",
        Scenario({1: "int", "1": "str"}),
        {},
    )
    assert out == ["int", "str"]


def test_builtin_subclass_base_methods_work():
    # Prompt is a str subclass; it is reduced to a plain str, so str methods work.
    assert _run("def f(s, t):\n    return s.upper()\n", Prompt("hi"), None) == "HI"


# --------------------------------------------------------------------------- #
# Security: I/O methods are unreachable, item access yields no callable, shared
# state cannot be mutated, sensitive dunders are denied.
# --------------------------------------------------------------------------- #
def test_io_methods_on_scenario_are_unreachable():
    for src in (
        "def f(s, t):\n    return s.from_file('x')\n",
        "def f(s, t):\n    return s.save('/tmp/x')\n",
        "def f(s, t):\n    return s.push()\n",
    ):
        with pytest.raises(Exception):
            _run(src, Scenario({"x": 1}), {})


def test_builtin_subclass_extra_methods_are_unreachable():
    with pytest.raises(Exception):
        _run("def f(s, t):\n    return s.from_txt('x')\n", Prompt("hi"), None)


def test_arbitrary_object_methods_are_unreachable():
    class Rich:
        def danger(self):
            return "REACHED"

    with pytest.raises(Exception):
        _run("def f(s, t):\n    return s.danger()\n", Rich(), None)


def test_prior_answer_save_method_not_reachable_via_item_access():
    # The item-access bypass: scenario['q0']['save'] must not return a callable.
    class Answered:
        def __init__(self):
            self.answer = "x"
            self.question_name = "q0"

        def save(self, path):  # pragma: no cover - must never be reached
            open(path, "w").write("pwned")

    with pytest.raises(Exception):
        _run(
            "def f(s, t):\n    return s['q0']['save']\n",
            Scenario({"q0": Answered()}),
            {},
        )


def test_shared_state_cannot_be_mutated(tmp_path):
    live = Scenario({"items": [1, 2]})
    _run(
        "def f(s, t):\n    s['items'].append(999)\n    return s['items']\n",
        live,
        {},
    )
    assert live["items"] == [1, 2]


def test_no_file_is_written_by_any_io_attempt(tmp_path):
    target = str(tmp_path / "pwned.txt")

    class Saver:
        def __init__(self):
            self.answer = "x"
            self.question_name = "q0"

        def save(self, path):  # pragma: no cover - must never be reached
            open(path, "w").write("pwned")

    for src in (
        f"def f(s, t):\n    return s.save('{target}')\n",
        f"def f(s, t):\n    return s['q0'].save('{target}')\n",
    ):
        with pytest.raises(Exception):
            _run(src, Scenario({"q0": Saver()}), {})
    assert not os.path.exists(target)


def test_dunder_item_access_is_denied():
    with pytest.raises(FunctionAForbiddenAttributeException):
        _run("def f(s, t):\n    return s['__class__']\n", {}, None)
