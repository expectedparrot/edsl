"""Security: Jobs._apply_post_run_methods must enforce the allowlist at replay.
A Jobs rebuilt from stored JSON carries attacker-controlled _post_run_methods."""
import os, tempfile
import pytest
from edsl.jobs import Jobs
from edsl.jobs.exceptions import JobsImplementationError
from edsl.results import Results


def _job_with(methods):
    d = Jobs.example().to_dict()
    d["_post_run_methods"] = methods
    return Jobs.from_dict(d)


def test_non_allowlisted_method_refused():
    with pytest.raises(JobsImplementationError):
        _job_with([["ggplot2", ["x"], {}]])._apply_post_run_methods(Results.example())


def test_filesystem_method_refused_on_replay():
    with tempfile.TemporaryDirectory() as tmp:
        target = os.path.join(tmp, "pwned.csv")
        with pytest.raises(JobsImplementationError):
            _job_with([["to_csv", [], {"filename": target}]])._apply_post_run_methods(
                Results.example())
        assert not os.path.exists(target)


def test_legitimate_post_run_still_runs():
    _job_with([["select", [], {}]])._apply_post_run_methods(Results.example())
