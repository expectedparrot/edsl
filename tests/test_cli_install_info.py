import json
from pathlib import Path
import subprocess
import sys

from edsl.cli_commands import install_info


def test_current_module_and_unknown_subcommand():
    def run(*args):
        return subprocess.run(
            [sys.executable, "-m", "edsl", *args], capture_output=True, text=True
        )

    r = run("info")
    assert r.returncode == 0
    info = json.loads(r.stdout)["data"]["installation"]
    assert info["python_executable"] == sys.executable
    assert (
        Path(info["entry_point"]).resolve()
        == Path(info["package_directory"]) / "__main__.py"
    )
    root = Path(info["package_directory"]).parent
    if (root / ".git").exists():
        assert (
            info["source_revision"]
            == subprocess.check_output(
                ["git", "-C", root, "rev-parse", "HEAD"], text=True
            ).strip()
        )
    for args, group in [(("imaginary",), "ep"), (("jobs", "imaginary"), "ep jobs")]:
        bad = run(*args)
        assert bad.returncode == 2
        error = json.loads(bad.stdout)["error"]
        assert error["code"] == "USAGE_ERROR"
        assert (
            f"{group} --help" in error["suggestion"]
            and "ep info" in error["suggestion"]
        )


def test_only_report_metadata_for_the_loaded_distribution(tmp_path, monkeypatch):
    class Dist:
        metadata = None

        def locate_file(self, name):
            return tmp_path / name

        def read_text(self, name):
            return self.metadata

    dist = Dist()
    monkeypatch.setattr(install_info.metadata, "distribution", lambda _: dist)
    package = tmp_path / "edsl"
    assert install_info._revision(package) is None
    dist.metadata = json.dumps(
        {
            "url": "https://token@example.invalid",
            "vcs_info": {"vcs": "git", "commit_id": "a" * 40},
        }
    )
    assert install_info._revision(package) == "a" * 40
    assert install_info._revision(tmp_path / "shadow" / "edsl") is None
    dist.metadata = '{"vcs_info":{"vcs":"git","commit_id":"untrusted value"}}'
    assert install_info._revision(package) is None
