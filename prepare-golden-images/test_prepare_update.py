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

    def prepare(self, *names):
        images = [{"path": name, "maxChannelError": 0, "maxBadPixelRatio": 0} for name in names]
        (self.captures / "manifest_vk.json").write_text(json.dumps({"version": 1, "images": images}))
        with patch.dict(os.environ, self.env), redirect_stdout(None):
            prepare_update.main()
        self.report = json.loads((self.bundle / "update.json").read_text())
        return Path("outputs").read_text().splitlines()

    def test_dry_run_reports_changes_without_publishing(self):
        self.env["INPUT_DRY_RUN"] = "true"
        self.assertEqual(self.prepare(self.path), ["added=1", "updated=0", "skipped=0"])
        self.assertTrue(self.report["dryRun"])
        self.assertFalse((self.bundle / "GoldenImages").exists())

    def test_identical_images_need_no_approval(self):
        (self.references / self.path).write_bytes((self.captures / self.path).read_bytes())
        self.assertEqual(self.prepare(self.path), ["added=0", "updated=0", "skipped=1"])
        self.assertFalse((self.bundle / "GoldenImages").exists())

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
