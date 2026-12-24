"""Check the files and outputs handed to the publishing job."""

from contextlib import chdir, redirect_stdout
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

import prepare_update


class PrepareUpdateTest(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(chdir(root))
        self.env = dict(INPUT_DRY_RUN="false", INPUT_MODE="failed", PROJECT="Radient",
                        TEST_DATA_BRANCH="radient", BASE_SHA="a" * 40, REVISION="b" * 12,
                        MANIFESTS="manifest_vk.json", GITHUB_OUTPUT="outputs")
        self.captures = Path("Captures")
        self.references = Path("DiligentTestData/GoldenImages")
        self.bundle = Path("GoldenImageUpdate")
        self.path = "GLTF/Cube/Cube_vk.png"
        for directory in (self.captures, self.references):
            (directory / self.path).parent.mkdir(parents=True)
        Image.new("RGB", (2, 1), "red").save(self.captures / self.path)

    def prepare(self, *names, threshold=0):
        images = [{"path": name, "maxChannelError": threshold, "maxBadPixelRatio": 0} for name in names]
        (self.captures / "manifest_vk.json").write_text(json.dumps({"version": 1, "images": images}))
        with patch.dict(os.environ, self.env), redirect_stdout(None):
            prepare_update.main()
        self.report = json.loads((self.bundle / "update.json").read_text())
        return Path("outputs").read_text().splitlines()

    def summary(self, url=""):
        with patch.dict(os.environ, SUMMARY="## Radient golden images\n", DIFFERENCES_URL=url,
                        GITHUB_STEP_SUMMARY="summary.md"):
            prepare_update.write_summary()
        text = (self.bundle / "update.md").read_text(encoding="utf-8")
        self.assertEqual(text, Path("summary.md").read_text(encoding="utf-8"))
        return text

    def test_dry_run_reports_changes_without_publishing(self):
        self.env["INPUT_DRY_RUN"] = "true"
        self.assertEqual(self.prepare(self.path), ["added=1", "updated=0", "skipped=0"])
        self.assertTrue(self.report["dryRun"])
        self.assertFalse((self.bundle / "GoldenImages").exists())
        text = self.summary()
        self.assertIn(f"### Added images\n\n    {self.path}", text)
        self.assertNotIn("Download difference images", text)

    def test_preview_lists_all_changes_and_links_passed_and_failed_differences(self):
        self.env["INPUT_DRY_RUN"] = "true"
        added = "GLTF/Cube/New_vk.png"
        near = "GLTF/Cube/Near_vk.png"
        failed = "GLTF/Cube/Another_vk.png"
        for name in (added, near, failed):
            Image.new("RGB", (2, 1), "red").save(self.captures / name)
        for name in (failed, self.path):
            Image.new("RGB", (2, 1), "blue").save(self.references / name)
        Image.new("RGB", (2, 1), (254, 0, 0)).save(self.references / near)
        outputs = self.prepare(self.path, near, failed, added, threshold=1)
        self.assertIn("differences=true", outputs)
        self.assertNotIn("publish=true", outputs)
        self.assertFalse((self.bundle / "GoldenImages").exists())
        url = "https://github.com/DiligentGraphics/DiligentFX/actions/runs/123/artifacts/456"
        text = self.summary(url)
        self.assertIn(f"[Download difference images]({url})", text)
        self.assertIn(f"### Added images\n\n    {added}", text)
        self.assertIn(f"### Updated images\n\n    {failed}\n    {self.path}", text)
        self.assertNotIn(near, text)
        differences = Path("GoldenImageDifferences")
        for image in self.report["images"]:
            if image["path"] == added:
                self.assertNotIn("difference", image)
                continue
            path = Path(image["difference"])
            self.assertEqual(path.parent, Path("Passed" if image["path"] == near else "Failed"))
            self.assertTrue((differences / path).is_file())
            self.assertFalse((self.bundle / path).exists())

    def test_identical_images_need_no_approval(self):
        (self.references / self.path).write_bytes((self.captures / self.path).read_bytes())
        self.assertEqual(self.prepare(self.path), ["added=0", "updated=0", "skipped=1"])
        self.assertFalse((self.bundle / "GoldenImages").exists())
        self.assertEqual(self.summary(), "## Radient golden images\n")

    def test_tolerated_difference_is_available_without_requesting_approval(self):
        Image.new("RGB", (2, 1), (254, 0, 0)).save(self.references / self.path)
        outputs = self.prepare(self.path, threshold=1)
        self.assertIn("differences=true", outputs)
        self.assertNotIn("publish=true", outputs)
        self.assertTrue(Path("GoldenImageDifferences/Passed/Cube_vk_diff_OK_.png").is_file())
        text = self.summary("https://example.com/differences")
        self.assertIn("Download difference images", text)
        self.assertNotIn(self.path, text)

    def test_only_publish_changed_bytes_and_keep_original_checkout(self):
        same = "GLTF/Cube/Same_vk.png"
        for directory in (self.captures, self.references):
            Image.new("RGB", (2, 1), "blue").save(directory / same)
        original = (self.references / same).read_bytes()
        (self.references / self.path).write_bytes(original)
        self.assertIn("publish=true", self.prepare(self.path, same))
        self.assertEqual(self.report["baseSha"], self.env["BASE_SHA"])
        self.assertEqual(self.report["revision"], self.env["REVISION"])
        self.assertEqual((self.references / self.path).read_bytes(), original)
        changed = self.bundle / "GoldenImages"
        self.assertEqual((changed / self.path).read_bytes(), (self.captures / self.path).read_bytes())
        self.assertFalse((changed / same).exists())
        self.assertIn(f"### Updated images\n\n    {self.path}", self.summary())
        self.assertTrue(Path("GoldenImageDifferences/Failed/Cube_vk_diff_FAIL_.png").is_file())
