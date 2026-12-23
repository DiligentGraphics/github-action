"""Select builds of one revision and collect their golden image captures."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "compare-golden-images"))
from compare_golden_images import load_manifest


class Project(NamedTuple):
    artifact_prefix: str
    directories: tuple[str, ...]
    windows: tuple[str, ...]
    linux: tuple[str, ...]


# The caller selects the project. Downloaded manifests cannot choose their own destinations.
PROJECTS = {
    "Radient": Project("RadientRenderImages", ("GLTF", "PostEffects"), ("d3d11", "d3d12", "wgpu"), ("vk",)),
    "Samples": Project("SampleRenderImages", ("Samples", "Tutorials"), ("d3d11_sw", "d3d12_sw", "wgpu"), ("vk_sw", "gl")),
}


def api(endpoint, *, paginate=False):
    args = ["gh", "api", endpoint]
    if paginate:
        args.extend(["--paginate", "--slurp"])
    return json.loads(subprocess.check_output(args))


def download(repo, run_id, artifact, directory):
    subprocess.run(["gh", "run", "download", str(run_id), "--repo", repo,
                    "--name", artifact, "--dir", str(directory)], check=True)


def get_pull_request(repo, number):
    # GitHub can return null while computing the test merge after a branch update.
    for attempt in range(6):
        if attempt:
            time.sleep(2)
        pr = api(f"repos/{repo}/pulls/{number}")
        if pr["state"] != "open":
            raise ValueError(f"PR #{number} must be open")
        if pr["mergeable"] is not None:
            if not pr["mergeable"] or not pr["merge_commit_sha"]:
                raise ValueError(f"PR #{number} has no mergeable revision")
            return pr
    raise ValueError(f"GitHub is still computing the merge for PR #{number}. Try again later.")


def select_builds(repo, source, workflows):
    branch = os.environ["GITHUB_REF_NAME"]
    links = []
    if re.fullmatch(r"#[1-9][0-9]*", source):
        number = source[1:]
        pr = get_pull_request(repo, number)
        event = "pull_request"
        head_sha = pr["head"]["sha"]
        sha = pr["merge_commit_sha"]
        links.append(f"- [PR {source}]({pr['html_url']}) at `{head_sha[:12]}`")
        revision = f"PR {number} (merge {sha[:12]})"
    else:
        # A blank source pins the selected branch at dispatch time.
        event = "push"
        sha = source or os.environ["GITHUB_SHA"]
        if not re.fullmatch(r"[0-9a-f]{7,40}", sha):
            raise ValueError("Enter a commit SHA (7 to 40 hex digits), a PR such as #123, or leave source blank")
        if len(sha) < 40:
            sha = api(f"repos/{repo}/commits/{source}")["sha"]
            if not sha.startswith(source) or len(sha) != 40:
                raise ValueError(f"Unable to resolve commit {source}")
        head_sha = sha
        revision = sha[:12]

    # A failed comparison is a common reason to update the references.
    endpoint = f"repos/{repo}/actions/runs?event={event}&head_sha={head_sha}&per_page=100"
    pages = api(endpoint, paginate=True)
    runs = [run for page in pages for run in page["workflow_runs"]
            if run["event"] == event and run["head_sha"] == head_sha and run["path"] in workflows]
    groups = {}
    for run in sorted(runs, key=lambda r: (r["head_branch"] == branch, r["id"]), reverse=True):
        if event == "pull_request":
            # head_sha identifies the contributor's commit. The local reusable workflow
            # identifies the rendered merge even when pull_requests is empty for a fork.
            workflow = f"{repo}/{run['path'].removesuffix('.yml')}-configuration.yml"
            if not any(ref["path"].split("@")[0] == workflow and ref.get("ref") == f"refs/pull/{number}/merge"
                       and ref["sha"] == sha for ref in run.get("referenced_workflows") or []):
                continue
        elif not source and run["head_branch"] != branch:
            continue
        groups.setdefault(run["head_branch"], {}).setdefault(run["path"], run)
    builds = next((group for group in groups.values() if workflows.keys() <= group.keys()), None)
    if not builds:
        configs = ", ".join(config for config, _ in workflows.values())
        message = f"No matching set of {event} builds for {revision} covering {configs}."
        if event == "pull_request":
            message += " If the base changed, update or rebase the PR branch to trigger new builds."
        raise ValueError(message)
    return builds, dict(sha=sha, revision=revision, builds=links)


def check_windows_path(path):
    # Linux and browser captures must also be safe to check out on Windows.
    for part in path.split("/"):
        stem = part.partition(".")[0].rstrip(" ").upper()
        if (part.endswith((" ", ".")) or re.search(r'[<>:"\\|?*]', part)
                or re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]", stem)):
            raise ValueError(f"Invalid Windows path component {part!r} in capture {path!r}")


def collect_manifest(root, captures, project, backend):
    name = f"manifest_{backend}.json"
    manifest = root / name
    if manifest.is_symlink() or not manifest.is_file():
        raise ValueError(f"Missing or invalid {name}")
    marker = root / f"success_{backend}"
    if marker.is_symlink() or not marker.is_file():
        raise ValueError(f"Cannot confirm rendering succeeded for {backend}: missing or invalid {marker.name}")
    # Native and Chrome WebGPU use the same suffix. Only Chrome stores images under Chrome/.
    prefix = "Chrome/" if backend == "chrome_wgpu" else ""
    directories = tuple(f"{prefix}{directory}/" for directory in project.directories)
    suffix = f"_{backend.removeprefix('chrome_')}.png"
    for entry in load_manifest(root, name, set()).values():
        path = entry["path"]
        if not path.startswith(directories) or not path.endswith(suffix) or not path.isprintable():
            raise ValueError(f"Unexpected capture path for {name}: {path!r}")
        check_windows_path(path)
        image = root / path
        if image.resolve() != image or not image.is_file():
            raise ValueError(f"Missing or invalid capture for {name}: {path}")
        target = captures / path
        if target.exists():
            raise ValueError(f"Duplicate capture path in {name}: {path}")
        target.parent.mkdir(parents=True, exist_ok=True)
        image.rename(target)
    manifest.rename(captures / name)
    return name


def collect(project, source, windows, linux, browser, captures):
    if project not in PROJECTS:
        raise ValueError(f"Unknown golden image project: {project}")
    layout = PROJECTS[project]
    workflows = {}
    for platform, prefix, config, backends in [
        ("windows", "Windows-x64", windows, layout.windows),
        ("linux", "Linux-Clang", linux, layout.linux),
        ("emscripten", "Chrome", browser, ("chrome_wgpu",)),
    ]:
        if config == "Skip":
            continue
        if config not in ("Debug", "Release"):
            raise ValueError(f"Invalid configuration for {platform}: {config}")
        workflows[f".github/workflows/build-{platform}.yml"] = (f"{prefix}-{config}", backends)
    if not workflows:
        raise ValueError("Select at least one platform")

    repo = os.environ["GITHUB_REPOSITORY"]
    builds, result = select_builds(repo, source.strip().lower(), workflows)
    captures.mkdir()
    manifests = []
    for workflow, (config, backends) in workflows.items():
        run = builds[workflow]
        artifact = f"{layout.artifact_prefix}-{config}"
        print(f"Downloading {artifact} from {run['html_url']}", flush=True)
        result["builds"].append(f"- [{config}]({run['html_url']})")
        # Each manifest must be complete in its own artifact before combining captures.
        with tempfile.TemporaryDirectory(dir=captures.parent) as temp:
            root = Path(temp).resolve()
            download(repo, run["id"], artifact, root)
            for backend in backends:
                manifests.append(collect_manifest(root, captures, layout, backend))
    result["manifests"] = manifests
    return result


def main():
    env = os.environ
    target = env["TEST_DATA_BRANCH"]
    if not target or any(c.isspace() for c in target):
        raise ValueError("Set test-data-branch to a valid branch in DiligentTestData")
    project = env["PROJECT"]
    result = collect(project, env["SOURCE"], env["WINDOWS"], env["LINUX"], env["BROWSER"], Path("Captures"))
    short_sha = result["sha"][:12]
    result["short_sha"] = short_sha
    result["artifact"] = f"{project}Update-{short_sha}-{env['GITHUB_RUN_ATTEMPT']}"
    with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        for key, value in result.items():
            if isinstance(value, list):
                print(f"{key}<<EOF", *value, "EOF", sep="\n", file=output)
            else:
                print(f"{key}={value}", file=output)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
