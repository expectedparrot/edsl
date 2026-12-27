"""Run from the EDSL checkout with python -m scripts.schelling_demo my-run.

The default Rust backend needs Cargo at build time. The Python backend produces
the same boards. Movie rendering uses Pillow and FFmpeg with libx264.
"""

import argparse
import csv
from pathlib import Path

from edsl.examples.shared_state.schelling import personas, schelling
from scripts.render_schelling import render


def generate(directory, *, threshold=0.4, seed=42, backend="rust"):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)

    # Freeze the initial board with 1,125 members of each group and 250 vacancies.
    roster = personas(side=50, vacancies=250, seed=seed)
    plan = schelling(side=50, roster=roster, threshold=threshold, seed=seed)
    roster.git.save(str(directory / "schelling.personas.ep"), sync_coop=False)
    (directory / "schelling.plan.json").write_text(plan.to_json(), encoding="utf-8")

    results = plan.run(backend=backend)
    (directory / "schelling.results.json").write_text(
        results.to_json(), encoding="utf-8"
    )
    rows = results.rows["rounds"]
    with (directory / "schelling.rounds.csv").open(
        "w", newline="", encoding="utf-8"
    ) as f:
        writer = csv.writer(f)
        writer.writerow(
            ["round", "threshold", "unhappy", "similarity", "moves_into_round"]
        )
        previous = None
        for row in rows:
            ids = row["residents"]
            moved = (
                0
                if previous is None
                else sum(
                    bool(person) and person != old for person, old in zip(ids, previous)
                )
            )
            writer.writerow(
                [row["round"], threshold, row["unhappy"], row["similarity"], moved]
            )
            previous = ids

    movie = directory / "schelling.mp4"
    render(rows, movie)
    return movie


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", help="New output directory")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--threshold", type=float, default=0.4)
    parser.add_argument("--backend", choices=["python", "rust"], default="rust")
    print(generate(**vars(parser.parse_args())))
