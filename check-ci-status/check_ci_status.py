"""Check individual CI jobs after a partial matrix rerun."""

import json
import os
import subprocess
import sys


def list_jobs(repo, run_id):
    endpoint = f"repos/{repo}/actions/runs/{run_id}/jobs?filter=all&per_page=100"
    pages = json.loads(subprocess.check_output(["gh", "api", "--paginate", "--slurp", endpoint]))
    jobs = [job for page in pages for job in page["jobs"]]
    if not pages or len(jobs) != pages[0]["total_count"]:
        raise ValueError("Incomplete workflow job list")
    return jobs


def check_jobs(jobs, check_run_id, expected):
    if expected < 1:
        raise ValueError("expected-jobs must be positive")

    # A partial rerun can leave failures in configurations that were not retried.
    latest = {}
    seen = set()
    for job in jobs:
        name, attempt = job["name"], job["run_attempt"]
        if (name, attempt) in seen:
            raise ValueError(f"Ambiguous job name '{name}' in attempt {attempt}")
        seen.add((name, attempt))
        if name not in latest or attempt > latest[name]["run_attempt"]:
            latest[name] = job

    # Identify the status job by its check run, then exclude its entire history.
    current = next((job for job in latest.values()
                    if (job.get("check_run_url") or "").endswith(f"/{check_run_id}")), None)
    if current is None:
        raise ValueError("Could not identify the current status job")
    del latest[current["name"]]

    required = [job for job in latest.values() if job["conclusion"] != "skipped"]
    errors = []
    if len(required) != expected:
        errors.append(f"Expected {expected} non-skipped jobs, found {len(required)}")
    for job in required:
        if job["conclusion"] != "success":
            errors.append(f"{job['name']} (attempt {job['run_attempt']}) {job['conclusion'] or job['status']}")
    if errors:
        raise ValueError("\n".join(errors))


if __name__ == "__main__":
    try:
        env = os.environ
        jobs = list_jobs(env["GITHUB_REPOSITORY"], env["GITHUB_RUN_ID"])
        check_jobs(jobs, int(env["CHECK_RUN_ID"]), int(env["EXPECTED_JOBS"]))
        print(f"All {env['EXPECTED_JOBS']} required jobs passed.")
    except (KeyError, ValueError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
