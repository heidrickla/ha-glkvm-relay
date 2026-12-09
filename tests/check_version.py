"""Check that release metadata agrees with the Supervisor app version."""

import os
import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    app = ROOT / "glkvm_relay"
    version = yaml.safe_load((app / "config.yaml").read_text(encoding="utf-8"))["version"]
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    headings = (app / "CHANGELOG.md").read_text(encoding="utf-8").splitlines()
    latest = next(
        (line.removeprefix("## ").strip() for line in headings if line.startswith("## ") and line != "## Unreleased"),
        None,
    )
    versions = {
        "pyproject.toml project.version": project["project"]["version"],
        "glkvm_relay/CHANGELOG.md latest heading": latest,
    }
    tag_prefix = "refs/tags/"
    ref = os.environ.get("GITHUB_REF", "")
    if ref.startswith(tag_prefix):
        versions["checkout tag"] = ref.removeprefix(tag_prefix).removeprefix("v")

    mismatches = [f"{source} is {value!r}" for source, value in versions.items() if value != version]
    if mismatches:
        print(f"App config version {version!r} disagrees with " + ", ".join(mismatches))
        return 1
    print(f"Relay versions agree on {version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
