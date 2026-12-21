"""Hosted Humanize phone access and local EDSL voice interviews."""

import json
import os
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory

import click

from edsl.cli_shared import (
    EXIT_AUTH,
    EXIT_REMOTE,
    EXIT_VALIDATION,
    error,
    output,
    private_output,
    save_results,
)


@click.group()
def voice():
    """Run question-by-question surveys with ElevenLabs Agents."""


def _hosted_phone(human_survey_uuid, enabled):
    from edsl.coop import Coop

    try:
        output(Coop().human_survey_phone(human_survey_uuid, enabled=enabled))
    except Exception as exc:
        error("HUMANIZE_ERROR", str(exc), exit_code=EXIT_REMOTE)


@voice.command()
@click.argument("human_survey_uuid", type=click.UUID)
def enable(human_survey_uuid):
    """Enable hosted dial-in for a survey. Unclear answers can use owner credits."""
    _hosted_phone(human_survey_uuid, True)


@voice.command()
@click.argument("human_survey_uuid", type=click.UUID)
def status(human_survey_uuid):
    """Look up the survey's shared phone number and extension."""
    _hosted_phone(human_survey_uuid, None)


@voice.command()
@click.argument("human_survey_uuid", type=click.UUID)
def disable(human_survey_uuid):
    """Turn off phone access and retain the extension and existing answers."""
    _hosted_phone(human_survey_uuid, False)


@voice.command("call")
@click.argument("human_survey_uuid", type=click.UUID, required=False)
@click.option(
    "--database",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Use the database of a running single-survey server.",
)
@click.option("--respondent", type=click.UUID, help="Participant UUID for this survey.")
@click.option("--channel", type=click.Choice(["phone", "whatsapp"]), default="phone")
@click.option(
    "--to",
    "destination",
    envvar="EDSL_VOICE_TO",
    required=True,
    help="E.164 number or WhatsApp user ID.",
)
@click.option("--agent-id", envvar="EDSL_OUTBOUND_AGENT_ID", required=True)
@click.option(
    "--phone-number-id",
    envvar="EDSL_PHONE_NUMBER_ID",
    required=True,
    help="Source number ID for the selected channel.",
)
@click.option("--template", help="Approved WhatsApp call-permission template name.")
@click.option("--language", help="WhatsApp permission template language code.")
@click.option(
    "--confirm",
    is_flag=True,
    help="Contact this recipient. Without this, only preview locally.",
)
def outbound_call(
    human_survey_uuid,
    database,
    respondent,
    channel,
    destination,
    agent_id,
    phone_number_id,
    template,
    language,
    confirm,
):
    """Invite one respondent by phone or WhatsApp. No extension is needed."""
    import httpx
    from edsl.surveys import voice_outbound as outbound

    if (database is None) == (human_survey_uuid is None):
        raise click.UsageError("Choose a Humanize UUID or --database.")
    hosted = database is None
    try:
        path, body = outbound.call_request(
            channel, destination, agent_id, phone_number_id, template, language
        )
    except ValueError as exc:
        error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
    if not confirm:
        output(
            {
                "preview": True,
                "channel": channel,
                "hosted": hosted,
                "respondent_linked": bool(respondent),
                "destination_suffix": destination[-4:],
                "permission_template": template,
            }
        )
        return
    base, headers, reference, _ = _prepare_invitation(
        human_survey_uuid, database, respondent, channel, agent_id
    )
    body["conversation_initiation_client_data"] = {
        "dynamic_variables": {outbound.VARIABLE: reference}
    }
    try:
        provider = (
            httpx.post(base + path, headers=headers, json=body, timeout=30)
            .raise_for_status()
            .json()
        )
        if provider["success"] is not True:
            raise ValueError
    except (httpx.HTTPError, KeyError, ValueError, TypeError):
        error(
            "REMOTE_ERROR",
            "ElevenLabs did not confirm the request. Check its call history before retrying.",
            exit_code=EXIT_REMOTE,
        )
    output(
        {
            "accepted": True,
            "channel": channel,
            "conversation_id": provider.get("conversation_id"),
            "may_await_permission": channel == "whatsapp",
        }
    )


def _prepare_invitation(human_survey_uuid, database, respondent, channel, agent_id):
    import httpx
    import re
    from edsl.surveys import voice_outbound as outbound
    from edsl.surveys.elevenlabs_agent import (
        API_BASE,
        HOSTED_BASE,
        MODEL,
        CONVERSATION,
        TURN,
    )

    hosted = database is None
    if not re.fullmatch(r"[A-Za-z0-9_-]+", agent_id):
        raise click.UsageError("Invalid agent ID.")
    key = os.getenv("ELEVENLABS_API_KEY")
    if not key:
        error("AUTH_ERROR", "Set ELEVENLABS_API_KEY.", exit_code=EXIT_AUTH)
    base = "https://api.elevenlabs.io/v1/convai/"
    headers = {"xi-api-key": key}
    try:
        profile = (
            httpx.get(base + "agents/" + agent_id, headers=headers, timeout=15)
            .raise_for_status()
            .json()
        )
        if profile["platform_settings"]["privacy"]["record_voice"] is not False:
            raise ValueError
        config = profile["conversation_config"]
        agent = config["agent"]
        custom = agent["prompt"]["custom_llm"]
        expected = (HOSTED_BASE if hosted else API_BASE) + "/outbound"
        from urllib.parse import urlsplit

        if (
            urlsplit(custom["url"]).scheme != "https"
            or not urlsplit(custom["url"]).hostname
            or urlsplit(custom["url"]).query
            or urlsplit(custom["url"]).fragment
            or urlsplit(custom["url"]).username is not None
            or urlsplit(custom["url"]).path.rstrip("/") != expected
            or agent["prompt"]["llm"] != "custom-llm"
            or custom["model_id"] != MODEL
            or custom["request_headers"][CONVERSATION]["variable_name"]
            != "system__conversation_id"
            or custom["request_headers"][TURN]["variable_name"] != "system__agent_turns"
            or custom["request_headers"][outbound.HEADER]["variable_name"]
            != outbound.VARIABLE
            or agent["first_message"] != outbound.GREETING
        ):
            raise ValueError
    except (httpx.HTTPError, KeyError, ValueError, TypeError, AttributeError):
        error(
            "VALIDATION_ERROR",
            "Could not verify the dedicated outbound agent. Check its ID, configuration and read access. No call was placed.",
            exit_code=EXIT_VALIDATION,
        )
    if hosted:
        from edsl.coop import Coop

        try:
            coop = Coop()
            if custom["url"].rstrip("/") != coop.api_url.rstrip("/") + expected:
                raise ValueError("The agent targets a different Coopr server.")
            reference = coop.human_survey_voice_invitation(
                human_survey_uuid, channel=channel, respondent_uuid=respondent
            )
        except Exception as exc:
            error("HUMANIZE_ERROR", str(exc), exit_code=EXIT_REMOTE)
    else:
        try:
            reference = outbound.reserve_local(database, channel, respondent)
        except (ValueError, sqlite3.Error, OSError) as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
    return base, headers, reference, custom["url"].rstrip("/").removesuffix("/outbound")


@voice.command("web-link")
@click.argument("human_survey_uuid", type=click.UUID, required=False)
@click.option(
    "--database", type=click.Path(exists=True, dir_okay=False, path_type=Path)
)
@click.option("--respondent", type=click.UUID)
@click.option("--agent-id", envvar="EDSL_OUTBOUND_AGENT_ID", required=True)
def web_link(human_survey_uuid, database, respondent, agent_id):
    """Create one private, short-lived link to a hands-free web interview."""
    import httpx
    from urllib.parse import urlencode, urlsplit

    if (database is None) == (human_survey_uuid is None):
        raise click.UsageError("Choose a Humanize UUID or --database.")
    base, headers, reference, origin = _prepare_invitation(
        human_survey_uuid, database, respondent, "browser_voice", agent_id
    )
    try:
        signed = (
            httpx.get(
                base + "conversation/get-signed-url",
                headers=headers,
                params={"agent_id": agent_id, "include_conversation_id": "true"},
                timeout=15,
            )
            .raise_for_status()
            .json()["signed_url"]
        )
        url = urlsplit(signed)
        if url.scheme != "wss" or not (url.hostname or "").endswith(".elevenlabs.io"):
            raise ValueError
    except (httpx.HTTPError, KeyError, ValueError, TypeError):
        error(
            "REMOTE_ERROR",
            "Could not obtain a signed interview session.",
            exit_code=EXIT_REMOTE,
        )
    fragment = urlencode({"session": signed, "invite": reference})
    output(
        {
            "url": origin + "/interview#" + fragment,
            "start_within_minutes": 15,
            "single_use": True,
        }
    )


@voice.command("elevenlabs-config")
@click.option(
    "--outbound",
    is_flag=True,
    help="Create a dedicated agent for phone and WhatsApp invitations.",
)
@click.option(
    "--hosted",
    is_flag=True,
    help="Use Coopr for the interview. Incoming calls use extension entry.",
)
@click.option(
    "--ask-extension", is_flag=True, help="Request a keypad extension instead of start."
)
@click.option(
    "--public-url",
    required=True,
    help="HTTPS origin serving the selected EDSL endpoint.",
)
@click.option(
    "--secret-id",
    required=True,
    help="ElevenLabs workspace secret ID for EDSL_VOICE_TOKEN. Never pass its value.",
)
@click.option("--voice-id", help="Optional ElevenLabs speaking voice.")
@click.option(
    "--output",
    "-o",
    "destination",
    required=True,
    type=click.Path(dir_okay=False, path_type=Path),
)
@click.option(
    "--record-days",
    type=click.Choice(["7", "30", "90"]),
    help="Dedicated hosted outbound agent only. Record with prior permission and a spoken consent check.",
)
def elevenlabs_config(
    public_url,
    secret_id,
    voice_id,
    destination,
    ask_extension,
    hosted,
    outbound,
    record_days,
):
    """Write a Create Agent request locally without contacting ElevenLabs."""
    from edsl.surveys.elevenlabs_agent import agent_config

    try:
        if secret_id in (
            os.getenv("EDSL_VOICE_TOKEN"),
            os.getenv("ELEVENLABS_API_KEY"),
        ):
            raise ValueError("Supply a workspace secret ID, never a key or token.")
        config = agent_config(
            public_url,
            secret_id,
            voice_id,
            ask_extension=ask_extension,
            hosted=hosted,
            outbound=outbound,
            record_days=int(record_days or 0),
        )
        destination.parent.mkdir(parents=True, exist_ok=True)
        with private_output(destination) as temp:
            temp.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
        output(
            {
                "saved": {"path": str(destination), "format": "json"},
                "endpoint": config["conversation_config"]["agent"]["prompt"][
                    "custom_llm"
                ]["url"]
                + "/chat/completions",
            }
        )
    except (ValueError, OSError) as exc:
        error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)


@voice.command("elevenlabs-create")
@click.option(
    "--outbound",
    is_flag=True,
    help="Create a dedicated agent for phone and WhatsApp invitations.",
)
@click.option(
    "--hosted",
    is_flag=True,
    help="Use Coopr for the interview. Incoming calls use extension entry.",
)
@click.option(
    "--ask-extension", is_flag=True, help="Request a keypad extension instead of start."
)
@click.option("--public-url", required=True, help="HTTPS origin serving EDSL.")
@click.option("--voice-id", help="Optional ElevenLabs speaking voice.")
@click.option("--secret-id", help="Existing ElevenLabs secret ID for EDSL_VOICE_TOKEN.")
@click.option(
    "--create-secret",
    is_flag=True,
    help="Store EDSL_VOICE_TOKEN as a new ElevenLabs workspace secret.",
)
@click.option(
    "--record-days",
    type=click.Choice(["7", "30", "90"]),
    help="Dedicated hosted outbound agent only. Record with prior permission and a spoken consent check.",
)
def elevenlabs_create(
    public_url,
    voice_id,
    secret_id,
    create_secret,
    ask_extension,
    hosted,
    outbound,
    record_days,
):
    """Create a private agent using ELEVENLABS_API_KEY. Does not place a call."""
    import httpx
    from uuid import uuid4
    from edsl.surveys.elevenlabs_agent import agent_config, validate_voice_token
    from edsl.surveys.voice_calls import validate_origin

    if record_days and not (hosted and outbound and voice_id):
        raise click.UsageError("Recording requires --hosted --outbound --voice-id.")
    if outbound and ask_extension:
        raise click.UsageError("Omit --ask-extension for outbound calls.")
    if (secret_id is not None) == create_secret:
        raise click.UsageError("Choose either --secret-id or --create-secret.")
    key = os.environ.get("ELEVENLABS_API_KEY")
    token = os.environ.get("EDSL_VOICE_TOKEN", "")
    if not key:
        error("AUTH_ERROR", "Set ELEVENLABS_API_KEY.", exit_code=EXIT_AUTH)

    def create(path, body, field):
        try:
            response = httpx.post(
                "https://api.elevenlabs.io/v1/convai/" + path,
                headers={"xi-api-key": key},
                json=body,
                timeout=30,
            )
            response.raise_for_status()
            identifier = response.json()[field]
            if not isinstance(identifier, str) or not identifier:
                raise ValueError
            return identifier
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            # Provider errors can echo the submitted workspace secret.
            status = getattr(getattr(exc, "response", None), "status_code", None)
            auth = status in (401, 403)
            suggestion = "Check the ElevenLabs workspace before retrying."
            if create_secret and secret_id:
                suggestion += f" Reuse the saved secret with --secret-id {secret_id}."
            error(
                "AUTH_ERROR" if auth else "REMOTE_ERROR",
                f"ElevenLabs did not confirm {path}."
                + (f" HTTP {status}." if status else ""),
                suggestion=suggestion,
                exit_code=EXIT_AUTH if auth else EXIT_REMOTE,
            )

    try:
        validate_origin(public_url)
        if create_secret:
            validate_voice_token(token)
            if token == key:
                raise ValueError("Use a separate EDSL_VOICE_TOKEN.")
            secret_id = create(
                "secrets",
                {"type": "new", "name": f"EDSL Voice {uuid4().hex}", "value": token},
                "secret_id",
            )
        elif secret_id in (key, token):
            raise ValueError("Supply a workspace secret ID, never a key or token.")
        config = agent_config(
            public_url,
            secret_id,
            voice_id,
            ask_extension=ask_extension,
            hosted=hosted,
            outbound=outbound,
            record_days=int(record_days or 0),
        )
        agent_id = create("agents/create", config, "agent_id")
        output({"agent_id": agent_id, "secret_id": secret_id})
    except ValueError as exc:
        error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)


def _calls(
    survey_path, database, max_clarifications=2, extension=None, coopr_validation=False
):
    from .humanize import _load_survey_object
    from edsl.surveys.voice_calls import VoiceCalls
    from edsl.surveys.voice_validation import TranscriptValidator

    return VoiceCalls(
        _load_survey_object(survey_path, local=True),
        database,
        max_clarifications=max_clarifications,
        extension=extension,
        validator=TranscriptValidator() if coopr_validation else None,
    )


@voice.command()
@click.option("--survey", required=True, type=click.Path(exists=True))
@click.option("--database", required=True, type=click.Path(dir_okay=False))
@click.option(
    "--provider",
    type=click.Choice(["twilio", "elevenlabs"]),
    default="elevenlabs",
    show_default=True,
)
@click.option(
    "--public-url",
    help="Twilio only. HTTPS origin forwarding /voice and /voice/* to this server.",
)
@click.option("--port", default=8080, type=click.IntRange(1, 65535))
@click.option(
    "--coopr-validation",
    is_flag=True,
    help="Send unclear replies and the current question to Claude Haiku 4.5 through Coopr. Uses Expected Parrot credits.",
)
@click.option(
    "--extension", help="Require this extension before the first ElevenLabs question."
)
@click.option("--max-clarifications", default=2, type=click.IntRange(0, 5))
@click.option(
    "--elevenlabs-voice-id",
    help="Twilio only. Use ElevenLabs for prompt audio with ELEVENLABS_API_KEY.",
)
def serve(
    survey,
    database,
    provider,
    extension,
    coopr_validation,
    public_url,
    port,
    max_clarifications,
    elevenlabs_voice_id,
):
    """Serve ElevenAgents with EDSL_VOICE_TOKEN or Twilio with TWILIO_AUTH_TOKEN."""
    from aiohttp import web
    from edsl.surveys.voice_calls import voice_app

    try:
        if provider == "elevenlabs":
            from edsl.surveys.elevenlabs_agent import elevenlabs_app

            if public_url or elevenlabs_voice_id:
                raise ValueError(
                    "Set the URL and voice with elevenlabs-create or elevenlabs-config."
                )
            app = elevenlabs_app(
                _calls(
                    survey, database, max_clarifications, extension, coopr_validation
                ),
                os.environ.get("EDSL_VOICE_TOKEN", ""),
            )
        else:
            if extension is not None:
                raise ValueError("Extensions require --provider elevenlabs.")
            if not public_url:
                raise ValueError("Twilio requires --public-url.")
            speech = None
            if elevenlabs_voice_id:
                from edsl.surveys.voice_audio import ElevenLabsSpeech

                speech = ElevenLabsSpeech(
                    elevenlabs_voice_id, os.environ.get("ELEVENLABS_API_KEY")
                )
            app = voice_app(
                _calls(
                    survey,
                    database,
                    max_clarifications,
                    coopr_validation=coopr_validation,
                ),
                public_url,
                os.environ.get("TWILIO_AUTH_TOKEN", ""),
                speech=speech,
            )
        web.run_app(
            app,
            host="127.0.0.1",
            port=port,
            access_log=None,
            print=lambda text: click.echo(text, err=True),
        )
        output({"stopped": True, "database": database})
    except ImportError:
        error(
            "MISSING_DEPENDENCY",
            "Install the voice extra to serve Twilio calls.",
            suggestion="Install edsl[voice] in the environment running ep.",
            exit_code=EXIT_VALIDATION,
        )
    except (ValueError, OSError, sqlite3.Error) as exc:
        error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)


@voice.command()
@click.option("--survey", required=True, type=click.Path(exists=True))
@click.option("--database", required=True, type=click.Path(exists=True, dir_okay=False))
@click.option("--include-partial", is_flag=True)
@click.option(
    "--output", "-o", "destination", required=True, type=click.Path(dir_okay=False)
)
def results(survey, database, include_partial, destination):
    """Export completed calls, including transcripts, as EDSL Results."""
    try:
        calls = _calls(survey, database)
        rows = calls.results(include_partial=include_partial)
        if Path(destination).suffix not in {".ep", ".json"} or Path(
            destination
        ).resolve() in {Path(database).resolve(), Path(survey).resolve()}:
            raise ValueError("Use a separate .ep or .json file for results.")
        output({"count": len(rows), "saved": save_results(rows, destination)})
    except (ValueError, OSError, sqlite3.Error) as exc:
        error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)


@voice.command()
@click.option("--survey", required=True, type=click.Path(exists=True))
@click.option(
    "--responses",
    required=True,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="JSON array of spoken replies in turn order. An empty string is silence.",
)
@click.option("--max-clarifications", default=2, type=click.IntRange(0, 5))
@click.option(
    "--coopr-validation",
    is_flag=True,
    help="Use Expected Parrot credits for Claude Haiku 4.5 on unclear replies.",
)
def rehearse(survey, responses, max_clarifications, coopr_validation):
    """Simulate an ElevenLabs call with an automatic 'start' and scripted answers."""
    from edsl.surveys.elevenlabs_agent import GREETING

    try:
        replies = json.loads(responses.read_text(encoding="utf-8"))
        if not isinstance(replies, list) or not all(
            isinstance(r, str) for r in replies
        ):
            raise ValueError("Supply a JSON array of strings.")
        with TemporaryDirectory() as directory:
            calls = _calls(
                survey,
                Path(directory) / "preview.db",
                max_clarifications,
                coopr_validation=coopr_validation,
            )
            prompts = [GREETING]
            for turn, speech in enumerate(["start", *replies]):
                reply = calls.exchange(
                    "preview", turn, channel="preview", speech=speech, greeted=True
                )
                prompts.append(reply.text)
                if reply.status != "active":
                    break
            row = calls.results(include_partial=True)[0]
            output(
                {
                    "call_status": row.agent.traits["voice_status"],
                    "prompts": prompts,
                    "answers": row.answer,
                    "attempts": row.metadata["voice_attempts"],
                    "unused_replies": len(replies) - turn,
                }
            )
    except (ValueError, OSError, sqlite3.Error) as exc:
        error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
