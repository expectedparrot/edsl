"""Run only the catalog's synthetic archive on loopback, if present."""

from pathlib import Path
import json
import shutil
import time

root = Path("/root")
if (root / "service/remote-job.json").exists():
    from remote_job_fixture import remote_job_environment

    (root / "case").mkdir(exist_ok=True)
    shutil.copyfile(root / "service/remote-job.json", root / "case/remote-job.json")
    with remote_job_environment(root) as env:
        (root / "endpoint").write_text(json.dumps(env))
        while not (root / "finish").exists():
            time.sleep(0.1)
while True:
    time.sleep(3600)
