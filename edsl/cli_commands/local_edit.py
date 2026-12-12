"""Lock the read-modify-write cycle for in-place CLI edits."""

from pathlib import Path

import click
from filelock import FileLock, Timeout

from edsl.cli_shared import EXIT_ERROR, error


class LocalEditCommand(click.Command):
    source_param = "path"
    io_error = "LIST_EDIT_ERROR"

    def invoke(self, ctx):
        source = Path(ctx.params[self.source_param]).resolve()
        output_path = ctx.params.get("output_path", ctx.params.get("output"))
        if output_path == "-" or (output_path and Path(output_path).resolve() != source):
            return super().invoke(ctx)

        # Saving may replace the archive, so lock a stable sibling path.
        lock = FileLock(str(source.with_name(f".{source.name}.lock")))
        try:
            with lock.acquire(timeout=30):
                return super().invoke(ctx)
        except Timeout:
            error("EDIT_CONFLICT", f"Another edit is still using {source}.",
                  suggestion="Retry the edit after the other writer finishes.", exit_code=EXIT_ERROR)
        except OSError as exc:
            error(self.io_error, str(exc), exit_code=EXIT_ERROR)
