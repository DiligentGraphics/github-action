"""Publish the updated reference images and their Markdown record together."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys


def write_record(repo, images):
    now = datetime.now(timezone.utc)
    actor = os.environ.get("GITHUB_TRIGGERING_ACTOR") or os.environ["GITHUB_ACTOR"]
    run = os.environ["GITHUB_RUN_ID"]
    attempt = os.environ["GITHUB_RUN_ATTEMPT"]
    record = Path("GoldenImageUpdates") / f"{now:%Y-%m-%d_%H-%M-%SZ}-{run}-{attempt}.md"
    (repo / record.parent).mkdir(exist_ok=True)
    with (repo / record).open("x", encoding="utf-8", newline="\n") as stream:
        print(Path("update.md").read_text(encoding="utf-8").rstrip(), file=stream)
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
    if not os.environ.get("GH_TOKEN"):
        raise ValueError("A DiligentTestData write token is required to publish golden images")

    repo = Path("DiligentTestData")
    branch = os.environ["TEST_DATA_BRANCH"]
    ref = f"refs/heads/{branch}"
    git = ["git", "-C", str(repo)]
    # Pin the lease to the snapshot used for comparison, even if origin is fetched again.
    expected = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()
    report = json.loads(Path("update.json").read_text(encoding="utf-8"))
    record = write_record(repo, report["images"])
    subprocess.run([*git, "add", "--", "GoldenImages", str(record)], check=True)
    subprocess.run([*git, "-c", "user.name=github-actions[bot]",
                    "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
                    "commit", "--quiet", "--amend", "--reset-author", "-m", os.environ["COMMIT_MESSAGE"]], check=True)
    subprocess.run([*git, "-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential",
                    "push", f"--force-with-lease={ref}:{expected}", "origin", f"HEAD:{ref}"], check=True)

    url = f"https://github.com/DiligentGraphics/DiligentTestData/blob/{branch}/{record.as_posix()}"
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as stream:
        print(f"[View the golden image update record]({url})", file=stream)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
