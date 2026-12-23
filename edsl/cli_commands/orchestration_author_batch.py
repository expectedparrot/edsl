"""Run ordinary local construction commands sequentially with durable receipts."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
from time import perf_counter

import click

from edsl.cli_shared import output, error, EXIT_USAGE, EXIT_VALIDATION


def read_commands(path, bindings=None):
    from .construction_plan import expand

    nodes = []
    for line_number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(), 1
    ):
        if not line.strip():
            continue
        try:
            node = json.loads(line)
            json.dumps(node, allow_nan=False)
            nodes.append(node)
        except ValueError as exc:
            raise ValueError(f"Line {line_number}: invalid or non-finite JSON") from exc
    if not nodes:
        raise ValueError("The command file is empty")
    commands = []
    for argv, source in expand(nodes, bindings):
        allowed = (
            (
                len(argv) >= 2
                and argv[0] == "state"
                and argv[1]
                in {
                    "init",
                    "constant",
                    "field",
                    "command",
                    "effect",
                    "view",
                    "complete",
                    "validate",
                    "inspect",
                    "simulate",
                    "syntax",
                    "evaluate",
                }
            )
            or (
                len(argv) >= 2
                and argv[0] == "surveys"
                and argv[1]
                in {
                    "create",
                    "add-question",
                    "update-question",
                    "rename-question",
                    "add-skip-rule",
                    "add-stop-rule",
                    "set-memory",
                    "add-instruction",
                }
            )
            or (
                len(argv) >= 3
                and argv[:2] == ["orchestration", "author"]
                and argv[2] != "batch"
            )
            or (
                len(argv) >= 3
                and argv[:3] == ["orchestration", "players", "set"]
            )
            or (
                len(argv) >= 2
                and argv[0] == "orchestration"
                and argv[1] in {"validate", "explain", "context", "add-readiness"}
            )
        )
        if not allowed or "--help" in argv:
            raise ValueError(
                f"{source}: use a local state, survey or experiment construction command; nested batches and help are not supported"
            )
        commands.append(argv)
    if not commands:
        raise ValueError("The command file is empty")
    return commands


def invoke(root, argv):
    stdout, stderr = io.StringIO(), io.StringIO()
    code = 0
    with redirect_stdout(stdout), redirect_stderr(stderr):
        try:
            result = root.main(args=argv, prog_name="ep", standalone_mode=False)
            if type(result) is int:
                code = result
        except click.ClickException as exc:
            code = exc.exit_code
            print(
                json.dumps(
                    {
                        "status": "error",
                        "error": {
                            "code": "USAGE_ERROR",
                            "message": exc.format_message(),
                        },
                    }
                )
            )
        except (SystemExit, click.exceptions.Exit) as exc:
            code = getattr(exc, "exit_code", getattr(exc, "code", 1)) or 0
        except Exception as exc:
            code = 1
            print(
                json.dumps(
                    {
                        "status": "error",
                        "error": {"code": "COMMAND_ERROR", "message": str(exc)},
                    }
                )
            )
    raw = stdout.getvalue()
    try:
        envelope = json.loads(raw)
        valid = isinstance(envelope, dict) and envelope.get("status") in {"ok", "error"}
    except ValueError:
        valid = False
    if not valid:
        return (
            EXIT_VALIDATION,
            raw,
            stderr.getvalue(),
            "Command did not return a JSON status envelope; use file outputs, not raw stdout.",
        )
    if code or envelope["status"] == "error":
        return (
            code or EXIT_VALIDATION,
            raw,
            stderr.getvalue(),
            envelope.get("error", {}).get("message", "Command failed"),
        )
    return 0, raw, stderr.getvalue(), None


def register_batch_command(author):
    @author.command("batch")
    @click.option(
        "--commands",
        required=True,
        type=click.Path(exists=True, dir_okay=False, path_type=Path),
        help="JSON Lines: ep argument arrays or bounded repeat/conditional construction blocks.",
    )
    @click.option(
        "--receipts",
        type=click.Path(path_type=Path),
        help="New directory for numbered stdout, stderr, argv and exit receipts.",
    )
    @click.option(
        "--check-only",
        is_flag=True,
        help="Check command-list shape and supported prefixes without executing or writing files.",
    )
    @click.option(
        "--define",
        "bindings",
        multiple=True,
        help="NAME=JSON construction binding; repeat for more names.",
    )
    @click.option(
        "--expand-only",
        type=click.Path(path_type=Path),
        help="Write expanded argument arrays to a new JSONL file without executing commands.",
    )
    @click.pass_context
    def batch(ctx, commands, receipts, check_only, bindings, expand_only):
        """Execute local construction in one process; stop at the first failure.

        Paths resolve from the current working directory. Commands retain their
        normal validation and saves. Earlier successful edits remain on failure;
        this is not a transaction or a resume mechanism. Use a fresh build path.
        """
        try:
            from .construction_plan import definitions

            if expand_only is not None and (receipts is not None or check_only):
                raise ValueError("Use --expand-only without --receipts or --check-only")
            argv_list = read_commands(commands, definitions(bindings))
            if expand_only is not None:
                with expand_only.open("x", encoding="utf-8") as stream:
                    stream.write("".join(json.dumps(argv) + "\n" for argv in argv_list))
                output(
                    {
                        "command_count": len(argv_list),
                        "executed": False,
                        "expanded_commands": str(expand_only),
                    }
                )
                return
            if check_only:
                output({"command_count": len(argv_list), "executed": False})
                return
            if receipts is None:
                raise ValueError("Supply --receipts for execution")
            receipts.mkdir(parents=True, exist_ok=False, mode=0o700)
        except (ValueError, OSError) as exc:
            error("USAGE_ERROR", str(exc), exit_code=EXIT_USAGE)
        root = ctx.find_root().command
        started = perf_counter()
        warnings = []
        for index, argv in enumerate(argv_list, 1):
            base = receipts / f"{index:04d}"
            base.with_suffix(".command.json").write_text(
                json.dumps(["ep", *argv]) + "\n"
            )
            command_started = perf_counter()
            code, stdout, stderr, failure = invoke(root, argv)
            base.with_suffix(".json").write_text(stdout)
            base.with_suffix(".stderr").write_text(stderr)
            base.with_suffix(".exit.json").write_text(
                json.dumps(
                    {
                        "exit_code": code,
                        "elapsed_seconds": perf_counter() - command_started,
                    }
                )
                + "\n"
            )
            if failure:
                error(
                    "BATCH_COMMAND_FAILED",
                    f"Command {index}: {failure}",
                    suggestion="Inspect the numbered receipts. Earlier commands remain saved; correct the recipe and use a fresh build path.",
                    exit_code=code,
                    details=[
                        {
                            "completed": index - 1,
                            "failed_index": index,
                            "receipts": str(receipts),
                        }
                    ],
                )
            warnings.extend(
                {"command": index, "warning": warning}
                for warning in json.loads(stdout).get("warnings", [])
            )
        output(
            {
                "command_count": len(argv_list),
                "completed": len(argv_list),
                "receipts": str(receipts),
                "elapsed_seconds": perf_counter() - started,
            },
            warnings=warnings,
        )
