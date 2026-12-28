"""Render a self-contained, offline session reader."""

import base64
from html import escape
from pathlib import Path


def _download(name, content, label):
    if isinstance(content, str):
        content = content.encode("utf-8")
    encoded = base64.b64encode(content).decode("ascii")
    return (
        f'<a download="{escape(Path(name).name)}" '
        f'href="data:application/octet-stream;base64,{encoded}">{escape(label)}</a>'
    )


def render_session(session, filename=None, *, embedded=False):
    from edsl.base.html_artifacts import embedded_assets, embedded_csp

    brand = (
        ""
        if embedded
        else '<div class="brand">Expected Parrot / Research Agent session</div>'
    )
    label = "Research session" if embedded else "Research Agent session"
    messages = []
    for turn in session.messages:
        role = escape(turn["role"].capitalize())
        timestamp = escape(turn.get("created_at") or "")
        text = escape(turn["content"])
        messages.append(
            f"<article><header><strong>{role}</strong><time>{timestamp}</time></header><p>{text}</p></article>"
        )
    downloads = [_download(name, session.files[name], name) for name in session.files]
    title = escape(session.title)
    html = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'{embedded_csp() if embedded else ''}">
<title>{title} · {label}</title><style>
*{{box-sizing:border-box}}body{{margin:0;background:#f6f8f5;color:#20342a;font:16px/1.55 system-ui,sans-serif}}
main{{max-width:900px;padding:32px clamp(18px,5vw,56px);margin:auto;background:white;min-height:100vh}}
.brand{{color:#246348;font-weight:650}}h1{{font:clamp(29px,5vw,44px)/1.12 Georgia,serif;margin:16px 0}}
time,.sub{{color:#53685a;font-size:.88rem}}nav,article header{{display:flex;gap:15px;align-items:baseline;flex-wrap:wrap}}
nav{{border-block:1px solid #d8e1d9;padding:12px 0;margin:22px 0}}a{{color:#126344;overflow-wrap:anywhere}}
article{{padding:17px 0;border-bottom:1px solid #d8e1d9}}article p{{white-space:pre-wrap;overflow-wrap:anywhere;margin:7px 0 0}}
ul{{padding-left:20px}}li{{padding:3px 0}}h2{{font:26px Georgia,serif}}#files{{display:none}}
main:has(#files:target) #files{{display:block}}main:has(#files:target) #transcript{{display:none}}
</style>{embedded_assets() if embedded else ''}</head><body><main>{brand}
<h1>{title}</h1><p>{escape(session.description)}</p><p class="sub">Captured {escape(session.captured_at)} · {escape(session.session_id)}</p>
<nav aria-label="Session sections"><a href="#transcript">Transcript ({len(messages)})</a><a href="#files">Files ({len(downloads)})</a>
{_download("chat_history.md", session.transcript, "Download Markdown")}</nav>
<section id="transcript"><h2>Transcript</h2>{''.join(messages) or '<p>No messages captured.</p>'}</section>
<section id="files"><h2>Files</h2><ul>{''.join('<li>'+link+'</li>' for link in downloads)}</ul></section>
</main></body></html>"""
    if filename is not None:
        Path(filename).write_text(html, encoding="utf-8")
    return html
