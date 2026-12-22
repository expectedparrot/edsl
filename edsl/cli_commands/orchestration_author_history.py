"""Assert the exact own-history sequence captured when an authored step opens."""

import json
import click

from .orchestration_author import (
    ancestors,
    check_assigned,
    edit,
    rehearsal_case,
)


def register_history_checks(author):
    @author.command("case-history")
    @click.option("--case", required=True)
    @click.option("--step", required=True)
    @click.option("--participant", required=True)
    @click.option(
        "--entry",
        type=(str, str, str),
        multiple=True,
        help="SOURCE_STEP QUESTION ANSWER_JSON; repeat in the expected recall order.",
    )
    @click.option("--empty", is_flag=True, help="Expect no recalled entries.")
    @edit
    def check_history(data, case, step, participant, entry, empty):
        row = check_assigned(data, step, participant)
        if bool(entry) == empty:
            raise ValueError("Supply --entry or --empty, but not both")
        prior = ancestors(data, row)
        entries = []
        seen = set()
        for source, question, raw_answer in entry:
            source_row = check_assigned(data, source, participant)
            if source not in prior:
                raise ValueError("History source must be an ancestor step")
            if question not in [
                q["question_name"] for q in source_row["survey"]["questions"]
            ]:
                raise ValueError("Unknown history question")
            if (source, question) in seen:
                raise ValueError("Duplicate history entry")
            seen.add((source, question))
            answer = json.loads(raw_answer)
            # Refuse non-JSON numeric constants accepted by Python's decoder.
            json.dumps(answer, allow_nan=False)
            entries.append(
                dict(source_step=source, question_name=question, answer=answer)
            )
        checks = rehearsal_case(data, case).setdefault("expected_history", [])
        if any((c["step"], c["participant"]) == (step, participant) for c in checks):
            raise ValueError("Duplicate history expectation")
        checks.append(dict(step=step, participant=participant, entries=entries))
