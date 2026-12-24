"""Exercise the command-line comparator with small, generated PNGs."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from compare_golden_images import main


def entry(path="scene/frame.png", threshold=0, ratio=0):
    return {"path": path, "maxChannelError": threshold, "maxBadPixelRatio": ratio}


def write_png(path, pixels):
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGBA" if len(pixels[0]) == 4 else "RGB", (len(pixels), 1))
    image.putdata(pixels)
    image.save(path)


class CompareGoldenImagesTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.captures = self.root / "captures"
        self.references = self.root / "references"
        self.output = self.root / "results"
        self.captures.mkdir()
        self.references.mkdir()

    def manifest(self, images, name="manifest_vk.json"):
        (self.captures / name).write_text(json.dumps({"version": 1, "images": images}), encoding="utf-8")

    def run_cli(self, expected, *args, expect_report=True):
        command = ["--captures", str(self.captures), "--references", str(self.references),
                   "--output", str(self.output), *args]
        with redirect_stdout(io.StringIO()) as stdout, redirect_stderr(io.StringIO()) as stderr:
            if not expect_report:
                with self.assertRaises(SystemExit) as error:
                    main(command)
                self.assertEqual(error.exception.code, expected)
                self.assertFalse((self.output / "results.json").exists())
                return stderr.getvalue()
            status = main(command)
            self.stdout = stdout.getvalue()
            self.stderr = stderr.getvalue()
            self.assertEqual(status, expected, self.stdout + self.stderr)
        return json.loads((self.output / "results.json").read_text(encoding="utf-8"))

    def manifest_error(self, *args):
        report = self.run_cli(2, *args)
        self.assertEqual(report["images"], [])
        error, = report["manifestErrors"]
        return error

    @patch.dict("os.environ", GITHUB_ACTIONS="true", NO_COLOR="")
    def test_log_highlights_differences_and_recaps_only_failures(self):
        self.manifest([entry("match.png"), entry("near.png", 1), entry("bad.png"), entry("missing.png")])
        for name, red in (("match.png", 0), ("near.png", 1), ("bad.png", 2)):
            write_png(self.references / name, [(0, 0, 0)])
            write_png(self.captures / name, [(red, 0, 0)])

        self.run_cli(1)
        self.assertTrue(self.stdout.startswith("[PASS] match.png\n"))
        self.assertIn("\033[33m[DIFF] near.png\033[0m", self.stdout)
        self.assertIn("1 differing pixel, max error 1", self.stdout)
        self.assertIn("1 bad pixel (0 allowed), max error 2", self.stdout)
        self.assertIn("Missing captured image", self.stdout)
        details, recap = self.stdout.split("Failed images:")
        self.assertIn("\033[31mCompared 4 images\033[0m", details)
        self.assertIn("1 identical", details)
        self.assertIn("1 within tolerance", details)
        self.assertIn("2 failed", details)
        for name in ("bad.png", "missing.png"):
            line = f"\033[31m[FAIL] {name}\033[0m"
            self.assertIn(line, details)
            self.assertIn(line, recap)
        self.assertNotIn("match.png", recap)
        self.assertNotIn("near.png", recap)

    @patch.dict("os.environ", GITHUB_ACTIONS="true", NO_COLOR="")
    def test_log_summary_color_and_plain_output(self):
        self.manifest([entry(ratio=0.5)])
        write_png(self.references / "scene/frame.png", [(0, 0, 0), (0, 0, 0)])
        write_png(self.captures / "scene/frame.png", [(1, 0, 0), (0, 0, 0)])
        self.run_cli(0)
        self.assertIn("\033[32mCompared 1 image\033[0m", self.stdout)
        self.assertIn("1 differing pixel (1 bad, 1 allowed)", self.stdout)
        self.assertNotIn("Failed images", self.stdout)
        for settings in ({"NO_COLOR": "1"}, {"GITHUB_ACTIONS": "false"}):
            with self.subTest(settings=settings), patch.dict("os.environ", settings):
                self.run_cli(0)
                self.assertIn("[DIFF] scene/frame.png", self.stdout)
                self.assertNotIn("\033", self.stdout)

        self.run_cli(2, "--manifest", "manifest_vk.json", "--manifest", "missing.json")
        self.assertIn("\033[31m[FAIL] missing.json", self.stderr)
        self.assertIn("\033[31mCompared 1 image\033[0m", self.stdout)
        self.assertIn("Failed manifests:", self.stdout)
        self.assertIn("[FAIL] missing.json", self.stdout)
        self.assertNotIn("Failed images", self.stdout)

    def test_matching_rgb_and_ignored_alpha(self):
        self.manifest([entry()])
        write_png(self.captures / "scene/frame.png", [(1, 2, 3, 0), (4, 5, 6, 255)])
        write_png(self.references / "scene/frame.png", [(1, 2, 3), (4, 5, 6)])
        report = self.run_cli(0)
        self.assertEqual(report["summary"], {"total": 1, "passed": 1, "failed": 0})
        self.assertEqual(report["images"][0]["maxDifference"], 0)
        self.assertNotIn("difference", report["images"][0])
        self.assertEqual(list(self.output.iterdir()), [self.output / "results.json"])

    def test_within_channel_threshold_writes_ok_difference(self):
        self.manifest([entry(threshold=2)])
        write_png(self.references / "scene/frame.png", [(0, 0, 0), (0, 0, 0)])
        write_png(self.captures / "scene/frame.png", [(1, 2, 0), (0, 0, 0)])
        image, = self.run_cli(0)["images"]
        self.assertEqual(image["badPixels"], 0)
        self.assertEqual(image["toleratedPixels"], 1)
        self.assertEqual(image["maxDifference"], 2)
        self.assertEqual(image["difference"], "Passed/frame_diff_OK_.png")
        with Image.open(self.output / image["difference"]) as diff:
            self.assertEqual(diff.getpixel((0, 1)), (1, 2, 0))

    def test_thresholds_and_core_difference_layout(self):
        # Pixel 0 is at the channel limit. Pixel 1 exceeds it in multiple channels.
        reference = [(3, 4, 5), (255, 20, 3)]
        actual = [(5, 3, 5), (0, 17, 19)]
        self.manifest([entry("accepted.png", 2, 0.5), entry("failed.png", 2, 0.49)])
        for name in ("accepted.png", "failed.png"):
            write_png(self.references / name, reference)
            write_png(self.captures / name, actual)
        report = self.run_cli(1)
        self.assertEqual(report["summary"], {"total": 2, "passed": 1, "failed": 1})
        accepted, failed = report["images"]
        self.assertTrue(accepted["passed"])
        self.assertFalse(failed["passed"])
        self.assertEqual(accepted["difference"], "Passed/accepted_diff_OK_.png")
        self.assertEqual(failed["difference"], "Failed/failed_diff_FAIL_.png")
        for result in report["images"]:
            self.assertEqual(result["badPixels"], 1)
            self.assertEqual(result["toleratedPixels"], 1)
            self.assertEqual(result["maxDifference"], 255)
            with Image.open(self.output / result["difference"]) as diff:
                self.assertEqual(diff.size, (4, 2))
                self.assertEqual([diff.getpixel((x, 0)) for x in range(4)], reference + actual)
                self.assertEqual([diff.getpixel((x, 1)) for x in range(4)],
                                 [(2, 1, 0), (255, 3, 16), (32, 16, 0), (255, 48, 255)])

    def test_float32_ratio_boundary(self):
        # Core promotes the float32 ratio to double before multiplication.
        # 10000 * float32(0.0001) is just below one, so one bad pixel fails.
        self.manifest([entry("a.png", 0, 0.0001), entry("b.png", 0, 0.00010001)])
        for name in ("a.png", "b.png"):
            Image.new("RGB", (100, 100)).save(self.references / name)
            actual = Image.new("RGB", (100, 100))
            actual.putpixel((99, 99), (0, 0, 1))
            actual.save(self.captures / name)
        results = self.run_cli(1)["images"]
        self.assertEqual([r["maxBadPixels"] for r in results], [0, 1])
        self.assertEqual([r["passed"] for r in results], [False, True])

    def test_multiple_manifests_keep_paths_and_individual_limits(self):
        first = entry("GLTF/A/A_wgpu.png", 255)
        second = entry("Chrome/GLTF/A/A_wgpu.png", 0)
        self.manifest([first], "manifest_wgpu.json")
        self.manifest([second], "manifest_chrome_wgpu.json")
        for image in (first, second):
            write_png(self.references / image["path"], [(0, 0, 0)])
            write_png(self.captures / image["path"], [(0, 255, 1)])
        report = self.run_cli(1)
        results = {r["path"]: r for r in report["images"]}
        self.assertTrue(results[first["path"]]["passed"])
        self.assertFalse(results[second["path"]]["passed"])
        self.assertEqual(results[first["path"]]["difference"], "Passed/A_wgpu_diff_OK_.png")
        self.assertEqual(results[second["path"]]["difference"], "Failed/A_wgpu_Chrome_diff_FAIL_.png")
        for image in results.values():
            self.assertTrue((self.output / image["difference"]).is_file())
        selected = self.run_cli(0, "--manifest", "manifest_wgpu.json")
        self.assertEqual(selected["summary"]["total"], 1)

    def test_flat_differences_keep_each_image_with_the_same_filename(self):
        names = ["GLTF/A/A_wgpu.png", "Chrome/GLTF/A/A_wgpu.png", "PostEffects/A/a_wgpu.png",
                 "Other/A_wgpu_2.png"]
        self.manifest([entry(name) for name in names])
        for value, name in enumerate(names, 1):
            write_png(self.references / name, [(0, 0, 0)])
            write_png(self.captures / name, [(value, 0, 0)])

        images = self.run_cli(1)["images"]
        self.assertEqual(len({image["difference"].casefold() for image in images}), len(names))
        for value, image in enumerate(images, 1):
            path = Path(image["difference"])
            self.assertEqual(path.parent, Path("Failed"))
            with Image.open(self.output / path) as diff:
                self.assertEqual(diff.getpixel((1, 0)), (value, 0, 0))

    def test_missing_or_corrupt_images_and_size_mismatch_do_not_stop_comparison(self):
        names = ["missing.png", "new.png", "corrupt.png", "bad_ref.png", "size.png", "good.png"]
        self.manifest([entry(name) for name in names])
        for name in names:
            if name != "missing.png":
                write_png(self.captures / name, [(1, 2, 3)])
            if name != "new.png":
                write_png(self.references / name, [(1, 2, 3)])
        (self.captures / "corrupt.png").write_bytes(b"broken")
        (self.references / "bad_ref.png").write_bytes(b"broken")
        write_png(self.references / "size.png", [(1, 2, 3), (1, 2, 3)])
        report = self.run_cli(1)
        self.assertEqual(report["summary"], {"total": 6, "passed": 1, "failed": 5})
        for result, message in zip(report["images"], ["Missing captured", "Missing reference",
                                                     "Invalid captured", "Invalid reference", "Dimension mismatch"]):
            self.assertIn(message, result["error"])
        self.assertTrue(report["images"][-1]["passed"])

    def test_incomplete_iend_fails_even_when_pixels_match(self):
        self.manifest([entry("frame.png")])
        write_png(self.captures / "frame.png", [(1, 2, 3)])
        reference = self.references / "frame.png"
        reference.write_bytes((self.captures / "frame.png").read_bytes()[:-4])
        result, = self.run_cli(1)["images"]
        self.assertIn("Invalid reference image", result["error"])

    def test_missing_manifest_does_not_hide_other_backends(self):
        for backend in ("d3d11", "d3d12"):
            path = f"frame_{backend}.png"
            self.manifest([entry(path)], f"manifest_{backend}.json")
            write_png(self.references / path, [(0, 0, 0)])
            write_png(self.captures / path, [(1 if backend == "d3d12" else 0, 0, 0)])

        report = self.run_cli(2, "--manifest", "manifest_d3d11.json", "--manifest", "manifest_wgpu.json",
                              "--manifest", "manifest_d3d12.json")
        self.assertEqual(report["summary"], {"total": 2, "passed": 1, "failed": 1})
        error, = report["manifestErrors"]
        self.assertEqual(error["manifest"], "manifest_wgpu.json")
        self.assertTrue(error["error"])
        passed, failed = report["images"]
        self.assertTrue(passed["passed"])
        self.assertEqual(failed["path"], "frame_d3d12.png")
        self.assertTrue((self.output / failed["difference"]).is_file())

    def test_rejected_manifests_do_not_reserve_paths(self):
        (self.captures / "manifest_a.json").write_text("{", encoding="utf-8")
        self.manifest([entry("FRAME.png"), entry(threshold=-1)], "manifest_b.json")
        self.manifest([entry("frame.png")], "manifest_c.json")
        for directory in (self.captures, self.references):
            write_png(directory / "frame.png", [(1, 2, 3)])

        report = self.run_cli(2)
        self.assertEqual(report["summary"], {"total": 1, "passed": 1, "failed": 0})
        self.assertEqual(report["images"][0]["manifest"], "manifest_c.json")
        self.assertEqual([e["manifest"] for e in report["manifestErrors"]], ["manifest_a.json", "manifest_b.json"])

    def test_no_manifests(self):
        self.assertIn("No capture manifests", self.run_cli(2, expect_report=False))
        error = self.manifest_error("--manifest", "manifest_missing.json")
        self.assertEqual(error["manifest"], "manifest_missing.json")

    def test_overlapping_directories(self):
        self.manifest([entry()])
        self.assertIn("different", self.run_cli(2, "--references", str(self.captures), expect_report=False))
        self.assertIn("overlaps", self.run_cli(2, "--output", str(self.captures / "out"), expect_report=False))
        self.assertIn("overlaps", self.run_cli(2, "--output", str(self.root), expect_report=False))

    def test_invalid_manifests(self):
        path = self.captures / "manifest_vk.json"
        for data in ("{", "[]", '{"version": 2, "images": []}', '{"version": 1, "images": []}',
                     '{"version": 1, "images": {}}', '{"version": true, "images": [{}]}'):
            with self.subTest(data=data):
                path.write_text(data, encoding="utf-8")
                self.assertEqual(self.manifest_error()["manifest"], path.name)

    def test_invalid_entries(self):
        for image in (None, {}, {"path": "a.png"}, entry(threshold=-1), entry(threshold=256),
                      entry(threshold=1.5), entry(threshold=True), entry(ratio=-0.1), entry(ratio=1.1),
                      entry(ratio=float("nan")), entry(ratio="0.1"), entry(ratio=False)):
            with self.subTest(image=image):
                self.manifest([image])
                self.manifest_error()

    def test_duplicate_paths_within_and_across_manifests(self):
        self.manifest([entry(), entry()])
        self.assertIn("duplicate", self.manifest_error()["error"])
        self.manifest([entry()])
        self.manifest([entry("Scene/FRAME.png")], "manifest_other.json")
        report = self.run_cli(2, "--manifest", "manifest_vk.json", "--manifest", "manifest_other.json")
        error, = report["manifestErrors"]
        self.assertEqual(error["manifest"], "manifest_other.json")
        self.assertIn("duplicate", error["error"])
        image, = report["images"]
        self.assertEqual(image["manifest"], "manifest_vk.json")

    def test_invalid_paths(self):
        for path in ("../a.png", "/a.png", "a/../b.png", "C:/a.png", r"a\b.png", "a.jpg", "a//b.png"):
            with self.subTest(path=path):
                self.manifest([entry(path)])
                self.assertIn("Invalid relative", self.manifest_error()["error"])
        self.assertIn("Invalid relative", self.manifest_error("--manifest", "../manifest.json")["error"])


if __name__ == "__main__":
    unittest.main()
