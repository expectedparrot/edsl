"""Special paper layouts. Coordinates are in the registered, top-down canvas."""

import math


def draw_widget(
    pdf,
    q,
    parts,
    y,
    left,
    right,
    height,
    scale,
    fillable,
    accent,
    measure,
    text,
    wrap,
    mark,
):
    """Measure and draw from identical geometry for both stocks."""
    card = height == 432
    width = right - left
    bold = "Helvetica-Bold"
    size = 8 if card else 9
    step = 19.5 if card else 21

    def line(x1, y1, x2, y2, color="#B7CFD1"):
        if not measure:
            pdf.setStrokeColor(color)
            pdf.setLineWidth(0.55)
            pdf.line(x1, height - y1, x2, height - y2)

    def box(p, x, top, w, h):
        p["box"] = [x, top, x + w, top + h]
        if card:
            p["line_height"] = step
        if fillable and not measure:
            pdf.acroForm.textfield(
                name=p["name"],
                x=x,
                y=height - top - h,
                width=w * scale,
                height=h * scale,
                relative=True,
                fieldFlags="multiline",
                borderWidth=0,
                fontSize=10 if card else 12,
            )

    def grid(x, top, cols, rows, pitch):
        for i in range(cols + 1):
            line(x + i * pitch, top, x + i * pitch, top + rows * pitch)
        for j in range(rows + 1):
            line(x, top + j * pitch, x + cols * pitch, top + j * pitch)

    def caption(label, available):
        nonlocal y
        for row in wrap(label, available, bold, size):
            text(left, y + size, row, bold, size, accent)
            y += size + 3

    first = parts[0]
    if first.get("grid"):
        # Use the same vertical allowance as a lined response.
        h = step * first["lines"]
        rows = max(1, round(h / 14))
        pitch = h / rows
        cols = int(width / pitch)
        first["grid_pitch"] = pitch
        box(first, left, y, cols * pitch, h)
        grid(left, y, cols, rows, pitch)
        return y + h + 6
    if first.get("x_scale"):
        from .paper_fields import axis_value
        from .paper_draw import option_captions

        bracket = first.get("bracket")
        for p in parts[:1] if bracket else parts:
            if p["label"] and not bracket:
                caption(p["label"], width)
            axis = p.get("axis")
            if axis:
                count = axis["intervals"]
                divisions = next(d for d in (4, 5, 3, 2, 1) if count % d == 0)
                indices = list(range(0, count + 1, count // divisions))
                captions = [str(axis_value(axis, i)) for i in indices]
            else:
                count = len(p["options"]) - 1
                indices = list(range(count + 1))
                captions = option_captions(
                    q.question_name,
                    p["options"],
                    getattr(q, "option_labels", None) or {},
                )
            inset = 14
            if not axis and count > 1:
                inset = max(
                    inset,
                    min(
                        width * 0.14,
                        max(
                            pdf.stringWidth(t, bold, size) / 2
                            for t in (captions[0], captions[-1])
                        ),
                    ),
                )
            span = width - 2 * inset
            labels = []
            for i, t in zip(indices, captions):
                x = left + inset + span * i / count
                lines = wrap(
                    t,
                    (
                        min(width, span / count * (1.7 if i in (0, count) else 1) - 4)
                        if not axis
                        else width
                    ),
                    bold,
                    size,
                )
                w = max(pdf.stringWidth(row, bold, size) for row in lines)
                cx = max(left + w / 2, min(x, right - w / 2))
                if labels and cx - w / 2 < labels[-1][1] + 4:
                    raise ValueError(
                        f"Labels for {q.question_name} overlap. Choose larger paper or bubbles."
                    )
                labels.append((cx, cx + w / 2, lines, x))
            if bracket:
                # Keep numbers below the scale so they never enter the ink crop.
                mid = y + 34
                for part in parts:
                    part["scale_line"] = [left + inset, mid, right - inset]
                line(left + inset, mid, right - inset, mid, "#8AA4A7")
                if span / count >= 9:
                    for i in range(count + 1):
                        x = left + inset + span * i / count
                        line(x, mid, x, mid + 3)
                for cx, _, rows, x in labels:
                    line(x, mid, x, mid + 5, "#ADC4C4")
                    text(cx, mid + 21, rows[0], bold, size, accent, True)
                y = mid + 29
                if fillable:
                    for j, part in enumerate(parts):
                        start = left + j * width / 2
                        text(start, y + 11, part["label"], pt=size)
                        if not measure:
                            pdf.acroForm.textfield(
                                name=part["name"],
                                x=start + 48,
                                y=height - y - 15,
                                width=(width / 2 - 53) * scale,
                                height=16 * scale,
                                relative=True,
                                borderWidth=0.5,
                                fontSize=10,
                            )
                    y += 20
                return y + 2
            y += max(len(lines) for _, _, lines, _ in labels) * (size + 2)
            mid = y + 18
            p["scale_line"] = [left + inset, mid, right - inset]
            line(left + inset, mid, right - inset, mid, "#8AA4A7")
            for cx, _, rows, x in labels:
                for j, row in enumerate(reversed(rows)):
                    text(cx, y - j * (size + 2), row, bold, size, accent, True)
                line(x, mid - 4, x, mid + 4, "#A9BCBF")
            y = mid + 16
            if fillable:
                text(left, y + 10, "Typed proof answer", pt=size)
                if not measure:
                    pdf.acroForm.textfield(
                        name=p["name"],
                        x=left + 100,
                        y=height - y - 14,
                        width=(width - 100) * scale,
                        height=16 * scale,
                        relative=True,
                        borderWidth=0.5,
                        fontSize=10,
                    )
                y += 21
        return y + 2
    if first.get("slider"):
        labels = [str(v) for v in first["options"]]
        pitch = max(21, max(pdf.stringWidth(t, bold, size) for t in labels) + 4)
        per_row = int(width / pitch)
        if per_row < 2:
            raise ValueError("Shorten slider labels or choose a larger page.")
        for p in parts:
            if p["label"]:
                caption(p["label"], width)
            n = len(labels)
            columns = min(n, per_row)
            spacing = min(width / columns, 48)
            start = left + (width - spacing * (columns - 1)) / 2
            for i, label in enumerate(labels):
                row, col = divmod(i, columns)
                x = start + col * spacing
                top = y + row * 34
                text(x, top + size, label, bold, size, accent, True)
                mark(p, i, x, top + 22)
            y += math.ceil(n / columns) * 34
        return y + 3
    if first.get("histogram"):
        pitch = (width - 36) / len(parts)
        if pitch < 21:
            raise ValueError("Use fewer histogram columns or choose a larger page.")
        headers = [wrap(p["label"], pitch - 3, bold, size) for p in parts]
        y += max(map(len, headers)) * (size + 2)
        for j, p in enumerate(parts):
            x = left + 36 + (j + 0.5) * pitch
            for i, label in enumerate(reversed(headers[j])):
                text(x, y - i * (size + 2), label, bold, size, accent, True)
            for i, v in enumerate(p["options"]):
                cy = y + 16 + i * 21
                if j == 0:
                    text(left, cy + 3, f"{v}%", bold, size)
                if j:
                    line(x - pitch + 10, cy, x - 10, cy, "#DAE5E6")
                mark(p, i, x, cy)
        return y + 16 + 10 * 21 + 12
    if first.get("plot"):
        axes = q.background == "cartesian"
        n = len(parts)
        cols = min(n, 1 if card or n == 1 else 2)
        side = min(150 if card else 196, (width / cols) - (50 if axes else 12))
        if axes:
            caption(
                f"Horizontal axis   {q.x_label or 'x'}      /      Vertical axis   {q.y_label or 'y'}",
                width,
            )
        for i, p in enumerate(parts):
            x = (
                left
                + (i % cols) * width / cols
                + (width / cols - side) / 2
                + (11 if axes else 0)
            )
            if p["label"]:
                wrap(p["label"], width / cols - 8, bold, size)
                if pdf.stringWidth(p["label"], bold, size) > width / cols - 8:
                    raise ValueError("Shorten drawing line labels.")
                text(x + side / 2, y + size, p["label"], bold, size, accent, True)
            top = y + (18 if p["label"] else 7)
            box(p, x, top, side, side)
            cells = 1 if q.background == "blank" else 10
            p["grid_pitch"] = side / cells
            grid(x, top, cells, cells, side / cells)
            if q.initial_lines and not measure:
                # Locked starting lines. Only readers that subtract the blank form
                # (edsl.surveys.paper_local) allow them on paper.
                (x0, x1), (y0, y1) = q.x_range, q.y_range
                pdf.saveState()
                pdf.setStrokeColor("#5B6B73")
                pdf.setLineWidth(1.2)
                pdf.setDash(4, 2)
                for item in q.initial_lines:
                    points = [
                        (
                            x + (px - x0) / (x1 - x0) * side,
                            height - (top + side - (py - y0) / (y1 - y0) * side),
                        )
                        for px, py in item["points"]
                    ]
                    path = pdf.beginPath()
                    path.moveTo(*points[0])
                    for point in points[1:]:
                        path.lineTo(*point)
                    pdf.drawPath(path)
                pdf.restoreState()
            if axes:
                for j in (0, 2, 4, 5, 6, 8, 10):
                    for a, b, horiz in [(*q.x_range, True), (*q.y_range, False)]:
                        if j == 5 and a != -b:
                            continue
                        if j in (4, 6) and a == -b:
                            continue
                        label = f"{a+(b-a)*j/10:g}"
                        if pdf.stringWidth(label, bold, 7.5) > min(side / 5 - 2, 30):
                            raise ValueError(
                                "Use shorter axis values for the printed plot."
                            )
                        tx = x + side * j / 10 if horiz else x - 19
                        ty = top + side + 11 if horiz else top + side * (1 - j / 10) + 2
                        text(tx, ty, label, bold, 7.5, accent, True)
            if i % cols == cols - 1 or i == n - 1:
                y = top + side + (19 if axes else 7)
        return y
    if q.question_type == "side_by_side":
        count = len(parts) // len(q.question_items)
        cols = parts[:count]
        weights = [max(2, len(p["options"] or [])) for p in cols]
        pitch = width * 0.76 / sum(weights)
        if pitch < 21:
            raise ValueError(
                "Too many side-by-side columns. Choose larger paper or collect online."
            )
        x = left + width * 0.24
        starts = []
        headers = []
        for p, weight in zip(cols, weights):
            w = pitch * weight
            starts.append((x, w))
            headers.append((x + w / 2, wrap(p["label"], w - 5, bold, size)))
            x += w
        for cx, lines in headers:
            for i, t in enumerate(lines):
                text(cx, y + size + i * (size + 2), t, bold, size, accent, True)
        y += max(len(lines) for cx, lines in headers) * (size + 2) + 2
        labels = []
        for p, (x, w) in zip(cols, starts):
            options = p["options"] or []
            for i, t in enumerate(options):
                labels.append(
                    (
                        x + w * (i + 0.5) / len(options),
                        wrap(t, w / len(options) - 3, "Helvetica", size),
                    )
                )
        for cx, lines in labels:
            for i, t in enumerate(lines):
                text(cx, y + size + i * (size + 2), t, "Helvetica", size, center=True)
        y += max((len(lines) for cx, lines in labels), default=0) * (size + 2) + 4
        for offset in range(0, len(parts), count):
            lines = wrap(parts[offset]["row"], width * 0.24 - 5)
            h = max(30, len(lines) * 13 + 7)
            line(left, y, right, y)
            for i, t in enumerate(lines):
                text(left, y + 14 + i * 13, t)
            for p, (x, w) in zip(parts[offset : offset + count], starts):
                if p["options"]:
                    for i in range(len(p["options"])):
                        mark(p, i, x + w * (i + 0.5) / len(p["options"]), y + h / 2)
                else:
                    box(p, x + 4, y + 4, w - 8, step)
                    line(x + 4, y + 4 + step - 3, x + w - 4, y + 4 + step - 3)
            y += h
        return y + 3
    if first.get("cells"):
        for p in parts:
            groups = p["cells"]
            if groups is True:
                groups = [int(width / (15 if card else 17))]
                rows = p["lines"]
            else:
                rows = 1
            gap = 4
            n = sum(groups)
            cell_w = min(18, (width - gap * (len(groups) - 1)) / n)
            if cell_w < 12:
                raise ValueError("Not enough room for the character boxes.")
            w = cell_w * n + gap * (len(groups) - 1)
            x = left
            if p["label"]:
                if w > width * 0.6:
                    caption(p["label"], width)
                else:
                    x = left + min(width - w, max(100, width * 0.41))
                    lines = wrap(p["label"], x - left - 6)
                    for i, t in enumerate(lines):
                        text(left, y + 14 + i * 13, t)
                    y += 13 * (len(lines) - 1)
            box(p, x, y, w, rows * step - 2)
            p["cell_size"] = [cell_w, step - 2]
            p["cells"] = []
            for row in range(rows):
                top = y + row * step
                xx = x
                for length in groups:
                    for i in range(length + 1):
                        line(xx + i * cell_w, top, xx + i * cell_w, top + step - 2)
                    line(xx, top, xx + length * cell_w, top)
                    line(xx, top + step - 2, xx + length * cell_w, top + step - 2)
                    for i in range(length):
                        p["cells"].append(
                            [xx + (i + 0.5) * cell_w, top + (step - 2) / 2]
                        )
                    xx += length * cell_w + gap
            y += rows * step + 4
        return y + 2
    return None
