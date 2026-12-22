"""Exercise the command-line comparator with small, generated PNGs."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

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

    def run_cli(self, expected, *args):
        command = ["--captures", str(self.captures), "--references", str(self.references),
                   "--output", str(self.output), *args]
        with redirect_stdout(io.StringIO()) as stdout, redirect_stderr(io.StringIO()) as stderr:
            if expected == 2:
                with self.assertRaises(SystemExit) as error:
                    main(command)
                self.assertEqual(error.exception.code, expected)
                self.assertFalse((self.output / "results.json").exists())
                return stderr.getvalue()
            self.assertEqual(main(command), expected, stdout.getvalue())
        return json.loads((self.output / "results.json").read_text(encoding="utf-8"))

    def test_matching_rgb_and_ignored_alpha(self):
        self.manifest([entry()])
        write_png(self.captures / "scene/frame.png", [(1, 2, 3, 0), (4, 5, 6, 255)])
        write_png(self.references / "scene/frame.png", [(1, 2, 3), (4, 5, 6)])
        report = self.run_cli(0)
        self.assertEqual(report["summary"], {"total": 1, "passed": 1, "failed": 0})
        self.assertEqual(report["images"][0]["maxDifference"], 0)
        self.assertFalse((self.output / "differences").exists())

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
        for path in results:
            self.assertTrue((self.output / "differences" / path).is_file())
        selected = self.run_cli(0, "--manifest", "manifest_wgpu.json")
        self.assertEqual(selected["summary"]["total"], 1)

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

    def test_missing_manifest(self):
        self.assertIn("No capture manifests", self.run_cli(2))
        self.manifest([entry()])
        error = self.run_cli(2, "--manifest", "manifest_vk.json", "--manifest", "manifest_gl.json")
        self.assertIn("manifest_gl.json", error)

    def test_overlapping_directories(self):
        self.manifest([entry()])
        self.assertIn("different", self.run_cli(2, "--references", str(self.captures)))
        self.assertIn("overlaps", self.run_cli(2, "--output", str(self.captures / "out")))
        self.assertIn("overlaps", self.run_cli(2, "--output", str(self.root)))

    def test_invalid_manifests(self):
        path = self.captures / "manifest_vk.json"
        for data in ("{", "[]", '{"version": 2, "images": []}', '{"version": 1, "images": []}',
                     '{"version": 1, "images": {}}', '{"version": true, "images": [{}]}'):
            with self.subTest(data=data):
                path.write_text(data, encoding="utf-8")
                self.assertIn(path.name, self.run_cli(2))

    def test_invalid_entries(self):
        for image in (None, {}, {"path": "a.png"}, entry(threshold=-1), entry(threshold=256),
                      entry(threshold=1.5), entry(threshold=True), entry(ratio=-0.1), entry(ratio=1.1),
                      entry(ratio=float("nan")), entry(ratio="0.1"), entry(ratio=False)):
            with self.subTest(image=image):
                self.manifest([image])
                self.run_cli(2)

    def test_duplicate_paths_within_and_across_manifests(self):
        self.manifest([entry(), entry()])
        self.assertIn("duplicate", self.run_cli(2))
        self.manifest([entry()])
        self.manifest([entry("Scene/FRAME.png")], "manifest_other.json")
        self.assertIn("duplicate", self.run_cli(2))

    def test_invalid_paths(self):
        for path in ("../a.png", "/a.png", "a/../b.png", "C:/a.png", r"a\b.png", "a.jpg", "a//b.png"):
            with self.subTest(path=path):
                self.manifest([entry(path)])
                self.assertIn("Invalid relative", self.run_cli(2))
        self.assertIn("Invalid relative", self.run_cli(2, "--manifest", "../manifest.json"))


if __name__ == "__main__":
    unittest.main()
