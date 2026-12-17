"""Harbor's reward only confirms artifact capture. Grade with the frozen case."""

import shutil
import time
from pathlib import Path


def snapshot(src, dest):
    if src.is_symlink():
        raise ValueError("Invalid workspace")
    dest.mkdir()
    for f in src.rglob("*"):
        if f.is_symlink() or not f.is_file():
            continue
        target = dest / f.relative_to(src)
        target.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(f, target)
        # Some handoffs require an executable command. Never copy special bits.
        target.chmod(0o644 | (f.stat().st_mode & 0o111))


if __name__ == "__main__":
    out = Path("/logs/verifier")
    snapshot(Path("/study"), out / "workspace")
    if Path("/root/endpoint").exists():
        Path("/root/finish").touch()
        for _ in range(100):
            if Path("/root/remote-requests.json").exists():
                break
            time.sleep(0.1)
        shutil.copyfile("/root/remote-requests.json", out / "remote-requests.json")
    (out / "reward.json").write_text('{"captured":1}')
