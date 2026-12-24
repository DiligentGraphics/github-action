"""Package the update report and only the images selected for publication."""

import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "compare-golden-images"))
from compare_golden_images import DifferenceWriter
from update_golden_images import update

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "common"))
from golden_images import format_image_list


def write_summary():
    directory = Path("GoldenImageUpdate")
    report = json.loads((directory / "update.json").read_text(encoding="utf-8"))
    sections = [os.environ["SUMMARY"].rstrip()]
    if url := os.environ["DIFFERENCES_URL"]:
        sections.append(f"[Download difference images]({url})")
    if changes := format_image_list(report["images"]):
        sections.append(changes)
    summary = "\n\n".join(sections) + "\n"
    (directory / "update.md").write_text(summary, encoding="utf-8")
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as stream:
        stream.write(summary)


def main():
    env = os.environ
    dry_run = env["INPUT_DRY_RUN"].lower()
    if dry_run not in ("true", "false"):
        raise ValueError("Set dry-run to true or false")
    if env["INPUT_MODE"] not in ("failed", "all"):
        raise ValueError("Set mode to failed or all")

    directory = Path("GoldenImageUpdate").resolve()
    directory.mkdir()
    # Only the update bundle goes to the publishing runner.
    differences_dir = Path("GoldenImageDifferences")
    differences_dir.mkdir()
    differences = DifferenceWriter(differences_dir.resolve())
    report_path = directory / "update.json"
    report = update(Path("Captures").resolve(), Path("DiligentTestData/GoldenImages").resolve(),
                    env["MANIFESTS"].splitlines(), env["INPUT_MODE"], dry_run == "true",
                    report_path, changes_dir=directory / "GoldenImages", differences=differences)
    report.update(project=env["PROJECT"], branch=env["TEST_DATA_BRANCH"],
                  baseSha=env["BASE_SHA"], revision=env["REVISION"])
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
        for key in ("added", "updated", "skipped"):
            print(f"{key}={report['summary'][key]}", file=stream)
        if any("difference" in image for image in report["images"]):
            print("differences=true", file=stream)
        if (directory / "GoldenImages").is_dir():
            print("publish=true", file=stream)


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--summary"]:
            write_summary()
        else:
            main()
    except (OSError, ValueError) as error:
        sys.exit(str(error))
