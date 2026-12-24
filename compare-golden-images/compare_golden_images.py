"""Compare PNG captures against golden images using version 1 capture manifests."""

import argparse
from io import BytesIO
import json
import os
from pathlib import Path
import struct
import sys

from PIL import Image, ImageChops


RED = "\033[31m"
GREEN = "\033[32m"
YELLOW = "\033[33m"

# IEND always has zero length and the same CRC. Pillow's verify() stops before its CRC.
PNG_IEND = b"\x00\x00\x00\x00IEND\xae\x42\x60\x82"


def log(message, color, *, file=None):
    stream = file or sys.stdout
    if not os.getenv("NO_COLOR") and (os.getenv("GITHUB_ACTIONS") == "true" or stream.isatty()):
        message = f"{color}{message}\033[0m"
    print(message, file=stream)


def log_image(image):
    if image.get("maxDifference") == 0:
        print(f"[PASS] {image['path']}")
        return

    status, color = ("DIFF", YELLOW) if image["passed"] else ("FAIL", RED)
    log(f"[{status}] {image['path']}", color)
    if "error" in image:
        log(f"       {image['error']}", color)
        return

    bad = image["badPixels"]
    allowed = image["maxBadPixels"]
    if image["passed"]:
        count = image["toleratedPixels"] + bad
        detail = f"{count} differing pixel{'s' if count != 1 else ''}"
        if bad:
            detail += f" ({bad} bad, {allowed} allowed)"
    else:
        detail = f"{bad} bad pixel{'s' if bad != 1 else ''} ({allowed} allowed)"
    log(f"       {detail}, max error {image['maxDifference']}", color)


def log_summary(summary, images, manifest_errors):
    color = RED if summary["failed"] or manifest_errors else GREEN
    total = summary["total"]
    identical = sum(image.get("maxDifference") == 0 for image in images)
    print()
    log(f"Compared {total} image{'s' if total != 1 else ''}", color)
    log(f"  {identical:4} identical", color)
    log(f"  {summary['passed'] - identical:4} within tolerance", color)
    log(f"  {summary['failed']:4} failed", color)
    if summary["failed"]:
        print()
        log("Failed images:", RED)
        for image in images:
            if not image["passed"]:
                log(f"[FAIL] {image['path']}", RED)
    if manifest_errors:
        print()
        log("Failed manifests:", RED)
        for error in manifest_errors:
            log(f"[FAIL] {error['manifest']}", RED)


def check_path(name, suffix):
    """Manifests use relative, slash-separated paths on every platform."""
    if (not isinstance(name, str) or not name.lower().endswith(suffix)
            or any(c in name for c in ("\\", ":", "\0"))
            or any(part in ("", ".", "..") for part in name.split("/"))):
        raise ValueError(f"Invalid relative {suffix} path: {name!r}")


def under(root, name):
    path = root / name
    if not path.resolve().is_relative_to(root):
        raise ValueError(f"Path escapes {root}: {name}")
    return path


def load_manifest(captures, name, seen):
    check_path(name, ".json")
    manifest = json.loads(under(captures, name).read_text(encoding="utf-8"))
    if (not isinstance(manifest, dict) or type(manifest.get("version")) is not int
            or manifest["version"] != 1):
        raise ValueError("expected a version 1 manifest")
    images = manifest.get("images")
    if not isinstance(images, list) or not images:
        raise ValueError("expected a nonempty images array")

    entries = {}
    for index, image in enumerate(images):
        where = f"images[{index}]"
        if not isinstance(image, dict):
            raise ValueError(f"{where}: expected an object")
        path = image.get("path")
        check_path(path, ".png")
        key = path.casefold()
        if key in seen or key in entries:
            raise ValueError(f"{where}: duplicate capture path {path}")

        threshold = image.get("maxChannelError")
        ratio = image.get("maxBadPixelRatio")
        if type(threshold) is not int or not 0 <= threshold <= 255:
            raise ValueError(f"{where}: maxChannelError must be an integer in [0, 255]")
        if type(ratio) not in (int, float) or not 0 <= ratio <= 1:
            raise ValueError(f"{where}: maxBadPixelRatio must be a number in [0, 1]")

        # Core stores the ratio as a float, then multiplies in double precision.
        ratio = struct.unpack("f", struct.pack("f", ratio))[0]
        entries[key] = {"manifest": name, "path": path, "maxChannelError": threshold,
                        "maxBadPixelRatio": ratio}
    return entries


def load_plan(captures, manifests):
    if not manifests:
        manifests = sorted(path.name for path in captures.glob("manifest_*.json"))
    if not manifests:
        raise ValueError(f"No capture manifests found in {captures}")

    plan = {}
    errors = []
    for name in manifests:
        try:
            # An invalid manifest must not reserve paths used by a later backend.
            plan.update(load_manifest(captures, name, plan))
        except (OSError, ValueError, RecursionError) as error:
            errors.append({"manifest": name, "error": str(error)})
            log(f"[FAIL] {name}: {error}", RED, file=sys.stderr)
    return plan.values(), errors


def read_png(root, name, role):
    """Return the decoded RGB image and the exact PNG bytes that were validated."""
    # The updater can replace a corrupt reference, but must abort on a read error.
    try:
        data = under(root, name).read_bytes()
    except FileNotFoundError as error:
        raise FileNotFoundError(f"Missing {role} image: {name}") from error

    try:
        if not data.endswith(PNG_IEND):
            raise ValueError(f"Missing or invalid IEND chunk in {name}")
        with Image.open(BytesIO(data), formats=["PNG"]) as image:
            image.verify()
        with Image.open(BytesIO(data), formats=["PNG"]) as image:
            return image.convert("RGB"), data
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as error:
        raise ValueError(f"Invalid {role} image: {error}") from error


def write_difference(path, reference, actual, delta):
    """Match Core's four-panel report, including differences within tolerance."""
    width, height = reference.size
    report = Image.new("RGB", (2 * width, 2 * height))
    report.paste(reference, (0, 0))
    report.paste(actual, (width, 0))
    report.paste(delta, (0, height))
    report.paste(delta.point(lambda value: min(value * 16, 255)), (width, height))
    path.parent.mkdir(parents=True, exist_ok=True)
    report.save(path, format="PNG")


class DifferenceWriter:
    """Keep each result folder flat without overwriting another test's image."""

    def __init__(self, root):
        self.root = root
        self.names = set()

    def write(self, name, passed, reference, actual, delta):
        folder, status = ("Passed", "OK") if passed else ("Failed", "FAIL")
        stem = Path(name).stem
        # Chrome and native WebGPU captures have the same filename.
        if name.startswith("Chrome/"):
            stem += "_Chrome"
        base = stem
        index = 1
        while stem.casefold() in self.names:
            index += 1
            stem = f"{base}_{index}"
        self.names.add(stem.casefold())
        relative = f"{folder}/{stem}_diff_{status}_.png"
        write_difference(under(self.root, relative), reference, actual, delta)
        return relative


def compare_pixels(entry, actual, reference):
    """Return the comparison statistics and the RGB difference, if any."""
    if reference.size != actual.size:
        raise ValueError(f"Dimension mismatch: expected {reference.width}x{reference.height}, "
                         f"captured {actual.width}x{actual.height}")

    pixels = actual.width * actual.height
    allowed = int(pixels * entry["maxBadPixelRatio"])
    delta = ImageChops.difference(reference, actual)
    result = {"pixelCount": pixels, "maxBadPixels": allowed, "badPixels": 0,
              "toleratedPixels": 0, "maxDifference": 0, "passed": True}
    if delta.getbbox() is None:
        return result, None

    # Count each pixel once, using the largest absolute RGB channel difference.
    red, green, blue = delta.split()
    errors = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    histogram = errors.histogram()
    bad = sum(histogram[entry["maxChannelError"] + 1:])
    result.update(badPixels=bad, toleratedPixels=pixels - histogram[0] - bad,
                  maxDifference=errors.getextrema()[1], passed=bad <= allowed)
    return result, delta


def compare_image(entry, captures, references, differences):
    name = entry["path"]
    actual, _ = read_png(captures, name, "captured")
    reference, _ = read_png(references, name, "reference")
    result, delta = compare_pixels(entry, actual, reference)
    if delta is not None:
        result["difference"] = differences.write(name, result["passed"], reference, actual, delta)
    return result


def compare(captures, references, output, manifests):
    for directory in (captures, references):
        if not directory.is_dir():
            raise ValueError(f"Missing input directory: {directory}")
        if output.is_relative_to(directory) or directory.is_relative_to(output):
            raise ValueError(f"Output directory overlaps input directory: {directory}")
    if captures == references:
        raise ValueError("Capture and reference directories must be different")

    plan, manifest_errors = load_plan(captures, manifests)
    output.mkdir(parents=True, exist_ok=True)
    differences = DifferenceWriter(output)
    results = []
    for entry in plan:
        try:
            result = compare_image(entry, captures, references, differences)
        except (OSError, ValueError) as error:
            result = {"passed": False, "error": str(error)}
        image = {**entry, **result}
        results.append(image)
        log_image(image)

    passed = sum(image["passed"] for image in results)
    failed = len(results) - passed
    summary = {"total": len(results), "passed": passed, "failed": failed}
    report = {"version": 1, "summary": summary, "images": results}
    if manifest_errors:
        report["manifestErrors"] = manifest_errors
    under(output, "results.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    log_summary(summary, results, manifest_errors)
    if manifest_errors:
        return 2
    return 1 if failed else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--captures", type=Path, required=True, help="Directory containing manifests and captured PNGs")
    parser.add_argument("--references", type=Path, required=True, help="Directory containing the reference PNGs")
    parser.add_argument("--output", type=Path, required=True, help="Directory for results.json and difference PNGs")
    parser.add_argument("--manifest", action="append",
                        help="Required manifest relative to --captures. Repeat for multiple manifests. "
                             "Defaults to all manifest_*.json files in --captures.")
    args = parser.parse_args(argv)
    try:
        return compare(args.captures.resolve(), args.references.resolve(), args.output.resolve(), args.manifest)
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    sys.exit(main())
