"""Read-only comparison of saved survey revisions."""

from contextlib import ExitStack
from pathlib import Path
import shutil

import click

from edsl.cli_shared import EXIT_VALIDATION, error, output


@click.command(
    "diff", short_help="Compare revisions or check several copies against one saved survey."
)
@click.argument("before_path", type=click.Path(exists=True, path_type=Path))
@click.argument(
    "after_paths", nargs=-1, metavar="[AFTER_PATH ...]", type=click.Path(exists=True, path_type=Path)
)
@click.option(
    "--from-ref",
    help="Starting commit, tag or branch. Defaults to HEAD when comparing packages or the preceding commit for one package.",
)
@click.option(
    "--to-ref", default="HEAD", show_default=True, help="Ending commit, tag or branch."
)
def survey_diff(before_path, after_paths, from_ref, to_ref):
    """Show what changed in the saved survey definition, including assignment policies.

    With one package compare the selected revision with its first parent.
    With several packages compare each AFTER_PATH against the same BEFORE_PATH.
    Each comparison includes its source path, even when the definitions match.
    No survey execution or cloud access is needed.
    """
    from edsl.surveys.revision_diff import survey_changes

    start_ref = from_ref or ("HEAD" if after_paths else to_ref + "^")
    source_path = before_path.resolve()
    comparisons = []
    try:
        with ExitStack() as primary:
            tree = _open_tree(source_path, primary)
            before, master = _read_revision(tree, before_path, start_ref)
            for path in after_paths or (before_path,):
                with ExitStack() as candidate:
                    target = path.resolve()
                    other = tree if target == source_path else _open_tree(target, candidate)
                    after, revision = _read_revision(other, path, to_ref)
                    changes = survey_changes(master, revision)
                    comparisons.append({"after": after, "changed": bool(changes), "changes": changes})
    except Exception as exc:
        error(
            "SURVEY_DIFF_ERROR", str(exc),
            suggestion="Check the packages and refs with ep log. A one-version package has no preceding commit; pass a second package or an explicit --from-ref.",
            exit_code=EXIT_VALIDATION,
        )
    if len(comparisons) == 1:
        output({"before": before, **comparisons[0]})
    else:
        output({"before": before, "changed": any(c["changed"] for c in comparisons), "comparisons": comparisons})


def _open_tree(path, stack):
    from edsl.base import git_package as gitpkg

    if path.is_dir():
        return path
    try:
        tree = gitpkg.unpack_package_archive(path, package_suffix=".ep")
    except Exception as exc:
        raise ValueError(f"Could not open {path}: {exc}") from exc
    stack.callback(shutil.rmtree, tree, ignore_errors=True)
    return tree


def _read_revision(tree, path, ref):
    from edsl.base import git_package as gitpkg
    from edsl.surveys.survey_git import _read_survey_dict_at_ref

    try:
        commit = gitpkg.git(tree, "rev-parse", "--verify", "--end-of-options",
                            ref + "^{commit}", capture=True).strip()
        definition = _read_survey_dict_at_ref(tree, commit)
    except Exception as exc:
        raise ValueError(f"Could not read {path} at {ref!r}: {exc}") from exc
    return {"path": str(path), "ref": ref, "commit": commit}, definition
