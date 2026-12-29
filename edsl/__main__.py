"""
EDSL CLI — agent-friendly interface. Default output is JSON on stdout.

Entry point: ep = "edsl.__main__:main" (pyproject.toml)
"""


import click

from edsl.cli_commands import account as account_commands
from edsl.cli_commands import agents as agents_commands
from edsl.cli_commands import auth as auth_commands
from edsl.cli_commands.compare import compare
from edsl.cli_commands.causal import causal
from edsl.cli_commands import costs as costs_commands
from edsl.cli_commands import collections as collections_commands
from edsl.cli_commands import knowledge as knowledge_commands
from edsl.cli_commands import file_trees as file_tree_commands
from edsl.cli_commands import discovery
from edsl.cli_commands import docs as docs_commands
from edsl.cli_commands import edit as edit_commands
from edsl.cli_commands import humanize as humanize_commands
from edsl.cli_commands import inspect as inspect_commands
from edsl.cli_commands import jobs as jobs_commands
from edsl.cli_commands import models as models_commands
from edsl.cli_commands import objects as objects_commands
from edsl.cli_commands import open as open_commands
from edsl.cli_commands import orchestration as orchestration_commands
from edsl.cli_commands import orgs as orgs_commands
from edsl.cli_commands import packages as package_commands
from edsl.cli_commands import playbooks as playbooks_commands
from edsl.cli_commands import profiles as profiles_commands
from edsl.cli_commands import research_agent as research_agent_commands
from edsl.cli_commands import present as present_commands
from edsl.cli_commands import ask as ask_commands
from edsl.cli_commands import report as report_commands
from edsl.cli_commands import results as results_commands
from edsl.cli_commands.results_assignments import check_assignments
from edsl.cli_commands import run as run_commands
from edsl.cli_commands import run_manifest as run_manifest_commands
from edsl.cli_commands import schema as schema_commands
from edsl.cli_commands import scenarios as scenarios_commands
from edsl.cli_commands import state as state_commands
from edsl.cli_commands import surveys as surveys_commands
from edsl.cli_commands import study as study_commands
from edsl.skills.cli import guide as guide_command, skills as skills_commands
from edsl.cli_commands import validate as validate_commands
from edsl.skills.cli import guide as guide_command, skills as skills_commands
from edsl.cli_commands.workflow_gates import cli as workflow_commands
from edsl.cli_shared import (
    EXIT_AUTH,
    EXIT_ERROR,
    EXIT_NOT_FOUND,
    EXIT_REMOTE,
    EXIT_USAGE,
    EXIT_VALIDATION,
    error as _error,
    output as _output,
)


# ---------------------------------------------------------------------------
# Click app hierarchy
# ---------------------------------------------------------------------------

@click.group(invoke_without_command=True)
@click.pass_context
def app(ctx):
    """EDSL CLI — run LLM surveys. Default output is JSON."""
    if ctx.invoked_subcommand is None:
        _output({
            "commands": [
                "run",
                "models",
                "docs",
                "check",
                "inspect",
                "info",
                "validate",
                "objects",
                "open",
                "edit",
                "unpack",
                "unzip",
                "clone",
                "search",
                "search-sources",
                "push",
                "pull",
                "log",
                "metadata",
                "update-metadata",
                "share",
                "unshare",
                "shared",
                "transfer",
                "delete",
                "balance",
                "credits",
                "profile",
                "profiles",
                "settings",
                "humanize",
                "research-agent",
                "schema",
                "state",
                "causal",
                "orchestration",
                "agents",
                "personas",
                "scenarios",
                "auth",
                "orgs",
                "results",
                "jobs",
                "surveys",
                "collections",
                "knowledge",
                "file-trees",
                "costs",
                "workflow",
                "present",
                "ask",
                "user-input",
                "report",
                "study",
                "guide",
                "skills",
                "playbooks",
            ],
            "help": "Use 'ep <command> --help' for details on each command.",
            "pipe_contract": {
                "durable_objects": "Use .ep paths for durable git-backed object packages.",
                "pipeable_objects": "Use '-' for raw obj.to_dict() JSON on stdin/stdout.",
                "envelopes": "Normal command output is a status envelope; --output - emits raw object JSON for piping.",
            },
        })


@app.group(invoke_without_command=True)
@click.pass_context
def objects(ctx):
    """Manage Expected Parrot objects."""
    if ctx.invoked_subcommand is None:
        _output({
            "commands": [
                "search",
                "clone",
                "push",
                "pull",
                "log",
                "metadata",
                "update-metadata",
                "share",
                "shared",
                "unshare",
                "transfer",
                "delete",
            ],
            "help": "Use 'ep objects <command> --help' for details.",
        })


@app.group(invoke_without_command=True)
@click.pass_context
def collections(ctx):
    """Create and manage local metadata-only Collection packages."""
    if ctx.invoked_subcommand is None:
        _output({
            "commands": ["create", "from-search", "add", "remove", "show", "metadata"],
            "help": "Use 'ep collections <command> --help' for details.",
        })


@app.group(invoke_without_command=True)
@click.pass_context
def schema(ctx):
    """Introspect object schemas for construction.

    \b
    Examples:
      ep schema list
      ep schema show --class Survey
      ep schema show --class AgentList
      ep schema show --question_type multiple_choice
      ep schema error
    """
    if ctx.invoked_subcommand is None:
        _output({
            "commands": ["list", "show", "error"],
            "help": "Use 'ep schema <command> --help' for details.",
        })


@app.group(invoke_without_command=True)
@click.pass_context
def auth(ctx):
    """Authentication management."""
    if ctx.invoked_subcommand is None:
        _output({
            "commands": ["login", "status", "setup-git", "balance"],
            "help": "Use 'ep auth <command> --help' for details.",
        })


@app.group(invoke_without_command=True)
@click.pass_context
def orgs(ctx):
    """Create an org and manage its members.

    Needs org management to be turned on for your account. A user belongs to
    one org at most. Without --org, commands use the one org you administer.

    \b
    Examples:
      ep orgs create --name Research --company "Acme Inc"
      ep orgs show
      ep orgs add-members --email ana@acme.com --email ben@acme.com
      ep orgs set-role --email ana@acme.com --role admin
      ep orgs remove-member --email ben@acme.com
      ep orgs transfer --email ana@acme.com
    """
    if ctx.invoked_subcommand is None:
        _output({
            "commands": ctx.command.list_commands(ctx),
            "help": "Use 'ep orgs <command> --help' for details.",
        })


@app.group(invoke_without_command=True)
@click.pass_context
def profiles(ctx):
    """Manage local Expected Parrot environment profiles."""
    if ctx.invoked_subcommand is None:
        _output({
            "commands": ["list", "current", "show", "create", "update", "set", "check"],
            "help": "Use 'ep profiles <command> --help' for details.",
        })


@app.group(invoke_without_command=True)
@click.pass_context
def results(ctx):
    """Query, export, or join rosters with results sql.

    To compare saved responses with an AgentList or ScenarioList, pass each
    lookup to ep results sql as --table NAME FILE. Use --describe to list
    their fields before running a saved query.

    For a CSV with group totals, use results export or results sql with
    --count-by HEADER. Use SQL aliases and COALESCE for custom headings and
    missing-value labels. The receipt counts the rows written to the file.

    For model agreement or a model switch, results sql --pair answer.FIELD matches answers
    by participant, scenario and iteration. It reports excluded pairs and can
    export disagreements to CSV. Run ep results sql --help for the syntax.

    \b
    Examples:
      ep results check-assignments results.ep --against study.ep --by agent.name --by scenario.site --by model.model -n 2
      ep inspect source-results.json --save results.ep
      ep results summary results.ep
      ep results sample results.ep --group-by scenario.site --rows 3 --seed 41 -o review.ep
      ep results score responses.ep --key key.json -o scored.ep
      ep results classification predictions.ep --reference scenario.truth --prediction answer.label
      ep results agreement ratings.ep --rating answer.label --rater model.model --on scenario.item_id
      ep results rake responses.ep --targets targets.csv --id-field agent.name --cap 4 -o weighted.ep
      ep results weights weighted.ep --weight metadata.bounded_weight --column answer.age
      ep results rate results.ep --column answer.approved --value Yes --group-by scenario.region --output rates.csv
      ep results rate results.ep --column answer.activities --value Walking --value Cycling --group-by agent.age_band --weight agent.survey_weight --output choices.csv
      ep results rate results.ep --column answer.services --all-options --group-by agent.branch --output services.csv
      ep results rate results.ep --column answer.booking --all-options --denominator filtered --filter "iteration.iteration == 0 and answer.eligible == 'Yes'" --group-by scenario.invitation --output booking.csv
      ep results rate results.ep --column answer.repairs --all-options --among-offered --output demand.csv
      ep results columns --file results.ep
      ep results select --file results.ep --column answer.q0 --column agent.age --limit 10
      ep results select --file results.ep --filter "agent.age > 30" --csv
      ep results export results.ep --column answer.q0 --output answers.csv
      ep results export results.ep --field scenario.code id --field answer.q0 reply -o partner.ndjson
      ep results export results.ep --column answer.q0 --header answer.q0 Rating --output answers.xlsx
      ep results sql results.ep --query "SELECT COUNT(*) AS responses FROM self"
      ep results sql results.ep --query-file report.sql -o report.csv --preview-rows 5
      ep results sql results.ep --pair answer.choice --on agent.id --on scenario.offer --on iteration.iteration
      ep results sql before.ep --as baseline --table followup after.ep --table roster roster.csv --query-file panel.sql -o changes.csv
      ep results event-summary responses.ep --events events.jsonl --question route_choice --event map_open -o opens.csv
      ep results sql responses.ep --table events events.jsonl --query-file analysis.sql -o report.csv
      ep results cost results.ep
      ep results interview-turns interviews.ep --question debrief --id agent.name -o quotes.csv
      ep results review results.ep --column answer.rating --group-by agent.district --group-by scenario.wave
    """
    if ctx.invoked_subcommand is None:
        _output({
            "commands": ctx.command.list_commands(ctx),
            "help": "Use 'ep results <command> --help' for details.",
        })


@app.group(invoke_without_command=True)
@click.pass_context
def jobs(ctx):
    """Build and audit local interview schedules or manage remote jobs.

    \b
    Examples:
      ep jobs build --survey survey.ep --agents agents.ep --scenarios scenarios.ep --models models.ep --output jobs.ep
      ep jobs compare-assignments approved.ep revised.ep --by agent.name --by scenario.ticket
      ep jobs set-treatment-assignment jobs.ep --policy treatment-policy.json
      ep run --jobs jobs.ep --background
      ep jobs list --status completed --page_size 20
      ep jobs status <job_uuid>
      ep jobs results <job_uuid> --output results.ep
      ep jobs errors <job_uuid>
      ep jobs errors <job_uuid> --format json
    """
    if ctx.invoked_subcommand is None:
        _output({
            "commands": ctx.command.list_commands(ctx),
            "help": "Use 'ep jobs <command> --help' for details.",
        })


@app.group(invoke_without_command=True)
@click.pass_context
def agents(ctx):
    """Import or check respondent panels (AgentList or PersonaList) and their invitation contacts.

    \b
    Examples:
      ep compare approved-panel.ep proposed-panel.ep
      ep agents check-quotas panel.ep --quotas recruitment.csv --by district --by shift
      ep agents sample-quotas roster.ep --quotas recruitment.csv --seed pilot -o pilot.ep
      ep agents create --from-csv people.csv --output agents.ep
      ep personas create --from-csv people.csv --output panel.ep
      ep agents create --from-csv people.csv --name-field name --instructions instructions.txt --output agents.ep
      ep agents create --from-xlsx people.xlsx --sheet Sheet1 --name-field respondent_id --output agents.ep
      ep agents create --from-csv people.csv --codebook '{"age":"Age in years"}' --output agents.json
      ep agents check-contacts jobs.ep --delivery-map delivery.json --unique-email
      ep inspect agents.ep
      ep run --survey survey.ep --agent_list agents.ep --model gpt-4o

    \b
    Use 'ep agents create --help' for all creation options.
    """
    if ctx.invoked_subcommand is None:
        _output({
            "commands": ctx.command.list_commands(ctx),
            "help": f"Use 'ep {ctx.info_name} <command> --help' for details.",
        })


@app.group(invoke_without_command=True)
@click.pass_context
def scenarios(ctx):
    """Create, preview and export scenario rows (JSON or JSON Lines).

    \b
    Examples:
      ep scenarios create --from-csv topics.csv --output scenarios.ep
      ep scenarios create --from-jsonl events.jsonl --filter "not is_preview" --output participants.ep
      ep scenarios create --from-xlsx topics.xlsx --sheet Sheet1 --output scenarios.ep
      ep scenarios create --from-image image1.png --from-image image2.png --output image_scenarios.ep
      ep scenarios export scenarios.ep --output rows.ndjson

      ep scenarios cross sites.ep messages.ep time_slots.ep -o design.ep
      ep scenarios join visits.ep rates.ep --on site --id-field visit_id --check-only
      ep scenarios join visits.ep rates.ep --on site --output priced.ep
      ep inspect scenarios.ep
      ep run --survey survey.ep --scenario_list scenarios.ep --model gpt-4o
    """
    if ctx.invoked_subcommand is None:
        _output({
            "commands": sorted(ctx.command.commands),
            "help": "Use 'ep scenarios <command> --help' for details.",
        })


@app.group(invoke_without_command=True)
@click.pass_context
def surveys(ctx):
    """Create, edit and inspect Survey objects.

    Edit an existing question with ep surveys update-question. For an AI interview,
    --interview-guide-file reads the moderator's text and --max-turns sets its
    length. Use --output to save a separate revision. Reopen the saved settings
    with ep surveys questions.

    For web survey styling and respondent settings, use ep humanize schema create.
    Use --base-schema approved.json --append-css designer.css to extend a theme.

    In a simulated survey, quote a previous answer exactly with
    {{ prior.answer | verbatim }}. An ordinary pipe allows nested Jinja expansion.

    For Qualtrics QSF migration, use the block order and ChoiceOrder. Map an
    ENDOFSURVEY skip to add-stop-rule on the question whose answer ends the
    interview. Check both paths on the saved survey with surveys check-paths.

    \b
    Examples:
      ep surveys create --question-type free_text --question-name q0 --question-text "What do you think?" --output survey.ep
      ep surveys add-question survey.ep --question-type multiple_choice --question-name q1 --question-text "Pick one." --option A --option B
      ep surveys add-instruction survey.ep --name cue --text cue.txt --for-question rating --output revised.ep
      ep surveys questions survey.ep
      ep surveys find-revisions survey.ep --question '{"question_text":"Why?"}'
      ep surveys diff survey.ep
      ep surveys diff old.ep release.ep --instruction-csv changes.csv
      ep surveys export-wording survey.ep --output wording.csv --source-heading English --translation-heading Spanish
      ep surveys add-stop-rule survey.ep --question consent --expression "{{ consent.answer }} == 'No'"
      ep surveys check-paths survey.ep --routes '{"accept":{"consent":"Yes"},"decline":{"consent":"No"}}'
      ep inspect survey.ep
    """
    if ctx.invoked_subcommand is None:
        _output({
            "commands": ctx.command.list_commands(ctx),
            "help": "Use 'ep surveys <command> --help' for details. For a QSF end-of-survey branch, "
                    "use add-stop-rule and replay both answers with check-paths.",
        })


@app.group(invoke_without_command=True)
@click.pass_context
def knowledge(ctx):
    """Evidence-backed, versioned records of facts about entities.

    \b
    Examples:
      ep knowledge init acme --name "Acme research"
      ep knowledge kind Company --path acme
      ep knowledge entity Company Acme --path acme
      ep knowledge question employees --for Company --type Int --path acme
      ep knowledge record --subject Acme --question employees --value 12 --valid-from 2026-06-01 \\
        --source-title "Acme profile" --source-type web --url https://example.com/acme \\
        --retrieved-at 2026-06-02 --excerpt "Acme has 12 employees." --path acme
      ep knowledge records --kind Company --path acme
      ep knowledge pack acme.ep -m "First pass" --path acme
    """
    if ctx.invoked_subcommand is None:
        _output({
            "commands": ctx.command.list_commands(ctx),
            "help": "Use 'ep knowledge <command> --help' for details.",
        })


@app.group(invoke_without_command=True)
@click.pass_context
def costs(ctx):
    """Track estimated and actual job costs.

    \b
    Examples:
      ep costs log --output costs.jsonl --estimated 1.25 --model gpt-4o --agents 10 --questions 5
      ep costs log --output costs.jsonl --actual-from results.ep --note "pilot run"
      ep results cost results.ep
    """
    if ctx.invoked_subcommand is None:
        _output({
            "commands": ["log"],
            "help": "Use 'ep costs <command> --help' for details.",
        })


@app.group(invoke_without_command=True)
@click.pass_context
def workflow(ctx):
    """Track task approvals and audit signed-off files."""
    if ctx.invoked_subcommand is None:
        _output({
            "commands": ["setup", "init", "status", "audit-files", "verify", "freeze", "repair", "gate"],
            "help": "Use 'ep workflow <command> --help' for details.",
        })


@app.group(invoke_without_command=True)
@click.pass_context
def report(ctx):
    """Validate generated study reports."""
    if ctx.invoked_subcommand is None:
        _output({"commands": ["check"], "help": "Use 'ep report check --help' for details."})


@workflow.group(invoke_without_command=True)
@click.pass_context
def gate(ctx):
    """Define, attest, verify, and clear ordered gates."""
    if ctx.invoked_subcommand is None:
        _output({
            "commands": ["set", "attest", "verify", "clear"],
            "help": "Use 'ep workflow gate <command> --help' for details.",
        })


@app.group(invoke_without_command=True, short_help="Field human surveys. Trace local pages with surveys check-paths.")
@click.pass_context
def humanize(ctx):
    """Field human surveys and check invitation rosters.

    Preview local respondent page sequences with ep surveys check-paths. Supply
    the Humanize schema for page grouping and a named answer set for each route.

    \b
    Examples:
      ep humanize schema create --survey survey.ep --base-schema approved.json --append-css designer.css -o pilot.json
      ep humanize create --survey survey.ep --name "Customer feedback"
      ep humanize check-contacts jobs.ep --delivery-map delivery.json --unique-email
      ep humanize list
      ep humanize status <humanize_uuid>
      ep humanize paper create <humanize_uuid> -o handout.pdf
      ep humanize conversation create <humanize_uuid>
      ep humanize responses <humanize_uuid> --output results.ep
      ep surveys check-paths survey.ep --schema web.json --routes routes.json --page-csv screens.csv
      ep humanize preview --survey survey.ep
    """
    if ctx.invoked_subcommand is None:
        _output({
            "commands": [
                "list", "create", "status", "pause", "resume", "responses", "qr",
                "preview", "check-contacts", "paper", "conversation",
                "respondents", "links", "expire-links", "reopen-links", "events", "interactions", "assistant",
                "background", "schedules", "deliveries", "callbacks",
                "agent-list", "persona-list", "agent-access", "schema", "css", "custom-js-access",
                "email-access",
                "assets", "prolific",
            ],
            "help": "Use 'ep humanize <command> --help' for details. To trace local respondent screens, "
                    "use ep surveys check-paths SURVEY --schema SCHEMA --routes ROUTES --page-csv screens.csv.",
        })


@app.group("research-agent", invoke_without_command=True)
@click.pass_context
def research_agent(ctx):
    """Inspect, download, and capture Research Agent sessions."""
    if ctx.invoked_subcommand is None:
        _output({
            "commands": ["sessions", "session", "files", "download", "pull", "capture"],
            "help": "Use 'ep research-agent <command> --help' for details.",
        })




app.add_command(compare)
app.add_command(causal)
account_commands.register(app)
agents_commands.register(agents)
app.add_command(agents, "personas")
auth_commands.register(app, auth)
costs_commands.register(costs)
docs_commands.register(app)
humanize_commands.register(humanize)
research_agent_commands.register(research_agent)
inspect_commands.register(app)
jobs_commands.register(jobs)
models_commands.register(app)
objects_commands.register(app)
orgs_commands.register(orgs)
for command_name in [
    "search",
    "clone",
    "push",
    "pull",
    "log",
    "metadata",
    "update-metadata",
    "share",
    "shared",
    "unshare",
    "transfer",
    "delete",
]:
    objects.add_command(app.commands[command_name], command_name)
discovery.register(app, objects.commands["search"])
open_commands.register(app)
edit_commands.register(app)
package_commands.register(app)
profiles_commands.register(app, profiles)
present_commands.register(app)
ask_commands.register(app)
report_commands.register(report)
results_commands.register(results)
results.add_command(check_assignments)
state_commands.register(app, results)
orchestration_commands.register(app)
run_commands.register(app)
run_manifest_commands.register(app)
schema_commands.register(schema)
scenarios_commands.register(scenarios)
collections_commands.register(collections)
knowledge_commands.register(knowledge)
file_tree_commands.register(app)
surveys_commands.register(surveys)
study_commands.register(app)
playbooks_commands.register(app)
app.add_command(skills_commands)
app.add_command(guide_command)
validate_commands.register(app)
workflow_commands.register(workflow, gate)




# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    try:
        app(standalone_mode=False)
    except click.exceptions.MissingParameter as e:
        ctx = e.ctx
        command = "ep"
        if ctx is not None:
            command += ctx.command_path.removeprefix(ctx.find_root().command_path)
        hint = f"Run '{command} --help' for usage."
        if isinstance(e.param, click.Option):
            message = f"Missing required option: {e.param.opts[0]}"
            if e.param.help:
                hint = f"{e.param.help} {hint}"
        else:
            message = e.format_message()
        _error("USAGE_ERROR", message, suggestion=hint, exit_code=EXIT_USAGE)
    except click.exceptions.BadParameter as e:
        _error("USAGE_ERROR", str(e), exit_code=EXIT_USAGE)
    except click.exceptions.UsageError as e:
        hint = ""
        if isinstance(e.ctx.command if e.ctx else None, click.Group) and str(e).startswith("No such command "):
            group = "ep" + e.ctx.command_path.removeprefix(e.ctx.find_root().command_path)
            hint = f"Run '{group} --help' for available commands and 'ep info' to identify this installation."
        _error("USAGE_ERROR", str(e), suggestion=hint, exit_code=EXIT_USAGE)
    except click.exceptions.ClickException as e:
        _error("USAGE_ERROR", e.format_message(), exit_code=EXIT_USAGE)


if __name__ == "__main__":
    main()
