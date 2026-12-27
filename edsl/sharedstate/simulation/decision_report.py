"""An offline view of the actual scenario and answer for each Ask."""

from html import escape
import json


def render_decisions(rows, title, description):
    def show(value):
        if isinstance(value, str):
            return escape(value)
        return escape(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))

    def options(key):
        return "".join(
            f"<option>{escape(value)}</option>"
            for value in sorted({r[key] for r in rows})
        )

    cards = []
    for i, row in enumerate(rows, 1):
        actor = escape(row["machine"])
        question = escape(row["question"])
        inputs = "".join(
            f"<dt>{escape(key)}</dt><dd>{show(value)}</dd>"
            for key, value in row["scenario"].items()
        )
        cards.append(
            f"""
        <article data-actor="{actor}" data-question="{question}">
        <div class="meta">#{i:02} &nbsp; Run {int(row["run_id"])} · Round {int(row["round"])} · Step {int(row["step"])}</div>
        <h2>{actor} [{int(row["index"])}] <span>{question}</span></h2>
        <p class="answer">{show(row["answer"])}</p>
        <details><summary>What the model saw</summary>
        <p>{escape(row["service"])} / {escape(row["model"])} · Scenario inputs</p>
        <dl>{inputs}</dl></details></article>"""
        )
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>{escape(title)}</title><style>
    *{{box-sizing:border-box}}body{{margin:0;color:#172e3a;background:#f7f7f2;font:16px/1.5 system-ui}}
    main{{max-width:840px;padding:28px 18px 60px;margin:auto;overflow-wrap:anywhere}}
    header,.meta{{font-size:12px;font-weight:650;text-transform:uppercase;letter-spacing:.08em;color:#516770}}
    header{{border-top:3px solid #172e3a;padding-top:16px}}
    h1{{font:normal clamp(36px,6vw,58px)/1.1 Georgia,serif;margin:26px 0 16px}}
    h2{{font-size:19px;margin:10px 0}}span{{color:#08786e;font-weight:500;margin-left:12px}}
    nav{{display:flex;align-items:center;flex-wrap:wrap;gap:12px;margin:22px 0}}
    select{{font:inherit;color:inherit;background:white;border:1px solid #bbcaca;padding:6px;border-radius:8px;max-width:100%}}
    article{{background:white;border:1px solid #d9e0de;border-radius:14px;margin:14px 0;padding:20px}}
    .answer{{white-space:pre-wrap;font:21px/1.4 Georgia,serif;margin:10px 0 18px}}
    summary{{cursor:pointer;border-top:1px solid #d9e0de;padding-top:12px;color:#08786e;font-size:14px}}
    dt{{font-weight:600}}dd{{margin:4px 0 14px;white-space:pre-wrap;font:14px/1.5 monospace}}
    </style></head><body><main><header>Expected Parrot &nbsp; / &nbsp; Simulation decisions</header>
    <h1>{escape(title)}</h1><p>{escape(description)}</p>
    <nav><select id="actor" aria-label="Machine"><option value="">All machines</option>{options("machine")}</select>
    <select id="question" aria-label="Question"><option value="">All questions</option>{options("question")}</select>
    <output>{len(rows)} decisions</output></nav>{"".join(cards)}
    </main><script>
    const controls = [...document.querySelectorAll('select')];
    function update() {{
      let n = 0;
      for (const card of document.querySelectorAll('article')) {{
        card.hidden = controls.some(s => s.value && s.value !== card.dataset[s.id]);
        if (!card.hidden) n++;
      }}
      document.querySelector('output').textContent = n + (n === 1 ? ' decision' : ' decisions');
    }}
    controls.forEach(s => s.addEventListener('change', update));
    </script></body></html>"""
