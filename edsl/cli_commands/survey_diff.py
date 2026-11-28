"""Read-only comparison of saved survey revisions."""

from contextlib import ExitStack
from pathlib import Path
import shutil

import click

from edsl.cli_shared import EXIT_VALIDATION, error, output


@click.command(
    "diff", short_help="Compare two survey revisions or two local survey packages."
)
@click.argument("before_path", type=click.Path(exists=True, path_type=Path))
@click.argument(
    "after_path", required=False, type=click.Path(exists=True, path_type=Path)
)
@click.option(
    "--from-ref",
    help="Starting commit, tag or branch. Defaults to the preceding commit for one package, HEAD for two.",
)
@click.option(
    "--to-ref", default="HEAD", show_default=True, help="Ending commit, tag or branch."
)
def survey_diff(before_path, after_path, from_ref, to_ref):
    """Show what changed in the saved survey definition, including assignment policies.

    With one package compare the selected revision with its first parent.
    With two packages compare their saved definitions even without shared history.
    No survey execution or cloud access is needed.
    """
    from edsl.base import git_package as gitpkg
    from edsl.surveys.revision_diff import survey_changes
    from edsl.surveys.survey_git import _read_survey_dict_at_ref

    start_ref = from_ref or ("HEAD" if after_path is not None else to_ref + "^")
    with ExitStack() as stack:
        trees = {}
        definitions = []
        sources = []
        try:
            for path, ref in (
                (before_path, start_ref),
                (after_path or before_path, to_ref),
            ):
                resolved = path.resolve()
                if resolved not in trees:
                    tree = resolved
                    if not tree.is_dir():
                        tree = gitpkg.unpack_package_archive(
                            resolved, package_suffix=".ep"
                        )
                        stack.callback(shutil.rmtree, tree, ignore_errors=True)
                    trees[resolved] = tree
                tree = trees[resolved]
                commit = gitpkg.git(
                    tree,
                    "rev-parse",
                    "--verify",
                    "--end-of-options",
                    ref + "^{commit}",
                    capture=True,
                ).strip()
                definitions.append(_read_survey_dict_at_ref(tree, commit))
                sources.append({"path": str(path), "ref": ref, "commit": commit})
            changes = survey_changes(*definitions)
        except Exception as exc:
            error(
                "SURVEY_DIFF_ERROR",
                str(exc),
                suggestion="Check both survey packages and refs with ep log. A one-version package has no preceding commit; pass a second package or an explicit --from-ref.",
                exit_code=EXIT_VALIDATION,
            )
    output(
        {
            "before": sources[0],
            "after": sources[1],
            "changed": bool(changes),
            "changes": changes,
        }
    )
