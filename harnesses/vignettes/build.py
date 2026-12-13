"""Refresh the editable EDSL source in the shared offline Harbor image."""

import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
IMAGE = "ep-vignettes:local"


def git(*args):
    return subprocess.check_output(["git", "-C", ROOT, *args])


def source():
    files = (
        git("ls-files", "-z", "edsl", "pyproject.toml", "README.md")
        .decode()
        .split("\0")
    )
    return [Path(f) for f in files if f]


def fingerprint():
    digest = hashlib.sha256()
    for f in source():
        digest.update(
            str(f).encode() + b"\0" + hashlib.sha256((ROOT / f).read_bytes()).digest()
        )
    return digest.hexdigest()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        shutil.copy(HERE / "Dockerfile", base)
        for f in source():
            dest = base / "source" / f
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / f, dest)
        subprocess.run(
            [
                "docker",
                "build",
                "-t",
                IMAGE,
                "--build-arg",
                "REVISION=" + git("rev-parse", "HEAD").decode().strip(),
                "--label",
                "edsl.source=" + fingerprint(),
                tmp,
            ],
            check=True,
        )
