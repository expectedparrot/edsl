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
@click.option(
    "--expect-field", "expected_fields", type=(str, str), multiple=True,
    metavar="QUESTION FIELD",
    help="Require exactly these existing question fields to change. Repeat for additional fields. Check the resulting values in changes.",
)
def survey_diff(before_path, after_paths, from_ref, to_ref, expected_fields):
    """Show what changed in the saved survey definition, including assignment policies.

    To find a revision by wording or choices, use ep surveys find-revisions.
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
                    comparison = {"after": after, "changed": bool(changes), "changes": changes}
                    if expected_fields:
                        comparison["field_check"] = _check_changed_fields(changes, expected_fields)
                    comparisons.append(comparison)
    except Exception as exc:
        error(
            "SURVEY_DIFF_ERROR", str(exc),
            suggestion="Check the packages and refs with ep log. A one-version package has no preceding commit; pass a second package or an explicit --from-ref.",
            exit_code=EXIT_VALIDATION,
        )
    if len(comparisons) == 1:
        data = {"before": before, **comparisons[0]}
    else:
        data = {"before": before, "changed": any(c["changed"] for c in comparisons), "comparisons": comparisons}
    if expected_fields:
        data["expected_fields"] = [
            {"question": name, "field": field} for name, field in sorted(set(expected_fields))
        ]
        failures = sum(not comp["field_check"]["passed"] for comp in comparisons)
        if failures:
            error(
                "VALIDATION_ERROR",
                f"{failures} of {len(comparisons)} survey comparisons differ from the expected set of changed fields.",
                suggestion="Read each field_check for missing or unexpected edits. Inspect the before and after values in changes.",
                details=[data], exit_code=EXIT_VALIDATION,
            )
    output(data)


def _check_changed_fields(changes, expected_fields):
    expected = set(expected_fields)
    seen = set()
    unexpected = []
    for change in changes:
        entry = {key: change[key] for key in ("kind", "element", "name") if key in change}
        if change["kind"] == "changed" and change["element"] == "question":
            name = change["name"]
            fields = set(change["fields"])
            seen.update((name, field) for field in fields)
            extra = sorted(field for field in fields if (name, field) not in expected)
            if not extra:
                continue
            entry["fields"] = extra
        unexpected.append(entry)
    missing = [{"question": name, "field": field} for name, field in sorted(expected - seen)]
    return {"passed": not missing and not unexpected, "missing": missing, "unexpected": unexpected}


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
