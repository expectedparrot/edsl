"""Independent truth table for gates, jumps, joins, stops and corrections."""

from edsl import Survey, QuestionYesNo
import itertools

import pytest


def instrument():
    s = Survey(
        [
            QuestionYesNo(question_name=f"q{i}", question_text=f"Item {i}?")
            for i in range(10)
        ]
    )
    s.add_rule("q0", "{{ q0.answer }} == 'No'", "q4")
    s.add_skip_rule("q2", "{{ q1.answer }} == 'No'")
    s.add_rule("q3", "{{ q3.answer }} == 'Yes'", "q6")
    s.add_stop_rule("q4", "{{ q4.answer }} == 'No'")
    s.add_skip_rule("q7", "{{ q6.answer }} == 'No'")
    s.add_stop_rule("q8", "{{ q8.answer }} == 'No'")
    return s


def expected(bits):
    path = [0]
    if bits[0]:
        path.append(1)
        if bits[1]:
            path.append(2)
        path.append(3)
    if not bits[0] or not bits[3]:
        path.append(4)
        if not bits[4]:
            return path
        path.append(5)
    path.append(6)
    if bits[6]:
        path.append(7)
    path.append(8)
    if bits[8]:
        path.append(9)
    return path


def send(session, bits, indices):
    props = {}
    for i in indices:
        value = "Yes" if bits[i] else "No"
        props[f"q{i}"] = dict(value=value, quote=f"Item {i} {value}")
    session.process_utterance(
        ". ".join(v["quote"] for v in props.values()), proposals=props
    )


def trial(s, bits, mode):
    st = s.conversational_session(window_size=10)
    path = expected(bits)
    if mode == "single":
        for i in path:
            assert st.current_name == f"q{i}", st.current_name
            send(st, bits, [i])
    elif mode == "batch":
        send(st, bits, range(10))
    elif mode == "pending":
        send(st, bits, range(9, 0, -1))
        assert not st.answers
        send(st, bits, [0])
    elif mode == "correct":
        send(st, [not bits[0], *bits[1:]], [0])
        send(st, bits, range(10))
    assert st.complete and st.answers == {
        f"q{i}": ("Yes" if bits[i] else "No") for i in path
    }, (st.current_name, st.answers)


@pytest.mark.parametrize("mode", ["single", "batch", "pending", "correct"])
def test_every_answer_combination(mode):
    """The same final path must survive batching, early answers and reversals."""
    survey = instrument()
    for bits in itertools.product((0, 1), repeat=10):
        trial(survey, bits, mode)
