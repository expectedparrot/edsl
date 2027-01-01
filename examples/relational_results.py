"""Run python examples/relational_results.py to query Results in memory.

Build two local interviews with scripted answers. No inference or credentials
are required. Optionally supply a new visits.sqlite or visits.duckdb path
to run the same queries on a saved database.
"""

import argparse
import sqlite3
from contextlib import closing
from pathlib import Path

from edsl import (
    Agent,
    Model,
    Question,
    QuestionFreeText,
    QuestionList,
    Results,
    Scenario,
    Survey,
)
from edsl.results import Result


def sample_results():
    modes = ["rail", "bus", "car"]
    survey = Survey(
        [
            QuestionFreeText(
                question_name="how_feeling", question_text="How are you feeling?"
            ),
            Question(
                "checkbox",
                question_name="tags",
                question_text="Which travel modes did you use?",
                question_options=modes,
            ),
            Question(
                "rank",
                question_name="preference",
                question_text="Rank your two favorite modes.",
                question_options=modes,
                num_selections=2,
            ),
            Question(
                "budget",
                question_name="spending",
                question_text="Divide $100 across travel modes.",
                question_options=modes,
                budget_sum=100,
            ),
            Question(
                "matrix",
                question_name="ratings",
                question_text="Rate your last trip.",
                question_options=[1, 2, 3],
                option_labels={1: "Poor", 3: "Great"},
                question_items=["Comfort", "Speed"],
            ),
            Question(
                "interview",
                question_name="follow_up",
                question_text="Describe your last trip.",
                interview_guide="Ask about the journey.",
                max_turns=1,
            ),
            QuestionList(
                question_name="visits",
                question_text="List visits with city, score and tags.",
            ),
        ]
    )

    def transcript(reply):
        return [
            {
                "role": "interviewer",
                "content": [{"type": "text", "text": "How was the journey?"}],
            },
            {"role": "respondent", "content": [{"type": "text", "text": reply}]},
        ]

    answers = [
        {
            "how_feeling": "OK",
            "tags": ["rail", "bus"],
            "preference": ["rail", "bus"],
            "spending": [{"rail": 60}, {"bus": 40}, {"car": 0}],
            "ratings": {"Comfort": 3, "Speed": 2},
            "follow_up": transcript("The train was comfortable."),
            "visits": [
                {"city": "Boston", "score": 5, "tags": ["work", "family"]},
                {"city": "Paris", "score": 4, "tags": []},
            ],
        },
        {
            "how_feeling": "Great",
            "tags": ["bus"],
            "preference": ["bus", "rail"],
            "spending": [{"rail": 10}, {"bus": 90}, {"car": 0}],
            "ratings": {"Comfort": 2, "Speed": 3},
            "follow_up": transcript("The bus arrived early."),
            "visits": [],
        },
    ]
    return Results(
        survey=survey,
        data=[
            Result(
                survey=survey,
                agent=Agent(name=name),
                model=Model("test"),
                scenario=Scenario(),
                iteration=0,
                answer=answer,
            )
            for name, answer in zip(["Ada", "Ben"], answers)
        ],
    )


QUERIES = {
    "Budget for each person's first choice": """
        SELECT i."agent.name", r.option, a.allocation
        FROM rankings r
        JOIN allocations a USING (interview_id, option)
        JOIN interviews i ON i._id = r.interview_id
        WHERE r.question_name = 'preference' AND r.rank = 1
          AND a.question_name = 'spending'
        ORDER BY i._id
    """,
    "People who used each mode": """
        SELECT option, count(DISTINCT interview_id)
        FROM selections WHERE question_name = 'tags'
        GROUP BY option ORDER BY option
    """,
    "Ratings with scale labels": """
        SELECT m.interview_id, m.item, m.numeric_value, o.label
        FROM matrix_responses m
        LEFT JOIN question_options o ON m.question_id = o.question_id AND m.choice = o.option
        ORDER BY m.interview_id, m.item
    """,
    "Respondent turns with the saved question text": """
        SELECT t.interview_id, q.question_text, t.turn, t.text
        FROM interview_turns t JOIN questions q USING (question_id)
        WHERE t.speaker = 'respondent' ORDER BY t.interview_id, t.turn
    """,
    "One row per travel mode": """
        SELECT i."agent.name", i."answer.how_feeling", t._index, t.value
        FROM interviews i JOIN answer__tags t ON t._parent_id = i._id
        ORDER BY i._id, t._index
    """,
    "Visits and their tags, including untagged visits": """
        SELECT i."agent.name", v."value.city", v."value.score", t.value
        FROM interviews i
        JOIN answer__visits v ON v._parent_id = i._id
        LEFT JOIN answer__visits__tags t ON t._parent_id = v._id
        ORDER BY i._id, v._index, t._index
    """,
    "Independent counts per person, including people with zero visits": """
        SELECT i."agent.name",
               (SELECT count(*) FROM answer__tags t WHERE t._parent_id = i._id) AS modes,
               (SELECT count(*) FROM answer__visits v WHERE v._parent_id = i._id) AS visits
        FROM interviews i ORDER BY i._id
    """,
}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, nargs="?")
    path = parser.parse_args().output
    results = sample_results()
    if path is None:
        with results.database() as db:
            schema = db.schema()
            print(
                "Rows per view", {k: v["row_count"] for k, v in schema["views"].items()}
            )
            for title, query in QUERIES.items():
                print(title)
                for row in db.sql(query).to_list():
                    print("  ", row)
        raise SystemExit(0)

    print(results.to_database(path))
    if path.suffix.lower() == ".duckdb":
        import duckdb

        connect = duckdb.connect
    else:
        connect = sqlite3.connect
    with closing(connect(str(path))) as db:
        for title, query in QUERIES.items():
            print(title)
            for row in db.execute(query).fetchall():
                print("  ", row)
