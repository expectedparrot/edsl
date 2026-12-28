"""Links where an AI interviewer asks a human survey's questions."""

from __future__ import annotations

import click

from edsl.cli_shared import output

from .paper import _client, _guard

LINK = click.option(
    "--link", type=click.UUID, help="Needed when the survey has several links."
)
LIMIT = click.IntRange(1, 1_000_000)


@click.group(invoke_without_command=True)
@click.pass_context
def conversation(ctx):
    """Create and manage conversational survey links.

    An AI interviewer asks the questions, and respondents answer in their own words.
    Conversations use your credits, up to each link's limit.

    \b
    Examples:
      ep humanize conversation create <humanize_uuid> --name "Week 6 course evaluation"
      ep humanize conversation create <humanize_uuid> --live-calls --limit 2000
      ep humanize conversation list <humanize_uuid>
      ep humanize conversation update <humanize_uuid> --limit 3000
      ep humanize conversation pause <humanize_uuid>
    """
    if ctx.invoked_subcommand is None:
        output({
            "commands": ["create", "list", "update", "pause", "resume"],
            "help": "Use 'ep humanize conversation <command> --help' for details.",
        })


@conversation.command("create")
@click.argument("uuid", type=click.UUID)
@click.option(
    "--name",
    help="Name for this link in Collect and the results, up to 100 characters. "
    "Defaults to one based on today's date.",
)
@click.option(
    "--live-calls",
    is_flag=True,
    help="Also offer hands-free calls of up to five minutes.",
)
@click.option(
    "--limit",
    type=LIMIT,
    default=1000,
    show_default=True,
    help="Most credits the link can spend in total.",
)
@click.option("--interviewer-model", help="Anthropic model that asks the questions in writing.")
@click.option("--extractor-model", help="Anthropic model that turns replies into answers.")
@_guard
def create(uuid, name, live_calls, limit, interviewer_model, extractor_model):
    """Create a link to share. Anyone with it can use your credits, up to the limit."""
    output(
        _client().create_conversation_link(
            str(uuid),
            name=name,
            live_calls=live_calls,
            limit=limit,
            interviewer_model=interviewer_model,
            extractor_model=extractor_model,
        )
    )


@conversation.command("list")
@click.argument("uuid", type=click.UUID)
@_guard
def list_links(uuid):
    """List a survey's conversation links, with what each has spent."""
    output({"links": _client().list_conversation_links(str(uuid))})


def _update(uuid, link, **changes):
    client = _client()
    if link is None:
        links = client.list_conversation_links(str(uuid))
        if len(links) != 1:
            raise ValueError(
                "Use --link UUID when the survey has several links. Create one first if it has none."
            )
        link = links[0]["uuid"]
    output(client.update_conversation_link(str(uuid), str(link), **changes))


@conversation.command("update")
@click.argument("uuid", type=click.UUID)
@LINK
@click.option("--name", help="New name, unique within the survey.")
@click.option("--live-calls/--no-live-calls", default=None, help="Offer hands-free calls.")
@click.option("--limit", type=LIMIT, help="Most credits the link can spend in total.")
@_guard
def update(uuid, link, name, live_calls, limit):
    """Rename a link, or change its limit or live calls."""
    if name is None and live_calls is None and limit is None:
        raise click.UsageError("Specify --name, --live-calls, --no-live-calls or --limit.")
    _update(uuid, link, name=name, live_calls=live_calls, limit=limit)


@conversation.command("pause")
@click.argument("uuid", type=click.UUID)
@LINK
@_guard
def pause(uuid, link):
    """Stop a link from taking replies, including in unfinished conversations."""
    _update(uuid, link, active=False)


@conversation.command("resume")
@click.argument("uuid", type=click.UUID)
@LINK
@_guard
def resume(uuid, link):
    """Let a paused link take replies again."""
    _update(uuid, link, active=True)
