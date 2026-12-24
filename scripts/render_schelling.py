"""Render and verify the 50x50 example from saved simulation rows (Pillow + FFmpeg)."""

import argparse
from collections import Counter
import json
import math
from pathlib import Path
import subprocess

from PIL import Image, ImageDraw, ImageFont

W, H, FPS = 1920, 1080, 30
SIDE, CELL, X, Y = 50, 18, 935, 90
INK, PAPER, MUTED, LINE = "#0b1726", "#f2f4ef", "#aebdd0", "#2a3a4f"
BLUE, AMBER, MINT = "#5cb8ff", "#ff995a", "#77e4c1"


def check(rows):
    """Independently reconstruct neighborhood satisfaction and legal destinations."""
    first = rows[0]["residents"]
    assert len(first) == SIDE * SIDE
    roster = Counter(first)
    assert all(n == 1 for k, n in roster.items() if k)
    moves = []
    for t, row in enumerate(rows):
        assert t == row["round"]
        board = row["residents"]
        assert Counter(board) == roster
        same = edges = 0
        unhappy = set()
        for i, p in enumerate(board):
            if not p:
                continue
            y, x = divmod(i, SIDE)
            groups = [
                q[0]
                for dy in (-1, 0, 1)
                for dx in (-1, 0, 1)
                if (dx or dy) and 0 <= y + dy < SIDE and 0 <= x + dx < SIDE
                if (q := board[(y + dy) * SIDE + x + dx])
            ]
            count = groups.count(p[0])
            same += count
            edges += len(groups)
            if count < len(groups) * row["param.threshold"]:
                unhappy.add(p)
        assert len(unhappy) == row["unhappy"]
        assert math.isclose(same / edges, row["similarity"])
        if t + 1 < len(rows):
            dest = {p: i for i, p in enumerate(rows[t + 1]["residents"]) if p}
            moving = [
                (i, dest[p], p) for i, p in enumerate(board) if p and dest[p] != i
            ]
            assert len(moving) == min(len(unhappy), roster[""])
            assert all(p in unhappy and not board[j] for i, j, p in moving)
            moves.append(moving)
    return moves


def font(size, bold=False):
    mac = Path("/System/Library/Fonts/Avenir Next.ttc")
    if mac.exists():
        return ImageFont.truetype(str(mac), size, index=2 if bold else 5)
    return ImageFont.truetype("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf", size)


def token(group, moving=False):
    tile = Image.new("RGBA", (80, 80))
    d = ImageDraw.Draw(tile)

    def shape(box, color):
        if group == "A":
            d.ellipse(box, fill=color)
        else:
            d.rounded_rectangle(box, radius=11, fill=color)

    if moving:
        shape((1, 1, 78, 78), PAPER)
    shape((10, 10, 69, 69), BLUE if group == "A" else AMBER)
    return tile.resize((20, 20), Image.Resampling.LANCZOS)


def xy(i):
    y, x = divmod(i, SIDE)
    return X + x * CELL + 9, Y + y * CELL + 9


def frames(rows, moves):
    base = Image.new("RGB", (W, H), INK)
    d = ImageDraw.Draw(base)

    def text(x, y, msg, size, fill=PAPER, bold=False, anchor="la"):
        d.text((x, y), msg, font=font(size, bold), fill=fill, anchor=anchor)

    text(92, 81, "EDSL    /    SPATIAL SIMULATION", 23, MINT, True)
    text(88, 129, "Schelling’s model", 78, PAPER, True)
    threshold = rows[0]["param.threshold"]
    text(92, 249, f"Residents move if fewer than {threshold:.0%} of their", 32)
    text(92, 293, "occupied neighbors belong to their group.", 32)
    text(92, 347, "Movers take randomly assigned vacant cells.", 27, MUTED)
    counts = Counter(p[:1] for p in rows[0]["residents"])
    for x, g, label in [(92, "A", "A"), (357, "B", "B"), (622, "", "Vacant")]:
        if g == "A":
            d.ellipse((x, 429, x + 25, 454), fill=BLUE)
        elif g == "B":
            d.rounded_rectangle((x, 429, x + 25, 454), 5, fill=AMBER)
        else:
            d.ellipse((x + 4, 433, x + 21, 450), fill="#526277")
        text(
            x + 41,
            421,
            f"{'Group ' if g else ''}{label}  {counts[g]:,}",
            24,
            PAPER,
            True,
        )
    for y in (506, 710):
        d.line((92, y, 820, y), fill=LINE, width=2)
    for x, label in [(92, "Round"), (343, "Dissatisfied"), (633, "Moves")]:
        text(x, 538, label, 25, MUTED, True)
    text(92, 748, "Same-group neighbor share", 30, PAPER, True)
    for y, label in [(832, "100%"), (980, "0%")]:
        text(92, y, label, 20, MUTED, anchor="lm")
        d.line((165, y, 820, y), fill=LINE, width=2)
    d.line((165, 906, 820, 906), fill=LINE, width=2)
    text(92, 1009, "50 × 50 grid   /   Up to eight neighbors per cell", 21, MUTED)
    size = SIDE * CELL
    d.rounded_rectangle(
        (X - 12, Y - 12, X + size + 12, Y + size + 12), radius=14, fill="#112337"
    )
    pieces = {(g, m): token(g, m) for g in "AB" for m in (True, False)}
    for i in range(SIDE**2):
        x, y = xy(i)
        d.ellipse((x - 3, y - 3, x + 3, y + 3), fill="#465771")

    def place(im, x, y, p, moving=False):
        tile = pieces[p[0], moving]
        im.paste(tile, (round(x) - 10, round(y) - 10), tile)

    path = []
    for t, row in enumerate(rows):
        board = row["residents"]
        moving = moves[t] if t < len(moves) else []
        origins = {a for a, b, p in moving}
        static = base.copy()
        d = ImageDraw.Draw(static)
        text(92, 578, f"{t:02d}", 75, bold=True)
        text(343, 578, f'{row["unhappy"]:,}', 75, bold=True)
        text(633, 578, f"{len(moving):,}", 75, bold=True)
        text(820, 733, f'{row["similarity"]:.1%}', 46, MINT, True, "ra")
        pt = (
            round(165 + 655 * t / max(1, len(rows) - 1)),
            round(980 - 148 * row["similarity"]),
        )
        path.append(pt)
        if len(path) > 1:
            d.line(path, fill=MINT, width=5, joint="curve")
        x, y = pt
        d.ellipse((x - 7, y - 7, x + 7, y + 7), fill=MINT)
        for i, p in enumerate(board):
            if p and i not in origins:
                place(static, *xy(i), p)
        if t == len(rows) - 1:
            if not row["unhappy"]:
                text(820, 80, "ALL SATISFIED", 23, MINT, True, "ra")
            yield static, 3 * FPS
            return
        still = static.copy()
        for i, j, p in moving:
            place(still, *xy(i), p)
        yield still, (3 * FPS if t == 0 else 16 if t < 9 else 9)
        # Interpolate only verified origin/destination pairs. Metrics change on arrival.
        duration = 23 if t < 9 else 18
        for f in range(1, duration):
            im = static.copy()
            u = (1 - math.cos(math.pi * f / duration)) / 2
            for i, j, p in moving:
                x, y = xy(i)
                a, b = xy(j)
                place(im, x + u * (a - x), y + u * (b - y), p, True)
            yield im, 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    render(json.loads(args.results.read_text())["rounds"], args.output)


def render(rows, output):
    """Verify one saved trajectory and render its transitions as a silent MP4."""
    moves = check(rows)
    print(
        f"Verified {len(rows)} boards, {sum(map(len,moves))} relocations.", flush=True
    )
    cmd = [
        "ffmpeg",
        "-loglevel",
        "error",
        "-n",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{W}x{H}",
        "-r",
        str(FPS),
        "-i",
        "-",
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "16",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(output),
    ]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE) as movie:
        for frame, repeat in frames(rows, moves):
            pixels = frame.tobytes()
            for _ in range(repeat):
                movie.stdin.write(pixels)
        movie.stdin.close()
        if movie.wait():
            raise RuntimeError("Could not encode movie")


if __name__ == "__main__":
    main()
