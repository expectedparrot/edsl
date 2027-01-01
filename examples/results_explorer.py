"""Create an offline HTML explorer with synthetic data and no model calls.

Run python examples/results_explorer.py and open commute.html in a browser.
"""

import argparse
from random import Random

from edsl import Agent, Model, Question, Results, Scenario, Survey
from edsl.results import Result, ResultsDatabase


def wave(seed, weights):
    rng = Random(seed)
    modes = ["Train", "Car", "Bus", "Bicycle", "Walking", "Ferry"]
    factors = ["Reliability", "Cost", "Speed", "Comfort", "Accessibility"]
    survey = Survey(
        [
            Question(
                "multiple_choice",
                question_name="commute",
                question_text="How do you usually get to work?",
                question_options=modes,
            ),
            Question(
                "checkbox",
                question_name="other_modes",
                question_text="Which other modes have you used this month?",
                question_options=modes,
            ),
            Question(
                "rank",
                question_name="priorities",
                question_text="What matters most when choosing your route?",
                question_options=factors,
                num_selections=3,
            ),
            Question(
                "list",
                question_name="improvements",
                question_text="What would make your commute easier?",
            ),
            Question(
                "list",
                question_name="journey",
                question_text="Describe each leg of your most recent commute.",
            ),
        ]
    )
    model = Model("test")
    rows = []
    for i in range(120):
        mode = rng.choices(modes, weights=weights)[0]
        other = rng.sample([m for m in modes if m != mode], rng.randrange(4))
        legs = ["Walking", mode] if mode in ("Bus", "Ferry", "Train") else [mode]
        rows.append(
            Result(
                survey=survey,
                agent=Agent(name=f"R{i+1:03d}"),
                scenario=Scenario({"wave": seed}),
                model=model,
                iteration=0,
                answer={
                    "commute": mode,
                    "other_modes": other,
                    "priorities": rng.sample(factors, 3),
                    "improvements": rng.sample(
                        [
                            "Lower fares",
                            "Bike lanes",
                            "Fewer transfers",
                            "More frequent service",
                            "Better sidewalks",
                            "Live arrivals",
                        ],
                        rng.randrange(4),
                    ),
                    "journey": [
                        {"mode": leg, "minutes": rng.randint(4, 34)} for leg in legs
                    ],
                },
            )
        )
    return Results(survey=survey, data=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", nargs="?", default="commute.html")
    path = parser.parse_args().output
    study = ResultsDatabase(
        {
            "Spring": wave(1, [40, 24, 16, 10, 6, 4]),
            "Autumn": wave(2, [28, 22, 14, 20, 11, 5]),
        }
    )
    study.to_explorer(path, title="City commuting survey")
    print(path)
