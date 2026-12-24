"""Exercise snapshot publication against a local Git remote."""

from contextlib import chdir, contextmanager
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

[Download difference images](https://github.com/DiligentGraphics/DiligentFX/actions/runs/123/artifacts/456)

### Added images

    GLTF/Cube/Added{attempt}_vk.png

### Updated images

    GLTF/Cube/Update_vk.png
"""


def git(repo, *args):
    return subprocess.check_output(["git", *args], cwd=repo, encoding="utf-8").strip()


class PublishSnapshotTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.remote = self.root / "data.git"
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k != "GH_TOKEN"}
        env.update(GIT_ALLOW_PROTOCOL="file", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                   TEST_DATA_BRANCH="radient", PROJECT="Radient", GITHUB_REPOSITORY="DiligentGraphics/DiligentFX",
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
        cube = seed / "GoldenImages/GLTF/Cube"
        cube.mkdir(parents=True)
        (cube / "Update_vk.png").write_bytes(b"original")
        (cube / "Skip_vk.png").write_bytes(b"unchanged")
        git(seed, "add", ".")
        git(seed, "commit", "-q", "-m", "Snapshot")
        git(self.root, "clone", "-q", "--bare", seed, self.remote)

    @contextmanager
    def checkout(self, name, attempt=1, base=None):
        workspace = self.root / name
        repo = workspace / "DiligentTestData"
        git(self.root, "clone", "-q", "--depth=2", "--sparse", self.remote.as_uri(), repo)
        git(repo, "sparse-checkout", "set", "GoldenImages", "GoldenImageUpdates")
        base = base or git(repo, "rev-parse", "HEAD")

        artifact = workspace / "GoldenImageUpdate"
        (artifact / "GoldenImages/GLTF/Cube").mkdir(parents=True)
        added = f"GLTF/Cube/Added{attempt}_vk.png"
        images = [{"path": path, "action": action, "reason": reason, "manifest": "manifest_vk.json"}
                  for path, action, reason in [(added, "add", "missing reference"),
                                               ("GLTF/Cube/Update_vk.png", "update", "failed comparison"),
                                               ("GLTF/Cube/Skip_vk.png", "skip", "identical")]]
        report = {"version": 1, "mode": "failed", "dryRun": False, "images": images,
                  "revision": "abcd12345678", "project": "Radient", "branch": "radient", "baseSha": base,
                  "summary": {"total": 3, "added": 1, "updated": 1, "skipped": 1}}
        (artifact / "update.json").write_text(json.dumps(report), encoding="utf-8")
        (artifact / "update.md").write_text(SUMMARY.format(attempt=attempt), encoding="utf-8")
        for path in (added, "GLTF/Cube/Update_vk.png"):
            (artifact / "GoldenImages" / path).write_bytes(f"image{attempt}".encode())
        with chdir(workspace), patch.dict(os.environ, BASE_SHA=base, GITHUB_RUN_ATTEMPT=str(attempt)):
            yield artifact

    def publish(self):
        record = publish_snapshot.main()
        with patch.dict(os.environ, GH_TOKEN="unused"):
            publish_snapshot.push(record)

    def test_repeated_updates_amend_snapshot_and_keep_records(self):
        records = {}
        for attempt in (1, 2):
            with self.checkout(str(attempt), attempt):
                self.publish()
            self.assertEqual(git(self.remote, "rev-parse", "radient^"), self.parent)
            self.assertEqual(git(self.remote, "log", "-1", "--format=%s", "radient"), MESSAGE)
            self.assertEqual(git(self.remote, "log", "-1", "--format=%an", "radient"), "github-actions[bot]")
            self.assertEqual(git(self.remote, "show", "radient:Assets/model.bin"), "model")
            self.assertEqual(git(self.remote, "show", "radient:GoldenImages/GLTF/Cube/Skip_vk.png"), "unchanged")
            for path in (f"GLTF/Cube/Added{attempt}_vk.png", "GLTF/Cube/Update_vk.png"):
                self.assertEqual(git(self.remote, "show", f"radient:GoldenImages/{path}"), f"image{attempt}")

            names = git(self.remote, "ls-tree", "--name-only", "radient:GoldenImageUpdates").splitlines()
            current = {name: git(self.remote, "show", f"radient:GoldenImageUpdates/{name}") for name in names}
            self.assertLessEqual(records.items(), current.items())
            self.assertEqual(len(current), attempt)
            name, = current.keys() - records.keys()
            self.assertTrue(name.endswith(".md"))
            self.assertTrue(current[name].startswith(SUMMARY.format(attempt=attempt) + "\nPublished by `test-user`"))
            self.assertEqual(current[name].count("### Added images"), 1)
            self.assertEqual(current[name].count("### Updated images"), 1)
            self.assertNotIn("Skip_vk.png", current[name])
            self.assertNotIn("GoldenImages/", current[name])
            self.assertIn(f"/radient/GoldenImageUpdates/{name}", (self.root / "summary.md").read_text())
            records = current

    def test_reject_mismatched_summary_before_applying_changes(self):
        with self.checkout("mismatch") as artifact:
            summary = artifact / "update.md"
            summary.write_text(summary.read_text().replace("Update_vk.png", "Other_vk.png"))
            with self.assertRaisesRegex(ValueError, "image list"):
                publish_snapshot.main()
            self.assertEqual(git("DiligentTestData", "status", "--porcelain"), "")

    def test_snapshot_changed_while_awaiting_approval(self):
        base = git(self.remote, "rev-parse", "radient")
        with self.checkout("first"):
            self.publish()
        with self.checkout("late", 2, base):
            with self.assertRaises(ValueError):
                publish_snapshot.main()
            self.assertEqual(git("DiligentTestData", "status", "--porcelain"), "")

    def test_stale_checkout_cannot_overwrite_new_snapshot(self):
        with self.checkout("stale", 2):
            with self.checkout("first"):
                self.publish()
            winner = git(self.remote, "rev-parse", "radient")
            # A background fetch must not change the expected SHA for the push.
            git("DiligentTestData", "fetch", "-q", "origin")
            with self.assertRaises(subprocess.CalledProcessError) as error:
                self.publish()
            self.assertIn("push", error.exception.cmd)
            self.assertEqual(git(self.remote, "rev-parse", "radient"), winner)

    def test_reject_preview_and_mismatched_metadata(self):
        with self.checkout("metadata") as artifact:
            path = artifact / "update.json"
            report = json.loads(path.read_text())
            for key, value in [("dryRun", True), ("project", "Samples"), ("branch", "other"), ("baseSha", "0" * 40)]:
                with self.subTest(key=key), self.assertRaises(ValueError):
                    path.write_text(json.dumps({**report, key: value}))
                    publish_snapshot.main()

    def test_reject_traversal_and_wrong_backend(self):
        with self.checkout("paths") as artifact:
            path = artifact / "update.json"
            report = json.loads(path.read_text())
            image = report["images"][0]
            image["path"] = "GLTF/Cube/../Cube/Added1_vk.png"
            path.write_text(json.dumps(report))
            with self.assertRaises(ValueError):
                publish_snapshot.main()
            source = artifact / "GoldenImages" / image["path"]
            image["path"] = "GLTF/Cube/Added1_wgpu.png"
            source.rename(artifact / "GoldenImages" / image["path"])
            path.write_text(json.dumps(report))
            with self.assertRaises(ValueError):
                publish_snapshot.main()

    def test_reject_case_collision_with_unlisted_reference(self):
        with self.checkout("case") as artifact:
            path = artifact / "update.json"
            report = json.loads(path.read_text())
            report["images"].pop()  # Skip_vk.png is still present in the reference checkout.
            report["images"][0]["path"] = "GLTF/Cube/skip_vk.png"
            cube = artifact / "GoldenImages/GLTF/Cube"
            (cube / "Added1_vk.png").rename(cube / "skip_vk.png")
            path.write_text(json.dumps(report))
            with self.assertRaises(ValueError):
                publish_snapshot.main()

    def test_require_exact_set_of_changed_images(self):
        with self.checkout("files") as artifact:
            cube = artifact / "GoldenImages/GLTF/Cube"
            extra = cube / "Skip_vk.png"
            extra.write_bytes(b"unapproved")
            with self.assertRaises(ValueError):
                publish_snapshot.main()
            extra.unlink()
            (cube / "Update_vk.png").unlink()
            with self.assertRaises(ValueError):
                publish_snapshot.main()

    def test_reject_link_to_file_outside_artifact(self):
        with self.checkout("symlink") as artifact:
            image = artifact / "GoldenImages/GLTF/Cube/Added1_vk.png"
            image.unlink()
            try:
                image.symlink_to(self.root / "seed/Assets/model.bin")
            except OSError as error:
                self.skipTest(f"Cannot create a symbolic link: {error}")
            with self.assertRaises(ValueError):
                publish_snapshot.main()
