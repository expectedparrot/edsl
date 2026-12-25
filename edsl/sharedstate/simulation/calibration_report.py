"""Self-contained calibration reports. Only aggregate diagnostics reach the browser."""

from html import escape

_STYLE = """
*{box-sizing:border-box}
:root{--ink:#142d3a;--paper:#f7f7f2;--line:#d9e0de;--teal:#08786e;--orange:#a5421c;--grey:#546871}
body{background:var(--paper);color:var(--ink);margin:0;font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
main{max-width:1080px;margin:auto;padding:35px 32px 60px}
header,.tools,.row,.key{display:flex;gap:16px;align-items:center;justify-content:space-between;flex-wrap:wrap}
header{border-top:3px solid;padding:16px 0}
.tag,th,header,button,select{font:600 12px/1.4 -apple-system,BlinkMacSystemFont,sans-serif;letter-spacing:.07em}
.tag,header,th{text-transform:uppercase}
header span:last-child{color:var(--teal)}
h1,h2,h3{font-family:Georgia,serif;font-weight:normal;letter-spacing:-.03em;line-height:1.15}
h1{font-size:clamp(38px,5.3vw,68px);margin:18px 0}
h2{font-size:31px;margin:0 0 8px}
p{color:var(--grey);margin:5px 0 15px;max-width:780px}
.intro{font-size:17px}
.tools{margin:25px 0 28px;padding:14px 0;border-block:1px solid var(--line)}
button,select{padding:9px 15px;background:white;color:var(--ink);border:1px solid var(--line);border-radius:7px;cursor:pointer}
button[aria-pressed=true]{color:white;background:var(--ink)}
select{margin-left:10px;max-width:230px}
section{margin:32px 0 40px}
section[hidden]{display:none}
.panel{border:1px solid var(--line);background:white;border-radius:14px;overflow:hidden;margin:14px 0}
.scroll{overflow-x:auto}
table{width:100%;border-collapse:collapse;text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
td,th{padding:13px 16px}
th{text-align:right;color:var(--grey);font-size:11px;letter-spacing:.04em}
td:first-child,th:first-child{text-align:left}
td:first-child{font-weight:550}
td{border-top:1px solid #e5ebe9}
small{font-size:12px;font-weight:400;color:var(--grey)}
.key{justify-content:flex-start;font-size:13px;color:var(--grey);gap:18px}
.mark{display:inline-block;width:10px;height:10px;margin-right:5px;background:var(--ink);border-radius:50%}
.mark.forecast{border-radius:1px;background:var(--teal);transform:rotate(45deg)}
.plot{min-width:145px;width:36%}
.line{height:3px;background:#e5ebeb;position:relative}
.line .mark{position:absolute;top:50%;margin:-5px 0 0 -5px}
.line .bar{height:3px;background:#84bcb5;position:absolute}
.line .forecast{outline:1px solid white}
.negative{color:var(--orange)}
.positive{color:var(--teal)}
.notice{background:#ffebd9;border-left:4px solid var(--orange);padding:12px;margin-bottom:18px}
footer{border-top:1px solid var(--line);padding-top:18px;color:var(--grey);font-size:13px}
@media(max-width:700px){main{padding:20px 14px}td,th{padding:10px 9px;font-size:12px}.plot{display:none} .key{display:none} h2{font-size:25px}}
@media print{main{padding:0}.tools{display:none}section[hidden]{display:block}section{break-inside:avoid}.scroll{overflow:visible}td,th{font-size:10px;padding:6px}.plot{min-width:90px}}
"""

_SCRIPT = """
const panels=Array.from(document.querySelectorAll('[data-panel]'));
const buttons=Array.from(document.querySelectorAll('button[data-split]'));
const groups=document.querySelector('select');
function show(split){
  buttons.forEach(b=>b.setAttribute('aria-pressed',b.dataset.split===split));
  Array.from(groups.options).forEach(o=>o.disabled=!panels.some(p=>p.dataset.panel===split&&p.dataset.group===o.value));
  if(groups.selectedOptions[0].disabled)groups.value="0";
  panels.forEach(p=>p.hidden=p.dataset.panel!==split||p.dataset.group!==groups.value);
}
buttons.forEach(b=>b.onclick=()=>show(b.dataset.split));
groups.onchange=()=>show(buttons.find(b=>b.getAttribute('aria-pressed')==='true').dataset.split);
show(buttons[0].dataset.split);
"""


def _table(headers, rows, plot=False):
    head = "".join(
        f'<th class="plot">{h}</th>' if plot and i == 1 else f"<th>{h}</th>"
        for i, h in enumerate(headers)
    )
    return f'<div class="panel scroll"><table><thead><tr>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'


def _num(x):
    if x is None:
        return "—"
    if 0 < abs(x) < 1e-4:
        return f"{x:.2e}"
    return f"{x:,.4f}".rstrip("0").rstrip(".")


def render(fit, title, description, percentages, labels, choices):
    info = fit.rows
    estimation = fit.estimation.rows
    summary = info["summary"]
    perc = set(percentages)
    outputs = list(dict.fromkeys(r["output"] for r in summary))
    if not perc.issubset(outputs):
        raise ValueError("Percentage outputs must be recorded in the calibration")

    def label(k):
        return escape(labels.get(k, k.replace("_", " ").capitalize()))

    def compare(rows):
        items = []
        for r in rows:
            out = r["output"]
            a, b = r["observed"], r["predicted"]
            gap = b - a
            if out in perc:
                low, high = min(0.0, a, b), max(1.0, a, b)
                observed, model = f"{a:.1%}", f"{b:.1%}"
                diff = f"{gap*100:+.1f} pp" if abs(gap) >= 0.0005 else "0.0 pp"
            else:
                low, high = min(0.0, a, b), max(0.0, a, b)
                observed, model = _num(a), _num(b)
                diff = f"{gap:+.3g}" if abs(gap) > 1.0e-10 else "0"
            color = "positive" if gap > 1e-10 else "negative" if gap < -1e-10 else ""
            x, y = [4 + 92 * (v - low) / (high - low or 1.0) for v in (a, b)]
            role = "Target" if r["used"] else "Check"
            items.append(
                f"""<tr><td>{label(out)}<br><small>{role}</small></td>
                <td class="plot"><div class="line"><i class="bar" style="left:{min(x,y)}%;width:{abs(x-y)}%"></i>
                <i class="mark" style="left:{x}%"></i><i class="mark forecast" style="left:{y}%"></i></div></td>
                <td>{observed}</td><td>{model}</td><td class="{color}">{diff}</td></tr>"""
            )
        return _table(
            ["Measure", "Within each measure", "Observed", "Model", "Gap"],
            items,
            plot=True,
        )

    def score_card(split, group):
        if not scores:
            return ""
        score = scores[split, group]
        difference = score["improvement"]
        comparison = ""
        if difference is not None:
            comparison = (
                f' ({abs(difference):.1%} {"lower" if difference>=0 else "higher"})'
            )
        return f"""<p><b>Choice prediction</b> · The model’s mean squared probability error is
        {score["model"]:.3f} versus {score["baseline"]:.3f} for the training shares{comparison}.
        This score sums squared errors across the choices for each person, then averages across people.</p>"""

    scores = (
        {(r["split"], r["group"]): r for r in fit.choice_scores(choices)}
        if choices
        else {}
    )

    def errors(rows):
        if rows[0]["rmse"] is None:
            return ""
        items = []
        for r in rows:
            base = r["baseline_rmse"]
            increase = r["rmse"] - base
            delta = f"{increase/base:+.1%}" if base else "—"
            items.append(
                f'<tr><td>{label(r["output"])}</td><td>{_num(base)}</td><td>{_num(r["rmse"])}</td><td class="{"negative" if increase>0 else "positive"}">{delta}</td></tr>'
            )
        return """<h2>Does the model improve individual predictions?</h2>
        <p>Root mean squared error in the original units. The baseline predicts the training mean for everyone. A negative change means less error.</p>""" + _table(
            ["Measure", "Baseline", "Model", "Change"], items
        )

    splits = [s for s in ("holdout", "training") if info["counts"][s]]
    groups = [None] + sorted({r["group"] for r in summary if r["group"] is not None})
    buttons = " ".join(
        f'<button data-split="{s}">{s.title()} · {info["counts"][s]}</button>'
        for s in splits
    )
    options = "".join(
        f'<option value="{i}">{escape(g) if g is not None else "All observations"}</option>'
        for i, g in enumerate(groups)
    )
    panels = []
    for split in splits:
        for i, group in enumerate(groups):
            subset = [r for r in summary if r["split"] == split and r["group"] == group]
            if not subset:
                continue
            subset.sort(key=lambda r: r["output"] not in perc)
            heading = split.title() + (
                f" · {escape(group)}" if group is not None else ""
            )
            panels.append(
                f"""<section data-panel="{split}" data-group="{i}" {"hidden" if panels else ""}>
            <div class="row"><h2>{heading} · {subset[0]["n"]} observations</h2>
            <div class="key"><span><i class="mark"></i> Observed</span><span><i class="mark forecast"></i> Model</span></div></div>
            <p>Gap is model minus observed. Targets informed estimation. Checks were left out of the objective. Each line has its own scale. {"Shares use a 0–100% scale and gaps in percentage points (pp)." if perc else ""}</p>
            {compare(subset)}{score_card(split,group)}<br>{errors(subset)}</section>"""
            )
    names = estimation["parameter_order"]
    param_rows = []
    for name in names:
        lo, hi = fit.estimation.problem.bounds[name]
        mark = " · at bound" if name in estimation["boundary"] else ""
        se = (estimation["standard_errors"] or {}).get(name)
        param_rows.append(
            f"<tr><td>{label(name)}{mark}</td><td>{_num(lo)} to {_num(hi)}</td><td>{_num(fit.estimates[name])}</td><td>{_num(se)}</td></tr>"
        )
    parameters = _table(["Parameter", "Range", "Estimate", "Std. error"], param_rows)
    heat = []
    for spec in info["targets"]:
        out = spec["output"]
        row = [r["change"] for r in info["sensitivity"] if r["output"] == out]
        scale = max(map(abs, row)) or 1.0
        cells = []
        for x in row:
            color = "8,120,110" if x >= 0 else "196,82,23"
            v = (
                f"{x*100:+.2f} pp"
                if out in perc and not spec["instrument"]
                else f"{x:+.3g}"
            )
            cells.append(
                f'<td style="background:rgba({color},{.32*abs(x)/scale})">{v}</td>'
            )
        heat.append(f'<tr><td>{label(out)}</td>{"".join(cells)}</tr>')
    sensitivity = _table(["Moment"] + [label(k) for k in names], heat)
    warnings = []
    if not estimation["converged"]:
        warnings.append(
            "The solver did not establish convergence. Interpret these diagnostics as the last evaluated profile."
        )
    if estimation["boundary"]:
        warnings.append(
            "An estimate reached a bound. Check the parameter range before interpreting it."
        )
    notice = "".join(f'<div class="notice">{escape(x)}</div>' for x in warnings)
    status = escape(estimation["status"].replace("_", " "))
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(title)}</title>
    <style>{_STYLE}</style></head><body><main>
    <header><span>Expected Parrot &nbsp; / &nbsp; Calibration</span><span>GMM &nbsp; · &nbsp; {status}</span></header>
    <h1>{escape(title)}</h1><p class="intro">{escape(description)}</p>{notice}
    <div class="tools"><div>{buttons}</div><label {"hidden" if len(groups)==1 else ""}>{label(info["group_by"] or "Group")}<select>{options}</select></label></div>
    {"".join(panels)}
    <section><h2>Estimated parameters</h2><p>Fitted on {info["counts"]["training"]} observations. Standard errors assume independent moment contributions and fixed targets.</p>{parameters}</section>
    <section><h2>Which parameters move each moment?</h2>
    <p>Local change in the training moment for an increase of 1% of each parameter’s allowed range, holding the others fixed. Darker shading means a larger effect within that row. This sensitivity check alone cannot establish identification.</p>{sensitivity}</section>
    <footer>{len(estimation["stages"])}-step GMM · {estimation["evaluations"]} model evaluations · Final training objective {_num(estimation["objective"])}<br>
    The holdout, when present, uses separate observations. A new set of simulation seeds alone does not test performance on new data.</footer>
    </main><script>{_SCRIPT}</script></body></html>"""


def render_comparison(result, title):
    """Summarize held-out errors, showing each candidate on the same scale."""
    plan = result.plan
    scores = result.rows["scores"]
    folds = result.rows["folds"]
    overall = [r for r in scores if r["group"] is None]
    if plan.choices:
        metric = "Brier score"
        detail = "Each score sums the squared probability errors across alternatives and averages across observations. The baseline uses choice shares from each training fold."
    else:
        metric = f"RMSE · {escape(plan.score)}"
        if next(iter(plan.candidates.values())).population is None:
            detail = "Errors compare the predicted statistic with the statistic in each held-out fold. The baseline uses the same statistic from the training rows. Squared errors are weighted by fold size before taking the square root."
        else:
            detail = "Root mean squared error pools individual predictions from all held-out folds. The baseline always predicts its training fold’s mean."
    blocks = (
        f" All rows sharing <b>{escape(plan.block_by)}</b> stayed together."
        if plan.block_by
        else ""
    )
    scale = max(max(r["model"], r["baseline"]) for r in overall) or 1.0

    def score_row(r):
        gain = r["improvement"]
        color = (
            "positive" if gain and gain > 0 else "negative" if gain and gain < 0 else ""
        )
        gain_text = "—" if gain is None else f"{gain:+.1%}"
        return f"""<tr><td>{escape(r["candidate"])}</td><td class="plot">
        <div class="line"><i class="mark" style="left:{4+92*r["baseline"]/scale}%"></i>
        <i class="mark forecast" style="left:{4+92*r["model"]/scale}%"></i></div></td>
        <td>{_num(r["baseline"])}</td><td>{_num(r["model"])}</td><td class="{color}">{gain_text}</td></tr>"""

    table = _table(
        ["Candidate", "Error", "Baseline", "Model", "Reduction"],
        [score_row(r) for r in overall],
        plot=True,
    )
    groups = [r for r in scores if r["group"] is not None]
    breakdown = ""
    if groups:
        breakdown = (
            "<section><h2>Performance by group</h2>"
            + _table(
                [escape(plan.group_by), "Candidate", "Rows", "Baseline", "Model"],
                [
                    f'<tr><td>{escape(r["group"])}</td><td>{escape(r["candidate"])}</td><td>{int(r["n"])}</td><td>{_num(r["baseline"])}</td><td>{_num(r["model"])}</td></tr>'
                    for r in groups
                ],
            )
            + "</section>"
        )
    by_fold = {(r["fold"], r["candidate"]): r for r in folds if r["group"] is None}
    fold_rows = []
    for i in range(plan.folds):
        rows = [by_fold[i, name] for name in plan.candidates]
        fold_rows.append(
            f'<tr><td>{i+1}</td><td>{int(rows[0]["n"])}</td><td>{_num(rows[0]["baseline"])}</td>'
            + "".join(f'<td>{_num(r["model"])}</td>' for r in rows)
            + "</tr>"
        )
    fold_table = _table(
        ["Fold", "Held out", "Baseline", *[escape(k) for k in plan.candidates]],
        fold_rows,
    )
    details = []
    for name, candidate in plan.candidates.items():
        subset = [by_fold[i, name] for i in range(plan.folds)]
        cells = []
        for k in candidate.parameters:
            cells.append(
                f"<tr><td>{escape(k)}</td>"
                + "".join(
                    f'<td>{_num(r["estimates"][k])}{" *" if k in r["boundary"] else ""}</td>'
                    for r in subset
                )
                + "</tr>"
            )
        details.append(
            f"<details><summary>{escape(name)}</summary>"
            + _table(["Parameter", *[f"Fold {i+1}" for i in range(plan.folds)]], cells)
            + "</details>"
        )
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(title)}</title>
    <style>{_STYLE}summary{{cursor:pointer;font-weight:600;padding:12px 0;border-top:1px solid var(--line)}}</style></head>
    <body><main><header><span>Expected Parrot &nbsp; / &nbsp; Model comparison</span>
    <span>{plan.folds} folds · {len(result.rows["assignments"])} observations</span></header>
    <h1>{escape(title)}</h1><p class="intro">Each observation was held out once. Every candidate used the same training and test splits.{blocks}</p>
    <section><div class="row"><h2>{metric}</h2><div class="key"><span><i class="mark"></i> Baseline</span>
    <span><i class="mark forecast"></i> Model</span></div></div><p>Lower scores are better. {detail}</p>{table}</section>
    <section><h2>How stable are the scores?</h2><p>Compare candidates within each fold to see whether the result depends on which records they saw.</p>{fold_table}</section>
    {breakdown}<section><h2>Fitted parameters</h2><p>Expand a candidate to inspect its estimates across folds. An asterisk marks a parameter at its bound.</p>{"".join(details)}</section>
    <footer>Fit the selected specification on all development rows. Reserve independent test data for a final evaluation after model selection.</footer>
    </main></body></html>"""
