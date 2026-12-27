"""Print a Job as scannable paper and read the scans back into Results, all locally.

Each scenario becomes one printed version. Every sheet carries a QR with the form
identifier, version and page number, so the form can be photocopied freely: each
complete scanned copy becomes one Result. Nothing is uploaded and no Coop survey is
created. Fields the reader cannot settle (handwriting, drawings, unclear marks) are
left for review: a person or coding agent supplies corrections, or an EDSL review
Job asks a vision model to read each crop.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
from enum import Enum
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterable, Optional, Union

from .base import EndOfSurvey

from .paper import LOCAL_FORM_PREFIX as PREFIX
from .paper_fields import printed_geometry
PREPRESS = PREFIX + "0000000000"
SETTINGS_KEY = "/EDSLPaperSettings"
MAX_VERSIONS = 200
MAX_SHEETS = 2000


# ----------------------------------------------------------------------------
# Printing
# ----------------------------------------------------------------------------


def _components(job):
    """Return the survey and the scenarios to print, refusing respondent data."""
    from ..jobs import Jobs
    from ..scenarios import Scenario, ScenarioList
    from .survey import Survey

    if isinstance(job, Survey):
        return job, ScenarioList([Scenario({})])
    if not isinstance(job, Jobs):
        raise TypeError("Supply a Survey or a Jobs object.")
    if len(job.agents):
        raise ValueError(
            "Paper versions are printed from the survey and scenarios only. "
            "Remove the AgentList: the people filling in the paper are the respondents."
        )
    scenarios = job.scenarios if len(job.scenarios) else ScenarioList([Scenario({})])
    if len(scenarios) > MAX_VERSIONS:
        raise ValueError(f"Print at most {MAX_VERSIONS} versions (scenarios) at a time.")
    return job.survey, scenarios


def _scenario_data(scenario) -> dict:
    data = scenario.to_dict(add_edsl_version=False)
    data.pop("edsl_class_name", None)
    return data


def resolve_version(survey, scenario):
    """Fill scenario values into every question, keeping rules and question names."""
    from .survey import Survey

    values = dict(scenario)
    replacements = {**values, "scenario": values}
    questions = []
    for q in survey.questions:
        rendered = q.render(replacements)
        text = json.dumps(rendered.to_dict(add_edsl_version=False), default=str)
        if "{{" in text or "{%" in text:
            raise ValueError(
                f"{q.question_name} still contains a template after filling in the scenario. "
                "Paper forms print fixed wording: pipe only scenario fields, not earlier answers."
            )
        questions.append(rendered)
    data = survey.to_dict(add_edsl_version=False)
    data["questions"] = [q.to_dict(add_edsl_version=False) for q in questions]
    return Survey.from_dict(data)


def _fingerprint(survey, scenarios, title, schema, layouts) -> str:
    payload = dict(
        survey=survey.to_dict(add_edsl_version=False),
        scenarios=[_scenario_data(s) for s in scenarios],
        title=title,
        schema=schema or {},
        fields=[layout["fields"] for layout in layouts],
    )
    blob = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()[:10]


def _renderer(schema, card_logo=None):
    from .paper import _render

    paper = ((schema or {}).get("survey") or {}).get("paper") or {}
    if paper.get("print_defaults", {}).get("page_size", "letter") not in ("letter", "a4"):
        from functools import partial

        from .paper_card import render_card

        return partial(render_card, logo=card_logo)
    return _render


AI_NOTICE = "AI may read handwriting and drawings on this form. Unclear answers are checked."


# The header write-in line (name_label). It is not a question: its reading becomes
# the paper_name trait.
NAME_FIELD = "_name"


def _render_versions(survey, scenarios, title, schema, code, notice=None, card_logo=None):
    """Render every version with the given form code. Returns (pdfs, layouts, warnings)."""
    from .paper import collection_copy, paper_split
    from .paper_draw import print_text

    paper = ((schema or {}).get("survey") or {}).get("paper") or {}
    mode = paper.get("print_defaults", {}).get("collection_mode") or "proctor"
    if mode != "proctor":
        raise ValueError("Locally read forms are collected by the organizer. Use collection_mode='proctor'.")
    renderer = _renderer(schema, card_logo)
    pdfs, layouts, warnings = [], [], []
    label = print_text(title, "the survey title")
    for index, scenario in enumerate(scenarios):
        version = resolve_version(survey, scenario)
        with printed_geometry():
            online = paper_split(version, schema or {})
        if online:
            raise ValueError(
                f"These questions cannot be printed: {', '.join(online)}. "
                "Remove them or collect them with Humanize."
            )
        args = (version, label, code, mode, notice, schema or {}, False, [])
        token = str(index + 1)
        with printed_geometry():
            _, first = renderer(*args)
            pdf, layout = renderer(*args, [token], first["page_count"])
        for warning in layout["warnings"]:
            note = warning if len(scenarios) == 1 else f"Version {token}: {warning}"
            if note not in warnings:
                warnings.append(note)
        pdfs.append(pdf)
        layouts.append(layout)
    return pdfs, layouts, warnings


def build_forms(job, title="Survey", *, humanize_schema=None, transcribe_model=None, card_logo=None):
    """Return (pdf_bytes, form) for a Job or Survey. form describes how to read scans.

    transcribe_model names the vision model that will read handwriting and
    anything else the scanner cannot settle. The form then discloses AI reading,
    and the reader uses that model unless told otherwise.
    """
    try:
        from PyPDF2 import PdfReader, PdfWriter
    except ImportError as exc:
        from edsl.utilities.optional_packages import missing_package

        raise missing_package("Printing surveys", "edsl[paper]", exc) from exc

    survey, scenarios = _components(job)
    if transcribe_model is not None and not isinstance(transcribe_model, str):
        transcribe_model = transcribe_model.model
    if humanize_schema:
        from ..coop.coop_humanize_schema import (
            HumanizeSchemaValidationError,
            validate_humanize_schema,
        )

        try:
            validate_humanize_schema(survey, humanize_schema)
        except HumanizeSchemaValidationError as exc:
            raise ValueError(str(exc)) from exc
    # The identifier covers the printed layout, so a different EDSL release that
    # moves a bubble cannot silently misread sheets printed by this one.
    notice = AI_NOTICE if transcribe_model else None
    _, layouts, _ = _render_versions(
        survey, scenarios, title, humanize_schema, PREPRESS, notice, card_logo
    )
    form_id = _fingerprint(survey, scenarios, title, humanize_schema, layouts)
    code = PREFIX + form_id
    pdfs, layouts, warnings = _render_versions(
        survey, scenarios, title, humanize_schema, code, notice, card_logo
    )
    writer = PdfWriter()
    manifests = []
    for pdf, layout in zip(pdfs, layouts):
        for page in PdfReader(io.BytesIO(pdf)).pages:
            writer.add_page(page)
        manifests.append(
            dict(
                fields=layout["fields"],
                pages=layout["page_count"],
                packets=1,
                canvas_size=layout.get("canvas_size", [612, 792]),
                live=False,
                fillable=False,
            )
        )
    writer.add_metadata(
        {
            "/Title": title,
            "/Keywords": "EDSL-PAPER-2:"
            + base64.b64encode(
                json.dumps(manifests, separators=(",", ":")).encode()
            ).decode(),
            # Lets the reader recover the print settings from the blank form.
            SETTINGS_KEY: json.dumps(
                dict(
                    title=title,
                    humanize_schema=humanize_schema or {},
                    transcribe_model=transcribe_model,
                ),
                separators=(",", ":"),
            ),
        }
    )
    out = io.BytesIO()
    writer.write(out)
    form = dict(
        pdf=out.getvalue(),
        form_id=form_id,
        code=code,
        survey=survey,
        scenarios=scenarios,
        layouts=layouts,
        versions=len(layouts),
        pages=[layout["page_count"] for layout in layouts],
        warnings=warnings,
        transcribe_model=transcribe_model,
    )
    return out.getvalue(), form


def form_settings(path) -> dict:
    """Return the title and Humanize schema saved in a PDF printed by build_forms."""
    from PyPDF2 import PdfReader

    metadata = PdfReader(str(path)).metadata or {}
    raw = metadata.get(SETTINGS_KEY)
    if not raw:
        raise ValueError(
            "This PDF has no saved print settings. Use the blank PDF from "
            "ep jobs export-pdf, or pass --title and --schema."
        )
    return json.loads(raw)


# ----------------------------------------------------------------------------
# Reading scans (ported from the Coopr scanner, which is CPU-only and local)
# ----------------------------------------------------------------------------


def _vision():
    try:
        import cv2
        import numpy as np
        import pypdfium2
        import zxingcpp
        from PIL import Image, ImageOps
    except ImportError as exc:
        from edsl.utilities.optional_packages import missing_package

        raise missing_package("Reading scans", "edsl[paper]", exc) from exc
    return SimpleNamespace(
        cv2=cv2, np=np, pdfium=pypdfium2, zxing=zxingcpp, Image=Image, ImageOps=ImageOps
    )


def scan_images(path, v=None):
    """Yield (page_number, grayscale array) for a PDF or one image file."""
    v = v or _vision()
    data = Path(path).read_bytes()
    if data.startswith(b"%PDF-"):
        doc = v.pdfium.PdfDocument(data)
        try:
            for number, page in enumerate(doc, 1):
                width, height = page.get_size()
                bitmap = page.render(scale=2000 / max(width, height), grayscale=True)
                yield number, bitmap.to_numpy().reshape(bitmap.height, bitmap.width).copy()
                bitmap.close()
                page.close()
        finally:
            doc.close()
    else:
        with v.Image.open(io.BytesIO(data)) as photo:
            photo.thumbnail((2600, 2600))
            yield 1, v.np.asarray(v.ImageOps.exif_transpose(photo).convert("L"))


def _qr_area(layout):
    left, top, right, bottom = (round(x * 3) for x in layout["qr_box"])
    return slice(top, bottom), slice(left, right)


def _align(image, layout, v):
    cv2, np = v.cv2, v.np
    detector = cv2.aruco.ArucoDetector(
        cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
    )
    corners, ids, _ = detector.detectMarkers(image)
    if ids is not None:
        keep = [i for i, n in enumerate(ids.flatten()) if n in (0, 1, 2, 3)]
        ids = ids[keep]
        corners = [corners[i] for i in keep]
    if ids is None or sorted(ids.flatten()) != [0, 1, 2, 3]:
        raise ValueError("Show all four corner marks and one sheet per page.")
    points = np.float32([c.mean(axis=1)[0] for c in corners])[ids.flatten().argsort()]
    target = np.float32(layout["markers"]) * 3
    matrix = cv2.getPerspectiveTransform(points, target)
    size = tuple(round(x * 3) for x in layout.get("canvas_size", (612, 792)))
    aligned = cv2.warpPerspective(image, matrix, size)
    region = aligned[_qr_area(layout)]
    qr = v.zxing.read_barcode(region, formats=v.zxing.BarcodeFormat.QRCode)
    for cutoff in (100, 55, 155, 200):
        if qr:
            break
        binary = cv2.threshold(region, cutoff, 255, cv2.THRESH_BINARY)[1]
        qr = v.zxing.read_barcode(binary, formats=v.zxing.BarcodeFormat.QRCode)
    return aligned, (qr.text if qr else "")


def _identify(value, form):
    """Return (version_index, page_number) from a decoded QR value."""
    if not value.startswith(PREFIX):
        raise ValueError("Unreadable QR or not an EDSL paper form.")
    code, _, rest = value.partition("#")
    if code != form["code"]:
        raise ValueError(
            "This sheet belongs to a different form. Read it with the same Job, "
            "title and schema that printed it."
        )
    token, _, number = rest.partition(".")
    if not (token.isdecimal() and number.isdecimal()):
        raise ValueError("Unrecognized sheet identifier.")
    version, page = int(token) - 1, int(number)
    if not (0 <= version < form["versions"] and 1 <= page <= form["pages"][version]):
        raise ValueError("Unrecognized sheet identifier.")
    return version, page


def _encode_png(v, array):
    _, encoded = v.cv2.imencode(".png", array)
    return encoded.tobytes()


def _page_index(form, version, page):
    return sum(form["pages"][:version]) + page - 1


def _blank_ink(form, version, page, v):
    """Ink printed on the blank sheet, slightly widened, in aligned scan coordinates.

    Subtracting it from a scan leaves only what the respondent wrote, so printed
    ticks, grids, plot axes and ruled lines never read as answers.
    """
    cache = form.setdefault("_blank_ink", {})
    key = (version, page)
    if key not in cache:
        cv2 = v.cv2
        doc = v.pdfium.PdfDocument(form["pdf"])
        try:
            sheet = doc[_page_index(form, version, page)]
            width, height = sheet.get_size()
            bitmap = sheet.render(scale=2000 / max(width, height), grayscale=True)
            image = bitmap.to_numpy().reshape(bitmap.height, bitmap.width).copy()
        finally:
            doc.close()
        aligned, _ = _align(image, form["layouts"][version], v)
        ink = cv2.adaptiveThreshold(
            aligned, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 101, 32
        )
        cache[key] = cv2.dilate(ink, v.np.ones((9, 9), v.np.uint8))
    return cache[key]


def _marks(residual, rows, cols, v, min_area=40):
    """Connected strokes in a region: list of (x0, y0, x1, y1, cx, area) in pixels."""
    region = residual[rows, cols]
    count, _, stats, centroids = v.cv2.connectedComponentsWithStats(region, connectivity=8)
    found = []
    for i in range(1, count):
        x, y, w, h, area = stats[i]
        if area >= min_area:
            found.append(
                (
                    cols.start + x,
                    rows.start + y,
                    cols.start + x + w,
                    rows.start + y + h,
                    cols.start + centroids[i][0],
                    area,
                )
            )
    return found


def _scale_value(field, x_pixels, *, continuous=False):
    """Map a horizontal position on a printed scale to a value.

    Returns (value, note). A stepped scale (a slider that prints its step, or a
    labeled rating) rounds to the nearest position. A bracket's instructions give
    no step, so its legs keep the measured position to a tenth of a tick,
    snapping to a tick when they nearly touch one. None means off the scale.
    """
    from decimal import Decimal

    from .paper_fields import axis_value

    left, _, right = field["scale_line"]
    axis = field.get("axis")
    steps = axis["intervals"] if axis else len(field["options"]) - 1
    position = (x_pixels / 3 - left) / (right - left) * steps
    if not -0.3 <= position <= steps + 0.3:
        return None, None
    position = min(max(position, 0), steps)
    index = round(position)
    offset = abs(position - index)
    if continuous and axis and offset > 0.1:
        tenth = Decimal(str(axis["step"])) / 10
        raw = Decimal(str(axis["start"])) + Decimal(str(position)) * Decimal(str(axis["step"]))
        value = (raw / tenth).quantize(Decimal(1)) * tenth
        return (int(value) if value == value.to_integral() else float(value)), None
    value = axis_value(axis, index) if axis else field["options"][index]
    note = None
    if offset > 0.4:
        note = f"The mark is nearly midway between two values; recorded the nearer, {value}."
    return value, note


def _read_x(field, residual, v, *, continuous=False):
    """Read one X centered on a printed scale. Returns (value, issue, note)."""
    left, y, right = field["scale_line"]
    rows = slice(round(3 * (y - 14)), round(3 * (y + 14)))
    cols = slice(round(3 * (left - 12)), round(3 * (right + 12)))
    found = _marks(residual, rows, cols, v)
    if not found:
        return None, None, None
    steps = field["axis"]["intervals"] if field.get("axis") else len(field["options"]) - 1
    pitch = 3 * (right - left) / steps
    centers = [m[4] for m in found]
    if max(centers) - min(centers) > max(0.5 * pitch, 30):
        return None, "More than one mark on the scale.", None
    center = sum(m[4] * m[5] for m in found) / sum(m[5] for m in found)
    value, note = _scale_value(field, center, continuous=continuous)
    if value is None:
        return None, "The mark is off the scale.", None
    return value, None, note


def _read_bracket(field, residual, v):
    """Read a bracket over a scale, or one X for equal endpoints.

    Returns ((lo, hi), (lo_issue, hi_issue), note). Each leg is located where it
    meets the line, so a slanted or wavy top bar does not move the endpoints.
    """
    left, y, right = field["scale_line"]
    rows = slice(round(3 * (y - 26)), round(3 * (y + 12)))
    cols = slice(round(3 * (left - 12)), round(3 * (right + 12)))
    found = _marks(residual, rows, cols, v)
    if not found:
        return (None, None), (None, None), None
    if max(m[3] for m in found) > 3 * (y + 3.5):
        # Bracket legs stop at the line. A mark crossing below it is an X.
        value, issue, note = _read_x(field, residual, v, continuous=True)
        return (value, value), (issue, issue), note
    feet = _marks(residual, slice(round(3 * (y - 8)), round(3 * (y - 1))), cols, v, min_area=6)
    if len(feet) < 2:
        issue = "Only one bracket leg reaches the line."
        return (None, None), (issue, issue), None
    feet.sort(key=lambda m: m[4])
    ends = [_scale_value(field, foot[4], continuous=True)[0] for foot in (feet[0], feet[-1])]
    issues = tuple(None if end is not None else "A bracket leg is off the scale." for end in ends)
    return tuple(ends), issues, None


def _skeleton(binary, v):
    """Zhang-Suen thinning: one-pixel-wide strokes that stay connected."""
    np = v.np
    image = np.pad((binary > 0).astype(np.uint8), 1)
    while True:
        changed = False
        for step in (0, 1):
            p2, p3, p4 = image[:-2, 1:-1], image[:-2, 2:], image[1:-1, 2:]
            p5, p6, p7 = image[2:, 2:], image[2:, 1:-1], image[2:, :-2]
            p8, p9 = image[1:-1, :-2], image[:-2, :-2]
            ring = [p2, p3, p4, p5, p6, p7, p8, p9, p2]
            count = sum(ring[:8])
            transitions = sum(((a == 0) & (b == 1)).astype(np.uint8) for a, b in zip(ring, ring[1:]))
            if step == 0:
                edge = (p2 * p4 * p6 == 0) & (p4 * p6 * p8 == 0)
            else:
                edge = (p2 * p4 * p8 == 0) & (p2 * p6 * p8 == 0)
            remove = (image[1:-1, 1:-1] == 1) & (count >= 2) & (count <= 6) & (transitions == 1) & edge
            if remove.any():
                image[1:-1, 1:-1][remove] = 0
                changed = True
        if not changed:
            return image[1:-1, 1:-1] * 255


def _trace(skeleton, v, min_pixels=12):
    """Order skeleton pixels into polylines. Returns a list of [(x, y), ...] in pixels."""
    np = v.np
    ys, xs = np.nonzero(skeleton)
    pixels = set(zip(xs.tolist(), ys.tolist()))
    steps = [(-1, -1), (0, -1), (1, -1), (-1, 0), (1, 0), (-1, 1), (0, 1), (1, 1)]

    def neighbors(p):
        return [(p[0] + dx, p[1] + dy) for dx, dy in steps if (p[0] + dx, p[1] + dy) in pixels]

    paths = []
    while pixels:
        # Start from an endpoint when one exists, so an open curve is traced end to end.
        start = next((p for p in pixels if len(neighbors(p)) == 1), next(iter(pixels)))
        path, current = [start], start
        pixels.discard(start)
        while True:
            options = neighbors(current)
            if not options:
                break
            # Prefer straight-on continuation over side branches.
            if len(path) > 1:
                dx, dy = current[0] - path[-2][0], current[1] - path[-2][1]
                options.sort(key=lambda p: -((p[0] - current[0]) * dx + (p[1] - current[1]) * dy))
            current = options[0]
            pixels.discard(current)
            path.append(current)
        if len(path) >= min_pixels:
            paths.append(path)
    return paths


def digitize_drawing(field, residual, v, ink=None):
    """Turn the respondent's ink in a drawing frame into strokes in plot units.

    The blank form is already subtracted, so printed grids, axes and starting
    lines are gone. Returns (answer_json or None, note).
    """
    cv2, np = v.cv2, v.np
    x0, y0, x1, y1 = (int(round(3 * i)) for i in field["box"])
    inset = 4
    region = residual[y0 + inset : y1 - inset, x0 + inset : x1 - inset]
    if cv2.countNonZero(region) < 80:
        return None, None
    if ink is not None:
        # Subtracting the printed grid also cuts the pen line where it crosses a
        # grid line. Restore the scan's ink just around the respondent's marks.
        near = cv2.dilate(region, np.ones((13, 13), np.uint8))
        region = cv2.bitwise_and(ink[y0 + inset : y1 - inset, x0 + inset : x1 - inset], near)
    joined = cv2.morphologyEx(region, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    paths = _trace(_skeleton(joined, v), v)
    if not paths:
        return None, None
    (xmin, xmax), (ymin, ymax) = field["plot"]["x"], field["plot"]["y"]
    width, height = x1 - x0, y1 - y0
    strokes = []
    for path in sorted(paths, key=len, reverse=True)[:100]:
        curve = np.array([[p[0] + inset, p[1] + inset] for p in path], dtype=np.int32).reshape(-1, 1, 2)
        simple = cv2.approxPolyDP(curve, 1.5, False).reshape(-1, 2)
        points = [
            [
                round(min(max(xmin + px / width * (xmax - xmin), xmin), xmax), 3),
                round(min(max(ymax - py / height * (ymax - ymin), ymin), ymax), 3),
            ]
            for px, py in simple
        ]
        stroke = {"points": points}
        if field.get("key"):
            stroke["line"] = field["key"]
        strokes.append(stroke)
    # Draw order is unknown on paper; strokes go left to right.
    strokes.sort(key=lambda s: min(p[0] for p in s["points"]))
    note = f"Digitized {len(strokes)} stroke(s) from the scan. Stroke order is left to right."
    return json.dumps({"strokes": strokes}), note


def _read_circles(field, ink, cv2):
    """Read one row of answer circles. Returns (answer, issue, note).

    Only a genuine conflict (two clearly filled circles of similar darkness on a
    single-choice item) is an issue. Light or stray marks are decided and noted.
    """
    fills = []
    for option, (x, y) in zip(field["options"], field["bubbles"]):
        x, y = int(x * 3), int(y * 3)
        fills.append((cv2.countNonZero(ink[y - 9 : y + 10, x - 9 : x + 10]) / 361, option))
    full = [(f, o) for f, o in fills if f >= 0.45]
    light = [(f, o) for f, o in fills if 0.15 <= f < 0.45]
    if field["kind"] == "checkbox":
        chosen = [o for f, o in fills if f >= 0.25]
        unsure = [o for f, o in fills if 0.15 <= f < 0.25]
        note = f"Ignored very light marks on {unsure}." if unsure else None
        return chosen, None, note
    if len(full) > 1:
        full.sort(key=lambda item: item[0], reverse=True)
        if full[0][0] - full[1][0] >= 0.3:
            return full[0][1], None, (
                f"Two circles marked; recorded the much darker {full[0][1]!r} "
                f"over {full[1][1]!r} (likely an erasure)."
            )
        return None, "More than one circle filled.", None
    if len(full) == 1:
        note = f"Ignored a light mark on {light[0][1]!r}." if light else None
        return full[0][1], None, note
    if len(light) == 1:
        return light[0][1], None, f"Recorded a lightly filled circle as {light[0][1]!r}."
    if len(light) > 1:
        return None, "Several circles are lightly marked.", None
    return None, None, None


def _crop_box(field, canvas_width):
    """The area to show a reviewer for a field, in points (left, top, right, bottom)."""
    if "passage_box" in field:
        return (*field["passage_box"][:3], field["box"][3])
    if "box" in field:
        return tuple(field["box"])
    if field.get("scale_line"):
        left, y, right = field["scale_line"]
        return (left - 30, y - 40, right + 30, y + 30)
    if field.get("bubbles"):
        xs = [x for x, _ in field["bubbles"]]
        ys = [y for _, y in field["bubbles"]]
        return (max(0, min(xs) - 20), min(ys) - 16, canvas_width - 30, max(ys) + 16)
    return None


def _crop_field(field, aligned, canvas_width, v):
    """The PNG a reviewer sees for one field, or None when it has no printed area."""
    box = _crop_box(field, canvas_width)
    if not box:
        return None
    x, y, right, bottom = (max(0, round(3 * i)) for i in box)
    return _encode_png(v, aligned[y:bottom, x:right])


def add_review_crops(form, copies, review, v=None):
    """Crop fields flagged after reading, such as combined answers that fail checks.

    read_sheet crops only what it could not settle itself; this rereads the few
    sheets whose later flags have no crop yet, so every flag can be reviewed.
    """
    from .paper_fields import physical_fields

    wanted = {}
    for item in review:
        n = int(item["copy"].split("-")[1])
        copy = copies[n - 1]
        layout = form["layouts"][copy["version"]]
        fields = {f["name"]: f for f in physical_fields(layout["fields"])}
        for name in item["issues"]:
            field = fields.get(name)
            if field is None or any(name in s["crops"] for s in copy["sheets"]):
                continue
            sheet = copy["sheets"][field.get("page", 1) - 1]
            wanted.setdefault(sheet["source"]["file"], []).append((sheet, layout, field))
    if not wanted:
        return
    v = v or _vision()
    for path, needs in wanted.items():
        pages = {sheet["source"]["page"] for sheet, _, _ in needs}
        for number, image in scan_images(path, v):
            if number not in pages:
                continue
            for sheet, layout, field in needs:
                if sheet["source"]["page"] != number:
                    continue
                aligned, _ = _align(image, layout, v)
                width = layout.get("canvas_size", (612, 792))[0]
                crop = _crop_field(field, aligned, width, v)
                if crop:
                    sheet["crops"][field["name"]] = crop


def read_sheet(image, form, v=None):
    """Read one sheet image. Returns version, page, answers, issues, notes and crops.

    issues are what the reader could not settle; notes record decisions it made.
    """
    from .paper_fields import physical_fields

    v = v or _vision()
    cv2 = v.cv2
    aligned, value = _align(image, form["layouts"][0], v)
    version, page = _identify(value, form)
    layout = form["layouts"][version]
    if layout.get("canvas_size") != form["layouts"][0].get("canvas_size"):
        aligned, _ = _align(image, layout, v)
    ink = cv2.adaptiveThreshold(
        aligned, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 101, 32
    )
    residual = cv2.bitwise_and(ink, cv2.bitwise_not(_blank_ink(form, version, page, v)))
    residual = cv2.morphologyEx(residual, cv2.MORPH_OPEN, v.np.ones((2, 2), v.np.uint8))
    canvas_width = layout.get("canvas_size", (612, 792))[0]
    answers, issues, notes = {}, {}, {}
    fields = [f for f in physical_fields(layout["fields"]) if f.get("page", 1) == page]
    for field in fields:
        name = field["name"]
        if name in answers:
            continue
        answers[name] = None
        issue = note = None
        if "passage_box" in field:
            issue = "Check the proofreading marks and enter the complete revision."
        elif field.get("bracket"):
            pair = [f for f in fields if f.get("bracket") and f["scale_line"] == field["scale_line"]]
            ends, problems, note = _read_bracket(field, residual, v)
            for part, end, problem in zip(pair, ends, problems):
                answers[part["name"]] = end
                if problem:
                    issues[part["name"]] = problem
        elif field.get("scale_line"):
            answers[name], issue, note = _read_x(field, residual, v)
        elif field.get("plot"):
            answers[name], note = digitize_drawing(field, residual, v, ink)
        elif "box" in field:
            x, y, right, bottom = (int(3 * i) for i in field["box"])
            if cv2.countNonZero(residual[y:bottom, x:right]) > 80:
                issue = "Transcribe the handwriting."
        elif field.get("bubbles"):
            answers[name], issue, note = _read_circles(field, ink, cv2)
        else:
            issue = "This printed field needs manual review."
        if issue:
            issues[name] = issue
        if note:
            notes[name] = note
    crops = {}
    name_box = layout.get("name_box")
    if name_box and page == 1:
        x, y, right, bottom = (round(3 * i) for i in name_box)
        if cv2.countNonZero(residual[y:bottom, x:right]) > 80:
            crops[NAME_FIELD] = _encode_png(v, aligned[y:bottom, x - 6 : right + 6])
    for field in fields:
        if field["name"] in issues or field["name"] in notes:
            crop = _crop_field(field, aligned, canvas_width, v)
            if crop:
                crops[field["name"]] = crop
    return dict(
        version=version, page=page, answers=answers, issues=issues, notes=notes, crops=crops
    )


def read_scans(paths: Iterable[Union[str, Path]], form, v=None):
    """Read every page of the scan files and group sheets into completed copies.

    A form may be photocopied, so the same sheet identifier can appear many times.
    Each page 1 starts a new copy, and the following pages of the same version must
    follow it in order. Returns (copies, rejected).
    """
    v = v or _vision()
    copies, rejected, current = [], [], None
    count = 0
    for path in paths:
        for number, image in scan_images(path, v):
            count += 1
            if count > MAX_SHEETS:
                raise ValueError(f"Read at most {MAX_SHEETS} sheets at a time.")
            source = dict(file=str(path), page=number)
            try:
                sheet = read_sheet(image, form, v)
            except ValueError as exc:
                rejected.append(dict(source, reason=str(exc)))
                continue
            sheet["source"] = source
            total = form["pages"][sheet["version"]]
            if sheet["page"] == 1:
                if current and len(current["sheets"]) < current["total"]:
                    rejected.extend(
                        dict(s["source"], reason="Incomplete copy: later pages are missing.")
                        for s in current["sheets"]
                    )
                current = dict(version=sheet["version"], total=total, sheets=[sheet])
                copies.append(current)
            elif (
                current is not None
                and current["version"] == sheet["version"]
                and len(current["sheets"]) == sheet["page"] - 1
            ):
                current["sheets"].append(sheet)
            else:
                rejected.append(
                    dict(
                        source,
                        reason=(
                            f"Page {sheet['page']} does not follow page "
                            f"{sheet['page'] - 1} of the same version. "
                            "Scan each copy's pages together and in order."
                        ),
                    )
                )
    if current and len(current["sheets"]) < current["total"]:
        rejected.extend(
            dict(s["source"], reason="Incomplete copy: later pages are missing.")
            for s in current["sheets"]
        )
    complete = [c for c in copies if len(c["sheets"]) == c["total"]]
    return complete, rejected


# ----------------------------------------------------------------------------
# Answers and Results
# ----------------------------------------------------------------------------


def _submitted(q, field, answers):
    """Join a question's physical values and validate them like any EDSL answer."""
    from .paper_fields import join_answer

    kind = q.question_type
    if kind == "survey_message":
        return "continued"
    parts = field.get("parts") or []
    if parts and parts[0].get("bracket"):
        # A bracket records where its legs touch, not the nearest printed tick.
        lo, hi = (answers.get(p["name"]) for p in parts[:2])
        if lo is None and hi is None:
            return None
        if lo is None or hi is None:
            raise ValueError("Only one end of the range was read.")
        answer = {"min": min(lo, hi), "max": max(lo, hi)}
    else:
        answer = join_answer(field, answers) if parts else answers[q.question_name]
    if answer in (None, "", []) and kind != "checkbox":
        return None
    if kind == "pydantic":
        return q.user_pydantic_model.model_validate(answer).model_dump(mode="json")
    if kind in {"matrix_with_text", "extract", "markdown"}:
        return q.response_model.model_validate({"answer": answer}).model_dump(mode="json")[
            "answer"
        ]
    if kind == "budget" and isinstance(answer, list):
        answer = {str(k): amount for k, amount in zip(q.question_options, answer)}
    coded = kind in CODED_KINDS and getattr(q, "use_code", False)
    if kind in TEXT_CHOICE_KINDS or coded:
        # The layout holds printed text. Give back the options themselves, such as 1 for "1".
        by_text = {str(option): option for option in q.question_options}
        if isinstance(answer, list):
            answer = [by_text.get(str(choice), choice) for choice in answer]
        else:
            answer = by_text.get(str(answer), answer)
    if coded:
        # These validate option codes; Results hold the option text, as in a model run.
        options = list(q.question_options)
        labels = answer if isinstance(answer, list) else [answer]
        if any(choice not in options for choice in labels):
            raise ValueError("Check the marked options.")
        codes = [options.index(choice) for choice in labels]
        checked = codes if isinstance(answer, list) else codes[0]
    try:
        validated = q._validate_answer({"answer": checked if coded else answer})
    except Exception as exc:
        raise ValueError(str(exc).splitlines()[0] if str(exc) else "Check the marked answer.")
    return answer if coded else validated["answer"]


# Question types that validate option codes when use_code is set.
CODED_KINDS = {"multiple_choice", "checkbox", "dropdown", "rank", "top_k"}
# Question types whose options are printed, and read back, as text. A dropdown's
# answers are text in any case, unless it uses codes.
TEXT_CHOICE_KINDS = {
    "multiple_choice",
    "checkbox",
    "likert_five",
    "yes_no",
    "rank",
    "top_k",
    "multiple_choice_with_other",
    "checkbox_with_other",
}


def evaluate(survey, layout, answers, scenario):
    """Replay skip, stop and jump rules. Returns (entries, issues, notes).

    ``scenario`` is the printed version's, since resolve_version leaves rules as they
    are and a rule can use ``{{ scenario.field }}``.

    Unlike Humanize, an unanswered question is recorded as None rather than blocking
    the whole copy: on a quiz, a blank is a legitimate response.
    """
    fields = {f["name"]: f for f in layout["fields"]}
    groups = {n: [p["name"] for p in f.get("parts", [f])] for n, f in fields.items()}
    values, entries, issues, notes = {}, {}, {}, {}

    def blank(name):
        return all(answers.get(key) in (None, "", []) for key in groups.get(name, [name]))

    scenario_values = {f"scenario.{key}": value for key, value in scenario.items()}
    stuck = None
    q = survey.next_question(None, scenario_values)
    while q != EndOfSurvey:
        name = q.question_name
        if name in values:
            issues[name] = "Repeated questions need manual review."
            break
        try:
            answer = _submitted(q, fields[name], answers)
        except (ValueError, TypeError, OverflowError, csv.Error) as exc:
            issues[name] = str(exc) or "Check the marked answer."
            answer = None
        entries[name] = dict(
            answer=answer,
            comment=None,
            question_presented=True,
            question_options=getattr(q, "question_options", None),
        )
        values[name] = answer
        try:
            q = survey.next_question(q, {**scenario_values, **values})
        except Exception:
            # A rule that cannot use this answer (often a blank) holds only this copy.
            # The rule's own error quotes its template, which must not reach review text.
            issues[name] = (
                "The survey's skip logic could not use this answer, so later questions "
                "were not routed."
            )
            stuck = name
            break
    for name in survey.question_names:
        if name in entries:
            continue
        if not blank(name):
            notes[name] = (
                f"Marked, but not routed because the skip logic stopped at {stuck}."
                if stuck
                else "Marked, but an earlier answer skips it; recorded as skipped."
            )
        entries[name] = dict(
            answer=None, comment=None, question_presented=False, question_options=None
        )
    return entries, issues, notes


def _copy_id(n):
    return f"copy-{n:04d}"


def _sources(copy):
    return [f"{s['source']['file']}#page={s['source']['page']}" for s in copy["sheets"]]


def _option_list(options):
    return ", ".join(json.dumps(o) if not isinstance(o, str) else f'"{o}"' for o in options)


def _distinct(word, options, prefix):
    """The word, prefixed if needed so that it isn't also one of the printed options."""
    taken = {str(option).strip().casefold() for option in options or []}
    while word.casefold() in taken:
        word = prefix + word
    return word


def _reply_words(field):
    """What a model replies when nothing is marked, and when it can't tell."""
    options = field.get("options")
    return _distinct("BLANK", options, "READER_"), _distinct("UNCLEAR", options, "READER_")


def _instructions(field, question):
    """What a reviewer, human or model, needs to read one flagged field from its crop."""
    head = f'A respondent filled in a paper form by hand. The printed question was: "{question.question_text}".'
    if field.get("label"):
        head += f' This part is labeled "{field["label"]}".'
    blank_word, unclear_word = _reply_words(field)
    blank = f" If nothing is marked, reply {blank_word}. If you cannot tell, reply {unclear_word}."
    if "passage_box" in field:
        return (
            f"{head}\nThe printed passage was:\n{getattr(question, 'text_to_edit', '')}\n"
            "The respondent used proofreading marks: a caret inserts, a strike-through deletes, "
            "text written above replaces, 'tr' transposes, STET cancels a correction and OK "
            "means unchanged. Reply with only the complete revised passage."
        )
    if field.get("scale_line"):
        axis = field.get("axis")
        scale = (
            f"The scale runs from {axis['start']} to {axis['end']} in steps of {axis['step']}."
            if axis
            else f"The scale positions from left to right are {_option_list(field['options'])}."
        )
        if field.get("bracket"):
            end = "left (lowest)" if field.get("key") == "min" else "right (highest)"
            return (
                f"{head}\n{scale} The respondent drew a bracket above the scale with each leg "
                f"touching a value, or a single X for one value. Reply with only the value where "
                f"the {end} leg touches the scale, or the X's value." + blank
            )
        return (
            f"{head}\n{scale} The respondent drew an X on the scale. Reply with only the "
            "value nearest the center of the X." + blank
        )
    if field.get("plot"):
        plot = field["plot"]
        line = f', "line": "{field["key"]}"' if field.get("key") else ""
        return (
            f"{head}\nThe respondent drew on a plot whose horizontal axis runs from "
            f"{plot['x'][0]} to {plot['x'][1]} and vertical axis from {plot['y'][0]} to "
            f"{plot['y'][1]}. The image is exactly the plot area: its left and right edges are "
            f"x = {plot['x'][0]} and {plot['x'][1]}, its bottom and top edges y = {plot['y'][0]} "
            f"and {plot['y'][1]}. Reply with only JSON of the form "
            f'{{"strokes": [{{"points": [[x, y], ...]{line}}}]}}, tracing each stroke in '
            "drawing order with 5 to 40 points in axis units." + blank
        )
    if field.get("bubbles"):
        if field["kind"] == "checkbox":
            return (
                f"{head}\nThe answer circles are for {_option_list(field['options'])}. Reply with "
                "only a JSON list of the labels whose circles are filled, or [] if none." + blank
            )
        return (
            f"{head}\nThe answer circles are for {_option_list(field['options'])}. Reply with "
            f"only the label whose circle is filled. If more than one is filled, reply {unclear_word}."
            + blank
        )
    fmt = field.get("format")
    if fmt in ("integer", "number"):
        return f"{head}\nReply with only the number the respondent wrote." + blank
    if fmt in ("date", "date_time"):
        return f"{head}\nReply with only the date written, as YYYY-MM-DD." + blank
    return (
        f"{head}\nTranscribe exactly what the respondent wrote, without correcting spelling "
        "or grammar. Write [unclear] for an unreadable word. If the space is empty, reply BLANK."
    )


def _match_option(field, text):
    for option in field["options"]:
        if str(option) == str(text):
            return option
    for option in field["options"]:
        if str(option).strip().lower() == str(text).strip().lower():
            return option
    raise ValueError(f"{text!r} is not one of the printed options.")


class Verdict(Enum):
    """What a person decided about a field instead of giving its answer.

    Not text, so it can't be mistaken for a printed option such as "UNCLEAR".
    """

    BLANK = "left blank"
    UNSURE = "can't tell"


def reading_value(field, text):
    """Turn a reviewer's reply, or their Verdict, into the physical value the field expects."""
    from .paper_fields import axis_index, axis_value

    nothing = [] if field.get("kind") == "checkbox" and field.get("bubbles") else None
    if text is Verdict.BLANK:
        return nothing
    if text is Verdict.UNSURE:
        raise ValueError("The reader could not tell.")
    t = str(text if text is not None else "").strip()
    if t.startswith("```"):
        t = t.strip("`").removeprefix("json").strip()
    if t.casefold() in {str(o).strip().casefold() for o in field.get("options") or []}:
        # A printed option such as "None" or "Unclear" is an answer. A model is asked
        # for other words when an option says the same as one of its own.
        option = _match_option(field, t)
        return [option] if field["kind"] == "checkbox" else option
    blank_word, unclear_word = _reply_words(field)
    if t.upper() in ("", "NONE", blank_word):
        return nothing
    # ? is what the review survey asks a person to type.
    if t.upper() == unclear_word or t == "?":
        raise ValueError("The reader could not tell.")
    if field.get("bubbles"):
        if field["kind"] == "checkbox":
            values = json.loads(t)
            if not isinstance(values, list):
                raise ValueError("Expected a list of labels.")
            return [_match_option(field, value) for value in values]
        return _match_option(field, t)
    if field.get("scale_line"):
        axis = field.get("axis")
        if not axis:
            return _match_option(field, t)
        if field.get("bracket"):
            number = float(t)
            if not float(axis["start"]) <= number <= float(axis["end"]):
                raise ValueError("The value is off the scale.")
            return int(number) if number.is_integer() else number
        index = round((float(t) - float(axis["start"])) / float(axis["step"]))
        return axis_value(axis, axis_index(axis, axis_value(axis, index)))
    if field.get("plot"):
        value = json.loads(t)
        if not isinstance(value, dict) or not isinstance(value.get("strokes"), list):
            raise ValueError("Expected drawing strokes.")
        return json.dumps(value)
    if field.get("format") in ("integer", "number"):
        number = float(t.replace(",", ""))
        return int(number) if number.is_integer() else number
    if UNCLEAR_MARK in t.lower():
        # A partial transcription stays open for a person rather than being saved.
        raise ValueError(f"Part of the handwriting was marked {UNCLEAR_MARK}.")
    return t


UNCLEAR_MARK = "[unclear]"


def review_job(form, copies, folder):
    """An EDSL Job asking a vision model to read every flagged field from its crop.

    Run it like any Job (choose a vision model), then pass its Results back as
    readings. Returns None when nothing needs reading.
    """
    from ..jobs import Jobs
    from ..questions import QuestionFreeText
    from ..scenarios import FileStore, Scenario, ScenarioList
    from .paper_fields import physical_fields
    from .survey import Survey

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    versions = [resolve_version(form["survey"], s) for s in form["scenarios"]]
    rows = []
    for n, copy in enumerate(copies, 1):
        version = copy["version"]
        fields = {f["name"]: f for f in physical_fields(form["layouts"][version]["fields"])}
        survey = versions[version]
        for sheet in copy["sheets"]:
            for name, image in sheet["crops"].items():
                if name != NAME_FIELD and name not in sheet["issues"]:
                    continue
                path = folder / f"{_copy_id(n)}.{name}.png"
                path.write_bytes(image)
                question = None if name == NAME_FIELD else survey.get(name.split(".")[0])
                instructions = (
                    "This is the handwritten name at the top of a paper form. "
                    "Reply with the name exactly as written, or UNCLEAR if you cannot read it."
                    if name == NAME_FIELD
                    else _instructions(fields[name], question)
                )
                rows.append(
                    Scenario(
                        {
                            "image": FileStore(str(path)),
                            "instructions": instructions,
                            "copy": _copy_id(n),
                            "field": name,
                            "issue": sheet["issues"].get(name, "Read the name."),
                            "sheets": _sources(copy),
                            "form_id": form["form_id"],
                        }
                    )
                )
    if not rows:
        return None
    question = QuestionFreeText(
        question_name="reading",
        question_text="{{ scenario.instructions }}\n{{ scenario.image }}",
    )
    return Jobs(Survey([question])).by(ScenarioList(rows))


BLANK_CHOICE = "Left blank"
UNSURE_CHOICE = "Can't tell"
MAX_SCALE_CHOICES = 30


def _review_choices(options):
    """The reviewer's own choices, reworded when a printed option says the same."""
    return (
        _distinct(BLANK_CHOICE, options, "Reviewer: "),
        _distinct(UNSURE_CHOICE, options, "Reviewer: "),
    )


def _flagged(form, copies, only=None):
    """Yield (copy_id, copy, field, question, issue, crop) for every flagged field with a crop.

    only maps copy IDs to the fields still unresolved; omit it to take every flag.
    """
    from .paper_fields import physical_fields

    versions = [resolve_version(form["survey"], s) for s in form["scenarios"]]
    for n, copy in enumerate(copies, 1):
        version = copy["version"]
        fields = {f["name"]: f for f in physical_fields(form["layouts"][version]["fields"])}
        for sheet in copy["sheets"]:
            for name, image in sheet["crops"].items():
                unresolved = (only or {}).get(_copy_id(n), {}) if only is not None else sheet["issues"]
                if name in unresolved:
                    question = versions[version].get(name.split(".")[0])
                    yield _copy_id(n), copy, fields[name], question, unresolved[name], image


def _review_question(qname, field, question, issue, image_key, position):
    """One Humanize question asking a person to read a flagged field from its crop."""
    from ..questions import (
        QuestionCheckBox,
        QuestionDrawing,
        QuestionFreeText,
        QuestionMultipleChoice,
        QuestionNumerical,
    )
    from .paper_fields import axis_value

    label = f' ({field["label"]})' if field.get("label") else ""
    head = (
        f"**{position}** · The respondent was asked: *{question.question_text}*{label}\n\n"
        f"Flagged because: {issue}\n\n{{{{ scenario.{image_key} }}}}\n\n"
    )
    extras = list(_review_choices(field.get("options")))
    if field.get("bubbles"):
        options = [str(o) for o in field["options"]]
        if field["kind"] == "checkbox":
            return QuestionCheckBox(
                question_name=qname,
                question_text=head + "Which circles are clearly filled?",
                question_options=options + extras,
            )
        return QuestionMultipleChoice(
            question_name=qname,
            question_text=head + "Which circle did the respondent mean to fill?",
            question_options=options + extras,
        )
    if field.get("scale_line"):
        axis = field.get("axis")
        if axis and (field.get("bracket") or axis["intervals"] + 1 > MAX_SCALE_CHOICES):
            return QuestionNumerical(
                question_name=qname,
                question_text=head
                + (
                    f"Where does {'the left (lowest)' if field.get('key') == 'min' else 'the right (highest)'} "
                    "leg of the bracket touch the scale? Leave empty if you can't tell."
                    if field.get("bracket")
                    else "What value is marked? Leave empty if you can't tell."
                ),
                min_value=float(axis["start"]),
                max_value=float(axis["end"]),
            )
        values = (
            [str(axis_value(axis, i)) for i in range(axis["intervals"] + 1)]
            if axis
            else [str(o) for o in field["options"]]
        )
        where = (
            {"min": "the left (lowest) leg of the bracket", "max": "the right (highest) leg of the bracket"}[field["key"]]
            if field.get("bracket")
            else "the mark"
        )
        return QuestionMultipleChoice(
            question_name=qname,
            question_text=head + f"Which value does {where} indicate?",
            question_options=values + extras,
        )
    if field.get("plot"):
        plot = field["plot"]
        return QuestionDrawing(
            question_name=qname,
            question_text=head
            + "Trace the respondent's drawing on this grid, matching its position in the frame. "
            "Ignore any axes or labels the respondent drew. Leave the grid empty if nothing is drawn.",
            x_range=list(plot["x"]),
            y_range=list(plot["y"]),
        )
    if "passage_box" in field:
        return QuestionFreeText(
            question_name=qname,
            question_text=head
            + f"The printed passage was:\n\n> {getattr(question, 'text_to_edit', '')}\n\n"
            "Apply the respondent's proofreading marks and type the complete revised passage.",
        )
    return QuestionFreeText(
        question_name=qname,
        question_text=head
        + "Type exactly what is written. Type BLANK if the space is empty, or ? if you can't read it.",
    )


def review_survey(form, copies, folder, only=None):
    """A Job for people to settle flagged fields in Humanize, one question per field.

    Each question shows the field's crop and uses the field's own answer format.
    The single scenario carries the crops and a map back to copies and fields.
    Deploy with scenario_method="single_scenario". Returns None when nothing is flagged.
    """
    from ..jobs import Jobs
    from ..scenarios import FileStore, Scenario, ScenarioList
    from .survey import Survey

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    items = list(_flagged(form, copies, only))
    if not items:
        return None
    data, questions, mapping = {}, [], {}
    for i, (copy_id, copy, field, question, issue, image) in enumerate(items, 1):
        path = folder / f"{copy_id}.{field['name']}.png"
        path.write_bytes(image)
        image_key = f"crop_{i:03d}"
        qname = f"review_{i:03d}"
        data[image_key] = FileStore(str(path))
        questions.append(
            _review_question(qname, field, question, issue, image_key, f"{copy_id} · {field['name']}")
        )
        mapping[qname] = dict(copy=copy_id, field=field["name"], sheets=_sources(copy))
    data.update(form_id=form["form_id"], paper_review_map=json.dumps(mapping))
    return Jobs(Survey(questions)).by(ScenarioList([Scenario(data)]))


def _person_reply(answer, options=None):
    """A reviewer's answer as reading_value takes it: a Verdict, or text to parse.

    None means the reviewer skipped the question.
    """
    if answer in (None, "", []):
        return None
    blank, unsure = _review_choices(options)
    chosen = answer if isinstance(answer, list) else [answer]
    if chosen == [blank]:
        return Verdict.BLANK
    # Blank along with a circle contradicts itself, so it stays open too.
    if unsure in chosen or blank in chosen:
        return Verdict.UNSURE
    if isinstance(answer, (list, dict)):
        if isinstance(answer, dict) and not answer.get("strokes"):
            return Verdict.BLANK
        return json.dumps(answer)
    return str(answer)


def readings_from_results(results, form, copies) -> dict:
    """Map review answers to {copy: {field: (reply, reader, by_person)}}.

    Accepts the Results of running review_job with a model, or the Humanize
    responses to review_survey. With several reviewer responses the last wins.
    """

    from .paper_fields import physical_fields

    def check(copy_id, sheets):
        n = int(copy_id.split("-")[1])
        if n > len(copies) or list(sheets) != _sources(copies[n - 1]):
            raise ValueError(
                "The scans changed since the review was made. Pass the same files in the same order."
            )

    out = {}
    for result in results:
        scenario = result["scenario"]
        if scenario.get("form_id") != form["form_id"]:
            raise ValueError("These readings come from a different form.")
        if "paper_review_map" in scenario:
            mapping = json.loads(scenario["paper_review_map"])
            for qname, item in mapping.items():
                check(item["copy"], item["sheets"])
                copy = copies[int(item["copy"].split("-")[1]) - 1]
                fields = physical_fields(form["layouts"][copy["version"]]["fields"])
                options = next(f.get("options") for f in fields if f["name"] == item["field"])
                reply = _person_reply(result["answer"].get(qname), options)
                if reply is not None:
                    out.setdefault(item["copy"], {})[item["field"]] = (reply, "reviewer", True)
            continue
        check(scenario["copy"], scenario["sheets"])
        reader = getattr(result["model"], "model", "model")
        out.setdefault(scenario["copy"], {})[scenario["field"]] = (
            result["answer"]["reading"],
            reader,
            False,
        )
    return out


def _paper_comment(name, entry, issues, notes):
    """Say how a paper answer was read, or why it is missing.

    Results viewers show the comment for a missing answer. A note records a
    decision the reader made, so it can be audited without a review.
    """

    def about(messages):
        found = [m for key, m in messages.items() if key == name or key.startswith(name + ".")]
        return " ".join(dict.fromkeys(found))

    if not entry["question_presented"]:
        return "Question skipped." + (f" {about(notes)}" if about(notes) else "")
    if about(issues):
        return "Needs review: " + about(issues)
    if entry["answer"] in (None, "", []):
        return "Left blank on paper."
    return about(notes) or None


def build_results(form, copies, *, corrections=None, readings=None):
    """Turn grouped copies into Results. Returns (results, review)."""
    from ..results.human_responses import HumanResponsesBuilder
    from .paper_fields import physical_fields

    corrections = corrections or {}
    readings = readings or {}
    unknown = set(corrections) - {_copy_id(n) for n in range(1, len(copies) + 1)}
    if unknown:
        raise ValueError(f"Corrections name unknown copies: {sorted(unknown)}")
    versions = [resolve_version(form["survey"], s) for s in form["scenarios"]]
    rows, review = [], []
    for n, copy in enumerate(copies, 1):
        copy_id = _copy_id(n)
        version = copy["version"]
        layout = form["layouts"][version]
        survey = versions[version]
        known = {f["name"]: f for f in physical_fields(layout["fields"])}
        answers, issues, notes = {}, {}, {}
        for sheet in copy["sheets"]:
            answers.update(sheet["answers"])
            issues.update(sheet["issues"])
            notes.update(sheet["notes"])
        reviewed, model_read = [], []
        taker = None
        copy_readings = dict(readings.get(copy_id, {}))
        if NAME_FIELD in copy_readings:
            reply = copy_readings.pop(NAME_FIELD)[0]
            text = str(reply).strip().strip("`").strip()
            if text and text.upper() not in {"UNCLEAR", "BLANK", "NONE"}:
                taker = text
            else:
                notes[NAME_FIELD] = "The name could not be read; see the scan."
        elif any(NAME_FIELD in sheet["crops"] for sheet in copy["sheets"]):
            notes[NAME_FIELD] = "A name is written but was not transcribed; see the scan."
        for name, (reply, reader, by_person) in copy_readings.items():
            try:
                answers[name] = reading_value(known[name], reply)
            except (ValueError, TypeError, KeyError) as exc:
                said = reply.value if isinstance(reply, Verdict) else reply
                issues[name] = f"{reader} replied {said!r}: {exc}"
                continue
            issues.pop(name, None)
            if by_person:
                reviewed.append(name)
                notes.pop(name, None)
            else:
                model_read.append(name)
                notes[name] = f"Read by {reader}: {reply!r}."
        fixes = corrections.get(copy_id, {})
        bad = set(fixes) - set(known)
        if bad:
            raise ValueError(f"Corrections for {copy_id} name unknown fields: {sorted(bad)}")
        for name, value in fixes.items():
            answers[name] = value
            issues.pop(name, None)
            notes.pop(name, None)
        entries, logic_issues, logic_notes = evaluate(
            survey, layout, answers, form["scenarios"][version]
        )
        notes.update(logic_notes)
        for name, entry in entries.items():
            if not entry["question_presented"]:
                # Routing discards a skipped answer, so its reading needs no review.
                for key in [k for k in issues if k == name or k.startswith(name + ".")]:
                    del issues[key]
        printed = {f["name"]: f for f in layout["fields"]}
        for name, message in logic_issues.items():
            # A part already flagged by the reader explains the question's own error.
            if not any(key == name or key.startswith(name + ".") for key in issues):
                # Flag the printed parts, so a reviewer sees each one's crop.
                for part in printed.get(name, {}).get("parts") or [{"name": name}]:
                    issues[part["name"]] = message
        for name, entry in entries.items():
            entry["comment"] = _paper_comment(name, entry, issues, notes)
        scenario = _scenario_data(form["scenarios"][version])
        sources = _sources(copy)
        scenario.update(paper_version=version + 1, paper_scan=sources)
        traits = dict(
            collection_interface="paper",
            paper_name=taker,
            paper_form=form["form_id"],
            paper_needs_review=bool(issues),
            paper_model_read=sorted(model_read),
            paper_reviewed=sorted(reviewed),
        )
        rows.append(
            dict(
                response_uuid=copy_id,
                fieldwork_question_attributes=survey.question_to_attributes(),
                response_json_string=json.dumps(entries, default=str),
                agent_traits_json_string=json.dumps(traits),
                scenario_json_string=json.dumps(scenario, default=str),
            )
        )
        if issues or notes:
            review.append(
                dict(copy=copy_id, version=version + 1, sheets=sources, issues=issues, notes=notes)
            )
    return HumanResponsesBuilder.build(form["survey"], rows), review


def read_paper_results(
    job,
    scans: Iterable[Union[str, Path]],
    *,
    title: str = "Survey",
    humanize_schema: Optional[dict] = None,
    corrections: Optional[dict] = None,
    readings: Any = None,
    transcribe_model: Any = None,
    review_dir: Optional[Union[str, Path]] = None,
    make_review_job: bool = False,
    make_review_survey: bool = False,
    run_options: Optional[dict] = None,
):
    """Read scanned copies of forms printed by build_forms into Results.

    Returns (results, report). report lists rejected pages and the copies to review.
    With make_review_job or transcribe_model, report["review_job"] holds an EDSL Job
    that asks a vision model to read each flagged field; transcribe_model runs it.
    readings takes the Results of running that Job. Corrections override both.
    """
    import tempfile

    v = _vision()
    # The AI notice is footer text outside every field and not part of the form
    # identifier, so the reader need not know how the form was printed.
    _, form = build_forms(job, title, humanize_schema=humanize_schema)
    copies, rejected = read_scans(scans, form, v)
    work = None
    folder = review_dir
    if folder is None and (make_review_job or make_review_survey or transcribe_model is not None):
        work = tempfile.TemporaryDirectory()
        folder = work.name
    try:
        pending = None
        if folder is not None:
            pending = review_job(form, copies, folder)
        if transcribe_model is not None and pending is not None:
            from ..language_models import Model

            model = Model(transcribe_model) if isinstance(transcribe_model, str) else transcribe_model
            options = {"progress_bar": False, "verbose": False, **(run_options or {})}
            readings = pending.by(model).run(**options)
        parsed = readings_from_results(readings, form, copies) if readings is not None else {}
        results, review = build_results(form, copies, corrections=corrections, readings=parsed)
        if make_review_survey or review_dir is not None:
            add_review_crops(form, copies, review, v)
        # People see only what the scanner and any model left unresolved.
        people = None
        if make_review_survey:
            unresolved = {item["copy"]: item["issues"] for item in review if item["issues"]}
            people = review_survey(form, copies, folder, only=unresolved) if unresolved else None
    finally:
        # FileStore keeps each crop's bytes, so the review Job outlives the folder.
        if work is not None:
            work.cleanup()
    if review_dir is not None:
        for item in review:
            copy = copies[int(item["copy"].split("-")[1]) - 1]
            images = {k: png for s in copy["sheets"] for k, png in s["crops"].items()}
            item["crops"] = {}
            for name in {**item["issues"], **item["notes"]}:
                path = Path(review_dir) / f"{item['copy']}.{name}.png"
                if not path.exists() and name in images:
                    path.write_bytes(images[name])
                if path.exists():
                    item["crops"][name] = str(path)
    report = dict(form_id=form["form_id"], copies=len(copies), rejected=rejected, review=review)
    if make_review_job:
        report["review_job"] = pending
    if make_review_survey:
        report["review_survey"] = people
    report["needs_people"] = sum(len(item["issues"]) for item in review)
    return results, report
