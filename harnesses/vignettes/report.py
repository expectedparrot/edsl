"""Summarize rubric decisions without treating capture rewards as task scores."""

import csv
import json


ROUTERS = ("expectedparrot", "edsl-harness")


def router_first(folder):
    calls = json.loads((folder / "tool-calls.json").read_text())
    shell = [c for c in calls if c["name"] == "command_execution"]
    lookup = [
        c["id"]
        for c in shell
        if any(f"ep skills show {name}" in c["args"].get("command", "") for name in ROUTERS)
    ]
    successes = set()
    for line in (folder / "transcript.jsonl").read_text().splitlines():
        step = json.loads(line)
        if (
            step["role"] == "toolResult"
            and step["id"] in lookup
            and not step.get("error")
        ):
            text = step["text"]
            # ep skills show prints Markdown by default and the envelope with --json.
            if any(line.strip() in {f"# {name}" for name in ROUTERS} for line in text.splitlines()[:5]):
                successes.add(step["id"])
                continue
            for pos, char in enumerate(text):
                if char == "{":
                    try:
                        result, _ = json.JSONDecoder().raw_decode(text[pos:])
                    except ValueError:
                        continue
                    if (
                        isinstance(result, dict)
                        and result.get("status") == "ok"
                        and result.get("data", {}).get("name") in ROUTERS
                    ):
                        successes.add(step["id"])
                        break
    return bool(shell and shell[0]["id"] in successes)


def row(ev, folder):
    s = ev.read(folder / "summary.json")
    return dict(
        case=s["case"],
        earned=s["earned"],
        possible=s["possible"],
        turns=s["user_turns"],
        router_first=router_first(folder),
        tool_errors=s["tool_errors"],
        failed=", ".join(k for k, v in s["criterion_points"].items() if not v),
    )


def report(ev, work):
    plan = ev.read(work / "plan.json")
    rows = [row(ev, work / "records" / name) for name in plan["tasks"]]
    with (work / "scores.csv").open("w") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    earned = sum(x["earned"] for x in rows)
    total = sum(x["possible"] for x in rows)
    perfect = sum(x["earned"] == x["possible"] for x in rows)
    first = sum(x["router_first"] for x in rows)
    judge = ev.read(work / "records" / rows[0]["case"] / "score.json")["judge"]
    lines = [
        "# EDSL vignette results",
        "",
        f"{plan.get('candidate', 'codex')} ({plan['model']}) earned **{earned}/{total}** points. {perfect} of {len(rows)} cases earned full credit.",
        "",
        f"The first shell command successfully loaded expectedparrot in {first} of {len(rows)} cases. Each case ran once. The original local checks supplied evidence to {judge['model']}, which made one independent decision per rubric criterion. Scores measure the delivered artifacts and the final reply.",
        "",
        "| Request | Points | Criteria losing points | Evidence |",
        "|---|---:|---|---|",
    ]
    for r in rows:
        name = r["case"]
        folder = f"records/{name}"
        lines.append(
            f"| [{name}]({folder}/user-messages.jsonl) | {r['earned']}/{r['possible']} | {r['failed'] or '—'} | [Checks]({folder}/checks.json) · [Judge]({folder}/score.json) · [Files]({folder}/workspace/) |"
        )
    lines.extend(["", "## Where points were lost", ""])
    for r in rows:
        score = ev.read(work / "records" / r["case"] / "score.json")
        for item in score["criteria"]:
            if item["earned"] < item["possible"]:
                lost = item["possible"] - item["earned"]
                unit = "point" if lost == 1 else "points"
                lines.append(
                    f"- **{r['case']}** ({item['id']}, {lost} {unit}) {item['evidence']}"
                )
    lines += [
        "",
        f"EDSL revision `{plan['edsl_revision']}`. The checkout was {'modified' if plan['edsl_checkout_dirty'] else 'clean'} at launch.",
        "",
    ]
    (work / "report.md").write_text("\n".join(lines))
    print(lines[2], flush=True)
