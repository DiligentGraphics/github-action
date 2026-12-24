# github-action

Custom actions used by the [Diligent Engine](https://github.com/DiligentGraphics/DiligentEngine) CI.

## checkout

Checks out the specified module and its required dependent modules.

Example:

```yml
steps:
- name: Checkout
    uses: DiligentGraphics/github-action/checkout@master
    with:
      module:     Tools # Optional; by default, current module is checked out
      submodules: true  # Optional; by default, 'recursive' is used
```

## setup-build-env

Sets up the build environment and downloads the required prerequisites:

- Ninja
- Vulkan SDK
- Java
- Emscripten SDK
- Required linux libraries

For Android, the action validates the runner's `ANDROID_HOME` and exports that
same value through `GITHUB_ENV`. No alternate SDK path is selected. Subsequent steps can use
both `$ANDROID_HOME` in scripts and `${{env.ANDROID_HOME}}` in workflow inputs.
An absent or invalid SDK path fails setup before CMake configuration.

Example:

```yml
steps:
- name: Set up build environment
    uses: DiligentGraphics/github-action/setup-build-env@v39
    with:
      platform:           Win32     # UWP, Linux, MacOS, tvOS, iOS, Android, Web
      cmake-generator:    Ninja     # Optional
      ninja-vs-arch:      x64       # When Ninja is used for VS build
      vulkan-sdk-version: 1.4.370.0 # Optional, see defaults below
      java-version:       17        # Optional, see defaults below
      emsdk-version:      7.0.0     # Optional, see defaults below
```

Default component versions are specified in the table below:

|  Component      |      v39      |
|-----------------|---------------|
| Vulkan SDK      | 1.4.370.0     |
| Java            | 17            |
| Emscripten SDK  | 7.0.0         |


Linux libraires:

* v1
  - build-essential
  - libx11-dev
  - libgl1-mesa-dev
  - libxrandr-dev
  - libxinerama-dev
  - libxcursor-dev
  - libxi-dev


## configure-cmake

Configures CMake; creates a helper `CMakeLists.txt` file, if necessary.

Example:

```yml
steps:
- name: Configure CMake
  if: success()
  uses: DiligentGraphics/github-action/configure-cmake@v1
  with:
    generator:             Visual Studio 17 2022
    vs-arch:               x64   # Required for VS generator
    build-type:            Debug # Required
    cmake-args:            -DDILIGENT_DEVELOPMENT=ON # Optional extra CMake arguments
    osx-deployment-target: 11         # Required for iOS/tvOS
    osx-architectures:     arm64      # Required for iOS/tvOS
    cc:                    clang-12   # Optional for Linux
    cxx:                   clang++-12 # Optional for Linux
    windows-sdk-version:   10.0.22621.0 # Optional for Visual Studio generator
```

Default versions are specified in the table below:

|  Parameter            |      v1       |
|-----------------------|---------------|
| osx-deployment-target |      11       |

The action sets the following environment variables:
* `DILIGENT_BUILD_TYPE`  - Build type (`${{inputs.build-type}}`)
* `DILIGENT_BUILD_DIR`   - Build directory (`${{runner.workspace}}/build`)
* `DILIGENT_INSTALL_DIR` - Install directory (`${{runner.workspace}}/build/install`)


## build

Runs the build for the current configuration.

Example:

```yml
steps:
- name: Build
  if: success()
  uses: DiligentGraphics/github-action/build@master
  with:
    target: install # Optional target
```


## check-ci-status

Checks that each required job passed on its most recent attempt. Run this in the
final status job on every attempt to catch missing jobs on the initial run and
failures left over from partial reruns.

Give each job a unique, stable name. Set `expected-jobs` to the number of jobs
that must pass, including any pre-checks and comparisons. Exclude the status job
itself and jobs that are intentionally skipped. Update the count when the matrix changes.

```yml
status:
  needs: build
  if: always()
  runs-on: ubuntu-latest
  permissions:
    actions: read
  steps:
    - run: test "${{ needs.build.result }}" = success
    - uses: DiligentGraphics/github-action/check-ci-status@v42
      with:
        expected-jobs: 4 # Two builds and two comparisons
```


## run-core-tests

Runs Diligent Core tests for the current configuration.

Example:

```yml
steps:
- name: DiligentCoreTest
  if:   success()
  uses: DiligentGraphics/github-action/run-core-tests@master
```


## run-core-gpu-tests

Runs Diligent Core GPU tests for the current configuration.

Example:

```yml
- name: DiligentCoreAPITest D3D12 DXC
  if:   success()
  uses: DiligentGraphics/github-action/run-core-gpu-tests@master
  with:
    mode:                d3d12_sw
    use-dxc:             true
    non-separable-progs: false
```


## run-tools-tests

Runs Diligent Tools tests for the current configuration.

Example:

```yml
steps:
- name: DiligentToolsTest
  if:   success()
  uses: DiligentGraphics/github-action/run-tools-tests@master
```


## run-tools-gpu-tests

Runs Diligent Tools GPU tests for the current configuration.

Example:

```yml
- name: DiligentToolsGPUTest D3D11
  if:   success()
  uses: DiligentGraphics/github-action/run-tools-gpu-tests@master
  with:
    mode:    d3d11_sw
```

## run-fx-gpu-tests

Runs the `DiligentFXGPUTest` suite for the current configuration. Build with
`DILIGENT_BUILD_FX_TESTS=ON` before running this action. Tests run from
`DiligentFX/Tests/DiligentFXGPUTest/assets`.

The required `mode` input selects the graphics backend; the optional `args` input
passes additional test arguments. Like the other GPU test actions, it captures
output in `TestOutput.log` and verifies the requested backend was used.

Example:

```yml
- name: DiligentFXGPUTest D3D11
  if:   success()
  uses: DiligentGraphics/github-action/run-fx-gpu-tests@master
  with:
    mode: d3d11_sw
    args: --gtest_filter=*AtlasSamplingTest*
```


## run-sample-tests

Runs sample and tutorial tests for the current configuration.

Example:

```yml
- name: Sample Tests D3D11
    uses: DiligentGraphics/github-action/run-sample-tests@v1
    with:
      mode:                d3d12_sw
      golden-image-mode:   compare_update
      non-separable-progs: false
```

## run-radient-render-tests

Runs the native Radient render tests. Both native and browser render actions
support the same `golden-image-mode` values.

| Mode | Behavior |
| --- | --- |
| `compare` (default) | Compare captures with existing references. |
| `update` | Write captures without reading or comparing references. |
| `compare_update` | Compare and replace references. Missing or mismatched references still fail the run. |

Use `update` to capture images for a separate comparison job.

```yml
- name: Radient Render Tests D3D11
  uses: DiligentGraphics/github-action/run-radient-render-tests@v42
  with:
    mode: d3d11_sw
    models-path: ${{github.workspace}}/glTF-Sample-Assets
    assets-path: ${{github.workspace}}/RadientTestData
    golden-image-mode: update
```

In `update` mode, start with an empty `<assets-path>/GoldenImages` directory
in a disposable checkout. Keep it between backends.

In both `update` and `compare_update`, the native and browser actions write
`success_<backend>` next to the capture manifest only when the tests pass.
Upload the entire directory, including the markers and manifests.

## compare-golden-images

Compares captures from any suite that writes version 1 manifests. The calling
workflow downloads the captures and checks out the desired references into
separate directories before running the action.

```yml
- name: Compare golden images
  uses: DiligentGraphics/github-action/compare-golden-images@v42
  with:
    captures-path: captures/GoldenImages
    references-path: DiligentTestData/GoldenImages
    manifests: |
      manifest_d3d11.json
      manifest_d3d12.json
    artifact-name: WindowsGoldenImageResults
```

List the expected manifests relative to `captures-path`, one per line.
A missing or invalid manifest fails the action. You still get results for
the valid manifests in `output-dir` (default `GoldenImageResults`).
Set `artifact-name` to upload the report and difference images even on
failure. Use a unique name for each matrix job. When images differ, the
job summary links to the uploaded results.

### Standalone utility

The standalone Python utility in `compare-golden-images` compares rendered PNGs
with references. It needs Python 3.10 or newer and Pillow. Run these commands
from the root of this repository.

```sh
python -m pip install -r compare-golden-images/requirements.txt
python compare-golden-images/compare_golden_images.py \
  --captures captures/GoldenImages \
  --references DiligentTestData/GoldenImages \
  --output comparison \
  --manifest manifest_d3d11.json \
  --manifest manifest_d3d12.json
```

In CI, pass one `--manifest` per expected capture manifest. Each named file
must exist under `--captures`. Omitting the option selects all
`manifest_*.json` files directly in that directory. Discovery cannot detect
a missing backend when other manifests are present.

Each version 1 manifest lists one or more images. Paths are relative to both
input directories, use forward slashes, and must be unique across the selected
manifests even on case-insensitive file systems.

```json
{
  "version": 1,
  "images": [
    {
      "path": "PostEffects/Bloom/Bloom_d3d11.png",
      "maxChannelError": 2,
      "maxBadPixelRatio": 0.0001
    }
  ]
}
```

A pixel counts as bad if any RGB channel differs by more than `maxChannelError`
(0–255). Alpha is ignored. An image passes if the fraction of bad pixels
does not exceed `maxBadPixelRatio` (0–1).

Use a fresh output directory separate from both inputs. `results.json`
contains per-image results and totals. If a manifest is missing or invalid,
the report lists its name and error in `manifestErrors` and excludes all of
its images from the totals.

For each pair of matching dimensions with any RGB difference, the comparator
writes a PNG and records its path in `difference`. The downloaded results
group these images by comparison outcome.

- `Failed/` contains differences outside tolerance (`_diff_FAIL_.png`).
- `Passed/` contains differences within tolerance (`_diff_OK_.png`).

Chrome filenames include `_Chrome` to distinguish them from native WebGPU.
The four panels show the reference, capture, absolute RGB difference, and
16x amplification. Exact RGB matches have no difference PNG.

The log marks exact matches with `[PASS]`, differences within tolerance with
`[DIFF]`, and failures with `[FAIL]`. Failed paths appear again at the end.
Set `NO_COLOR=1` to disable colors.

| Exit code | Meaning |
| --- | --- |
| 0 | All manifests were valid and all selected images passed. |
| 1 | All manifests were valid but at least one comparison failed, including missing, corrupt or differently sized images. |
| 2 | Invalid arguments, missing or invalid manifests, or failure to produce the results file. This takes precedence over image mismatches. |

## prepare-golden-images and publish-golden-images

Preview or publish golden images from existing CI builds. The default dry run
shows which references would change in `DiligentGraphics/DiligentTestData`.

| Mode | Images to update |
| --- | --- |
| `failed` (default) | Missing, corrupt, differently sized or out-of-tolerance references |
| `all` | Everything in `failed`, plus RGB differences within tolerance |

### Updating from CI builds

Use two jobs in one manual workflow. Give the preparation job read access to
`actions`, `contents` and `pull-requests`. Only the publishing job uses the
protected `golden-images` environment.

```yml
jobs:
  prepare:
    runs-on: ubuntu-latest
    permissions:
      actions: read
      contents: read
      pull-requests: read
    outputs:
      artifact-id: ${{ steps.prepare.outputs.artifact-id }}
      base-sha: ${{ steps.prepare.outputs.base-sha }}
    steps:
      - id: prepare
        uses: DiligentGraphics/github-action/prepare-golden-images@v42
        with:
          project: Radient
          source: ${{ inputs.source }}
          windows: ${{ inputs.windows }}
          linux: ${{ inputs.linux }}
          browser: ${{ inputs.browser }}
          mode: ${{ inputs.mode }}
          dry-run: ${{ inputs.dry_run }}
          test-data-branch: radient

  publish:
    needs: prepare
    if: ${{ !inputs.dry_run && needs.prepare.outputs.artifact-id != '' }}
    environment: golden-images
    runs-on: ubuntu-latest
    permissions:
      contents: read
    steps:
      - uses: DiligentGraphics/github-action/publish-golden-images@v42
        with:
          project: Radient
          test-data-branch: radient
          artifact-id: ${{ needs.prepare.outputs.artifact-id }}
          base-sha: ${{ needs.prepare.outputs.base-sha }}
          token: ${{ secrets.UPDATE_GOLDEN_IMAGES_TOKEN }}
```

| `source` | Builds to use |
| --- | --- |
| Blank | Push builds for the selected branch tip at dispatch time |
| Commit SHA (7–40 characters) | Push builds for that commit |
| `#123` | Builds for the current test merge of open PR #123 |

Choose `Release` (default), `Debug` or `Skip` for each platform. Select at
least one. Failed comparisons are fine. Previews and updates require successful
rendering and complete captures for every selected backend. If the PR base
has advanced, update or rebase the PR branch to trigger fresh builds.

The job summary and `update.md` list every image selected for addition or
replacement, including in a dry run. Use **Download difference images** to
inspect the `Failed/` and `Passed/` folders. This link appears when at least
one pair of same-size images differs. Differences within tolerance are
available even when `failed` mode skips the image.

Set `dry-run` to `false` to request publication. Review the summary and the
`<project>Update-<short-sha>-<attempt>` artifact before approving. It contains
`update.json`, `update.md` and the changed PNGs. Previews and unchanged runs
skip approval and include only the reports in this artifact. The separate
difference download remains available until its artifact expires.

**Publishing rewrites the tip of `test-data-branch`.** Use a dedicated
snapshot branch. Configure the `golden-images` environment with required
reviewers and restrict deployments to the trusted workflow branch.
Store `UPDATE_GOLDEN_IMAGES_TOKEN` only in that environment and remove any
repository-level copy. Use a fine-grained token with **Contents** read and
write access to DiligentTestData. The owner must be allowed to force-push
to the snapshot branch.

Each published update adds a Markdown file in `GoldenImageUpdates/` listing
the source builds, who ran the update, and which images were added or
replaced. The job summary links to the file. Previews and runs with no
changes leave the branch untouched. If someone else updates the branch
during a run, rerun the workflow against the latest references.

### Required build artifacts

Use `build-windows.yml`, `build-linux.yml` and `build-emscripten.yml` for
Windows, Linux and Chrome respectively. PR builds must use the corresponding
local `build-<platform>-configuration.yml` workflow. Name each artifact
`<prefix>-<configuration>-<Release|Debug>`, for example
`RadientRenderImages-Linux-Clang-Release`. Include `manifest_<backend>.json`,
`success_<backend>` and the PNGs for each listed backend.

| Project | Prefix | Windows-x64 | Linux-Clang | Chrome | Image directories |
| --- | --- | --- | --- | --- | --- |
| Radient | `RadientRenderImages` | d3d11, d3d12, wgpu | vk | chrome_wgpu | GLTF, PostEffects |
| Samples | `SampleRenderImages` | d3d11_sw, d3d12_sw, wgpu | vk_sw, gl | chrome_wgpu | Samples, Tutorials |

Native filenames must end in `_<backend>.png`. Chrome uses `_wgpu.png` and
places its image directories under `Chrome/`.

### Updating golden images locally

Use the [standalone utility prerequisites](#standalone-utility) and list
each required manifest. Preview the changes first, then omit `--dry-run`
to update local files. The command never commits or pushes changes.

```sh
python compare-golden-images/update_golden_images.py \
  --captures captures/GoldenImages \
  --references DiligentTestData/GoldenImages \
  --manifest manifest_d3d11.json \
  --manifest manifest_d3d12.json \
  --mode failed \
  --dry-run
```

The [update modes](#prepare-golden-images-and-publish-golden-images) match CI. Unlisted
references stay untouched. A dry run writes only the report. Use `--report`
to change its location (default `update.json`). Keep it outside both image
directories.

Missing or invalid captures or manifests stop the update. If a write fails
and some references cannot be restored, the error lists the affected paths
and the backup directory.

Run the tests from the repository root.

```sh
python -m unittest discover -s compare-golden-images -v
python -m unittest discover -s prepare-golden-images -v
python -m unittest discover -s publish-golden-images -v
```

## clean-disk-ubuntu

Frees disk space for Android builds on GitHub-hosted Ubuntu runners.
Keeps cached JDKs and the Android NDK selected by the workflow's
`ANDROID_NDK_VERSION`. If the variable is unset or the selected NDK is
unavailable, cleanup keeps all installed NDKs.

```yml
env:
  ANDROID_NDK_VERSION: '30.0.16248370'

jobs:
  build:
    runs-on: ubuntu-26.04
    steps:
      - name: Clean Disk
        uses: DiligentGraphics/github-action/clean-disk-ubuntu@master
```


## install-doxygen

Installs Doxygen.

Example:

```yml
- name: Install Doxygen
  uses: DiligentGraphics/github-action/install-doxygen@master
```


## run-core-cpu-browser-tests

Runs the already-built `DiligentCoreTest` CPU suite in one headless Chrome
session on Linux, Windows, and macOS. Python 3 and Chrome/Chromium with JSPI
support must be installed. No GPU or software graphics adapter is required. Each test's output
is streamed to the workflow log; test logs and Google Test XML are uploaded
even after a failure.

`source-dir` defaults to `.` and `build-dir` to `DILIGENT_BUILD_DIR`. For an
engine checkout, use `source-dir: DiligentCore` and
`build-dir: ${{env.DILIGENT_BUILD_DIR}}/DiligentCore`. Optional inputs are
`browser`, `filter` (Google Test pattern), `output-dir` (default
`CoreCPUBrowserTestResults`), and `artifact-name` (default `CoreCPUBrowserTests`).
Use a unique artifact name for each matrix job. Build settings and test
configuration, including exception-test exclusions in `exclude.txt`, remain
in DiligentCore; this action only runs the tests.

## run-core-browser-tests

Runs the already-built `DiligentCoreAPITest` Wasm module in headless
Chrome/SwiftShader on Linux and Windows. Python 3 and Chrome/Chromium must be
installed. The action uses the Core checkout's browser runner and `exclude.txt`; changing
test exclusions does not require updating the action. Logs and Google Test XML
are uploaded even if the tests fail.

```yml
- name: Test Core in Chrome
  uses: DiligentGraphics/github-action/run-core-browser-tests@v33
  with:
    artifact-name: CoreBrowserTests-${{runner.os}}-${{matrix.build_type}}
```

For an engine checkout, specify `source-dir: DiligentCore` and
`build-dir: ${{env.DILIGENT_BUILD_DIR}}/DiligentCore`. The defaults are `.` and
`DILIGENT_BUILD_DIR`, respectively. Optional inputs are `browser` (executable),
`filter` (Google Test pattern), and `output-dir` (default `BrowserTestResults`).
Use a unique `artifact-name` for each job in a build matrix.

## run-tools-cpu-browser-tests and run-tools-gpu-browser-tests

Run the already-built `DiligentToolsTest` and `DiligentToolsGPUTest` suites in
headless Chrome. CPU tests support Linux, Windows, and macOS; GPU tests support
Linux and Windows. The GPU action selects SwiftShader; the CPU action does not
require a graphics adapter. Both stream per-test output to the workflow
log and upload `tests.log`, `chrome.log`, and Google Test XML, including after
failure. Python 3 and Chrome/Chromium with JSPI support must be installed.

```yml
- name: Test Tools CPU in Chrome
  uses: DiligentGraphics/github-action/run-tools-cpu-browser-tests@v33
  with:
    artifact-name: ToolsCPU-Chrome-${{runner.os}}-${{matrix.build_type}}

- name: Test Tools WebGPU in Chrome
  uses: DiligentGraphics/github-action/run-tools-gpu-browser-tests@v33
  with:
    artifact-name: ToolsWebGPU-Chrome-${{runner.os}}-${{matrix.build_type}}
```

`source-dir` defaults to `DiligentTools` and `build-dir` to
`DILIGENT_BUILD_DIR/DiligentTools`, matching both Tools CI and an engine checkout.
Optional inputs are `browser`, `filter` (Google Test pattern), `output-dir`, and
`artifact-name`. CPU results default to `ToolsCPUBrowserTestResults`; GPU results
default to `ToolsGPUBrowserTestResults`. Use unique artifact names for matrix jobs.
The actions reuse Core's browser harness through the Tools entry points.
Each suite's `exclude.txt` and assets remain in DiligentTools. Build steps remain
in the calling workflow.

## run-radient-cpu-browser-tests and run-radient-gpu-browser-tests

Run the already-built `RadientTest` and `RadientGPUTest` suites in headless Chrome
on Linux and Windows, with CPU tests also supported on macOS. CPU tests need no
graphics adapter; GPU tests use WebGPU with SwiftShader. Both reuse Core's browser
harness, stream each test's output,
and upload logs and Google Test XML even after a failure.

```yml
- name: Test Radient CPU in Chrome
  uses: DiligentGraphics/github-action/run-radient-cpu-browser-tests@v34
  with:
    artifact-name: RadientCPU-Chrome-${{runner.os}}-${{matrix.build_type}}

- name: Test Radient WebGPU in Chrome
  uses: DiligentGraphics/github-action/run-radient-gpu-browser-tests@v34
  with:
    artifact-name: RadientWebGPU-Chrome-${{runner.os}}-${{matrix.build_type}}
```

Configure with `DILIGENT_BUILD_FX_TESTS=ON` and build the suites before running
these actions. Python 3 and Chrome/Chromium with JSPI support are required.
`source-dir` defaults to `DiligentFX`, and `build-dir` to
`DILIGENT_BUILD_DIR/DiligentFX`. Optional inputs are `browser`, `filter`,
`output-dir`, and `artifact-name`. Results default to `RadientCPUBrowserTestResults`
and `RadientGPUBrowserTestResults`. Test configuration, including `exclude.txt`,
stays in FX. These native suites complement the JavaScript binding and golden-image
tests run by `run-radient-render-browser-tests`.

## run-sample-browser-tests

Runs the existing sample/tutorial executables in one headless Chrome process on
Linux with SwiftShader. Each sample runs in its own tab. The native sample code
captures the swap-chain image, compares it with the reference, and encodes a PNG.
The action streams per-sample logs and uploads captured PNGs, JSON results, JUnit
XML, and Chrome diagnostics, including after failure.

```yml
- name: Test sample captures in Chrome
  uses: DiligentGraphics/github-action/run-sample-browser-tests@v35
  with:
    artifact-name: SamplesChrome-WebGPU-${{matrix.build_type}}
```

Build the samples normally with Emscripten before calling the action. Tests use
the same artifacts as the website; no separate test build configuration is needed.
The action expects `DiligentSamples` sources, build outputs under
`DILIGENT_BUILD_DIR/DiligentSamples`, and reference PNGs under
`DiligentTestData/GoldenImages/Chrome` (the `master` branch). Override these paths
with `source-dir`, `build-dir`, and `reference-directory`. Optional inputs include
`browser`, `mode` (default `wgpu`), `filter` (sample path glob), `output-dir`, and
`artifact-name`. The manifest, known-failure exclusions, and tolerance remain in
DiligentSamples. Reference generation is an explicit module-runner operation;
this action only compares images.

## run-radient-render-browser-tests

Runs the prebuilt Radient browser binding suites and golden-image tests
in headless Chrome with SwiftShader on Linux.
The action uploads the verbose CTest log, JUnit XML, and render reports,
including after a test failure. In comparison modes it also uploads rendered
images and differences.

```yml
- name: Test Radient in Chrome
  uses: DiligentGraphics/github-action/run-radient-render-browser-tests@v42
  with:
    models-path: ${{github.workspace}}/glTF-Sample-Assets
    assets-path: ${{github.workspace}}/DiligentTestData
    golden-image-mode: update
    artifact-name: RadientBrowserTests-${{matrix.build_type}}
```

`build-dir` defaults to `DILIGENT_BUILD_DIR/DiligentFX`; `configuration` defaults
to `DILIGENT_BUILD_TYPE`. Optional inputs are `browser` (executable), `filter`
(CTest test-name regular expression within the `Browser` label), and
`output-dir` (default `BrowserRenderResults`). Relative paths are resolved from
the workflow workspace. The [golden image modes](#run-radient-render-tests)
match the native action. In `update` mode the calling workflow separately
uploads `<assets-path>/GoldenImages`, which contains `manifest_chrome_wgpu.json`
and the captures under `Chrome/GLTF`.

Build the tests and check out the assets before running the browser actions.
For Core, Tools and Radient CPU/GPU tests, install Chrome on `PATH` or in
its standard Windows or macOS location. Windows runners can use software
rendering without a hardware GPU.

## setup-java-bindings, build-java-binding-tests, and run-java-binding-tests

Setup, build, and test are separate actions:

- `setup-java-bindings` prepares the Linux host JDK and Python environment for
  binding generation. It selects libclang and installs FX's pinned Python
  requirements. It exports `JAVA_HOME`, `RADIENT_BINDINGS_PYTHON_EXECUTABLE`,
  `RADIENT_BINDINGS_LIBCLANG`, and `RADIENT_JAVA_CMAKE_ARGS`, and adds the JDK to
  PATH. Linux and Android workflows use this same action; it builds no binaries.
- `build-java-binding-tests` uses that environment to configure and build the
  generic JNI marshalling fixtures. It exports `DILIGENT_JAVA_TEST_BUILD_DIR`.
  Android workflows do not need this host test build.
- `run-java-binding-tests` runs CTest for the generic fixtures and real Radient
  integration tests. It prints every test case and still runs integration tests
  if marshalling tests fail. It does not configure or build anything.

Pass `RADIENT_JAVA_CMAKE_ARGS` to the main CMake configuration to build Radient,
its JNI library, and integration-test classes together. Test configuration,
fixtures, API baselines, and Python requirements remain in DiligentFX.

```yml
- name: Set up Java bindings
  uses: DiligentGraphics/github-action/setup-java-bindings@v37

- name: Configure CMake
  uses: DiligentGraphics/github-action/configure-cmake@v37
  with:
    generator: Ninja
    build-type: ${{matrix.build_type}}
    cmake-args: ${{matrix.cmake_args}} ${{env.RADIENT_JAVA_CMAKE_ARGS}}
    cc: ${{matrix.cc}}
    cxx: ${{matrix.cxx}}

- name: Build
  uses: DiligentGraphics/github-action/build@v37

- name: Build Java marshalling tests
  uses: DiligentGraphics/github-action/build-java-binding-tests@v37
  with:
    configuration: ${{matrix.build_type}}
    cc: ${{matrix.cc}}
    cxx: ${{matrix.cxx}}

- name: Test Java bindings
  uses: DiligentGraphics/github-action/run-java-binding-tests@v37
```

Both FX and engine checkouts use `source-dir: DiligentFX`. Setup defaults to
`/usr/lib/llvm-22/lib/libclang-22.so.1` and prefers `JAVA_HOME_21_X64` over
`JAVA_HOME`; `libclang` and `java-home` override these selections. The fixture
build defaults to `build-dir: runner.temp/binding-java`, `configuration: Debug`,
and Clang 22 (`cc`/`cxx` can override the compiler).

The test action defaults to the fixture build directory exported by the build
step and `DILIGENT_BUILD_DIR/DiligentFX` for Radient. Override these with
`build-dir` and `radient-build-dir`; `configuration` defaults to
`DILIGENT_BUILD_TYPE`. Relative paths are resolved from the workflow workspace.
FX and main CI select GCC and Clang Debug/Release jobs, excluding sanitizer jobs.

## run-radient-android-tests

Runs the already-built `RadientTest`, `RadientJNI`, and `Radient-JavaClasses` on a
Linux runner with KVM and the Android SDK. The action starts an x86-64 Android
35 emulator, invokes FX's Android runner, then shuts down the emulator. The
runner exercises CPU and network tests plus Java factory/engine integration;
no GPU tests run. All tests are selected by default. Output streams to the job
log, and `tests.log`, `logcat.log`, and Google Test XML are uploaded even on failure.

```yml
- name: Test Radient on Android
  uses: DiligentGraphics/github-action/run-radient-android-tests@v37
  with:
    artifact-name: RadientAndroid-x86_64-Debug
```

`source-dir` defaults to `DiligentFX`; `build-dir` defaults to `DILIGENT_BUILD_DIR`
(the root of the one-ABI CMake build, not its FX subdirectory). Optional inputs
are `filter`, `timeout` (600 seconds), `api-level` (35; requires 33 or newer),
`compile-sdk` (35), `build-tools-version` (35.0.0), `output-dir`, and `artifact-name`.
The action installs the exact compile SDK and build-tools packages and passes
these versions to the runner; newer preinstalled versions are not selected.
The emulator API level is configured independently. Build configuration, test
assets, deployment, and assertions remain in FX. Build before starting the emulator to avoid
consuming memory needed by the compiler.

## package-radient-npm

Assembles `@diligentgraphics/radient` from an existing Release/WebGPU build,
then installs the packed tarball into an independent TypeScript/Vite consumer
and runs Node and Linux Chrome smoke tests for blob access, WebGPU rendering,
local files, and network loading.
Package contents and tests live in FX; the action supplies Node 24 and the shared
SwiftShader launcher. It does not rebuild Radient or publish to npm.

```yml
- name: Assemble and test Radient npm package
  uses: DiligentGraphics/github-action/package-radient-npm@v38
```

Defaults: `source-dir: DiligentFX`, `build-dir: DILIGENT_BUILD_DIR`,
`output-dir: RadientNpmPackage`. The output directory must not already exist.
`version` overrides the source package's development version; `browser` overrides
Chrome discovery. The `tarball` output is set only after validation succeeds.
The artifact contains that exact tarball, its SHA-256, and build metadata; logs
are uploaded separately even on failure. A future main-repository publishing job
must depend on all required test jobs and publish the tested artifact unchanged.
FX validates packages but never publishes them.
