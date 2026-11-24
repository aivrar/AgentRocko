"""Exact official BeeLlama CUDA 12.4 packages; no other publisher/layout."""
from pathlib import Path
import platform
import re
from urllib.parse import quote

from .bounded_json import loads_bounded_json
from .upstream_component_releases import validate_resolved_release

RECIPE = "beellama-linux-cuda-asset"
REPOSITORY = "Anbeeld/beellama.cpp"
MAX_DOWNLOAD = 1536 * 1024**2
MAX_EXPANDED = 4 * 1024**3
MAX_PAYLOAD = 2 * 1024**3
LIBRARY = re.compile(r"lib(?:llama|ggml|mtmd|gomp|cudart|cublas|nvrtc|nvJitLink|nccl)[A-Za-z0-9_.+-]*\.so(?:\.[0-9]+)*\Z")
FIELDS = {"schema_version", "release", "architecture", "recipe", "cuda", "asset",
          "download_bytes_upper_bound", "expanded_bytes_upper_bound", "may_compile",
          "working_runtime_unchanged_during_preparation"}
# This exact published 0.4.8 archive was inspected through AR: it has no
# CUDA/NCCL runtime companions or NVIDIA notices. Prefer the matched source
# recipe instead of offering every user the same known failing download.
UNSUPPORTED_ASSET_SHA256 = frozenset({'bb13766119e0c741449120e5e1c81cbe032c140d2a6d26050cfaa4633be9e5b9'})


def asset_url(release):
    ref = release["upstream_ref"]
    if (release["component_id"] != "inference.beellama" or release["channel"] != "stable"
            or ref != "v" + release["version"] or re.fullmatch(r"v\d+\.\d+\.\d+", ref) is None
            or release["source_url"] != f"https://github.com/{REPOSITORY}/archive/{release['revision']}.tar.gz"):
        raise ValueError("BeeLlama binary requires its exact official stable release")
    return f"https://github.com/{REPOSITORY}/releases/download/{quote(ref, safe='')}/beellama-{ref}-bin-ubuntu-cuda-12.4-x64.tar.gz"


def validate_review(value):
    if not isinstance(value, dict) or set(value) != FIELDS:
        raise ValueError("BeeLlama asset review fields differ")
    release = validate_resolved_release(value["release"])
    expected = asset_url(release)
    asset = value["asset"]
    if (value["schema_version"] != 1 or type(value["schema_version"]) is not int
            or value["architecture"] != "x86_64" or value["recipe"] != RECIPE or value["cuda"] is not True
            or value["may_compile"] is not False or value["working_runtime_unchanged_during_preparation"] is not True
            or value["download_bytes_upper_bound"] != MAX_DOWNLOAD or value["expanded_bytes_upper_bound"] != MAX_EXPANDED
            or not isinstance(asset, dict) or set(asset) != {"url", "bytes", "sha256", "release_ref", "release_prerelease"}
            or asset["url"] != expected or type(asset["bytes"]) is not int or not 1 <= asset["bytes"] <= MAX_DOWNLOAD
            or not isinstance(asset["sha256"], str) or re.fullmatch(r"[0-9a-f]{64}", asset["sha256"]) is None
            or asset["release_ref"] != release["upstream_ref"] or asset["release_prerelease"] is not False):
        raise ValueError("BeeLlama asset differs from its exact CUDA 12.4 recipe")
    return value


def review_asset(release, *, architecture, fetcher):
    if architecture != "x86_64" or release["channel"] != "stable":
        return None
    expected = asset_url(release)
    metadata = loads_bounded_json(fetcher.fetch(
        f"https://api.github.com/repos/{REPOSITORY}/releases/tags/{quote(release['upstream_ref'], safe='')}",
        accept="application/json", timeout_seconds=3), max_bytes=1024**2)
    if (metadata.get("tag_name") != release["upstream_ref"] or metadata.get("draft") is not False
            or metadata.get("prerelease") is not False):
        raise ValueError("BeeLlama binary metadata differs from its stable release")
    rows = [row for row in metadata.get("assets", []) if isinstance(row, dict) and row.get("name") == expected.rsplit("/", 1)[1]]
    if len(rows) > 1:
        raise ValueError("BeeLlama release has ambiguous CUDA 12.4 assets")
    if not rows:
        return None
    row = rows[0]
    if (row.get("browser_download_url") != expected or not isinstance(row.get("digest"), str)
            or re.fullmatch(r"sha256:[0-9a-f]{64}", row["digest"]) is None):
        raise ValueError("BeeLlama binary lacks exact official download metadata")
    if row['digest'][7:] in UNSUPPORTED_ASSET_SHA256:
        return None
    return validate_review({"schema_version":1, "release":release, "architecture":architecture, "recipe":RECIPE,
        "cuda":True, "asset":{"url":expected,"bytes":row.get("size"),"sha256":row["digest"][7:],
        "release_ref":release["upstream_ref"],"release_prerelease":False},
        "download_bytes_upper_bound":MAX_DOWNLOAD,"expanded_bytes_upper_bound":MAX_EXPANDED,
        "may_compile":False,"working_runtime_unchanged_during_preparation":True})


def validate_driver(output, *, windows_host=None):
    if windows_host is None:
        windows_host = "microsoft" in platform.release().lower()
    baseline = (551, 61, 0) if windows_host else (550, 54, 14)
    rows = output.decode("ascii").strip().splitlines()
    if not rows or any(re.fullmatch(r"\d+\.\d+(?:\.\d+){0,2}", row.strip()) is None
                       or (tuple(map(int, row.strip().split("."))) + (0,0))[:3] < baseline for row in rows):
        required = "551.61" if windows_host else "550.54.14"
        raise ValueError("BeeLlama CUDA 12.4 qualification needs NVIDIA driver " + required + " or newer")


def notice_files(root):
    selected = {}
    for path in root.rglob("*"):
        if not path.is_file() or not any(word in path.name.lower() for word in ("license", "copying", "copyright")):
            continue
        actual = path.resolve(strict=True)
        if not actual.is_relative_to(root.resolve()) or not 1 <= actual.stat().st_size <= 256 * 1024:
            raise ValueError("BeeLlama license notice left its bounded archive")
        name = "notices/" + path.name
        if name in selected or len(selected) >= 32:
            raise ValueError("BeeLlama license notice names are ambiguous or too numerous")
        selected[name] = actual
    if (not selected or not any("nvidia" in name.lower() for name in selected)
            or not any("nvidia" not in name.lower() for name in selected)):
        raise ValueError("BeeLlama archive lacks its upstream/NVIDIA redistribution notices")
    return selected


def validate_dependency_output(output, *, selected_paths):
    if not output or len(output) >= 60 * 1024 or b"not found" in output:
        raise ValueError("BeeLlama native dependency closure is missing or exceeds its output bound")
    allowed = {str(Path(path).resolve()) for path in selected_paths}
    system = re.compile(r"(?:linux-vdso\.so\.\d+|ld-linux[^/]*\.so(?:\.\d+)*|lib(?:c|m|dl|pthread|rt|resolv|gcc_s|stdc\+\+|gomp|numa)\.so(?:\.\d+)*|libcuda\.so(?:\.\d+)*)\Z")
    found = 0
    for line in output.decode("utf-8", errors="strict").splitlines():
        match = re.match(r"\s*(\S+)\s+=>\s+(\S+)\s+\(", line)
        if match is None:
            direct = re.match(r"\s*(/\S+)\s+\(", line)
            if direct and not system.fullmatch(Path(direct[1]).name) and str(Path(direct[1]).resolve()) not in allowed:
                raise ValueError("BeeLlama absolute dependency is outside its selected runtime")
            continue
        name, location = match.groups()
        if not system.fullmatch(name) and str(Path(location).resolve()) not in allowed:
            raise ValueError("BeeLlama dependency is outside the selected runtime: " + name)
        found += 1
    if not found:
        raise ValueError("BeeLlama dependency probe returned no library evidence")
