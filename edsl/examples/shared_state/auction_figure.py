"""Recover the plotted data in Manning, Zhu & Horton, arXiv 2404.11794v2.

Optional dependency for PDF extraction only: pypdf. Supply a local copy of
https://arxiv.org/pdf/2404.11794v2 . The parser deliberately checks the layout
and known axis values. It is specific to the vector plot on printed page 61.
"""

from pathlib import Path
import re


def _points(section):
    return [
        (float(x), float(y))
        for x, y in re.findall(r"^([.\d]+) ([.\d]+) [ml]$", section, re.M)
    ]


def _panel(body, b, c):
    # Read the horizontal and vertical grid lines at $100, $200, $300.
    grid = _points(body)[:12]
    y100, y300 = grid[0][1], grid[4][1]
    x100, x300 = grid[6][0], grid[10][0]

    def price(y):
        return 100 + 200 * (y - y100) / (y300 - y100)

    def key(x):
        value = 100 + 200 * (x - x100) / (x300 - x100)
        level = round(value / 50) * 50
        if abs(value - level) > 0.05 or not 50 <= level <= 350:
            raise ValueError("Unexpected budget coordinate")
        return level

    def line(rgb):
        _, found, stroke = body.partition(rgb + " SCN")
        if not found:
            return {}
        return {key(x): price(y) for x, y in _points(stroke.split("\nS")[0])}

    direct = line("0.000 0.000 1.000")
    assisted = line("1.000 0.000 0.000")
    theory = line("0.000 0.000 0.000")
    # Markers are repeated in the PDF. Use the centroid of each filled
    # triangle and count it once. Observations land within $0.03 of integers.
    points = _points(body.split("0.000 0.000 0.000 scn")[1])
    observed = {}
    for j in range(0, len(points), 3):
        a = key(points[j][0])
        y = price(sum(p[1] for p in points[j : j + 3]) / 3)
        if abs(y - round(y)) > 0.05 or observed.setdefault(a, round(y)) != round(y):
            raise ValueError("Inconsistent clearing price marker")
    # A single point cannot draw a line. Neither forecast is visible there.
    expected = set() if b == c == 350 else set(observed)
    if (
        observed.keys() != theory.keys()
        or direct.keys() != expected
        or assisted.keys() != expected
    ):
        raise ValueError("Unmatched plot series")
    for a, y in observed.items():
        second = sorted((a, b, c))[1]
        if abs(theory[a] - second) > 0.05:
            raise ValueError("Axis calibration failed against the theory line")
        yield dict(
            budget1=a,
            budget2=b,
            budget3=c,
            final_price=y,
            second=second,
            direct=round(direct[a]) if a in direct else None,
            assisted=round(assisted[a], 2) if a in assisted else None,
        )


def extract(pdf):
    from pypdf import PdfReader

    page = PdfReader(str(Path(pdf))).pages[60]
    raw = page["/Resources"]["/XObject"]["/Im5"].get_data().decode("latin1")
    panels = re.findall(r"Q q [.\d]+ [.\d]+ 93.29 93.29 re W n(.*?)Q q", raw, re.S)
    if len(panels) != 49:
        raise ValueError("Expected Figure A.10 from v2")
    rows = []
    for i, panel in enumerate(panels):
        rows.extend(_panel(panel, 350 - 50 * (i % 7), 50 + 50 * (i // 7)))
    if len(rows) != 263 or sum(r["direct"] is None for r in rows) != 1:
        raise ValueError("Unexpected coverage of plotted auctions")
    return rows
