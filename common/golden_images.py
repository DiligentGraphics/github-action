"""Golden image layouts and path checks shared by both update jobs."""

import re
from typing import NamedTuple


class Project(NamedTuple):
    artifact_prefix: str
    directories: tuple[str, ...]
    windows: tuple[str, ...]
    linux: tuple[str, ...]


# The caller selects the project. Downloaded manifests cannot choose their own destinations.
PROJECTS = {
    "Radient": Project("RadientRenderImages", ("GLTF", "PostEffects"), ("d3d11", "d3d12", "wgpu"), ("vk",)),
    "Samples": Project("SampleRenderImages", ("Samples", "Tutorials"), ("d3d11_sw", "d3d12_sw", "wgpu"), ("vk_sw", "gl")),
}


def format_image_list(images):
    sections = []
    for action, title in (("add", "Added images"), ("update", "Updated images")):
        paths = sorted(image["path"] for image in images if image["action"] == action)
        if paths:
            # Indented code keeps Markdown in contributor-supplied names literal.
            sections.append(f"### {title}\n\n" + "\n".join(f"    {path}" for path in paths))
    return "\n\n".join(sections)


def check_windows_path(path):
    # Linux and browser captures must also be safe to check out on Windows.
    for part in path.split("/"):
        stem = part.partition(".")[0].rstrip(" ").upper()
        if (part.endswith((" ", ".")) or re.search(r'[<>:"\\|?*]', part)
                or re.fullmatch(r"CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³]", stem)):
            raise ValueError(f"Invalid Windows path component {part!r} in capture {path!r}")


def check_capture_path(path, project, manifest):
    # Recheck paths on the publishing runner without loading any image libraries.
    backends = (*project.windows, *project.linux, "chrome_wgpu")
    backend = next((b for b in backends if manifest == f"manifest_{b}.json"), None)
    if backend is None:
        raise ValueError(f"Unexpected manifest: {manifest!r}")

    # Native and Chrome WebGPU use the same suffix. Only Chrome stores images under Chrome/.
    prefix = "Chrome/" if backend == "chrome_wgpu" else ""
    directories = tuple(f"{prefix}{directory}/" for directory in project.directories)
    suffix = f"_{backend.removeprefix('chrome_')}.png"
    if (not isinstance(path, str) or not path.startswith(directories) or not path.endswith(suffix)
            or not path.isprintable() or any(not part or part.startswith(".") for part in path.split("/"))):
        raise ValueError(f"Unexpected capture path for {manifest}: {path!r}")
    check_windows_path(path)
