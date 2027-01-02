"""Build a self-contained, read-only comparison from local interview recordings."""

from difflib import unified_diff
from pathlib import Path

from edsl.base.html_artifacts import EDSL_BRAND_HTML, render_standalone_html


def _changes(previous, snapshot):
    changes = []
    for path, text in snapshot.items():
        before = previous.get(path)
        state = (
            "First snapshot"
            if before is None
            else "Unchanged" if before == text else "Changed"
        )
        diff = []
        if isinstance(text, str) and isinstance(before, str) and state == "Changed":
            # Avoid quadratic comparisons on very large reports.
            if len(text) + len(before) <= 100_000:
                diff = list(
                    unified_diff(before.splitlines(), text.splitlines(), lineterm="")
                )[3:]
        changes.append(
            dict(
                path=path,
                state=state,
                diff=diff,
                text=text if isinstance(text, str) else None,
            )
        )
        previous[path] = text
    return changes


def _interview(result, label):
    session = result.agent_session
    events = session["events"]
    start, end = events[0], events[-1]
    ready = next((e for e in events if e["event"] == "ready"), {})
    answers, attributes = result.answer, result.data["question_to_attributes"]
    # Setup can fail before a prompt exists. Give that failure its own
    # stage, starting after the previous answer or branch boundary. This
    # also works for recordings saved before setup failures were surfaced.
    failed = end.get("question") if end["event"] == "failed" else None
    if failed and not any(
        e["event"] == "question" and e["question"] == failed for e in events
    ):
        boundary = next(
            e for e in reversed(events) if e["event"] in ("start", "answered", "fork")
        )
        setup = dict(
            event="question",
            question=failed,
            role=end.get("role", "main"),
            elapsed=boundary["elapsed"],
            sandbox_access=False,
            setup_failed=True,
            text="Setup failed before this question was presented.",
        )
        events = [*events[:-1], setup, end]
    stages = []
    previous = {"main": dict(start.get("inputs", {}))}
    ready_by_role = {}
    shared = bool(session.get("fork"))
    roles = {}

    for i, event in enumerate(events):
        if event["event"] == "ready":
            ready_by_role[event.get("role", "main")] = event
        if event["event"] == "fork":
            shared = False
        if event["event"] != "question":
            continue
        name = event["question"]
        if not name.isidentifier():
            raise ValueError("Invalid question name in event log")
        role = event.get("role", "main")
        roles[name] = role
        history = previous.setdefault(role, {})
        deliveries = []
        for dest, (source, path) in event.get("inputs", {}).items():
            history[dest] = result.agent_files(source)[path]
            deliveries.append(
                dict(source=source, role=roles[source], path=path, dest=dest)
            )
        group = []
        for row in events[i + 1 :]:
            if row["event"] in ("question", "finished", "fork"):
                break
            if row["event"] not in ("ready", "checkpoint"):
                group.append(row)
        stop = group[-1]["elapsed"] if group else event["elapsed"]
        files = []
        if name in session["files"]:
            files = _changes(history, result.agent_files(name))
        stages.append(
            dict(
                name=name,
                role=role,
                shared=shared,
                ready=ready_by_role.get(role, {}),
                deliveries=deliveries,
                start=event["elapsed"],
                end=stop,
                access=event["sandbox_access"],
                setup_failed=event.get("setup_failed", False),
                prompt=event.get("text")
                or attributes.get(name, {}).get("question_text"),
                answer=answers.get(name),
                events=group,
                files=files,
            )
        )
    status = {"finished": "Complete", "failed": "Failed"}.get(
        end["event"], "Incomplete"
    )
    return dict(
        name=label,
        fork=session.get("fork"),
        error=end.get("error"),
        cost=session.get("estimated_model_cost_usd"),
        status=status,
        duration=end["elapsed"],
        model=start.get("model"),
        provider=start.get("provider"),
        harness=start.get("harness"),
        sandbox=start.get("sandbox"),
        inputs=start.get("inputs", {}),
        ready=ready,
        stages=stages,
    )


def export_replay(results, output):
    agents = []
    for i, row in enumerate(results):
        if not row.agent_session:
            raise ValueError("Replay requires agent session recordings")
        name = row.agent.name
        label = f"{name} · {i + 1}" if name else f"Interview {i + 1}"
        fork = row.agent_session.get("fork")
        if fork:
            label = f"{fork['branch']} · {fork['parent'] + 1}"
        agents.append(_interview(row, label))
    if not agents:
        raise ValueError("No interviews to replay")
    source = Path(__file__).with_name("assets")
    page = render_standalone_html(
        title="Interview explorer · Expected Parrot",
        data_variable="INTERVIEWS",
        data=agents,
        body=BODY.replace("EP_BRAND", EDSL_BRAND_HTML),
        extra_css=(source / "explore.css").read_text()
        + (source / "replay.css").read_text(),
        script=(source / "explore.js").read_text()
        + "\n"
        + (source / "replay.js").read_text(),
    )
    with Path(output).open("x", encoding="utf-8") as stream:
        Path(output).chmod(0o600)
        stream.write(page)
    return Path(output)


BODY = """
<main class="shell">
<header>
  <div class="top">EP_BRAND<span class="offline">EDSL &nbsp; / &nbsp; AGENT INTERVIEWS</span></div>
  <div class="title-row">
    <div><h1>Interview explorer</h1><div class="subtitle" id="context"></div></div>
  </div>
</header>
<section id="forks" hidden aria-label="Branch outcomes"></section>
<div class="spread modes">
  <nav id="modes" aria-label="View">
    <button id="replayMode" aria-pressed="true">Replay</button>
    <button id="compareMode" aria-pressed="false">Compare agents</button>
  </nav>
  <button id="export" class="btn">Download trace ↓</button>
</div>
<section id="replay" aria-label="Interview replay">
  <div class="panel player">
    <div class="spread controls">
      <nav id="people" aria-label="Choose an agent"></nav>
      <div class="transport">
        <button id="prev" aria-label="Previous step">‹</button>
        <button id="play">▶ Play</button>
        <button id="next" aria-label="Next step">›</button>
        <input type="range" min="0" value="0" id="slider" aria-label="Interview step">
        <span id="counter"></span>
      </div>
    </div>
    <div class="workbench">
      <nav id="steps" aria-label="Recorded steps"></nav>
      <section id="evidence" aria-live="polite"></section>
    </div>
  </div>
  <div class="small" id="timing"></div>
</section>
<section id="comparison" hidden>
<section class="panel plot" aria-label="Interview timelines">
  <div class="spread"><h2>Timeline</h2><div id="summary"></div></div>
  <div id="lanes"></div>
  <div class="spread foot"><span>Seconds from each interview’s start</span>
    <span id="hint">Select a stage to compare agents</span></div>
</section>
<div class="spread inspect"><nav id="questions" aria-label="Questions"></nav>
</div>
<div id="prompt"></div>
<section id="agents" aria-label="Agent comparison" aria-live="polite"></section>
</section>
<footer>Recorded locally · Times include model, tool and controller work. Token counts come from the model provider.</footer>
</main>
"""
