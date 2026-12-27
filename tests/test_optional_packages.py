"""Missing optional packages are named, with a command for the running Python."""

import importlib.util
import shlex
import shutil
import sys

import pytest

from edsl.utilities import optional_packages


def test_command_uses_the_running_python(monkeypatch):
    monkeypatch.setattr(importlib.util, "find_spec", lambda _name: object())
    assert shlex.split(optional_packages.install_command("edsl[paper]")) == [
        sys.executable, "-m", "pip", "install", "edsl[paper]"]


@pytest.mark.parametrize("private, data_home", [(True, None), (True, "data"), (False, None)])
def test_command_uses_uv_when_pip_is_missing(tmp_path, monkeypatch, private, data_home):
    """Includes project environments, which are not beside the private uv."""
    monkeypatch.setattr(importlib.util, "find_spec", lambda _name: None)
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    if data_home:
        monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / data_home))
    else:
        monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    uv = tmp_path / (data_home or ".local/share") / "edsl/uv/uv"
    if private:
        uv.parent.mkdir(parents=True)
        uv.touch()
    assert shlex.split(optional_packages.install_command("edsl[paper]")) == [
        str(uv) if private else "uv", "pip", "install", "--python", sys.executable, "edsl[paper]"]


def test_scanning_names_the_package_that_is_missing(monkeypatch):
    from edsl.surveys import paper_local

    monkeypatch.setitem(sys.modules, "cv2", None)
    with pytest.raises(ImportError, match="Reading scans needs the Python package 'cv2'") as caught:
        paper_local._vision()
    assert "edsl[paper]" in str(caught.value)


def test_playwright_command_also_installs_a_browser(monkeypatch):
    monkeypatch.setattr(importlib.util, "find_spec", lambda _name: object())
    package, browser = optional_packages.playwright_command().split(" && ")
    assert shlex.split(package)[-1] == "edsl[screenshots]"
    assert shlex.split(browser) == [sys.executable, "-m", "playwright", "install", "--only-shell", "chromium"]
