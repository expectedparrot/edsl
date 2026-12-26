"""Where the Expected Parrot key is saved, and which key wins."""

import json
import os
import stat
import subprocess
import sys

import pytest

KEY = "EXPECTED_PARROT_API_KEY"
SITE = "http://localhost:9"
OTHER_SITE = "http://localhost:8"


@pytest.fixture
def account(tmp_path):
    """Run ep or Python as a user with an empty home directory."""
    project = tmp_path / "project"
    other = tmp_path / "other"
    project.mkdir()
    other.mkdir()

    class Account:
        def run(self, *args, cwd=project, **env):
            clean = {
                k: v for k, v in os.environ.items()
                if k not in (KEY, "EDSL_ACCOUNT_KEY_SITE", "XDG_CONFIG_HOME", "EDSL_RUN_MODE")
            }
            clean.update({"HOME": str(tmp_path / "home"), "EXPECTED_PARROT_URL": SITE, **env})
            clean["PYTHONPATH"] = os.pathsep.join(p for p in sys.path if p)
            result = subprocess.run(
                [sys.executable, *args], cwd=cwd, env=clean,
                capture_output=True, text=True, timeout=60,
            )
            assert result.returncode == 0, result.stdout + result.stderr
            return result.stdout.strip()

        def ep(self, *args, **kwargs):
            return json.loads(self.run("-m", "edsl", *args, **kwargs))

        def key(self, code="Coop().api_key", **kwargs):
            return self.run("-c", f"from edsl.coop import Coop; print({code})", **kwargs)

    account = Account()
    account.project, account.other = project, other
    return account


pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="HOME does not move the Windows config directory"
)


def test_login_works_in_every_directory(account):
    saved = account.ep("auth", "login", "--api_key", "account-key")["data"]["path"]
    assert stat.S_IMODE(os.stat(saved).st_mode) == 0o600
    assert not (account.project / ".env").exists()
    status = account.ep("auth", "status", cwd=account.other)["data"]
    assert (status["api_key_source"], status["api_key_path"]) == ("stored", saved)
    assert account.key(cwd=account.other) == "account-key"

    assert account.ep("auth", "logout")["data"]["removed"] is True
    assert account.key(cwd=account.other) == "None"


def test_project_then_shell_then_account(account):
    account.ep("auth", "login", "--api_key", "account-key")
    assert account.key(**{KEY: "shell-key"}) == "shell-key"
    (account.project / ".env").write_text(f"{KEY}=project-key\n")
    assert account.key(**{KEY: "shell-key"}) == "project-key"
    # A blank template line does not hide the saved key.
    (account.project / ".env").write_text(f"{KEY}=\n")
    assert account.key() == "account-key"


def test_key_is_only_used_for_its_site(account):
    account.ep("auth", "login", "--api_key", "account-key")
    assert account.key(EXPECTED_PARROT_URL=OTHER_SITE) == "None"
    assert account.key(f"Coop(url='{OTHER_SITE}').api_key") == "None"
    # A saved key is found for its site even when the default site has none.
    code = f"Coop(url='{SITE}').api_key"
    assert account.key(code, EXPECTED_PARROT_URL=OTHER_SITE) == "account-key"
    # A child process that uses another site does not inherit the key.
    child = (
        "import os, subprocess, sys, edsl; os.environ['EXPECTED_PARROT_URL'] = "
        f"'{OTHER_SITE}'; print(subprocess.run([sys.executable, '-c', "
        "'from edsl.coop import Coop; print(Coop().api_key)'], "
        "capture_output=True, text=True).stdout.strip())"
    )
    assert account.run("-c", child) == "None"


def test_login_replaces_a_key_that_would_override_it(account):
    env_file = account.project / ".env"
    env_file.write_text(f"OTHER=1\n{KEY}=old-key\n")
    below = account.project / "analysis"
    below.mkdir()
    result = account.ep("auth", "login", "--api_key", "new-key", cwd=below)
    assert os.path.samefile(result["data"]["path"], env_file)
    assert "OTHER=1" in env_file.read_text()
    assert account.key(cwd=below) == "new-key"
    assert account.key(cwd=account.other) == "None"


def test_project_option_and_shell_warning(account):
    account.ep("auth", "login", "--project", "--api_key", "project-key")
    assert "project-key" in (account.project / ".env").read_text()
    assert account.key(cwd=account.other) == "None"
    result = account.ep(
        "auth", "login", "--api_key", "account-key", cwd=account.other, **{KEY: "shell-key"}
    )
    assert "overrides the saved key" in result["warnings"][0]


def test_unreadable_file_is_ignored_and_replaced(account):
    saved = account.ep("auth", "login", "--api_key", "first")["data"]["path"]
    with open(saved, "w") as file:
        file.write("not json")
    assert account.key() == "None"
    account.ep("auth", "login", "--api_key", "second")
    assert account.key() == "second"


def test_profile_does_not_copy_the_saved_key(account):
    account.ep("auth", "login", "--api_key", "account-key")
    account.ep("profiles", "create", "local", "--from-current")
    text = (account.project / ".edsl/profiles/local.env").read_text()
    assert SITE in text and "account-key" not in text
