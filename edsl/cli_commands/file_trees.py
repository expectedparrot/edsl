"""Directory capture and materialization commands."""

from pathlib import Path

import click

from edsl.cli_shared import EXIT_NOT_FOUND, EXIT_USAGE, EXIT_VALIDATION, error, output


def register(app):
    @app.group("file-trees", invoke_without_command=True)
    @click.pass_context
    def group(ctx):
        """Capture and restore versioned directory trees."""
        if ctx.invoked_subcommand is None:
            output({"commands": ["create", "materialize", "export"]})

    @group.command("create")
    @click.argument("directory", type=click.Path(path_type=Path))
    @click.option(
        "--output", "-o", "package", type=click.Path(path_type=Path), required=True
    )
    @click.option(
        "--blob", multiple=True, help="Relative file path to store as opaque bytes."
    )
    @click.option("--message", "-m", default="", help="Revision message.")
    def create(directory, package, blob, message):
        """Snapshot DIRECTORY into a .ep package. Repeat to save a new revision."""
        from edsl import FileTree

        if package.suffix != ".ep" or package.resolve().is_relative_to(
            directory.resolve()
        ):
            error(
                "USAGE_ERROR",
                "Choose a .ep output path outside the source directory.",
                exit_code=EXIT_USAGE,
            )
        if not directory.exists():
            error(
                "FILE_NOT_FOUND",
                f"Directory does not exist: {directory}",
                exit_code=EXIT_NOT_FOUND,
            )
        try:
            tree = FileTree.from_directory(directory, blob_paths=blob)
            saved = tree.git.save(package, message=message, sync_coop=False)
        except Exception as exc:
            error("FILE_TREE_ERROR", str(exc), exit_code=EXIT_VALIDATION)
        output({"object_type": "FileTree", "file_count": len(tree), "saved": saved})

    @group.command("materialize")
    @click.argument("package", type=click.Path(path_type=Path))
    @click.option(
        "--output", "-o", "destination", type=click.Path(path_type=Path), required=True
    )
    @click.option("--ref", default="HEAD", help="Commit, tag, or branch to restore.")
    def materialize(package, destination, ref):
        """Write a package revision into a new or empty directory."""
        from edsl import FileTree

        if not package.is_file():
            error(
                "FILE_NOT_FOUND",
                f"Package does not exist: {package}",
                exit_code=EXIT_NOT_FOUND,
            )
        try:
            tree = FileTree.git.load(package, ref=ref, sync_coop=False)
            tree.materialize(destination)
        except FileExistsError as exc:
            error("USAGE_ERROR", str(exc), exit_code=EXIT_USAGE)
        except Exception as exc:
            error("FILE_TREE_ERROR", str(exc), exit_code=EXIT_VALIDATION)
        output(
            {
                "path": str(destination),
                "commit": tree.git.commit,
                "file_count": len(tree),
            }
        )

    @group.command("export")
    @click.argument("package", type=click.Path(path_type=Path))
    @click.option(
        "--output",
        "-o",
        "destination",
        type=click.Path(path_type=Path),
        help="Write one .md, .html, .docx or .pdf file.",
    )
    @click.option(
        "--output-dir",
        type=click.Path(path_type=Path),
        help="Write Markdown, HTML, and PDF using the source filename stem.",
    )
    @click.option(
        "--source",
        help="Markdown path inside the tree. Required with multiple documents.",
    )
    @click.option("--ref", default="HEAD", help="Commit, tag, or branch to export.")
    @click.option("--font", help="Installed PDF body font, e.g. Times New Roman.")
    def export(package, destination, output_dir, source, ref, font):
        """Export a Markdown document and report its revision, images, and output paths."""
        from edsl import FileTree
        from edsl.file_trees.export_revision import export_revision

        if (destination is None) == (output_dir is None):
            error(
                "USAGE_ERROR",
                "Specify exactly one of --output and --output-dir.",
                exit_code=EXIT_USAGE,
            )
        if font and destination is not None and destination.suffix.lower() != ".pdf":
            error("USAGE_ERROR", "--font applies to PDF output.", exit_code=EXIT_USAGE)
        if not package.is_file():
            error(
                "FILE_NOT_FOUND",
                f"Package does not exist: {package}",
                exit_code=EXIT_NOT_FOUND,
            )
        if destination is not None and destination.resolve() == package.resolve():
            error(
                "USAGE_ERROR",
                "Choose an output separate from the package.",
                exit_code=EXIT_USAGE,
            )
        try:
            tree = FileTree.git.load(package, ref=ref, sync_coop=False)
            receipt = export_revision(
                tree, source, destination=destination, output_dir=output_dir, font=font
            )
        except Exception as exc:
            error("FILE_TREE_EXPORT_ERROR", str(exc), exit_code=EXIT_VALIDATION)
        output(receipt)
