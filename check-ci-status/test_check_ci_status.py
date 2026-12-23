import json
import subprocess
import unittest
from unittest.mock import patch

from check_ci_status import check_jobs, list_jobs


def job(name, attempt, conclusion, check_id=1):
    return {
        "name": name,
        "run_attempt": attempt,
        "conclusion": conclusion,
        "status": "completed" if conclusion else "in_progress",
        "check_run_url": f"https://api.github.com/repos/org/repo/check-runs/{check_id}",
    }


class CheckStatusTests(unittest.TestCase):
    def setUp(self):
        self.status = [job("CI Status", 1, "failure"), job("CI Status", 2, None, 42)]

    def test_partial_rerun_keeps_other_failures(self):
        jobs = [
            job("Debug / compare", 2, "success"),
            job("Release / compare", 1, "failure"),
            job("Debug / compare", 1, "failure"),
        ]
        with self.assertRaisesRegex(ValueError, r"Release / compare \(attempt 1\) failure") as error:
            check_jobs(jobs + self.status, 42, 2)
        self.assertNotIn("Debug", str(error.exception))

        jobs.extend([job("Release / compare", 3, "success"), job("CI Status", 3, None, 43)])
        check_jobs(jobs + self.status, 43, 2)

    def test_missing_or_skipped_required_job(self):
        jobs = self.status + [job("build", 1, "success"), job("optional", 1, "skipped")]
        check_jobs(jobs, 42, 1)
        with self.assertRaisesRegex(ValueError, "Expected 2 non-skipped jobs, found 1"):
            check_jobs(jobs, 42, 2)
        jobs.extend([job("compare", 1, "success"), job("compare", 2, "skipped")])
        with self.assertRaisesRegex(ValueError, "Expected 2 non-skipped jobs, found 1"):
            check_jobs(jobs, 42, 2)

    def test_latest_result_must_succeed(self):
        for result in ("failure", "cancelled", "timed_out", None):
            with self.subTest(result=result), self.assertRaisesRegex(ValueError, "build .*" + (result or "in_progress")):
                check_jobs(self.status + [job("build", 1, "success"), job("build", 2, result)], 42, 1)

    def test_ambiguous_or_missing_job_identity(self):
        jobs = self.status + [job("build", 1, "success")]
        with self.assertRaisesRegex(ValueError, "Ambiguous job name"):
            check_jobs(jobs + [job("build", 1, "failure")], 42, 1)
        with self.assertRaisesRegex(ValueError, "current status job"):
            check_jobs(jobs, 2, 1)
        with self.assertRaisesRegex(ValueError, "positive"):
            check_jobs(self.status, 42, 0)

    @patch("subprocess.check_output")
    def test_all_attempts_and_pages_are_required(self, gh):
        pages = [{"total_count": 2, "jobs": [item]} for item in self.status]
        gh.return_value = json.dumps(pages)
        self.assertEqual(list_jobs("org/repo", 7), self.status)
        gh.assert_called_once_with(["gh", "api", "--paginate", "--slurp",
                                    "repos/org/repo/actions/runs/7/jobs?filter=all&per_page=100"])
        gh.return_value = json.dumps(pages[:1])
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            list_jobs("org/repo", 7)
        gh.side_effect = subprocess.CalledProcessError(1, "gh")
        with self.assertRaises(subprocess.CalledProcessError):
            list_jobs("org/repo", 7)
