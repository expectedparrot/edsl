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

import datetime
import os

import pytest

from edsl import Agent, QuestionMultipleChoice, Scenario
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
    agent = Agent(name="bob", traits={"age": 30})
    assert _run("def f(q, a):\n    return a.traits['age']\n", None, agent) == 30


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


# --------------------------------------------------------------------------- #
# Real EDSL objects read the same as they did before isolation.
# --------------------------------------------------------------------------- #
RESERVED = ["answer", "question_text", "question_name", "traits", "comment", "name"]


@pytest.mark.parametrize("key", RESERVED)
def test_scenario_column_names_do_not_change_how_it_is_read(key):
    s = Scenario({key: "v", "other": "KEEP"})
    src = f"def f(s, t):\n    return [s['{key}'], s['other'], s.other]\n"
    assert _run(src, s, {}) == ["v", "KEEP", "KEEP"]


@pytest.mark.parametrize("trait", ["answer", "question_text", "question_name"])
def test_agent_trait_names_do_not_change_how_it_is_read(trait):
    agent = Agent(name="bob", traits={trait: "v", "age": 30})
    src = "def f(self, s):\n    return [self.traits['age'], self.age, self.name]\n"
    assert _run(src, agent, {}) == [30, 30, "bob"]


def test_real_question_fields_and_prior_answer():
    q = QuestionMultipleChoice(
        question_name="q0", question_text="Pick", question_options=["a", "b"]
    )
    src = "def f(q, t):\n    return [q.question_type, q.question_options, q.question_name]\n"
    assert _run(src, q, {}) == ["multiple_choice", ["a", "b"], "q0"]
    q.answer = "a"
    src = "def f(s, t):\n    return [s['q0'].answer, s['q0']['answer']]\n"
    assert _run(src, Scenario({"q0": q}), {}) == ["a", "a"]


def test_dynamic_traits_and_direct_answer_from_source():
    agent = Agent(
        traits={"age": 1},
        dynamic_traits_function_source_code=(
            "def dyn(question):\n    return {'seen': question.question_name}\n"
        ),
        dynamic_traits_function_name="dyn",
    )
    q = QuestionMultipleChoice(
        question_name="q0", question_text="Pick", question_options=["a", "b"]
    )
    assert agent.traits_manager.get_traits(q) == {"seen": "q0"}

    agent = Agent(traits={"age": 30, "answer": "x"})
    agent.direct_answering.initialize_from_source_code(
        "def a(self, question, scenario):\n"
        "    return [self.traits['age'], question.question_options[1], scenario['k']]\n",
        "a",
    )
    assert agent.answer_question_directly(q, Scenario({"k": 5})) == [30, "b", 5]


def test_value_types_survive():
    day = datetime.date(2027, 1, 1)
    s = Scenario({"d": day, "t": (1, 2), "n": {"deep": [1]}})
    src = "def f(s, t):\n    return [s['d'].year, s['t'], s['n']['deep'][0]]\n"
    assert _run(src, s, {}) == [2027, (1, 2), 1]


@pytest.mark.parametrize("name", ["save", "push", "to_dict", "from_dict", "data"])
def test_real_objects_expose_no_methods(name):
    q = QuestionMultipleChoice(
        question_name="q0", question_text="Pick", question_options=["a", "b"]
    )
    objects = [Scenario({"a": 1}), Agent(traits={"a": 1}), q]
    for obj in objects:
        for access in (f"o.{name}()", f"o['{name}']()"):
            with pytest.raises(Exception):
                _run(f"def f(o, t):\n    return {access}\n", obj, {})
