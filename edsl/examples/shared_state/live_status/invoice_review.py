"""Collect independent checks of invoice discrepancies before routing cases."""

from edsl import QuestionCompute, QuestionMultipleChoice, Survey, SurveyMessage
from edsl.sharedstate import (
    Command,
    Machine,
    StateType,
    arg,
    choose,
    constant,
    current,
    current_value,
    dashboard_table,
    field,
    filter_items,
    local,
    put,
    record,
    require,
    state_field,
)
from . import study_board

CASES = {
    "INV-101": "Order: 12 crates at $40. Receiving log: 12 crates. Invoice: $480.",
    "INV-102": "Order: 8 cases at $65. Receiving log: 6 cases. Invoice: $520.",
    "INV-103": "Order: 10 kits at $30. Receiving log: 10 kits. Invoice: $330; no surcharge on the order.",
}
CHOICES = ["Matches records", "Flag discrepancy"]


def build_survey(*, state_id="invoice-review"):
    reports = field("reviews")
    case, reviewer, decision = arg("invoice"), arg("reviewer"), arg("decision")
    you = current_value("respondent_id", "")

    def status(invoice):
        reviews = reports.get(invoice, {}).values()
        return choose(
            reviews.contains(CHOICES[1]),
            "Investigate",
            choose(reviews.length() >= 2, "Cross-checked", "Open"),
        )

    invoice = local("invoice")
    mine = reports.get(case, {})
    machine = Machine(
        name="InvoiceReview",
        constants={"cases": list(CASES), "evidence": CASES},
        fields={
            "reviews": state_field(
                StateType.map(
                    StateType.text(),
                    StateType.map(StateType.text(), StateType.choice(CHOICES)),
                ),
                {},
            )
        },
        commands={
            "review": Command(
                inputs={
                    "invoice": StateType.choice(list(CASES)),
                    "reviewer": StateType.text(),
                    "decision": StateType.choice(CHOICES),
                },
                effects=(
                    require(reviewer.stripped().length() > 0, code="missing_reviewer"),
                    require(
                        ~mine.contains(reviewer) | (mine.get(reviewer) == decision),
                        code="review_changed",
                    ),
                    require(
                        mine.contains(reviewer) | (status(case) == "Open"),
                        code="case_closed",
                    ),
                    put("reviews", case, mine.with_item(reviewer, decision)),
                ),
            )
        },
        view={
            "open_cases": filter_items(
                constant("cases"),
                item="invoice",
                predicate=(status(invoice) == "Open")
                & ~reports.get(invoice, {}).contains(you),
            ),
            "evidence": constant("evidence"),
            "my_reviews": filter_items(
                constant("cases"),
                item="invoice",
                predicate=reports.get(invoice, {}).contains(you),
            ),
            "status": dashboard_table(
                "Invoice review queue",
                columns={
                    "invoice": "Invoice",
                    "reviews": "Checks recorded",
                    "status": "Disposition",
                },
                rows=[
                    record(
                        invoice=key,
                        reviews=reports.get(key, {}).length(),
                        status=status(key),
                    )
                    for key in CASES
                ],
            ),
        },
    )
    states, board = study_board(machine, state_id)
    gate = QuestionCompute(
        question_name="queue",
        question_text="{{ 'open' if shared_state.board.open_cases else 'empty' }}",
    )
    pick = QuestionMultipleChoice(
        question_name="invoice",
        question_text="Which invoice will you cross-check?",
        question_options="{{ shared_state.board.open_cases }}",
    )
    check = QuestionMultipleChoice(
        question_name="decision",
        question_text="{{ shared_state.board.evidence[invoice.answer] }} Do the invoice, order, and receiving log agree?",
        question_options=CHOICES,
    )
    receipt = SurveyMessage(
        question_name="receipt",
        question_text="{{ 'Your review was recorded.' if invoice.answer in shared_state.board.my_reviews else 'This invoice closed before your review was submitted.' }}",
    )
    survey = Survey(
        [
            board.read(),
            gate,
            pick,
            check,
            board.review(
                invoice=pick.answer,
                reviewer=current.agent.respondent_id,
                decision=check.answer,
            ),
            board.read(),
            receipt,
        ]
    )
    survey.add_stop_rule(gate, "{{ queue.answer }} == 'empty'")
    return survey, states
