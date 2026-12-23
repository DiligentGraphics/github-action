"""Package the update report and only the images selected for publication."""

import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "compare-golden-images"))
from update_golden_images import update


def main():
    env = os.environ
    dry_run = env["INPUT_DRY_RUN"].lower()
    if dry_run not in ("true", "false"):
        raise ValueError("Set dry-run to true or false")
    if env["INPUT_MODE"] not in ("failed", "all"):
        raise ValueError("Set mode to failed or all")

    directory = Path("GoldenImageUpdate").resolve()
    directory.mkdir()
    report_path = directory / "update.json"
    report = update(Path("Captures").resolve(), Path("DiligentTestData/GoldenImages").resolve(),
                    env["MANIFESTS"].splitlines(), env["INPUT_MODE"], dry_run == "true",
                    report_path, changes_dir=directory / "GoldenImages")
    report.update(project=env["PROJECT"], branch=env["TEST_DATA_BRANCH"],
                  baseSha=env["BASE_SHA"], revision=env["REVISION"])
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
        for key in ("added", "updated", "skipped"):
            print(f"{key}={report['summary'][key]}", file=stream)
        if (directory / "GoldenImages").is_dir():
            print("publish=true", file=stream)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        sys.exit(str(error))
