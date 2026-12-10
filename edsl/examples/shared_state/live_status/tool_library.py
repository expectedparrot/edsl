"""A repair café holds a shared tool until the borrower confirms or releases it."""

from dataclasses import replace

from edsl import QuestionCompute, QuestionMultipleChoice, Survey
from edsl.examples.shared_state.machine_primitives.appointment_booking import (
    build_machine,
)
from edsl.sharedstate import (
    choose,
    constant,
    current,
    current_value,
    dashboard_table,
    field,
    filter_items,
    local,
    map_sequence,
    record,
)

from . import study_board

TOOLS = ["Soldering iron", "Rivet press", "Torque wrench"]


def build_survey(*, state_id="tool-library"):
    base = build_machine(TOOLS)
    tool = local("tool")
    active = filter_items(
        field("bookings").values(),
        item="entry",
        predicate=(local("entry").get("slot") == tool)
        & (local("entry").get("status") != "released"),
    )
    my_booking = field("bookings").get(current_value("respondent_id", ""), {})
    machine = replace(
        base,
        name="ToolLibrary",
        view={
            "available": base.view["available"],
            "mine": my_booking.get("status", "missing"),
            "my_tool": my_booking.get("slot", ""),
            "status": dashboard_table(
                "Repair café tool desk",
                columns={"tool": "Tool", "status": "Availability"},
                rows=map_sequence(
                    constant("slots"),
                    item="tool",
                    value_expr=record(
                        tool=tool,
                        status=choose(
                            active.length() == 0,
                            "Available",
                            choose(
                                active.first({}).get("status") == "held",
                                "On hold",
                                "Reserved",
                            ),
                        ),
                    ),
                ),
                metrics={"Available tools": base.view["available"].length()},
            ),
        },
    )
    states, board = study_board(machine, state_id)
    identity = current.agent.respondent_id
    gate = QuestionCompute(
        question_name="availability",
        question_text="{{ 'open' if shared_state.board.available and shared_state.board.mine == 'missing' else 'closed' }}",
    )
    tool_q = QuestionMultipleChoice(
        question_name="tool",
        question_text="Which repair café tool would you like to hold?",
        question_options="{{ shared_state.board.available }}",
    )
    held = QuestionCompute(
        question_name="hold_status",
        question_text="{{ 'held' if shared_state.board.mine == 'held' else ('retry' if shared_state.board.available else 'full') }}",
    )
    backup = QuestionMultipleChoice(
        question_name="backup",
        question_text="Another borrower just took the {{ tool.answer }}. Which remaining tool would you like to hold?",
        question_options="{{ shared_state.board.available }}",
    )
    final_hold = QuestionCompute(
        question_name="final_hold", question_text="{{ shared_state.board.mine }}"
    )
    decision = QuestionMultipleChoice(
        question_name="decision",
        question_text="The {{ shared_state.board.my_tool }} is on hold for you. Confirm the reservation or release it for another borrower.",
        question_options=["Confirm", "Release"],
    )
    survey = Survey(
        [
            board.read(),
            gate,
            tool_q,
            board.hold(
                respondent_id=identity, reservation_id=identity, slot=tool_q.answer
            ),
            board.read(),
            held,
            backup,
            board.hold(
                respondent_id=identity, reservation_id=identity, slot=backup.answer
            ),
            board.read(),
            final_hold,
            decision,
            board.decide(
                respondent_id=identity,
                reservation_id=identity,
                decision=decision.answer,
            ),
        ]
    )
    survey.add_stop_rule(gate, "{{ availability.answer }} == 'closed'")
    survey.add_stop_rule(held, "{{ hold_status.answer }} == 'full'")
    survey.add_skip_rule(backup, "{{ hold_status.answer }} == 'held'")
    survey.add_stop_rule(final_hold, "{{ final_hold.answer }} != 'held'")
    return survey, states
