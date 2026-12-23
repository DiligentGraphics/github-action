"""Exercise snapshot publication against a local Git remote."""

from contextlib import chdir
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import publish_snapshot


MESSAGE = "Update Radient golden images for DiligentFX abcd12345678"
SUMMARY = """## Radient golden images

- [DiligentGraphics/DiligentFX commit `abcd12345678`](https://github.com/DiligentGraphics/DiligentFX/commit/abcd12345678)
- [Linux Release](https://github.com/DiligentGraphics/DiligentFX/actions/runs/122)
- [Update run and report](https://github.com/DiligentGraphics/DiligentFX/actions/runs/123/attempts/{attempt})

Update in `failed` mode

| Added | Updated | Skipped |
| ---: | ---: | ---: |
| 1 | 1 | 1 |
"""


def git(repo, *args):
    return subprocess.check_output(["git", *args], cwd=repo, encoding="utf-8").strip()


class PublishSnapshotTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.remote = self.root / "data.git"
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_ALLOW_PROTOCOL="file", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                   TEST_DATA_BRANCH="radient", GH_TOKEN="unused", COMMIT_MESSAGE=MESSAGE,
                   GITHUB_RUN_ID="123", GITHUB_ACTOR="test-user", GITHUB_TRIGGERING_ACTOR="test-user",
                   GITHUB_STEP_SUMMARY=str(self.root / "summary.md"))
        self.enterContext(patch.dict(os.environ, env, clear=True))

        seed = self.root / "seed"
        git(self.root, "init", "-q", "-b", "radient", seed)
        git(seed, "config", "user.name", "Original author")
        git(seed, "config", "user.email", "original@example.com")
        git(seed, "commit", "-q", "--allow-empty", "-m", "Initial")
        self.parent = git(seed, "rev-parse", "HEAD")
        (seed / "Assets").mkdir()
        (seed / "Assets/model.bin").write_bytes(b"model")
        (seed / "GoldenImages/Cube").mkdir(parents=True)
        (seed / "GoldenImages/Cube/Update.png").write_bytes(b"original")
        (seed / "GoldenImages/Cube/Skip.png").write_bytes(b"unchanged")
        git(seed, "add", ".")
        git(seed, "commit", "-q", "-m", "Snapshot")
        git(self.root, "clone", "-q", "--bare", seed, self.remote)

    def checkout(self, name):
        workspace = self.root / name
        repo = workspace / "DiligentTestData"
        git(self.root, "clone", "-q", "--depth=2", "--sparse", self.remote.as_uri(), repo)
        git(repo, "sparse-checkout", "set", "GoldenImages", "GoldenImageUpdates")
        return workspace

    def publish(self, workspace, attempt):
        with chdir(workspace):
            added = f"Cube/Added{attempt}.png"
            images = [{"path": path, "action": action, "reason": reason, "manifest": "manifest_vk.json"}
                      for path, action, reason in [(added, "add", "missing reference"),
                                                   ("Cube/Update.png", "update", "failed comparison"),
                                                   ("Cube/Skip.png", "skip", "identical")]]
            report = {"version": 1, "mode": "failed", "dryRun": False, "images": images,
                      "summary": {"total": 3, "added": 1, "updated": 1, "skipped": 1}}
            Path("update.json").write_text(json.dumps(report), encoding="utf-8")
            Path("update.md").write_text(SUMMARY.format(attempt=attempt), encoding="utf-8")
            for path in (added, "Cube/Update.png"):
                (Path("DiligentTestData/GoldenImages") / path).write_bytes(f"image{attempt}".encode())
            os.environ["GITHUB_RUN_ATTEMPT"] = str(attempt)
            publish_snapshot.main()

    def test_repeated_updates_amend_snapshot_and_keep_records(self):
        records = {}
        for attempt in (1, 2):
            self.publish(self.checkout(str(attempt)), attempt)
            self.assertEqual(git(self.remote, "rev-parse", "radient^"), self.parent)
            self.assertEqual(git(self.remote, "log", "-1", "--format=%s", "radient"), MESSAGE)
            self.assertEqual(git(self.remote, "log", "-1", "--format=%an", "radient"), "github-actions[bot]")
            self.assertEqual(git(self.remote, "show", "radient:Assets/model.bin"), "model")
            self.assertEqual(git(self.remote, "show", "radient:GoldenImages/Cube/Skip.png"), "unchanged")
            for path in (f"Cube/Added{attempt}.png", "Cube/Update.png"):
                self.assertEqual(git(self.remote, "show", f"radient:GoldenImages/{path}"), f"image{attempt}")

            names = git(self.remote, "ls-tree", "--name-only", "radient:GoldenImageUpdates").splitlines()
            current = {name: git(self.remote, "show", f"radient:GoldenImageUpdates/{name}") for name in names}
            self.assertLessEqual(records.items(), current.items())
            self.assertEqual(len(current), attempt)
            name, = current.keys() - records.keys()
            self.assertTrue(name.endswith(".md"))
            self.assertIn(SUMMARY.format(attempt=attempt).strip(), current[name])
            for text in ("test-user", f"### Added images\n\n    Cube/Added{attempt}.png",
                         "### Updated images\n\n    Cube/Update.png"):
                self.assertIn(text, current[name])
            self.assertNotIn("Skip.png", current[name])
            self.assertNotIn("GoldenImages/", current[name])
            self.assertIn(f"/radient/GoldenImageUpdates/{name}", (self.root / "summary.md").read_text())
            records = current

    def test_stale_checkout_cannot_overwrite_new_snapshot(self):
        stale = self.checkout("stale")
        self.publish(self.checkout("first"), 1)
        winner = git(self.remote, "rev-parse", "radient")
        # A background fetch must not change the expected SHA for the push.
        git(stale / "DiligentTestData", "fetch", "-q", "origin")
        with self.assertRaises(subprocess.CalledProcessError) as error:
            self.publish(stale, 2)
        self.assertIn("push", error.exception.cmd)
        self.assertEqual(git(self.remote, "rev-parse", "radient"), winner)
