"""Exercise capture selection and assembly without GitHub access."""

from contextlib import redirect_stdout
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from collect_captures import collect


REPO = "DiligentGraphics/DiligentFX"
HEAD = "a" * 40
MERGE = "b" * 40
PR = {"state": "open", "mergeable": True, "merge_commit_sha": MERGE,
      "head": {"sha": HEAD}, "html_url": f"https://github.com/{REPO}/pull/123"}


def build(platform, run_id, *, branch="development", pr=None, sha=MERGE, repo=REPO):
    workflow = f".github/workflows/build-{platform}"
    run = {"id": run_id, "event": "push", "path": workflow + ".yml", "head_sha": HEAD,
           "head_branch": branch, "html_url": f"https://github.com/{repo}/actions/runs/{run_id}"}
    if pr:
        # Fork runs can have no pull_requests entry. Only the reusable workflow identifies the merge.
        run.update(event="pull_request", head_branch="feature", pull_requests=[], referenced_workflows=[{
            "path": f"{repo}/{workflow}-configuration.yml@{sha}",
            "ref": f"refs/pull/{pr}/merge", "sha": sha}])
    return run


class CollectCapturesTest(unittest.TestCase):
    def setUp(self):
        self.paths = {backend: f"GLTF/Cube/Cube_{backend}.png"
                      for backend in ("d3d11", "d3d12", "wgpu", "vk")}
        self.paths["chrome_wgpu"] = "Chrome/GLTF/Cube/Cube_wgpu.png"
        self.missing_image = None
        self.failed_backend = None
        self.downloads = []

    def download(self, repo, run_id, artifact, directory):
        self.assertEqual(repo, os.environ["GITHUB_REPOSITORY"])
        self.downloads.append(run_id)
        backends = {"RadientRenderImages-Windows-x64-Release": ("d3d11", "d3d12", "wgpu"),
                    "RadientRenderImages-Linux-Clang-Debug": ("vk",),
                    "RadientRenderImages-Chrome-Release": ("chrome_wgpu",),
                    "SampleRenderImages-Linux-Clang-Debug": ("vk_sw", "gl")}
        for backend in backends[artifact]:
            if backend not in self.paths:
                continue
            path = self.paths[backend]
            image = {"path": path, "maxChannelError": 1, "maxBadPixelRatio": 0}
            manifest = directory / f"manifest_{backend}.json"
            manifest.write_text(json.dumps({"version": 1, "images": [image]}), encoding="utf-8")
            if backend != self.failed_backend:
                (directory / f"success_{backend}").touch()
            if backend != self.missing_image:
                (directory / path).parent.mkdir(parents=True, exist_ok=True)
                (directory / path).touch()

    def collect(self, runs, source="", windows="Skip", linux="Skip", browser="Skip", *,
                replies=(), project="Radient"):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.captures = Path(temp.name) / "Captures"
        repo = REPO if project == "Radient" else "DiligentGraphics/DiligentSamples"
        env = {"GITHUB_REPOSITORY": repo, "GITHUB_REF_NAME": "development",
               "GITHUB_SHA": "d" * 40 if source else HEAD}
        pages = [{"workflow_runs": runs[:1]}, {"workflow_runs": runs[1:]}]
        with (redirect_stdout(None), patch.dict(os.environ, env),
              patch("collect_captures.api", side_effect=[*replies, pages]) as api,
              patch("collect_captures.download", self.download)):
            result = collect(project, source, windows, linux, browser, self.captures)
            event = "pull_request" if source.startswith("#") else "push"
            api.assert_called_with(f"repos/{repo}/actions/runs?event={event}&head_sha={HEAD}&per_page=100",
                                   paginate=True)
            return result

    def test_branch_tip_collects_only_matching_pushes(self):
        runs = [build("windows", 1), build("linux", 2), build("emscripten", 3),
                build("windows", 4, branch="other"), build("linux", 5, pr=123)]
        result = self.collect(runs, "", "Release", "Debug", "Release")
        self.assertCountEqual(self.downloads, [1, 2, 3])
        self.assertCountEqual(result["manifests"], [f"manifest_{b}.json" for b in self.paths])
        for path in self.paths.values():
            self.assertTrue((self.captures / path).is_file())

    def test_explicit_commit_accepts_other_branch_but_never_falls_back_to_pr(self):
        runs = [build("linux", 1, branch="other"), build("linux", 2, pr=123)]
        with self.assertRaises(ValueError):
            self.collect(runs, linux="Debug")
        with self.assertRaises(ValueError):
            self.collect(runs[1:], HEAD, linux="Debug")
        result = self.collect(runs, HEAD[:7], linux="Debug", replies=[{"sha": HEAD}])
        self.assertEqual(result["sha"], HEAD)
        self.assertEqual(self.downloads, [1])

    @patch("time.sleep")
    def test_fork_pr_retries_pending_mergeability_and_pins_current_merge(self, sleep):
        runs = [build("linux", 1, pr=123), build("linux", 2, pr=456), build("linux", 3)]
        result = self.collect(runs, "#123", linux="Debug", replies=[dict(PR, mergeable=None), PR])
        sleep.assert_called_once_with(2)
        self.assertEqual(self.downloads, [1])
        self.assertEqual(result["sha"], MERGE)
        self.assertEqual(result["revision"], f"PR #123 (merge {MERGE[:12]})")

    @patch("time.sleep")
    def test_only_pending_mergeability_gets_bounded_retries(self, sleep):
        runs = [build("linux", 1, pr=123)]
        for pr in (dict(PR, state="closed", mergeable=None), dict(PR, mergeable=False)):
            with self.assertRaises(ValueError):
                self.collect(runs, "#123", linux="Debug", replies=[pr])
        sleep.assert_not_called()
        with self.assertRaises(ValueError):
            self.collect(runs, "#123", linux="Debug", replies=[dict(PR, mergeable=None)] * 6)
        self.assertEqual(sleep.call_count, 5)

    def test_reject_mixed_or_unverified_pr_builds_before_download(self):
        for run in (build("linux", 2, pr=123, sha="c" * 40), build("linux", 3, pr=456),
                    dict(build("linux", 4, pr=123), referenced_workflows=[])):
            with self.subTest(run=run), self.assertRaisesRegex(ValueError, "rebase"):
                self.collect([build("windows", 1, pr=123), run], "#123", "Release", "Debug", replies=[PR])
        self.assertFalse(self.downloads)

    def test_browser_only_pr_cannot_target_skipped_native_webgpu(self):
        self.paths["chrome_wgpu"] = self.paths["wgpu"]
        with self.assertRaisesRegex(ValueError, "Unexpected capture path"):
            self.collect([build("emscripten", 1, pr=123)], "#123", browser="Release", replies=[PR])

    def test_reject_native_capture_for_another_backend_or_browser(self):
        for path in (self.paths["chrome_wgpu"], self.paths["vk"], "GLTF/Cube/Cube.png"):
            self.paths["wgpu"] = path
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "Unexpected capture path"):
                self.collect([build("windows", 1)], windows="Release")

    def test_reject_windows_incompatible_capture_paths(self):
        # Exercise the manifest check without creating illegal files on Windows.
        self.missing_image = "vk"
        for name in ("AUX", "aUx .old", "CON", "prn.txt", "COM1", "LPT9", "com¹", "lpt²",
                     "CONIN$", "CONOUT$", "Cube.", "Cube ", "A<B", "A>B", 'A"B', "A|B", "A?B", "A*B"):
            self.paths["vk"] = f"GLTF/{name}/Cube_vk.png"
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "Invalid Windows path component"):
                self.collect([build("linux", 1)], linux="Debug")

        self.missing_image = "chrome_wgpu"
        self.paths["chrome_wgpu"] = "Chrome/GLTF/Cube/NuL.preview_wgpu.png"
        with self.assertRaisesRegex(ValueError, "Invalid Windows path component"):
            self.collect([build("emscripten", 1)], browser="Release")

    def test_accept_windows_device_name_prefixes(self):
        self.paths["vk"] = "GLTF/COM10/AUX_vk.png"
        self.collect([build("linux", 1)], linux="Debug")
        self.assertTrue((self.captures / self.paths["vk"]).is_file())

    def test_reject_incomplete_windows_and_empty_selection(self):
        del self.paths["wgpu"]
        with self.assertRaisesRegex(ValueError, "manifest_wgpu.json"):
            self.collect([build("windows", 1)], windows="Release")
        with self.assertRaisesRegex(ValueError, "at least one platform"):
            self.collect([])

    def test_reject_complete_captures_from_failed_render_tests(self):
        # A test can write all its PNGs and still fail a validation check.
        for platform, selection, backend in [
            ("windows", {"windows": "Release"}, "d3d12"),
            ("linux", {"linux": "Debug"}, "vk"),
            ("emscripten", {"browser": "Release"}, "chrome_wgpu"),
        ]:
            self.failed_backend = backend
            with self.subTest(backend=backend), self.assertRaisesRegex(ValueError, f"success_{backend}"):
                self.collect([build(platform, 1)], **selection)

    def test_failed_workflow_can_supply_successful_captures(self):
        # The separate image comparison may be the reason for updating.
        run = dict(build("linux", 1), conclusion="failure")
        result = self.collect([run], linux="Debug")
        self.assertEqual(result["manifests"], ["manifest_vk.json"])

    def test_samples_linux_requires_vulkan_and_opengl_images(self):
        runs = [build("linux", 1, repo="DiligentGraphics/DiligentSamples")]
        self.paths = {"vk_sw": "Samples/Shadows/Shadows_vk_sw.png",
                      "gl": "Tutorials/Tutorial02_Cube/Tutorial02_Cube_gl.png"}
        result = self.collect(runs, linux="Debug", project="Samples")
        self.assertCountEqual(result["manifests"], ["manifest_vk_sw.json", "manifest_gl.json"])
        self.missing_image = "gl"
        with self.assertRaisesRegex(ValueError, "Tutorial02_Cube_gl.png"):
            self.collect(runs, linux="Debug", project="Samples")
