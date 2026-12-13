"""Local browser delivery for portable workflow experiments."""

import json
from contextlib import redirect_stdout
from pathlib import Path
import sys

import click

from edsl.cli_shared import EXIT_USAGE, EXIT_VALIDATION, error, output


def register_live_commands(group):
    @group.command("matrix-presentation")
    @click.option("--file", "file_path", required=True, type=click.Path(exists=True))
    @click.option(
        "--output", "output_path", required=True, type=click.Path(path_type=Path)
    )
    def payoff_matrix_presentation(file_path, output_path):
        """Display declared two-player payoff matrices as public browser tables."""
        from .orchestration import _load_experiment
        from edsl.workflows.matrix_presentation import matrix_presentation

        if output_path.exists():
            error(
                "USAGE_ERROR", "Choose a new presentation file.", exit_code=EXIT_USAGE
            )
        try:
            config = matrix_presentation(_load_experiment(file_path))
            output_path.write_text(json.dumps(config, indent=2) + "\n")
        except Exception as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
        output({"path": str(output_path), "renderer": config["renderer"]})

    @group.command("market-presentation")
    @click.option("--file", "file_path", required=True, type=click.Path(exists=True))
    @click.option(
        "--output", "output_path", required=True, type=click.Path(path_type=Path)
    )
    def presentation(file_path, output_path):
        """Save the continuous asset market's data-only browser presentation."""
        from .orchestration import _load_experiment
        from edsl.workflows.market_presentation import market_presentation

        if output_path.exists():
            error(
                "USAGE_ERROR", "Choose a new presentation file.", exit_code=EXIT_USAGE
            )
        try:
            config = market_presentation(_load_experiment(file_path))
            output_path.write_text(json.dumps(config, indent=2) + "\n")
        except Exception as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
        output({"path": str(output_path), "renderer": config["renderer"]})

    @group.command("tutorial")
    @click.argument("name", default="asset-market")
    @click.option(
        "--output", "output_path", required=True, type=click.Path(path_type=Path)
    )
    @click.option(
        "--return-url",
        default=None,
        help="Optional link offered after practice; never opens automatically.",
    )
    def tutorial(name, output_path, return_url):
        """Save a data-only interactive tutorial for the standard live host."""
        from edsl.workflows.practice import load_tutorial

        if output_path.exists():
            error("USAGE_ERROR", "Choose a new tutorial file.", exit_code=EXIT_USAGE)
        try:
            experiment = load_tutorial(name, return_url=return_url)
            experiment.save(output_path)
        except Exception as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
        output(
            {
                "path": str(output_path),
                "tutorial": name,
                "lessons": len(experiment.metadata["guided_practice"]["lessons"]),
                "model_calls": 0,
            }
        )

    @group.command("demo")
    @click.option(
        "--output", "output_path", required=True, type=click.Path(path_type=Path)
    )
    @click.option("--players", default=4, type=click.IntRange(2, 50), show_default=True)
    @click.option("--rounds", default=2, type=click.IntRange(1, 100), show_default=True)
    @click.option("--groups", default=1, type=click.IntRange(1, 50), show_default=True)
    @click.option(
        "--ai-players",
        default=0,
        type=click.IntRange(0, 50),
        show_default=True,
        help="AI players per group; remaining players use browser links.",
    )
    @click.option("--model", help="Explicit model for AI players.")
    @click.option("--service", help="Inference service for AI players.")
    @click.option(
        "--model-parameters", default="{}", help="Model parameters as a JSON object."
    )
    @click.option(
        "--history",
        type=click.Choice(["none", "previous-round", "all-rounds"]),
        default="previous-round",
        show_default=True,
        help="Own completed feedback to include in later decisions.",
    )
    def demo(
        output_path,
        players,
        rounds,
        groups,
        ai_players,
        model,
        service,
        model_parameters,
        history,
    ):
        """Save a portable public-goods experiment for browser participants."""
        from edsl.workflows.live_example import public_goods_experiment

        if output_path.exists():
            error("USAGE_ERROR", "Choose a new experiment file.", exit_code=EXIT_USAGE)
        try:
            parameters = json.loads(model_parameters)
            if not isinstance(parameters, dict):
                raise ValueError("Model parameters must be a JSON object")
            experiment = public_goods_experiment(
                players=players,
                rounds=rounds,
                groups=groups,
                ai_players=ai_players,
                model=model,
                service=service,
                model_parameters=parameters,
                history=history,
            )
            experiment.save(output_path)
        except Exception as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
        output(
            {
                "path": str(output_path),
                "players_per_group": players,
                "groups": groups,
                "rounds": rounds,
                "human_players_per_group": players - ai_players,
                "ai_players_per_group": ai_players,
                "history": history,
            }
        )

    @group.command("set-history")
    @click.option(
        "--file",
        "file_path",
        required=True,
        type=click.Path(exists=True, dir_okay=False),
    )
    @click.option(
        "--step", required=True, help="Step receiving selected participant history."
    )
    @click.option(
        "--source-step", help="Ancestor step to recall for the same participant."
    )
    @click.option(
        "--question",
        multiple=True,
        help="Source question to recall; repeat for more questions.",
    )
    @click.option(
        "--clear", is_flag=True, help="Remove all history from the target step."
    )
    @click.option(
        "--output", "output_path", required=True, type=click.Path(path_type=Path)
    )
    def set_history(file_path, step, source_step, question, clear, output_path):
        """Add/replace one own-history selection in a new portable experiment file."""
        from .orchestration import _load_experiment
        from edsl.workflows import ParticipantHistory, WorkflowExperiment

        if output_path.exists():
            error("USAGE_ERROR", "Choose a new experiment file.", exit_code=EXIT_USAGE)
        if (clear and (source_step or question)) or (
            not clear and (not source_step or not question)
        ):
            error(
                "USAGE_ERROR",
                "Use --source-step with --question, or --clear alone.",
                exit_code=EXIT_USAGE,
            )
        experiment = _load_experiment(file_path)
        try:
            data = experiment.to_dict()
            target = next(
                (s for s in data["workflow"]["steps"] if s["name"] == step), None
            )
            if target is None:
                raise ValueError(f"Unknown step: {step}")
            selections = (
                []
                if clear
                else [
                    h
                    for h in target.get("participant_history", [])
                    if h["source_step"] != source_step
                ]
            )
            if not clear:
                selections.append(ParticipantHistory(source_step, question).to_dict())
            target["participant_history"] = selections
            if any(s.get("participant_history") for s in data["workflow"]["steps"]):
                data["workflow"]["version"] = max(4, data["workflow"]["version"])
            updated = WorkflowExperiment.from_dict(data)
            updated.save(output_path)
        except Exception as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
        output(
            {"path": str(output_path), "step": step, "participant_history": selections}
        )

    @group.command("serve")
    @click.option(
        "--file",
        "file_path",
        required=True,
        type=click.Path(exists=True, dir_okay=False),
    )
    @click.option(
        "--output", "output_dir", required=True, type=click.Path(file_okay=False)
    )
    @click.option(
        "--port", default=8765, type=click.IntRange(1, 65535), show_default=True
    )
    @click.option("--instance-id", default="experiment", show_default=True)
    @click.option(
        "--resume",
        is_flag=True,
        help="Recover the same saved live run and preserve participant links.",
    )
    @click.option(
        "--retry-failed",
        is_flag=True,
        help="With --resume, retry failed LLM items without accepted answers (three attempts maximum).",
    )
    @click.option(
        "--presentation",
        type=click.Path(exists=True, dir_okay=False),
        help="Optional JSON presentation sidecar; does not change experiment rules.",
    )
    @click.option(
        "--debug",
        is_flag=True,
        help="Capture LLM calls and enable a private experimenter debug panel.",
    )
    def serve(
        file_path,
        output_dir,
        port,
        instance_id,
        resume,
        retry_failed,
        presentation,
        debug,
    ):
        """Serve a local live experiment. Configured LLM executors may call providers.

        Prints one JSON startup receipt; server diagnostics go to stderr.
        Private participant links are also saved in OUTPUT/participant-links.json.
        Keep this process running. Use --resume after stopping it.
        """
        from .orchestration import _load_experiment
        from edsl.workflows.live import LiveWorkflow, create_live_app

        try:
            import uvicorn
        except ImportError:
            error(
                "USAGE_ERROR",
                "Install edsl[services] to serve live workflows.",
                exit_code=EXIT_USAGE,
            )
        experiment = _load_experiment(file_path)
        runtime = None
        sock = None
        try:
            runtime = LiveWorkflow(
                experiment,
                output_dir,
                resume=resume,
                retry_failed=retry_failed,
                instance_id=instance_id,
                presentation=(
                    json.loads(Path(presentation).read_text()) if presentation else None
                ),
                debug=debug,
            )
            app = create_live_app(runtime)
            # Bind before reporting success or starting model executors.
            import socket

            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", port))
            base_url = f"http://127.0.0.1:{port}"
            links = {
                name: f"{base_url}/join/{token}"
                for name, token in runtime.tokens.items()
            }
            path = Path(output_dir) / "participant-links.json"
            with path.open("w") as handle:
                path.chmod(0o600)
                json.dump(links, handle, indent=2)
        except Exception as exc:
            if sock is not None:
                sock.close()
            if runtime is not None:
                runtime.close()
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
        output(
            {
                "instance_id": instance_id,
                "url": base_url,
                "output_dir": output_dir,
                "participant_links": links,
                "participant_links_file": str(path),
                **(
                    {"debug_url": f"{base_url}/debug/{runtime.debug.token}"}
                    if runtime.debug
                    else {}
                ),
            }
        )
        sys.stdout.flush()
        config = uvicorn.Config(app, host="127.0.0.1", port=port, access_log=False)
        try:
            with redirect_stdout(sys.stderr):
                uvicorn.Server(config).run(sockets=[sock])
        finally:
            sock.close()
            if runtime.process_lock.is_locked:
                runtime.close()
