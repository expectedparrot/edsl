"""Create an Expected Parrot org and manage its members.

Needs the account to hold the ``edsl-org-management`` feature flag. Commands
that act on an org take ``--org``; without it they use the one org you
administer.
"""

from __future__ import annotations

import sys
from contextlib import redirect_stdout

import click
import requests

from edsl.cli_shared import (
    EXIT_AUTH,
    EXIT_NOT_FOUND,
    EXIT_REMOTE,
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    output,
)

FEATURE_NOT_ENABLED_MESSAGE = "Org management is not enabled for this account."

_STATUS_ERRORS = {
    400: ("VALIDATION_ERROR", EXIT_VALIDATION),
    401: ("AUTH_ERROR", EXIT_AUTH),
    403: ("FORBIDDEN", EXIT_AUTH),
    404: ("NOT_FOUND", EXIT_NOT_FOUND),
    422: ("VALIDATION_ERROR", EXIT_VALIDATION),
}

_org_option = click.option(
    "--org",
    "org_id",
    type=click.UUID,
    help="Org id. Defaults to the one org you administer.",
)


def _client():
    from edsl.coop import Coop

    client = Coop(interactive=False)
    if not client.has_api_key:
        error(
            "AUTH_ERROR",
            "Expected Parrot API key is not configured.",
            suggestion="Run 'ep auth login' or set EXPECTED_PARROT_API_KEY.",
            exit_code=EXIT_AUTH,
        )
    return client


def _call(method, *args, **kwargs):
    from edsl.coop.coop import noninteractive_requests
    from edsl.coop.exceptions import CoopServerResponseError

    try:
        # Keeps the client's upgrade prompt from blocking and its notices off the JSON on stdout.
        with noninteractive_requests(), redirect_stdout(sys.stderr):
            return method(*args, **kwargs)
    except CoopServerResponseError as exc:
        # The exception appends its docstring and doc links after the server's message.
        message = str(exc).partition("\n\n")[0]
        if exc.status_code == 403 and FEATURE_NOT_ENABLED_MESSAGE in message:
            error(
                "FEATURE_NOT_ENABLED",
                FEATURE_NOT_ENABLED_MESSAGE,
                suggestion="Ask Expected Parrot to turn on org management for your account.",
                exit_code=EXIT_AUTH,
            )
        code, exit_code = _STATUS_ERRORS.get(
            exc.status_code, ("REMOTE_ERROR", EXIT_REMOTE)
        )
        error(code, message, exit_code=exit_code)
    except requests.RequestException as exc:
        error(
            "REMOTE_ERROR",
            f"Could not reach Expected Parrot: {exc}",
            suggestion="Check your network connection and Expected Parrot URL.",
            exit_code=EXIT_REMOTE,
        )


def _resolve_org_id(client, org_id) -> str:
    if org_id is not None:
        return str(org_id)
    orgs = _call(client.list_orgs)
    if not orgs:
        error(
            "NOT_FOUND",
            "You don't administer any org.",
            suggestion="Create one with 'ep orgs create --name NAME'.",
            exit_code=EXIT_NOT_FOUND,
        )
    if len(orgs) > 1:
        error(
            "USAGE_ERROR",
            "You administer more than one org.",
            suggestion="Choose one with --org; 'ep orgs list' shows their ids.",
            exit_code=EXIT_USAGE,
            details=[{"id": org["id"], "name": org["name"]} for org in orgs],
        )
    return orgs[0]["id"]


def _resolve_member(client, org_id: str, email: str) -> dict:
    data = _call(client.get_org, org_id, search=email.strip())
    wanted = email.strip().lower()
    member = next(
        (m for m in data["members"] if (m.get("email") or "").lower() == wanted),
        None,
    )
    if member is None:
        error(
            "NOT_FOUND",
            f"{email} is not a member of this org.",
            suggestion="'ep orgs show' lists the org's members.",
            exit_code=EXIT_NOT_FOUND,
        )
    return member


def register(orgs: click.Group) -> None:
    @orgs.command("create")
    @click.option("--name", required=True, help="Org name.")
    @click.option("--company", default="", help="Company name.")
    def create(name, company):
        """Create an org you own. You can belong to only one org."""
        client = _client()
        output(_call(client.create_org, name, company_name=company))

    @orgs.command("list")
    def list_orgs():
        """List the orgs you administer."""
        client = _client()
        output({"orgs": _call(client.list_orgs)})

    @orgs.command("show")
    @_org_option
    @click.option("--search", help="Match members by email or username.")
    @click.option("--page", default=1, show_default=True, type=click.IntRange(min=1))
    @click.option(
        "--page-size",
        default=100,
        show_default=True,
        type=click.IntRange(min=1, max=100),
    )
    def show(org_id, search, page, page_size):
        """Show an org's details and members."""
        client = _client()
        org_id = _resolve_org_id(client, org_id)
        output(
            _call(client.get_org, org_id, search=search, page=page, page_size=page_size)
        )

    @orgs.command("rename")
    @_org_option
    @click.option("--name", required=True, help="New org name.")
    @click.option("--company", default=None, help="New company name; '' clears it.")
    def rename(org_id, name, company):
        """Rename an org."""
        client = _client()
        org_id = _resolve_org_id(client, org_id)
        output(_call(client.update_org, org_id, name, company_name=company))

    @orgs.command("add-members")
    @_org_option
    @click.option(
        "--email",
        "emails",
        multiple=True,
        required=True,
        help="Email of an existing account. Repeat for several.",
    )
    def add_members(org_id, emails):
        """Add existing accounts to an org as plain users."""
        client = _client()
        org_id = _resolve_org_id(client, org_id)
        output(_call(client.add_org_members, org_id, emails))

    @orgs.command("remove-member")
    @_org_option
    @click.option("--email", required=True, help="Member's email.")
    def remove_member(org_id, email):
        """Remove a member from an org. The owner cannot be removed."""
        client = _client()
        org_id = _resolve_org_id(client, org_id)
        member = _resolve_member(client, org_id, email)
        output(_call(client.remove_org_member, org_id, member["id"]))

    @orgs.command("set-role")
    @_org_option
    @click.option("--email", required=True, help="Member's email.")
    @click.option("--role", required=True, type=click.Choice(["admin", "user"]))
    def set_role(org_id, email, role):
        """Make a member an admin or a plain user."""
        client = _client()
        org_id = _resolve_org_id(client, org_id)
        member = _resolve_member(client, org_id, email)
        output(_call(client.set_org_member_role, org_id, member["id"], role))

    @orgs.command("transfer")
    @_org_option
    @click.option("--email", required=True, help="Email of the member to make owner.")
    def transfer(org_id, email):
        """Hand an org you own to another of its members."""
        client = _client()
        org_id = _resolve_org_id(client, org_id)
        output(_call(client.transfer_org_ownership, org_id, email.strip()))
