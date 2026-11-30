"""Local checks for the respondent addresses selected by a Humanize delivery map."""

import csv
from collections import Counter, defaultdict
from pathlib import Path

import click
from pydantic import ValidationError

from edsl.cli_shared import (
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    load_git_object,
    load_openable_json,
    output,
    private_output,
    read_json_file,
)


def _contact_report(agents, field, unique_email):
    by_inbox = defaultdict(list)
    issues = {}
    for index, agent in enumerate(agents):
        # Check the stored traits used for delivery, without asking a dynamic
        # traits function for a simulated answer.
        value = agent._traits.get(field)
        if value is None or (isinstance(value, str) and not value.strip()):
            issues[index] = ("missing", "")
        elif not isinstance(value, str):
            issues[index] = ("invalid", "")
        else:
            by_inbox[value.strip().casefold()].append(index)

    shared_groups = 0
    for members in by_inbox.values():
        if len(members) > 1:
            shared_groups += 1
            for index in members:
                issues[index] = ("shared", f"group-{shared_groups}")

    rows = []
    for index, (reason, group) in sorted(issues.items()):
        name = str(agents[index].name) if agents[index].name is not None else ""
        # Some rosters use the address itself as their respondent ID.
        rows.append(
            {
                "agent_index": index,
                "respondent_id": "" if "@" in name else name,
                "issue": reason,
                "shared_group": group,
            }
        )

    counts = Counter(row["issue"] for row in rows)
    blocked = counts["missing"] + counts["invalid"]
    if unique_email:
        blocked += counts["shared"]
    return {
        "email_field": field,
        "unique_email": unique_email,
        "respondents": len(agents),
        "missing": counts["missing"],
        "invalid": counts["invalid"],
        "shared_respondents": counts["shared"],
        "shared_groups": shared_groups,
        "blocked": blocked,
        "clear": len(agents) - blocked,
        "ready": bool(agents) and blocked == 0,
    }, rows


def _save_report(path, rows, inputs):
    destination = path.resolve()
    for source in inputs:
        if (
            destination == source.resolve()
            or source.resolve() in destination.parents
            or (destination.exists() and destination.samefile(source))
        ):
            error(
                "USAGE_ERROR",
                "The report would overwrite an input.",
                suggestion="Choose a separate CSV path outside the saved package.",
                exit_code=EXIT_USAGE,
            )
    with private_output(path) as temp, temp.open(
        "w", encoding="utf-8", newline=""
    ) as stream:
        writer = csv.DictWriter(
            stream, fieldnames=["agent_index", "respondent_id", "issue", "shared_group"]
        )
        writer.writeheader()
        for row in rows:
            identifier = row["respondent_id"]
            if identifier.lstrip().startswith(
                ("=", "+", "-", "@")
            ) or identifier.startswith(("\t", "\r", "\n")):
                row = {**row, "respondent_id": "'" + identifier}
            writer.writerow(row)


@click.command("check-contacts")
@click.argument("source", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--delivery-map",
    "--delivery_map",
    required=True,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
)
@click.option(
    "--unique-email",
    is_flag=True,
    help="Require one respondent per inbox. By default sharing is advisory.",
)
@click.option(
    "--output",
    "report_path",
    type=click.Path(dir_okay=False, path_type=Path),
    help="Write every flagged respondent to a redacted CSV.",
)
def check_contacts(source, delivery_map, unique_email, report_path):
    """Check a saved Jobs or AgentList roster locally before sending invitations."""
    from edsl.agents import AgentList
    from edsl.coop.coop_humanize_notifications import DeliveryMap
    from edsl.jobs import Jobs

    try:
        mapping = DeliveryMap.model_validate(read_json_file(str(delivery_map)))
    except (OSError, UnicodeError, ValidationError):
        error(
            "INVALID_DELIVERY_MAP",
            "Could not read the email mapping.",
            suggestion='Use a JSON file such as {"email":{"col_name":"contact_email"}}.',
            exit_code=EXIT_VALIDATION,
        )
    if not mapping.email or not mapping.email.col_name.strip():
        error(
            "INVALID_DELIVERY_MAP",
            "The delivery map needs a nonempty email.col_name.",
            suggestion="Set it to the exact saved trait name used for invitations.",
            exit_code=EXIT_VALIDATION,
        )

    try:
        if source.is_dir() or source.suffix == ".ep":
            obj = load_git_object(source, sync_coop=False)
        else:
            obj = load_openable_json(source, preview=True)
    except Exception:
        error(
            "INVALID_ROSTER",
            "Could not load the saved roster.",
            suggestion="Supply a readable local Jobs or AgentList package or JSON file.",
            exit_code=EXIT_VALIDATION,
        )
    agents = obj.agents if isinstance(obj, Jobs) else obj
    if not isinstance(agents, AgentList):
        error(
            "INVALID_ROSTER",
            "The saved object must be Jobs or an AgentList.",
            exit_code=EXIT_VALIDATION,
        )

    summary, rows = _contact_report(agents, mapping.email.col_name, unique_email)
    summary["issue_sample"] = rows[:10]
    if report_path is not None:
        try:
            _save_report(report_path, rows, [source, delivery_map])
        except OSError:
            error(
                "WRITE_ERROR",
                "Could not write the contact report.",
                suggestion="Check the CSV path and write permissions.",
            )
        summary["output"] = str(report_path)
    if not summary["ready"]:
        error(
            "CONTACT_ISSUES",
            "The roster did not pass invitation checks.",
            suggestion="Verify the mapped trait and affected respondents, then rerun. Use --output for all flagged rows.",
            details=[summary],
            exit_code=EXIT_VALIDATION,
        )
    warnings = (
        [
            "Some respondents share an inbox. Use --unique-email to require separate addresses."
        ]
        if summary["shared_groups"]
        else []
    )
    output(summary, warnings=warnings)
