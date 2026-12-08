"""Draft resource references preserve the compiled mechanism and reject bad links."""

from copy import deepcopy
import json

import pytest
from test_author_timing import recipe
from edsl.cli_commands.orchestration_author import compile_draft


def test_compact_and_legacy_inline_bindings_compile_identically(recipe):
    cli, author, draft, folder = recipe
    author(
        "state-read",
        "--step",
        "feedback",
        "--state",
        "resource",
        "--machine",
        "ledger",
        "--scope",
        "group-1",
        "--parameter",
        'block="1"',
    )
    compact = json.loads(draft.read_text())
    inline = deepcopy(compact)
    definition = compact["states"][0]["definition"]["definition"]
    operations = []
    for row in inline["steps"]:
        for op in row.get("reads", []) + row.get("writes", []):
            assert op["definition"] == {"$state_definition": "resource"}
            op["definition"] = deepcopy(definition)
            operations.append(op)
    assert len(operations) == 5
    assert len(json.dumps(compact)) < len(json.dumps(inline))
    assert compile_draft(compact).to_dict() == compile_draft(inline).to_dict()
    # A later edit to the source machine file does not alter the bound resource.
    cli(
        "state", "constant", folder / "ledger.json", "--name", "later", "--value", "123"
    )
    assert (
        compile_draft(json.loads(draft.read_text())).to_dict()
        == compile_draft(inline).to_dict()
    )
    assert operations[-1]["view_parameters"] == {"block": "1"}


@pytest.mark.parametrize(
    "bad_ref",
    [
        {"$state_definition": "missing"},
        {"$state_definition": "resource", "extra": True},
        {"$state_definition": None},
    ],
)
def test_unknown_or_malformed_binding_does_not_compile(recipe, bad_ref):
    _, _, draft, _ = recipe
    data = json.loads(draft.read_text())
    data["steps"][1]["writes"][0]["definition"] = bad_ref
    with pytest.raises(
        ValueError, match="Unknown or invalid shared-state definition reference"
    ):
        compile_draft(data)


def test_duplicate_resource_does_not_choose_one_silently(recipe):
    _, _, draft, _ = recipe
    data = json.loads(draft.read_text())
    data["states"].append(deepcopy(data["states"][0]))
    with pytest.raises(ValueError, match="Duplicate state resource"):
        compile_draft(data)
