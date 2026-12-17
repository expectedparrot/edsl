"""Plot directly relevant published human benchmarks beside model responses."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import plot_style  # noqa: E402,F401

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt


ROOT = Path(__file__).resolve().parents[1]
PLOT_OUT = ROOT / "writeup" / "plots" / "published_human_benchmarks.png"
SUMMARY = ROOT / "analysis" / "summary_model_comparison.json"

LINDA_CONJUNCTION = "Linda is a bank teller and active in a feminist organization."
BAT_BALL_INTUITIVE = "$0.10"

HUMAN = "#657786"
PERSIMMON = plot_style.DIVERGING2[0]
GPT6 = plot_style.DIVERGING2[1]


def draw_panel(ax, title, rows):
    y = list(range(len(rows)))
    values = [row[1] for row in rows]
    labels = [row[0] for row in rows]
    colors = [row[2] for row in rows]
    bars = ax.barh(y, values, color=colors, height=0.66)
    for bar, row in zip(bars, rows):
        ax.text(
            bar.get_width() + 1.2,
            bar.get_y() + bar.get_height() / 2,
            f"{row[1]:.0f}% (n={row[3]})",
            va="center",
            ha="left",
            fontsize=10,
        )
    ax.set_yticks(y, labels)
    ax.invert_yaxis()
    ax.set_xlim(0, 110)
    ax.set_xticks([0, 20, 40, 60, 80, 100])
    ax.set_xlabel("Share selecting the named response (%)")
    ax.set_title(title)


def model_rows(item: dict, option: str) -> list[tuple]:
    """Return each model's share choosing ``option`` among its valid responses."""
    rows = []
    for label, prefix, color in (
        ("Persimmon v0.1", "persimmon", PERSIMMON),
        ("GPT-6.2-Sol", "gpt6", GPT6),
    ):
        valid_n = item[f"{prefix}_valid_n"]
        count = item[f"{prefix}_answer_counts"].get(option, 0)
        share = 100 * count / valid_n if valid_n else 0
        rows.append((label, share, color, valid_n))
    return rows


def main() -> None:
    summary = json.loads(SUMMARY.read_text(encoding="utf-8"))
    items = {item["name"]: item for item in summary["items"]}
    fig, axes = plt.subplots(1, 2, figsize=plot_style.FIGSIZE["two_wide"])
    draw_panel(
        axes[0],
        "Linda: conjunction chosen",
        [
            ("Tversky & Kahneman 1983", 85, HUMAN, 142),
            ("Oechssler et al. 2009: lower CRT", 62.6, HUMAN, 157),
            ("Oechssler et al. 2009: higher CRT", 38.3, HUMAN, 407),
            *model_rows(items["linda_conjunction"], LINDA_CONJUNCTION),
        ],
    )
    draw_panel(
        axes[1],
        "Bat-and-ball: intuitive $0.10 answer",
        [
            ("Oechssler et al. 2009", 40.2, HUMAN, 564),
            *model_rows(items["bat_ball"], BAT_BALL_INTUITIVE),
        ],
    )
    plot_style.save(fig, PLOT_OUT)
    plt.close(fig)
    print(PLOT_OUT)


if __name__ == "__main__":
    main()
