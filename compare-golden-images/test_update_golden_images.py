"""Exercise the standalone updater against disposable capture and reference trees."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_compare_golden_images import entry, write_png
from update_golden_images import decide_update, main


def snapshot(root):
    return {file.relative_to(root).as_posix(): file.read_bytes() for file in root.rglob("*") if file.is_file()}


class UpdateGoldenImagesTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.captures = self.root / "captures"
        self.references = self.root / "references"
        self.report = self.root / "report.json"
        self.captures.mkdir()
        self.command = ["--captures", str(self.captures), "--references", str(self.references),
                        "--report", str(self.report)]

    def manifest(self, *images, name="manifest_vk.json"):
        (self.captures / name).write_text(json.dumps({"version": 1, "images": images}), encoding="utf-8")
        self.command.extend(["--manifest", name])

    def run_cli(self, *args):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main([*self.command, *args]), 0)
        return json.loads(self.report.read_text(encoding="utf-8"))

    def assert_aborted(self, message, *args):
        before = snapshot(self.references)
        with redirect_stderr(io.StringIO()) as stderr, self.assertRaises(SystemExit) as error:
            self.run_cli(*args)
        self.assertEqual(error.exception.code, 2)
        self.assertIn(message, stderr.getvalue())
        self.assertEqual(snapshot(self.references), before)
        self.assertFalse(self.report.exists())

    def test_modes_preserve_identical_unlisted_and_unrelated_images(self):
        self.manifest(entry("same.png"), entry("near.png", 2), entry("allowed.png", 0, 0.5),
                      entry("failed.png"), entry("new/frame.png"))
        for name in ("same.png", "near.png", "allowed.png", "failed.png", "unused.png"):
            write_png(self.references / name, [(0, 0, 0), (0, 0, 0)])
        # RGB is identical, but the capture has an alpha channel and different PNG bytes.
        write_png(self.captures / "same.png", [(0, 0, 0, 0), (0, 0, 0, 255)])
        for name in ("near.png", "allowed.png", "failed.png", "new/frame.png", "unlisted.png"):
            write_png(self.captures / name, [(2, 0, 0), (0, 0, 0)])
        before = snapshot(self.references)
        captures = snapshot(self.captures)
        report = self.run_cli()
        self.assertEqual(report["mode"], "failed")
        self.assertEqual(report["summary"], {"total": 5, "added": 1, "updated": 1, "skipped": 3})
        self.assertEqual([image["action"] for image in report["images"]], ["skip", "skip", "skip", "update", "add"])
        expected = {**before, "failed.png": captures["failed.png"], "new/frame.png": captures["new/frame.png"]}
        self.assertEqual(snapshot(self.references), expected)

        report = self.run_cli("--mode", "all")
        self.assertEqual(report["summary"], {"total": 5, "added": 0, "updated": 2, "skipped": 3})
        expected.update({"near.png": captures["near.png"], "allowed.png": captures["allowed.png"]})
        self.assertEqual(snapshot(self.references), expected)
        self.assertEqual(self.run_cli("--mode", "all")["summary"]["skipped"], 5)
        self.assertEqual(snapshot(self.captures), captures)

    def test_dry_run_across_backends(self):
        native = "GLTF/Cube/Cube_vk.png"
        browser = "Chrome/GLTF/Cube/Cube_wgpu.png"
        self.manifest(entry(native), entry("Bloom_vk.png"))
        self.manifest(entry(browser), name="manifest_chrome_wgpu.json")
        names = [native, "Bloom_vk.png", browser]
        for name in names:
            write_png(self.captures / name, [(1, 2, 3)])
        preview = self.run_cli("--dry-run")
        self.assertTrue(preview["dryRun"])
        self.assertFalse(self.references.exists())
        self.assertEqual([image["path"] for image in preview["images"]], names)
        report = self.run_cli()
        self.assertFalse(report["dryRun"])
        self.assertEqual(preview["images"], report["images"])
        self.assertEqual(set(snapshot(self.references)), set(names))

        write_png(self.captures / browser, [(3, 2, 1)])
        before = snapshot(self.references)
        self.run_cli("--dry-run")
        self.assertEqual(snapshot(self.references), before)

    def test_invalid_and_resized_references_are_replaced(self):
        self.manifest(entry("corrupt.png"), entry("resized.png"))
        write_png(self.references / "resized.png", [(0, 0, 0), (0, 0, 0)])
        for name in ("corrupt.png", "resized.png"):
            write_png(self.captures / name, [(1, 2, 3)])
        # Keep IEND intact so the decoder itself raises an OSError.
        (self.references / "corrupt.png").write_bytes((self.captures / "corrupt.png").read_bytes()[8:])
        self.assertEqual(self.run_cli()["summary"]["updated"], 2)
        for name, data in snapshot(self.references).items():
            self.assertEqual(data, (self.captures / name).read_bytes())

    def test_reference_read_error_aborts_entire_update(self):
        self.manifest(entry("new.png"), entry("near.png", 2))
        reference = self.references.resolve() / "near.png"
        write_png(reference, [(0, 0, 0)])
        for name in ("new.png", "near.png"):
            write_png(self.captures / name, [(1, 0, 0)])
        before = snapshot(self.references)
        read_bytes = Path.read_bytes

        def fail_read(path):
            if path == reference:
                raise PermissionError("simulated read error")
            return read_bytes(path)

        for args in (("--dry-run",), ()):
            with self.subTest(args=args), redirect_stderr(io.StringIO()) as stderr:
                with patch.object(Path, "read_bytes", fail_read), self.assertRaises(SystemExit) as error:
                    self.run_cli(*args)
                self.assertEqual(error.exception.code, 2)
                self.assertIn("simulated read error", stderr.getvalue())
                self.assertEqual(snapshot(self.references), before)
                self.assertFalse(self.report.exists())

    def test_missing_and_corrupt_capture_abort_entire_update(self):
        self.manifest(entry("frame.png"), entry("missing.png"))
        write_png(self.captures / "frame.png", [(0, 0, 0)])
        write_png(self.references / "frame.png", [(1, 1, 1)])
        self.assert_aborted("Missing captured image")
        (self.captures / "missing.png").write_bytes(b"bad PNG")
        self.assert_aborted("Invalid captured image")
        self.assert_aborted("Invalid captured image", "--dry-run")

    def test_invalid_iend_aborts_update(self):
        self.manifest(entry("frame.png"))
        write_png(self.references / "frame.png", [(0, 0, 0)])
        capture = self.captures / "frame.png"
        write_png(capture, [(1, 2, 3)])
        png = capture.read_bytes()
        for checksum in (b"", bytes(4)):
            with self.subTest(checksum=checksum):
                capture.write_bytes(png[:-4] + checksum)
                self.assert_aborted("Invalid captured image")

    def test_installs_the_bytes_that_were_validated(self):
        self.manifest(entry("first.png"), entry("second.png"))
        first = self.captures / "first.png"
        write_png(self.references / "first.png", [(0, 0, 0)])
        write_png(first, [(1, 2, 3)])
        write_png(self.captures / "second.png", [(4, 5, 6)])
        validated = first.read_bytes()

        def overwrite_first(image, *args):
            if image["path"] == "second.png":
                first.write_bytes(b"incomplete render")
            return decide_update(image, *args)

        with patch("update_golden_images.decide_update", overwrite_first):
            self.run_cli()
        self.assertEqual(first.read_bytes(), b"incomplete render")
        self.assertEqual((self.references / "first.png").read_bytes(), validated)

    def test_missing_invalid_or_duplicate_manifest_aborts_every_backend(self):
        self.manifest(entry("frame.png"))
        write_png(self.captures / "frame.png", [(1, 2, 3)])
        name = "manifest_wgpu.json"
        self.assert_aborted(name, "--manifest", name)
        (self.captures / name).write_text("{", encoding="utf-8")
        self.assert_aborted(name, "--manifest", name)
        self.manifest(entry("Frame.PNG"), name=name)
        self.assert_aborted("duplicate capture path")
        self.assertFalse(self.references.exists())

    def test_requires_explicit_manifests(self):
        self.assert_aborted("--manifest")

    def test_existing_reference_differs_only_in_case(self):
        self.manifest(entry("scene/frame.png"))
        write_png(self.captures / "scene/frame.png", [(1, 2, 3)])
        write_png(self.references / "Scene/Frame.PNG", [(0, 0, 0)])
        self.assert_aborted("differs only in case")

    def test_unsafe_directories_and_paths(self):
        self.manifest(entry("../outside.png"))
        self.assert_aborted("Invalid relative")
        self.assert_aborted("overlap", "--references", str(self.captures / "refs"))
        self.assert_aborted("overlap", "--references", str(self.root))
        for root in (self.captures, self.references):
            self.assert_aborted("Report must be outside", "--report", str(root / "report.json"))

    def test_write_error_rolls_back_additions_and_replacements(self):
        self.manifest(entry("old.png"), entry("new.png"), entry("last.png"))
        write_png(self.references / "old.png", [(0, 0, 0)])
        for name in ("old.png", "new.png", "last.png"):
            write_png(self.captures / name, [(1, 2, 3)])
        replace = Path.replace

        def fail_last(source, target):
            if target.name == "last.png":
                raise OSError("simulated write error")
            return replace(source, target)

        with patch.object(Path, "replace", fail_last):
            self.assert_aborted("simulated write error")

    def test_rollback_continues_and_keeps_unrestored_backup(self):
        self.manifest(entry("a.png"), entry("b.png"), entry("c.png"))
        for name in ("a.png", "b.png", "c.png"):
            write_png(self.references / name, [(0, 0, 0)])
            write_png(self.captures / name, [(1, 2, 3)])
        before = snapshot(self.references)
        replace = Path.replace
        backup = None

        def fail_write_and_restore(source, target):
            nonlocal backup
            if target.name == "c.png":
                raise OSError("simulated write error")
            if target.name == "b.png" and source.read_bytes() == before["b.png"]:
                backup = source
                raise OSError("simulated restore error")
            return replace(source, target)

        with patch.object(Path, "replace", fail_write_and_restore), redirect_stderr(io.StringIO()) as stderr:
            with self.assertRaises(SystemExit) as error:
                self.run_cli()
        self.assertEqual(error.exception.code, 2)
        self.assertFalse(self.report.exists())
        self.assertEqual((self.references / "a.png").read_bytes(), before["a.png"])
        self.assertEqual((self.references / "c.png").read_bytes(), before["c.png"])
        self.assertIsNotNone(backup)
        self.assertEqual(backup.read_bytes(), before["b.png"])
        self.assertIn("simulated write error", stderr.getvalue())
        self.assertIn("simulated restore error", stderr.getvalue())
        self.assertIn("b.png", stderr.getvalue())
        self.assertIn(str(backup.parent), stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
