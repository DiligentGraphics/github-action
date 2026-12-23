"""Publish the updated reference images and their Markdown record together."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "common"))
from golden_images import PROJECTS, check_capture_path


REPO = Path("DiligentTestData")
ARTIFACT = Path("GoldenImageUpdate")
GIT = ["git", "-C", str(REPO)]


def validate_update(project, branch, base):
    # Treat everything from the preparation runner as data, including its report.
    files = set()
    for path in ARTIFACT.rglob("*"):
        if path.is_symlink():
            raise ValueError(f"Unexpected symbolic link: {path}")
        if not path.is_dir():
            files.add(path.relative_to(ARTIFACT).as_posix())

    report = json.loads((ARTIFACT / "update.json").read_text(encoding="utf-8"))
    if (report["version"] != 1 or report["dryRun"] is not False or report["project"] != project
            or report["branch"] != branch or report["baseSha"] != base):
        raise ValueError("The prepared update does not match the requested snapshot")
    if not re.fullmatch(r"[0-9a-f]{12}|PR #[1-9][0-9]* \(merge [0-9a-f]{12}\)", report["revision"]):
        raise ValueError("Invalid source revision")

    layout = PROJECTS[project]
    expected = {"update.json", "update.md"}
    seen = {}
    changes = []
    for image in report["images"]:
        name = image["path"]
        check_capture_path(name, layout, image["manifest"])
        if name.casefold() in seen:
            raise ValueError(f"Duplicate image: {name}")
        seen[name.casefold()] = name
        if image["action"] == "skip":
            continue
        relative = f"GoldenImages/{name}"
        target = REPO / relative
        if target.resolve() != target.absolute() or (target.exists() and not target.is_file()):
            raise ValueError(f"Invalid reference path: {name}")
        if image["action"] != ("update" if target.exists() else "add"):
            raise ValueError(f"Unexpected operation for {name}")
        expected.add(relative)
        changes.append(relative)
    if not changes or files != expected:
        raise ValueError("Expected exactly the changed images listed in the update report")

    # An added file must also be distinct from references omitted from the report.
    references = REPO / "GoldenImages"
    for path in references.rglob("*"):
        existing = path.relative_to(references).as_posix()
        name = seen.get(existing.casefold())
        if name and existing != name:
            raise ValueError(f"Reference path differs only in case: {existing} and {name}")
    return report, changes


def write_record(repo, images):
    now = datetime.now(timezone.utc)
    actor = os.environ.get("GITHUB_TRIGGERING_ACTOR") or os.environ["GITHUB_ACTOR"]
    run = os.environ["GITHUB_RUN_ID"]
    attempt = os.environ["GITHUB_RUN_ATTEMPT"]
    record = Path("GoldenImageUpdates") / f"{now:%Y-%m-%d_%H-%M-%SZ}-{run}-{attempt}.md"
    (repo / record.parent).mkdir(exist_ok=True)
    with (repo / record).open("x", encoding="utf-8", newline="\n") as stream:
        print((ARTIFACT / "update.md").read_text(encoding="utf-8").rstrip(), file=stream)
        print(f"\nPublished by `{actor}` on {now:%Y-%m-%d at %H:%M:%S} UTC.", file=stream)
        for action, title in (("add", "Added images"), ("update", "Updated images")):
            paths = sorted(image["path"] for image in images if image["action"] == action)
            if paths:
                print(f"\n### {title}\n", file=stream)
                for path in paths:
                    # Indented code keeps Markdown in contributor-supplied names literal.
                    print(f"    {path}", file=stream)
    return record


def main():
    project = os.environ["PROJECT"]
    base = os.environ["BASE_SHA"]
    if subprocess.check_output([*GIT, "rev-parse", "HEAD"], text=True).strip() != base:
        raise ValueError("The reference snapshot changed after preparation. Run the workflow again.")
    report, changes = validate_update(project, os.environ["TEST_DATA_BRANCH"], base)
    for path in changes:
        (REPO / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ARTIFACT / path, REPO / path)

    record = write_record(REPO, report["images"])
    source = os.environ["GITHUB_REPOSITORY"].split("/")[-1]
    message = f"Update {project} golden images for {source} {report['revision']}"
    subprocess.run([*GIT, "--literal-pathspecs", "add", "--", *changes, str(record)], check=True)
    subprocess.run([*GIT, "-c", "user.name=github-actions[bot]",
                    "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
                    "commit", "--quiet", "--amend", "--reset-author", "-m", message], check=True)
    return record


def push(record):
    if not os.environ.get("GH_TOKEN"):
        raise ValueError("A DiligentTestData write token is required to publish golden images")
    branch = os.environ["TEST_DATA_BRANCH"]
    ref = f"refs/heads/{branch}"
    # Detect changes between the checkout and push, even if origin was fetched again.
    expected = os.environ["BASE_SHA"]
    subprocess.run([*GIT, "-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential",
                    "push", f"--force-with-lease={ref}:{expected}", "origin", f"HEAD:{ref}"], check=True)

    url = f"https://github.com/DiligentGraphics/DiligentTestData/blob/{branch}/{record.as_posix()}"
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as stream:
        print(f"[View the golden image update record]({url})", file=stream)


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--push"]:
            push(Path(os.environ["RECORD"]))
        else:
            record = main()
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
                print(f"record={record.as_posix()}", file=output)
    except (KeyError, OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
