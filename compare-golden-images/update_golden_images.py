"""Update golden PNGs from validated version 1 capture manifests."""

import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import shutil
import tempfile

from compare_golden_images import compare_pixels, load_plan, read_png, under


def decide_update(entry, actual, references, mode, differences):
    name = entry["path"]
    target = under(references, name)
    if target.resolve() != target:
        raise ValueError(f"Reference path contains a symbolic link: {name}")
    if not target.exists():
        return {"action": "add", "reason": "missing reference"}
    if not target.is_file():
        raise ValueError(f"Expected a reference file: {name}")

    try:
        reference, _ = read_png(references, name, "reference")
        result, delta = compare_pixels(entry, actual, reference)
    except ValueError as error:
        # A valid capture can replace an invalid or differently sized reference.
        return {"action": "update", "reason": str(error)}
    if delta is None:
        return {"action": "skip", "reason": "identical"}

    passed = result["passed"]
    decision = {"action": "update" if not passed or mode == "all" else "skip",
                "reason": "within tolerance" if passed else "failed comparison"}
    if differences is not None:
        decision["difference"] = differences.write(name, passed, reference, actual, delta)
    return decision


def plan_updates(captures, references, manifests, mode, dry_run, stack, differences):
    entries, errors = load_plan(captures, manifests)
    if errors:
        raise ValueError("One or more required manifests are missing or invalid")

    # A case-only addition on Linux would make the reference tree ambiguous on Windows.
    selected = {entry["path"].casefold(): entry["path"] for entry in entries}
    for path in references.rglob("*"):
        existing = path.relative_to(references).as_posix()
        name = selected.get(existing.casefold())
        if name and existing != name:
            raise ValueError(f"Reference path differs only in case: {existing} and {name}")

    images = []
    staging = None
    for entry in entries:
        name = entry["path"]
        actual, data = read_png(captures, name, "captured")
        decision = decide_update(entry, actual, references, mode, differences)
        if not dry_run and decision["action"] != "skip":
            if staging is None:
                # Stage on the destination filesystem so each replacement is atomic.
                parent = references if references.exists() else references.parent
                parent.mkdir(parents=True, exist_ok=True)
                staging = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=parent)))
            # The renderer may overwrite the capture while we validate later images.
            new = staging / name
            new.parent.mkdir(parents=True, exist_ok=True)
            new.write_bytes(data)
        images.append({"manifest": entry["manifest"], "path": name, **decision})
    return images, staging


def apply_updates(staging, references, changes, pending_report, report_path):
    references.mkdir(parents=True, exist_ok=True)
    # Backups must outlive the staging directory if a restoration fails.
    backups = Path(tempfile.mkdtemp(prefix=".golden-backups-", dir=references))
    applied = []
    rollback_errors = []
    try:
        for image in changes:
            if image["action"] == "update":
                name = image["path"]
                backup = backups / name
                backup.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(references / name, backup)

        for image in changes:
            name = image["path"]
            target = references / name
            target.parent.mkdir(parents=True, exist_ok=True)
            (staging / name).replace(target)
            applied.append(image)
        pending_report.replace(report_path)
    except OSError as error:
        for image in reversed(applied):
            name = image["path"]
            try:
                if image["action"] == "add":
                    (references / name).unlink(missing_ok=True)
                else:
                    (backups / name).replace(references / name)
            except OSError as restore_error:
                rollback_errors.append(f"{name}: {restore_error}")
        if rollback_errors:
            details = "\n".join(rollback_errors)
            raise OSError(f"{error}\nRollback failed for the following files\n{details}\n"
                          f"Backups retained in {backups}") from error
        raise
    finally:
        if not rollback_errors:
            shutil.rmtree(backups)


def update(captures, references, manifests, mode, dry_run, report_path, *, changes_dir=None, differences=None):
    if not captures.is_dir():
        raise ValueError(f"Missing capture directory: {captures}")
    if captures.is_relative_to(references) or references.is_relative_to(captures):
        raise ValueError("Capture and reference directories must not overlap")
    if report_path.is_relative_to(captures) or report_path.is_relative_to(references):
        raise ValueError("Report must be outside the capture and reference directories")
    if report_path.exists() and not report_path.is_file():
        raise ValueError(f"Expected a report file: {report_path}")
    if references.exists() and not references.is_dir():
        raise ValueError(f"Expected a reference directory: {references}")

    with ExitStack() as stack:
        images, staging = plan_updates(captures, references, manifests, mode, dry_run, stack, differences)
        changes = [image for image in images if image["action"] != "skip"]
        added = sum(image["action"] == "add" for image in changes)
        summary = {"total": len(images), "added": added, "updated": len(changes) - added,
                   "skipped": len(images) - len(changes)}
        report = {"version": 1, "mode": mode, "dryRun": dry_run,
                  "summary": summary, "images": images}

        report_path.parent.mkdir(parents=True, exist_ok=True)
        temp = stack.enter_context(tempfile.TemporaryDirectory(dir=report_path.parent))
        pending = Path(temp) / "update.json"
        pending.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        if changes and not dry_run and changes_dir is None:
            apply_updates(staging, references, changes, pending, report_path)
        else:
            if staging is not None:
                # CI publishes the validated bytes on a separate runner after approval.
                staging.rename(changes_dir)
            pending.replace(report_path)

    if dry_run:
        print("Dry run. No references changed.")
    for image in changes:
        print(f"[{image['action'].upper()}] {image['path']} ({image['reason']})")
    print(f"Selected {len(images)} images: {added} to add, {summary['updated']} to update, "
          f"{summary['skipped']} unchanged")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--captures", type=Path, required=True, help="Directory containing captures and manifests")
    parser.add_argument("--references", type=Path, required=True, help="Golden image directory to update")
    parser.add_argument("--manifest", action="append", required=True,
                        help="Required manifest relative to --captures. Repeat per backend.")
    parser.add_argument("--mode", choices=("failed", "all"), default="failed",
                        help="Update failed comparisons (default) or all RGB differences")
    parser.add_argument("--dry-run", action="store_true", help="Write the plan without changing any references")
    parser.add_argument("--report", type=Path, default=Path("update.json"), help="JSON report path (default: update.json)")
    args = parser.parse_args(argv)
    try:
        update(args.captures.resolve(), args.references.resolve(), args.manifest, args.mode,
               args.dry_run, args.report.resolve())
    except (OSError, ValueError) as error:
        parser.error(str(error))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
