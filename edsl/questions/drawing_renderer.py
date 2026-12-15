"""Deterministic SVG rendering in data coordinates, with optional PNG export."""

import base64
from html import escape

from .drawing_geometry import DASHES, validate_definition


def svg(q, strokes):
    """Use a square inner plot, independent of the legend and axis margins."""
    validate_definition(q)
    axes = q.background == "cartesian"
    left, top, side = (90, 24, 480) if axes else (12, 12, 480)
    bottom = top + side
    width = left + side + (36 if axes else 12)
    legend_y = bottom + (84 if axes else 32)
    legend = q.initial_lines + (q.lines or [])
    height = legend_y + 26 * len(legend) if legend else legend_y - 16
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" font-family="sans-serif" font-size="14" fill="#202937">',
        f"<title>{escape(q.question_text)}</title>",
        '<rect width="100%" height="100%" fill="white"/>',
    ]

    def text(x, y, label, anchor="middle", extra=""):
        parts.append(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" {extra}>{escape(label)}</text>'
        )

    def path(points, style):
        color = style.get("color", "#000000")
        weight = style.get("width", 2)
        if len(points) == 1:
            x, y = points[0]
            parts.append(f'<circle cx="{x}" cy="{y}" r="{weight / 2}" fill="{color}"/>')
            return
        coords = " ".join(f"{x:.15g},{y:.15g}" for x, y in points)
        pattern = DASHES[style.get("style", "solid")]
        dash = f' stroke-dasharray="{pattern}"' if pattern else ""
        parts.append(
            f'<polyline points="{coords}" fill="none" stroke="{color}" stroke-width="{weight}"'
            f' stroke-linejoin="round" stroke-linecap="round"{dash}/>'
        )

    if q.background != "blank":
        for i in range(11):
            t = i / 10
            x, y = left + t * side, bottom - t * side
            parts.append(
                f'<path d="M{x} {top}v{side} M{left} {y}h{side}" stroke="#d7dee7"/>'
            )
            if axes and i % 2 == 0:
                x0, x1 = q.x_range
                y0, y1 = q.y_range
                text(x, bottom + 22, f"{x0 * (1-t) + x1 * t:g}")
                text(left - 10, y + 5, f"{y0 * (1-t) + y1 * t:g}", "end")
    if axes:
        parts.append(
            f'<path d="M{left} {top}v{side}h{side}" fill="none" stroke="#202937"/>'
        )
        text(left + side / 2, bottom + 50, q.x_label or "x")
        text(-top - side / 2, 18, q.y_label or "y", extra='transform="rotate(-90)"')
    styles = {line["name"]: line for line in q.lines or []}
    for stroke in [*q.initial_lines, *strokes]:
        points = [q._normalize(pair) for pair in stroke["points"]]
        path(
            [(left + u * side, bottom - v * side) for u, v in points],
            styles.get(stroke.get("line"), stroke),
        )
    for i, line in enumerate(legend):
        y = legend_y + 26 * i
        path([(left, y), (left + 46, y)], line)
        label = line.get("label", line["name"])
        text(
            left + 58, y + 5, label + (" (locked)" if "points" in line else ""), "start"
        )
    return "".join(parts) + "</svg>"


def render_file(q, strokes, format):
    from ..scenarios import FileStore

    content = svg(q, strokes).encode()
    if format == "png":
        import shutil
        import subprocess

        converter = shutil.which("rsvg-convert")
        if converter:
            content = subprocess.run(
                [converter, "--format=png"],
                input=content,
                stdout=subprocess.PIPE,
                check=True,
            ).stdout
        else:
            try:
                from cairosvg import svg2png
            except ImportError as exc:
                raise ImportError(
                    "PNG export requires rsvg-convert or CairoSVG."
                ) from exc
            content = svg2png(bytestring=content)
    elif format != "svg":
        raise ValueError("format must be 'svg' or 'png'")
    return FileStore(
        base64_string=base64.b64encode(content).decode("ascii"),
        binary=True,
        suffix=format,
        mime_type="image/png" if format == "png" else "image/svg+xml",
        extracted_text="",
    )
