"""Author and compile once. Both market execution and estimation run in Rust."""

from dataclasses import replace
import json
from pathlib import Path
import shutil
import subprocess

from .plan import integrals, plan


def publish(root):
    design = plan()
    data = {}
    for target in ("first", "offer"):
        for part in ("training", "report"):
            name = f"{target}_{part}"
            data[name] = json.loads((root / f"{name}.json").read_text())
        if not data[f"{target}_report"]["converged"]:
            raise RuntimeError(f"{target} beliefs did not converge")
        cdf = data[f"{target}_training"]["cdf"]
        fitted = replace(
            design,
            parameters={**design.parameters, "cdf": cdf, "areas": integrals(cdf)},
        )
        (root / f"{target}_plan.json").write_text(fitted.to_json(), encoding="utf-8")
    template = Path(__file__).with_name("report.html").read_text(encoding="utf-8")
    (root / "index.html").write_text(
        template.replace("DATA_HERE", json.dumps(data, allow_nan=False)),
        encoding="utf-8",
    )


def main():
    root = Path("artifacts/job_search_equilibrium").resolve()
    root.mkdir(parents=True, exist_ok=True)
    design = plan()
    (root / "plan.json").write_text(design.to_json(), encoding="utf-8")
    compiled = design.compile(optimize=True)
    if not compiled.is_typed:
        raise RuntimeError("Could not compile a typed market")
    shutil.copy2(compiled.build(), root / "market")
    manifest = Path(__file__).with_name("Cargo.toml").resolve()
    subprocess.run(
        ["cargo", "run", "--release", "--locked", "--manifest-path", manifest],
        cwd=root,
        check=True,
    )
    publish(root)


if __name__ == "__main__":
    main()
