"""Code-owned preparation of current llama-family native releases.

The worker supplies an already admitted process runner. Commands, source hosts
and archive bounds are owned here, never supplied as shell text by an agent.
The result is an ordinary exact native lock for the existing installer.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from pathlib import Path, PurePosixPath
import re
import posixpath
import shutil
import tarfile
import time
from urllib.parse import quote, urlsplit
import urllib.request

from .bounded_json import loads_bounded_json, read_bounded_bytes
from .native_artifact_acquisition import _BoundedHttpsRedirectHandler
from .native_cli_updates import BoundedNativeCliUpdateFetcher
from .native_install_limits import MAX_NATIVE_SOURCE_BUILD_SECONDS, native_preparation_timeout_limit
from .qualified_native_component import BUNDLED_NATIVE_COMPONENT_LOCK_SCHEMA_VERSION, validate_qualified_native_component_lock
from .runtime_update_inventory import REPOSITORIES
from .upstream_component_releases import validate_resolved_release, _temporary_network_failure
from .beellama_release_assets import RECIPE as BEE_ASSET_RECIPE

_NATIVE_LLAMA = frozenset(key for key in REPOSITORIES if key.startswith("inference.llama-cpp.") or key in {
    "inference.llamampere", "inference.beellama", "inference.ik-llama"})
_HOSTS = {"github.com", "api.github.com", "codeload.github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}
_LIBRARY = re.compile(r"lib(?:llama|ggml|mtmd|gomp|cudart|cublas|nvrtc|nvJitLink)[A-Za-z0-9_.+-]*\.so(?:\.[0-9]+)*\Z")
_MAX_SOURCE = 2 * 1024**3
_MAX_EXPANDED = 4 * 1024**3
_MAX_MEMBERS = 16384
_MAX_BUILD_ENTRIES = 262144


def _digest_file(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _check(cancelled, deadline):
    if cancelled() or time.monotonic() >= deadline:
        raise RuntimeError("Optional release preparation cancelled or timed out; the working runtime is unchanged")


def download_release_input(url, target, *, maximum_bytes, deadline, cancelled,
                           expected_bytes=None, expected_sha256=None, progress=lambda **_: None, allowed_hosts=None):
    """Retry an idempotent download once for transient transport errors only."""
    for attempt in range(2):
        try:
            return _download_release_input_once(url, target, maximum_bytes=maximum_bytes,
                deadline=deadline, cancelled=cancelled, expected_bytes=expected_bytes,
                expected_sha256=expected_sha256, progress=progress, allowed_hosts=allowed_hosts)
        except OSError as error:
            if attempt or not _temporary_network_failure(error):
                raise
            _check(cancelled, deadline)
            progress(phase="downloading", message="Temporary download connection failure; retrying once within the same time limit",
                bytes_received=0, total_bytes=expected_bytes)


def _download_release_input_once(url, target, *, maximum_bytes, deadline, cancelled,
                                expected_bytes=None, expected_sha256=None, progress=lambda **_: None, allowed_hosts=None):
    parsed = urlsplit(url)
    hosts = _HOSTS if allowed_hosts is None else frozenset(allowed_hosts)
    if (parsed.scheme != "https" or parsed.hostname not in hosts or parsed.username or parsed.password
            or parsed.port not in (None, 443) or parsed.fragment):
        raise ValueError("Release input is outside the official HTTPS source hosts")
    _check(cancelled, deadline)
    if target.exists() or target.is_symlink():
        raise ValueError("Release preparation input already exists; inspect or resume its saved operation")
    opener = urllib.request.build_opener(_BoundedHttpsRedirectHandler(hosts))
    request = urllib.request.Request(url, headers={"User-Agent": "Agent-Rocko-optional-release/1", "Accept-Encoding": "identity"})
    digest, total = hashlib.sha256(), 0
    created = False
    try:
        with opener.open(request, timeout=min(30, max(1, deadline - time.monotonic()))) as response, target.open("xb") as stream:
            created = True
            if response.status != 200:
                raise ValueError("Release source did not return HTTP 200")
            raw_length = response.headers.get("Content-Length")
            if raw_length is not None:
                length = int(raw_length)
                if length > maximum_bytes or (expected_bytes is not None and length != expected_bytes):
                    raise ValueError("Release input size differs from the reviewed bound")
            while True:
                _check(cancelled, deadline)
                chunk = response.read(min(1024**2, maximum_bytes - total + 1))
                if not chunk:
                    break
                total += len(chunk)
                if total > maximum_bytes:
                    raise ValueError("Release input exceeds the reviewed download bound")
                stream.write(chunk)
                digest.update(chunk)
                progress(phase="downloading", bytes_received=total, total_bytes=expected_bytes)
            stream.flush()
        _check(cancelled, deadline)
        if (not total or (expected_bytes is not None and total != expected_bytes)
                or (expected_sha256 is not None and digest.hexdigest() != expected_sha256)):
            raise ValueError("Release input failed its exact upstream size or digest check")
        return {"bytes": total, "sha256": digest.hexdigest(), "source_url": url}
    except BaseException:
        if created:
            target.unlink(missing_ok=True)
        raise


def read_official_release_pointer(asset):
    """Read the official llama.cpp version tag's bounded binary-release alias."""
    opener = urllib.request.build_opener(_BoundedHttpsRedirectHandler(_HOSTS))
    request = urllib.request.Request(asset["browser_download_url"], headers={"User-Agent": "Agent-Rocko-optional-release/1"})
    with opener.open(request, timeout=3) as response:
        if response.status != 200:
            raise ValueError("Official binary release pointer did not return HTTP 200")
        value = response.read(65)
    if (len(value) != asset["size"] or hashlib.sha256(value).hexdigest() != asset["digest"][7:]):
        raise ValueError("Official binary release pointer failed its exact size/digest check")
    tag = value.decode("ascii").strip()
    if re.fullmatch(r"b[0-9]{1,9}", tag) is None:
        raise ValueError("Official binary release pointer is not a supported llama.cpp tag")
    return tag


def unpack_release_source(archive_path, target, *, cancelled, deadline, allow_file_links=False):
    """Extract regular source files only, with one canonical top-level folder."""
    target.mkdir()
    total, count, top, names = 0, 0, None, set()
    links = {}
    with tarfile.open(archive_path, "r:*") as archive:
        for member in archive:
            _check(cancelled, deadline)
            count += 1
            path = PurePosixPath(member.name)
            if (count > _MAX_MEMBERS or path.is_absolute() or ".." in path.parts or not path.parts
                    or "\\" in member.name or path.as_posix() != member.name.rstrip("/")):
                raise ValueError("Release source archive has unsafe paths or too many members")
            if top is None:
                top = path.parts[0]
            if path.parts[0] != top or member.name.rstrip("/") in names:
                raise ValueError("Release source archive has duplicate or mixed roots")
            names.add(member.name.rstrip("/"))
            relative = path.parts[1:]
            if not relative:
                if not member.isdir():
                    raise ValueError("Release source root is not a directory")
                continue
            destination = target.joinpath(*relative)
            if member.isdir():
                destination.mkdir(parents=True, exist_ok=True)
                continue
            if allow_file_links and (member.issym() or member.islnk()):
                linked = PurePosixPath(member.linkname)
                if linked.is_absolute() or "\\" in member.linkname:
                    raise ValueError("Release archive link leaves its root")
                if member.islnk():
                    if not linked.parts or linked.parts[0] != top:
                        raise ValueError("Release archive hard link leaves its root")
                    linked = PurePosixPath(*linked.parts[1:])
                else:
                    linked = PurePosixPath(*relative).parent / linked
                normalized = posixpath.normpath(linked.as_posix())
                if normalized == "." or normalized.startswith("../") or normalized == "..":
                    raise ValueError("Release archive link leaves its root")
                links[destination] = target.joinpath(*PurePosixPath(normalized).parts)
                continue
            if not member.isfile() or member.size < 0:
                raise ValueError("Release source archive contains links or special files")
            total += member.size
            if total > _MAX_EXPANDED:
                raise ValueError("Release source expansion exceeds its bound")
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(member) as source, destination.open("xb") as output:
                shutil.copyfileobj(source, output, length=1024**2)
            destination.chmod(0o755 if member.mode & 0o111 else 0o644)
    # Materialize aliases as regular files after all ordinary files. No archive
    # link ever becomes a filesystem symlink; cycles and missing targets refuse.
    for _ in range(16):
        if not links:
            break
        for destination, source in list(links.items()):
            if source in links or not source.exists():
                continue
            if source.is_symlink() or not source.is_file():
                raise ValueError("Release archive link does not target a regular file")
            total += source.stat().st_size
            if total > _MAX_EXPANDED:
                raise ValueError("Release alias expansion exceeds its bound")
            destination.parent.mkdir(parents=True, exist_ok=True)
            with source.open("rb") as original, destination.open("xb") as output:
                shutil.copyfileobj(original, output, length=1024**2)
            destination.chmod(source.stat().st_mode & 0o777)
            del links[destination]
    if links:
        raise ValueError("Release archive aliases are cyclic, too deep or incomplete")
    if not count:
        raise ValueError("Release source archive is empty")
    return total


class _HashingReader:
    def __init__(self, stream, cancelled, deadline):
        self.stream, self.cancelled, self.deadline = stream, cancelled, deadline
        self.digest = hashlib.sha256()

    def read(self, count):
        _check(self.cancelled, self.deadline)
        chunk = self.stream.read(count)
        self.digest.update(chunk)
        return chunk


def stage_build_runtime_libraries(build_root, runtime, *, cancelled, deadline):
    """Collect known CMake library outputs beside the server before probing.

    Some forks put shared libraries in sibling build directories. Materialize
    each SONAME alias as a regular in-tree copy, with no wider loader paths.
    """
    root, runtime = Path(build_root).absolute(), Path(runtime).absolute()
    if (root.resolve() != root or runtime.resolve() != runtime or not root.is_dir()
            or not runtime.is_dir() or root not in runtime.parents):
        raise ValueError("Native runtime staging needs real owned build directories")
    selected = {}
    for count, path in enumerate(root.rglob("*"), 1):
        _check(cancelled, deadline)
        if count > _MAX_BUILD_ENTRIES:
            raise ValueError("Native build output has too many entries")
        if not _LIBRARY.fullmatch(path.name):
            continue
        source = path.resolve(strict=True)
        if (root not in source.parents or not source.is_file()
                or not 1 <= source.stat().st_size <= 1024**3):
            raise ValueError("Native build library leaves its bounded output tree")
        old = selected.get(path.name)
        if old is not None and old != source and _digest_file(old) != _digest_file(source):
            raise ValueError("Native build contains conflicting runtime library names")
        selected[path.name] = source
        if len(selected) > 60:
            raise ValueError("Native build contains too many runtime libraries")
    if sum(path.stat().st_size for path in selected.values()) > _MAX_EXPANDED:
        raise ValueError("Native build library expansion exceeds its bound")
    staged = []
    for name, source in sorted(selected.items()):
        _check(cancelled, deadline)
        target = runtime / name
        if target.is_symlink():
            resolved = target.resolve()
            if (runtime not in resolved.parents and resolved.is_file()
                    and (resolved == source or _digest_file(resolved) == _digest_file(source))):
                target.unlink()
        if target.exists():
            if not target.is_file() or (target.resolve() != source and _digest_file(target) != _digest_file(source)):
                raise ValueError("Native runtime library conflicts with its build output")
            continue
        before = source.stat()
        with source.open("rb") as original, target.open("xb") as output:
            while chunk := original.read(1024**2):
                _check(cancelled, deadline)
                output.write(chunk)
        after = source.stat()
        if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
            raise ValueError("Native library changed during runtime staging")
        target.chmod(0o644)
        staged.append(name)
    return staged


def snapshot_native_payloads(root, destination, *, help_output, cancelled, deadline,
                             library_pattern=_LIBRARY, maximum_payload_bytes=1024**3, notices=None):
    """Stream runtime libraries/aliases into an exact relocation-safe archive."""
    selected = {}
    count = 0
    for source in root.rglob("*"):
        _check(cancelled, deadline)
        count += 1
        if count > _MAX_MEMBERS:
            raise ValueError("Native runtime output has too many entries")
        if source.name != "llama-server" and not library_pattern.fullmatch(source.name):
            continue
        resolved = source.resolve(strict=True)
        if root.resolve() not in resolved.parents or not resolved.is_file():
            raise ValueError("Native payload link leaves its prepared runtime")
        if not 1 <= resolved.stat().st_size <= maximum_payload_bytes:
            raise ValueError("Native runtime payload is empty or too large")
        name = "bin/" + source.name
        if name in selected and _digest_file(selected[name]) != _digest_file(resolved):
            raise ValueError("Native release contains conflicting runtime library names")
        selected[name] = resolved
        if len(selected) > 62:
            raise ValueError("Native release contains too many selected payloads")
    if "bin/llama-server" not in selected:
        raise ValueError("Prepared upstream release has no compatible llama-server")
    if not isinstance(help_output, bytes) or not help_output or len(help_output) > 256 * 1024:
        raise ValueError("Native runtime help is missing or exceeds its bound")
    help_file = root.parent / "qualified-help.txt"
    with help_file.open("xb") as stream:
        stream.write(help_output)
    selected["share/agent-rocko/llama-server-help.txt"] = help_file
    for name, path in (notices or {}).items():
        resolved = path.resolve(strict=True)
        if (re.fullmatch(r"notices/[A-Za-z0-9._+-]+", name) is None or name in selected
                or not resolved.is_relative_to(root.resolve()) or not resolved.is_file()
                or not 1 <= resolved.stat().st_size <= 256 * 1024 or len(selected) >= 62):
            raise ValueError("Native license notice is outside its bounded selected runtime")
        selected[name] = resolved
    if sum(p.stat().st_size for p in selected.values()) > _MAX_EXPANDED:
        raise ValueError("Prepared runtime exceeds its expansion bound")
    rows = []
    with tarfile.open(destination, "w:gz", compresslevel=1) as archive:
        for name, source in sorted(selected.items()):
            _check(cancelled, deadline)
            mode = 0o755 if name == "bin/llama-server" else 0o644
            info = tarfile.TarInfo(name)
            info.mode, info.size = mode, source.stat().st_size
            before = source.stat()
            with source.open("rb") as stream:
                reader = _HashingReader(stream, cancelled, deadline)
                archive.addfile(info, reader)
                if stream.read(1):
                    raise ValueError("Native payload grew while preparing its lock")
            after = source.stat()
            if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
                raise ValueError("Native payload changed while preparing its lock")
            rows.append({"archive_path": name, "install_path": name, "mode": mode,
                "bytes": info.size, "sha256": reader.digest.hexdigest()})
    return rows


def validate_native_preparation_review(reviewed):
    if isinstance(reviewed, dict) and reviewed.get("recipe") == BEE_ASSET_RECIPE:
        from .beellama_release_assets import validate_review
        return validate_review(reviewed)
    if isinstance(reviewed, dict) and reviewed.get("recipe") == "ninfer-linux-asset":
        from .ninfer_release_preparation import validate_review
        return validate_review(reviewed)
    fields = {"schema_version", "release", "architecture", "recipe", "cuda", "asset",
        "download_bytes_upper_bound", "expanded_bytes_upper_bound", "may_compile",
        "working_runtime_unchanged_during_preparation"}
    if (not isinstance(reviewed, dict) or set(reviewed) - {"runtime_asset", "runtime_support_sha256"} != fields or type(reviewed["schema_version"]) is not int
            or reviewed["schema_version"] != 1):
        raise ValueError("Native preparation review fields are invalid")
    release = validate_resolved_release(reviewed["release"])
    component = release["component_id"]
    cpu = component == "inference.llama-cpp.stock"
    if (component not in _NATIVE_LLAMA or reviewed["architecture"] not in {"x86_64", "aarch64"}
            or type(reviewed["cuda"]) is not bool or reviewed["cuda"] is not (not cpu)
            or reviewed["download_bytes_upper_bound"] != (2 * 1024**3 if reviewed.get("runtime_asset") is not None else _MAX_SOURCE)
            or reviewed["expanded_bytes_upper_bound"] != _MAX_EXPANDED
            or reviewed["working_runtime_unchanged_during_preparation"] is not True):
        raise ValueError("Native preparation review differs from its code-owned recipe")
    asset = reviewed["asset"]
    if asset is None:
        if reviewed["recipe"] != "llama-cmake" or reviewed["may_compile"] is not True:
            raise ValueError("Native source review must declare its build")
    else:
        arch = "x64" if reviewed["architecture"] == "x86_64" else "arm64"
        repo = REPOSITORIES[component]
        asset_ref = asset.get("release_ref") if isinstance(asset, dict) else None
        if (not isinstance(asset_ref, str) or (asset_ref != release["upstream_ref"]
                and (repo != "ggml-org/llama.cpp" or re.fullmatch(r"b[0-9]{1,9}", asset_ref) is None))):
            raise ValueError("Native asset reference is outside its official release policy")
        prefix = f"https://github.com/{repo}/releases/download/{quote(asset_ref, safe='')}/"
        cuda_binary = reviewed.get("runtime_asset") is not None
        if ((not cpu and not cuda_binary) or release["channel"] != "stable" or not isinstance(asset, dict)
                or set(asset) != {"url", "bytes", "sha256", "release_ref", "release_prerelease"} or not isinstance(asset["url"], str)
                or not asset["url"].startswith(prefix)
                or re.fullmatch(r"llama-[A-Za-z0-9._+-]+-bin-ubuntu-" + ("cuda-12.8-" if cuda_binary else "") + arch + r"\.tar\.gz", asset["url"][len(prefix):]) is None
                or type(asset["bytes"]) is not int or not 1 <= asset["bytes"] <= _MAX_SOURCE
                or not isinstance(asset["sha256"], str) or re.fullmatch(r"[0-9a-f]{64}", asset["sha256"]) is None
                or type(asset["release_prerelease"]) is not bool
                or (asset_ref == release["upstream_ref"] and asset["release_prerelease"])
                or reviewed["recipe"] != ("llama-linux-cuda-asset" if cuda_binary else "llama-linux-cpu-asset") or reviewed["may_compile"] is not False):
            raise ValueError("Native asset review left its exact official release")
        if cuda_binary:
            runtime = reviewed["runtime_asset"]
            if (cpu or repo != "ggml-org/llama.cpp" or arch != "x64"
                    or not isinstance(runtime, dict) or set(runtime) != set(asset)
                    or runtime.get("url") != prefix + "cudart-" + asset["url"][len(prefix):]
                    or runtime.get("release_ref") != asset_ref
                    or runtime.get("release_prerelease") is not asset["release_prerelease"]
                    or type(runtime.get("bytes")) is not int or not 1 <= runtime["bytes"] <= 1024**3
                    or asset["bytes"] + runtime["bytes"] > reviewed["download_bytes_upper_bound"]
                    or not isinstance(runtime.get("sha256"), str) or re.fullmatch(r"[0-9a-f]{64}", runtime["sha256"]) is None):
                raise ValueError("CUDA runtime companion differs from its exact official release")
    if reviewed.get("runtime_asset") is not None and asset is None:
        raise ValueError("CUDA runtime companion requires its matching binary")
    if "runtime_support_sha256" in reviewed:
        from .optional_native_build_tools import identity
        if asset is not None or reviewed["architecture"] != "x86_64" or reviewed["runtime_support_sha256"] != identity():
            raise ValueError("Native source tools differ from the exact portable recipe")
    return reviewed


def cuda_architectures(output):
    """Translate NVIDIA's capability query into explicit CMake GPU targets."""
    try:
        rows = output.decode("ascii").strip().splitlines()
    except (AttributeError, UnicodeDecodeError) as error:
        raise ValueError("NVIDIA GPU capability response is invalid") from error
    values = set()
    for row in rows:
        match = re.fullmatch(r"([1-9][0-9]?)\.([0-9])", row.strip())
        if match is None:
            raise ValueError("NVIDIA GPU capability response is unavailable or unsupported")
        values.add(int(match[1]) * 10 + int(match[2]))
    if not values:
        raise ValueError("CUDA compilation needs at least one detected NVIDIA GPU")
    return ";".join(str(value) for value in sorted(values))


def source_runtime_notices(tree, *, cuda, build_tools):
    """Retain source and redistributed CUDA notices before a costly build."""
    license_path = next((tree / name for name in ("LICENSE", "LICENSE.txt", "LICENSE.md")
                         if (tree / name).is_file() and not (tree / name).is_symlink()), None)
    if license_path is None:
        raise ValueError("Current native source is missing its license notice")
    notices = {"upstream-LICENSE.txt": read_bounded_bytes(license_path, max_bytes=256 * 1024)}
    if not notices["upstream-LICENSE.txt"]:
        raise ValueError("Current native source license notice is empty")
    if cuda:
        import importlib.metadata
        from .optional_native_build_tools import combine_notices
        items = [(label, data) for label, data in (build_tools or {}).get("notice_items", ())
                 if Path(label).name.startswith("nvidia_cuda_runtime-")]
        if not items:
            raise ValueError("The copied CUDA runtime is missing its downloaded license notice")
        if (build_tools or {}).get("staged_math_libs"):
            for stem in ("cublas", "cublasLt"):
                if not list((Path(build_tools["toolkit"]) / "lib").glob("lib" + stem + ".so.[0-9]*")):
                    raise ValueError("Staged CUDA math library is missing: " + stem)
            cublas_notices = [(label, data) for label, data in (build_tools or {}).get("notice_items", ())
                              if Path(label).name.startswith("nvidia_cublas-")]
            if not cublas_notices:
                raise ValueError("The staged CUDA cuBLAS wheel is missing its license notice")
            items.extend(cublas_notices)
        else:
            for name in ("nvidia-cublas",):
                distribution = importlib.metadata.distribution(name)
                entries = tuple(distribution.files or ())
                owned = {Path(distribution.locate_file(entry)).resolve() for entry in entries
                         if Path(entry).name.startswith(("libcublas.so.", "libcublasLt.so."))}
                for stem in ("cublas", "cublasLt"):
                    libraries = list((Path(build_tools["toolkit"]) / "lib").glob("lib" + stem + ".so.[0-9]*"))
                    if not libraries or min(libraries, key=lambda path: len(path.name)).resolve() not in owned:
                        raise ValueError("CUDA notice provenance differs from the copied library")
                found = []
                for entry in entries:
                    if re.search(r"(?i)(license|copying|copyright)", Path(entry).name):
                        data = read_bounded_bytes(Path(distribution.locate_file(entry)), max_bytes=256 * 1024)
                        if data:
                            found.append((name + " " + str(entry), data))
                if not found:
                    raise ValueError("The image-owned CUDA package is missing its license notice: " + name)
                items.extend(found)
        notice = combine_notices(items)
        if not 1 <= len(notice) <= 256 * 1024:
            raise ValueError("Native CUDA runtime notices exceed their bound")
        notices["NVIDIA-License.txt"] = notice
    return notices


class NativeReleasePreparer:
    def __init__(self, *, runner, request_factory, metadata_fetcher=None, downloader=download_release_input, pointer_reader=read_official_release_pointer):
        self.runner, self.request_factory = runner, request_factory
        self.fetcher = metadata_fetcher or BoundedNativeCliUpdateFetcher()
        self.downloader = downloader
        self.pointer_reader = pointer_reader

    def review(self, release, *, architecture):
        release = validate_resolved_release(release)
        component = release["component_id"]
        if component == "inference.llama-cpp.expert-cache":
            raise ValueError("Expert cache requires its pinned bundled proposal, not current-source preparation")
        if component == "inference.ninfer-3090":
            from .ninfer_release_preparation import review
            return review(release, architecture=architecture, fetcher=self.fetcher)
        if component not in _NATIVE_LLAMA or architecture not in {"x86_64", "aarch64"}:
            raise ValueError("This release requires its engine-specific preparation recipe")
        cpu = component == "inference.llama-cpp.stock"
        if component == "inference.beellama":
            from .beellama_release_assets import review_asset
            packaged = review_asset(release, architecture=architecture, fetcher=self.fetcher)
            if packaged is not None:
                return packaged
        asset, runtime_asset = None, None
        # Prefer the known official binary layout. CUDA 12.8 is the portable
        # baseline; its exact companion is required, never system-library luck.
        if REPOSITORIES[component] == "ggml-org/llama.cpp" and release["channel"] == "stable":
            repo = REPOSITORIES[component]
            url = f"https://api.github.com/repos/{repo}/releases/tags/{quote(release['upstream_ref'], safe='')}"
            metadata = loads_bounded_json(self.fetcher.fetch(url, accept="application/json", timeout_seconds=3), max_bytes=1024**2)
            if metadata.get("tag_name") != release["upstream_ref"] or metadata.get("draft") is not False or metadata.get("prerelease") is not False:
                raise ValueError("Native release metadata differs from the frozen stable tag")
            asset_ref = release["upstream_ref"]
            # Upstream's semver tag can be a small pointer to the actual build
            # release. Follow only that known official convention, and prove the
            # build tag has the SAME source commit before accepting its assets.
            pointer = next((r for r in metadata.get("assets", []) if r.get("name") == "nightly-tag.txt"), None)
            if repo == "ggml-org/llama.cpp" and pointer is not None:
                expected_pointer = f"https://github.com/{repo}/releases/download/{quote(asset_ref, safe='')}/nightly-tag.txt"
                if (pointer.get("browser_download_url") != expected_pointer or type(pointer.get("size")) is not int
                        or not 1 <= pointer["size"] <= 64 or not isinstance(pointer.get("digest"), str)
                        or re.fullmatch(r"sha256:[0-9a-f]{64}", pointer["digest"]) is None):
                    raise ValueError("Official release pointer lacks exact bounded metadata")
                asset_ref = self.pointer_reader(pointer)
                if not isinstance(asset_ref, str) or re.fullmatch(r"b[0-9]{1,9}", asset_ref) is None:
                    raise ValueError("Official release pointer is invalid")
                exact = loads_bounded_json(self.fetcher.fetch(
                    f"https://api.github.com/repos/{repo}/commits/{asset_ref}", accept="application/json", timeout_seconds=3), max_bytes=1024**2)
                if exact.get("sha") != release["revision"]:
                    raise ValueError("Official binary-release pointer changed source; refresh the release review")
                metadata = loads_bounded_json(self.fetcher.fetch(
                    f"https://api.github.com/repos/{repo}/releases/tags/{asset_ref}", accept="application/json", timeout_seconds=3), max_bytes=1024**2)
                if metadata.get("tag_name") != asset_ref or metadata.get("draft") is not False or type(metadata.get("prerelease")) is not bool:
                    raise ValueError("Official binary-release metadata is not the frozen source build")
            arch = "x64" if architecture == "x86_64" else "arm64"
            candidates = [r for r in metadata.get("assets", []) if isinstance(r, dict)
                and re.fullmatch(r"llama-[A-Za-z0-9._+-]+-bin-ubuntu-" + ("" if cpu else "cuda-12.8-") + arch + r"\.tar\.gz", str(r.get("name", "")))]
            if len(candidates) > 1:
                raise ValueError("Upstream release has ambiguous Linux assets")
            if candidates:
                row = candidates[0]
                expected_url = f"https://github.com/{repo}/releases/download/{quote(asset_ref, safe='')}/{row['name']}"
                digest = row.get("digest")
                if (row.get("browser_download_url") != expected_url or type(row.get("size")) is not int
                        or not 1 <= row["size"] <= _MAX_SOURCE or not isinstance(digest, str)
                        or re.fullmatch(r"sha256:[0-9a-f]{64}", digest) is None):
                    raise ValueError("Upstream Linux asset lacks an exact size/digest or left its release")
                asset = {"url": expected_url, "bytes": row["size"], "sha256": digest[7:], "release_ref": asset_ref, "release_prerelease": metadata["prerelease"]}
                if not cpu:
                    companions = [r for r in metadata.get("assets", []) if r.get("name") == "cudart-" + row["name"]]
                    if len(companions) != 1:
                        raise ValueError("Current CUDA binary has no single matching official runtime archive")
                    runtime = companions[0]
                    if (runtime.get("browser_download_url") != expected_url.rsplit("/", 1)[0] + "/cudart-" + row["name"]
                            or type(runtime.get("size")) is not int or not 1 <= runtime["size"] <= 1024**3
                            or not isinstance(runtime.get("digest"), str) or re.fullmatch(r"sha256:[0-9a-f]{64}", runtime["digest"]) is None):
                        raise ValueError("Current CUDA runtime archive lacks exact official metadata")
                    runtime_asset = {"url": runtime["browser_download_url"], "bytes": runtime["size"], "sha256": runtime["digest"][7:],
                        "release_ref": asset_ref, "release_prerelease": metadata["prerelease"]}
        result = {"schema_version": 1, "release": release, "architecture": architecture,
            "recipe": ("llama-linux-cpu-asset" if cpu else "llama-linux-cuda-asset") if asset else "llama-cmake",
            "cuda": not cpu, "asset": asset, "download_bytes_upper_bound": 2 * 1024**3 if runtime_asset else _MAX_SOURCE,
            "expanded_bytes_upper_bound": _MAX_EXPANDED,
            "may_compile": asset is None, "working_runtime_unchanged_during_preparation": True}
        if runtime_asset is not None:
            result["runtime_asset"] = runtime_asset
        if asset is None and architecture == "x86_64":
            from .optional_native_build_tools import identity
            result["runtime_support_sha256"] = identity()
        return validate_native_preparation_review(result)

    def _command(self, argv, directory, *, phase, deadline, cancelled, cancellation, environment=None,
                 accept_help_exit_one=False):
        _check(cancelled, deadline)
        timeout = min(MAX_NATIVE_SOURCE_BUILD_SECONDS if phase == "build" else 1800,
            max(1, int(deadline - time.monotonic())))
        result = self.runner.run(self.request_factory(phase, timeout), argv, cwd=directory,
            timeout_seconds=timeout, cancellation=cancellation, environment_overrides=environment)
        informational_help = (accept_help_exit_one is True and phase == "help-probe"
            and len(argv) == 2 and argv[-1] == "--help"
            and result.status == "failed" and result.returncode == 1)
        if (result.status != "completed" or result.returncode != 0) and not informational_help:
            raise RuntimeError(f"Optional release {phase} failed ({result.status}); inspect its process log. The working runtime was retained.")
        _check(cancelled, deadline)
        return result

    def prepare(self, reviewed, directory, *, architecture, max_build_jobs, cancellation,
                timeout_seconds=1800, progress=lambda **_: None):
        if isinstance(reviewed, dict) and reviewed.get("recipe") == "ninfer-linux-asset":
            from .ninfer_release_preparation import NinferReleasePreparer
            return NinferReleasePreparer(runner=self.runner, downloader=self.downloader).prepare(reviewed, directory,
                architecture=architecture, max_build_jobs=max_build_jobs, cancellation=cancellation,
                timeout_seconds=timeout_seconds, progress=progress)
        # Recompute code-owned fields, but keep the exact reviewed asset; no
        # network re-resolution or new moving release is allowed on execution.
        validate_native_preparation_review(reviewed)
        release = validate_resolved_release(reviewed["release"])
        if (release["component_id"] not in _NATIVE_LLAMA or reviewed["architecture"] != architecture
                or reviewed["recipe"] not in {"llama-linux-cpu-asset", "llama-linux-cuda-asset", "llama-cmake", BEE_ASSET_RECIPE}
                or type(max_build_jobs) is not int or not 1 <= max_build_jobs <= 128
                or type(timeout_seconds) is not int or not 1 <= timeout_seconds <= native_preparation_timeout_limit(reviewed)):
            raise ValueError("Native preparation review or resource bounds are invalid")
        cmake = None
        needs_tools = False
        if reviewed["asset"] is None:
            cmake = shutil.which("cmake")
            needs_tools = "runtime_support_sha256" in reviewed or cmake is None or shutil.which("c++") is None or (reviewed["cuda"] and shutil.which("nvcc") is None)
            if needs_tools and (architecture != "x86_64" or "runtime_support_sha256" not in reviewed):
                raise RuntimeError("This current release needs its reviewed optional C++/CUDA build tools. Refresh the source review; no working runtime or system package was changed.")
        if needs_tools:
            from .optional_native_build_tools import preflight
            preflight(cuda=reviewed["cuda"])
        directory = Path(directory).absolute()
        if directory.exists() or directory.is_symlink() or any(p.is_symlink() for p in directory.parents):
            raise ValueError("Native preparation needs a fresh owned staging directory")
        directory.mkdir(parents=True, mode=0o700)
        cancelled = cancellation.is_set
        deadline = time.monotonic() + timeout_seconds
        bee = reviewed["recipe"] == BEE_ASSET_RECIPE
        extra_evidence = []
        if bee:
            from .beellama_release_assets import validate_driver
            smi = shutil.which("nvidia-smi") or "/usr/lib/wsl/lib/nvidia-smi"
            driver = self._command([smi, "--query-gpu=driver_version", "--format=csv,noheader"], directory,
                phase="driver-probe", deadline=min(deadline, time.monotonic()+10),
                cancelled=cancelled, cancellation=cancellation)
            validate_driver(read_bounded_bytes(Path(driver.log_path), max_bytes=65536))
            extra_evidence.append(driver)
        build_tools = None
        if needs_tools:
            from .optional_native_build_tools import prepare
            build_tools = prepare(directory / "tools", downloader=self.downloader, cancelled=cancelled,
                deadline=deadline, progress=progress, cuda=reviewed["cuda"])
            cmake = build_tools["cmake"]
        inputs = directory / "input.tar.gz"
        asset = reviewed["asset"]
        source = release["source_url"] if asset is None else asset["url"]
        downloaded = self.downloader(source, inputs, maximum_bytes=(reviewed["download_bytes_upper_bound"] if bee else _MAX_SOURCE) - (build_tools["download_bytes"] if build_tools else 0), deadline=deadline,
            cancelled=cancelled, expected_bytes=None if asset is None else asset["bytes"],
            expected_sha256=None if asset is None else asset["sha256"], progress=progress)
        source_root = directory / "source"
        # Reviewed source trees also contain internal header aliases. The
        # extractor materializes only bounded in-tree regular-file copies.
        unpack_release_source(inputs, source_root, cancelled=cancelled, deadline=deadline, allow_file_links=True)
        source_notices = source_runtime_notices(source_root, cuda=bool(build_tools and reviewed["cuda"]), build_tools=build_tools) if asset is None else {}
        if asset is None:
            build = directory / "build"
            progress(phase="configuring", message="Preparing current upstream source; other work can continue")
            options = [cmake, "-S", str(source_root), "-B", str(build), "-DCMAKE_BUILD_TYPE=Release",
                "-DGGML_NATIVE=OFF", "-DLLAMA_CURL=OFF", "-DLLAMA_BUILD_TESTS=OFF",
                "-DFETCHCONTENT_FULLY_DISCONNECTED=ON", "-DCMAKE_BUILD_RPATH_USE_ORIGIN=ON",
                "-DCMAKE_BUILD_WITH_INSTALL_RPATH=ON", "-DCMAKE_INSTALL_RPATH=$ORIGIN",
                "-DGGML_CUDA=" + ("ON" if reviewed["cuda"] else "OFF")]
            if release["component_id"] == "inference.beellama":
                # Match the publisher's KVarN/Flash Attention release build.
                options.extend(("-DGGML_CUDA_KVARN=ON", "-DGGML_CUDA_FA=ON"))
            if build_tools:
                options.append("-DCMAKE_CXX_COMPILER=" + build_tools["cxx"])
                if reviewed["cuda"]:
                    options.extend(("-DCMAKE_CUDA_COMPILER=" + build_tools["cuda"],
                        "-DCMAKE_CUDA_HOST_COMPILER=" + build_tools["cxx"], "-DCUDAToolkit_ROOT=" + build_tools["toolkit"]))
                    options.extend(build_tools["cuda_options"])
            if reviewed["cuda"]:
                # The contained compiler has no CUDA devices. NVML can still
                # report capabilities without loading a model or allocating
                # device memory; pass explicit targets instead of `native`.
                smi = shutil.which("nvidia-smi")
                if smi is None and Path("/usr/lib/wsl/lib/nvidia-smi").is_file():
                    smi = "/usr/lib/wsl/lib/nvidia-smi"
                if smi is None:
                    raise RuntimeError("CUDA compilation needs NVIDIA's read-only GPU capability query; no working runtime was changed.")
                hardware = self._command([smi, "--query-gpu=compute_cap", "--format=csv,noheader"], directory,
                    phase="hardware-probe", deadline=min(deadline, time.monotonic() + 10),
                    cancelled=cancelled, cancellation=cancellation)
                architectures = cuda_architectures(read_bounded_bytes(Path(hardware.log_path), max_bytes=65536))
                options.append("-DCMAKE_CUDA_ARCHITECTURES=" + architectures)
                if build_tools:
                    from .optional_native_build_tools import probe_arguments
                    progress(phase="configuring", message="Checking the matched CUDA compiler and headers before the engine build")
                    self._command(probe_arguments(build_tools, directory, architectures), directory, phase="configure", deadline=deadline,
                        cancelled=cancelled, cancellation=cancellation, environment=build_tools["environment"])
            self._command(options, directory, phase="configure", deadline=deadline,
                cancelled=cancelled, cancellation=cancellation,
                environment=None if build_tools is None else build_tools["environment"])
            progress(phase="building", message="Compiling optional engine; large CUDA builds can take about an hour on a six-core PC. Progress and cancellation remain available.")
            self._command([cmake, "--build", str(build), "--config", "Release", "--target", "llama-server",
                "--parallel", str(max_build_jobs)], directory, phase="build", deadline=deadline,
                cancelled=cancelled, cancellation=cancellation,
                environment=None if build_tools is None else build_tools["environment"])
            runtime = build / "bin"
            stage_build_runtime_libraries(build, runtime, cancelled=cancelled, deadline=deadline)
        else:
            runtime = source_root
        servers = [p for p in runtime.rglob("llama-server") if p.is_file() and not p.is_symlink()]
        if len(servers) != 1:
            raise ValueError("Upstream output does not have one supported llama-server")
        server = servers[0]
        runtime_input = None
        if reviewed.get("runtime_asset") is not None:
            companion = reviewed["runtime_asset"]
            runtime_input = self.downloader(companion["url"], directory / "cuda-runtime.tar.gz",
                maximum_bytes=1024**3, expected_bytes=companion["bytes"], expected_sha256=companion["sha256"],
                deadline=deadline, cancelled=cancelled, progress=progress)
            runtime_tree = directory / "cuda-runtime"
            unpack_release_source(directory / "cuda-runtime.tar.gz", runtime_tree,
                cancelled=cancelled, deadline=deadline, allow_file_links=True)
            libraries = [p for p in runtime_tree.rglob("*") if p.is_file() and _LIBRARY.fullmatch(p.name)]
            if not libraries or len(libraries) > 60:
                raise ValueError("Official CUDA runtime archive has no bounded supported libraries")
            for library in libraries:
                _check(cancelled, deadline)
                target = server.parent / library.name
                if target.exists():
                    if _digest_file(target) != _digest_file(library):
                        raise ValueError("Official CUDA runtime library conflicts with its engine archive")
                else:
                    shutil.copyfile(library, target)
                    target.chmod(0o644)
        if build_tools and reviewed["cuda"]:
            for stem in ("cudart", "cublas", "cublasLt"):
                candidates = list((Path(build_tools["toolkit"]) / "lib").glob("lib" + stem + ".so.[0-9]*"))
                if not candidates:
                    raise ValueError("The image-owned CUDA toolkit is missing " + stem)
                library = min(candidates, key=lambda path: len(path.name))
                shutil.copyfile(library, server.parent / library.name)
        environment = {"LD_LIBRARY_PATH": str(server.parent)}
        version = self._command([str(server), "--version"], server.parent, phase="version-probe",
            deadline=deadline, cancelled=cancelled, cancellation=cancellation, environment=environment)
        help_run = self._command([str(server), "--help"], server.parent, phase="help-probe",
            deadline=deadline, cancelled=cancelled, cancellation=cancellation, environment=environment,
            accept_help_exit_one=True)
        version_output = read_bounded_bytes(Path(version.log_path), max_bytes=65536)
        help_output = read_bounded_bytes(Path(help_run.log_path), max_bytes=256 * 1024)
        if not version_output or any(flag not in help_output for flag in (b"--model", b"--host", b"--port", b"--ctx-size", b"--parallel")):
            raise ValueError("Current upstream server is incompatible with AR's required launch controls")
        artifact = directory / "prepared-runtime.tar.gz"
        bee_options = {}
        if source_notices:
            notice_root = runtime / "notices"
            notice_root.mkdir(mode=0o700)
            notice_paths = {}
            for name, data in source_notices.items():
                path = notice_root / name
                with path.open("xb") as stream:
                    stream.write(data)
                notice_paths["notices/" + name] = path
            bee_options["notices"] = notice_paths
        if bee:
            from .beellama_release_assets import LIBRARY, MAX_PAYLOAD, notice_files
            if release["version"].encode() not in version_output:
                raise ValueError("BeeLlama binary version differs from the frozen release")
            bee_options = {"library_pattern":LIBRARY, "maximum_payload_bytes":MAX_PAYLOAD, "notices":notice_files(runtime)}
        payloads = snapshot_native_payloads(runtime, artifact, help_output=help_output, cancelled=cancelled, deadline=deadline, **bee_options)
        if bee:
            from .beellama_release_assets import validate_dependency_output, LIBRARY
            selected = {path.name:path.resolve() for path in runtime.rglob("*")
                        if path.is_file() and (path.name == "llama-server" or LIBRARY.fullmatch(path.name))}
            ldd = shutil.which("ldd")
            if ldd is None:
                raise ValueError("BeeLlama publication needs the local native dependency checker")
            paths = list(selected.values())
            for offset in range(0, len(paths), 8):
                check = self._command([ldd, *map(str, paths[offset:offset+8])], runtime,
                    phase="dependency-probe", deadline=deadline, cancelled=cancelled,
                    cancellation=cancellation, environment=environment)
                validate_dependency_output(read_bounded_bytes(Path(check.log_path), max_bytes=65536), selected_paths=paths)
                extra_evidence.append(check)
        lock = validate_qualified_native_component_lock({"schema_version": BUNDLED_NATIVE_COMPONENT_LOCK_SCHEMA_VERSION,
            "component_id": release["component_id"], "platform": "linux", "architecture": architecture,
            "target": {"version": release["version"], "ref": release["revision"]},
            "artifact": {"file_name": artifact.name, "url": "ar-bundled://product", "bytes": artifact.stat().st_size,
                "sha256": _digest_file(artifact), "format": "tar.gz", "member_policy": "exact_members"},
            "payloads": payloads, "probe": {"executable": "bin/llama-server", "arguments": ["--version"],
                "expected_stdout_utf8": version_output.decode("utf-8"), "timeout_seconds": 30},
            "qualification": {"status": "qualified", "qualified_at": datetime.now(timezone.utc).isoformat(),
                "source_authority": source, "evidence": ["prepared-input-sha256:" + downloaded["sha256"],
                    *([] if runtime_input is None else ["prepared-runtime-sha256:" + runtime_input["sha256"]]),
                    *([] if "runtime_support_sha256" not in reviewed else ["prepared-support-sha256:" + reviewed["runtime_support_sha256"]]),
                    "version-process-log-sha256:" + version.log_sha256, "help-process-log-sha256:" + help_run.log_sha256,
                    *(["help-informational-exit-code:1"] if help_run.returncode == 1 else []),
                    *["native-dependency-log-sha256:"+row.log_sha256 for row in extra_evidence]]}})
        progress(phase="prepared", message="Exact optional release prepared; installing and verifying before selection")
        return {"lock": lock.as_dict(), "artifact_path": str(artifact), "input": downloaded,
            "process_evidence": [version.as_dict(), help_run.as_dict(), *[row.as_dict() for row in extra_evidence]]}
