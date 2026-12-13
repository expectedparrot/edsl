"""Security: OutputFormatter.render must enforce the method allowlist at replay,
not only when a chain is recorded. A formatter rebuilt from stored JSON carries
attacker-controlled _stored_commands."""
import os, tempfile
import pytest
from edsl.macros.output_formatter import OutputFormatter
from edsl.results import Results


def _formatter(cmd, kwargs):
    return OutputFormatter.from_dict({
        "description": "x", "target": "results", "output_type": "Results",
        "stored_commands": [{"name": cmd, "args": [], "kwargs": kwargs}],
    })


def test_non_allowlisted_method_is_refused():
    with pytest.raises(ValueError):
        _formatter("ggplot2", {"ggplot_code": "x"}).render(Results.example())


def test_filesystem_method_refused_on_replay():
    with tempfile.TemporaryDirectory() as tmp:
        target = os.path.join(tmp, "pwned.csv")
        with pytest.raises(ValueError):
            _formatter("to_csv", {"filename": target}).render(Results.example())
        assert not os.path.exists(target)


def test_legitimate_transform_still_runs():
    _formatter("select", {}).render(Results.example())


def test_example_does_not_replace_results_formatter():
    from edsl.macros.macro_run_output import MacroRunOutput

    MacroRunOutput.example()
    assert type(_formatter("select", {})) is OutputFormatter
