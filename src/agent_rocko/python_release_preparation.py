"""Freeze compatible wheels for an optional runtime before offline assembly.

Resolution reads registry metadata through uv with source builds disabled.
Assembly consumes the selected wheel hashes, not another moving resolution.
The app's own Python environment is never an installation target.
"""
from __future__ import annotations

from itertools import chain
import hashlib
import json
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import tarfile
import time
import tomllib
import zipfile
from urllib.parse import unquote, urlsplit

from packaging.markers import default_environment
from packaging.requirements import Requirement
from packaging.tags import compatible_tags, cpython_tags
from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import Version

PYTHON_VERSION = "3.12.14"
MAX_PACKAGES = 512
MAX_DOWNLOAD_BYTES = 24 * 1024**3
MAX_EXPANDED_BYTES = 48 * 1024**3
_WHEEL_HOSTS = frozenset({"files.pythonhosted.org", "download.pytorch.org", "download-r2.pytorch.org"})
_SHA = re.compile(r"[0-9a-f]{64}\Z")
_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*\Z")
PYTHON_ENGINES = {"inference.vllm": "vllm", "inference.vllm-isolated": "vllm",
    "inference.sglang": "sglang", "omni.comfyui": "comfyui", "inference.strata": "strata", "inference.exllamav3": "exllamav3", "inference.hyperqwen": "vllm"}
PACK_PREPARATION_RECIPES = frozenset({"isolated-python-wheels", "strata-release-components", "magnitude-linux-asset", "tqllm-cmake", "maya-cmake"})


def _direct_wheel_hosts(url, direct_wheel_urls):
    from .python_engine_jit_support import CUDA_TILE_URL
    if url not in direct_wheel_urls:
        return _WHEEL_HOSTS
    return _WHEEL_HOSTS | ({"pypi.nvidia.com"} if url == CUDA_TILE_URL else {"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"})


def runtime_expansion_metadata(archives, wheels, *, cancelled, deadline):
    """Count actual archive entries and shared parents; retain the same ceiling."""
    from .native_release_preparation import _check
    total = count = 0
    parents = set()
    def reserve(name, size, prefix):
        nonlocal total, count
        _check(cancelled, deadline)
        total += size
        count += 1
        parents.update(prefix + str(parent) for parent in PurePosixPath(name).parents if str(parent) != ".")
        # Room for generated metadata and console wrappers remains explicit.
        if count + len(parents) + 4096 > 131072:
            raise ValueError("Current runtime entries exceed the reviewed file-count ceiling")
    for index, path in enumerate(archives):
        with tarfile.open(path, "r:*") as archive:
            for member in archive:
                reserve(member.name, member.size, "archive:" + str(index) + ":")
    for path in wheels:
        with zipfile.ZipFile(path) as archive:
            for member in archive.infolist():
                reserve(member.filename, member.file_size, "site:")
    return total, count + len(parents) + 4096


def registry_requirements(text):
    """Accept package constraints, never shell flags, URLs or build backends."""
    if not isinstance(text, str) or len(text.encode("utf-8")) > 65536:
        raise ValueError("Runtime requirements exceed their source bound")
    result = []
    for raw in text.splitlines():
        line = raw.partition("#")[0].strip()
        if not line:
            continue
        if len(line) > 2048 or line.startswith("-") or "\\" in line:
            raise ValueError("This upstream requirement needs a separate reviewed source recipe")
        requirement = Requirement(line)
        if requirement.url is not None or not _NAME.fullmatch(canonicalize_name(requirement.name)):
            raise ValueError("Optional Python dependencies must be registry packages")
        result.append(str(requirement))
        if len(result) > MAX_PACKAGES:
            raise ValueError("Runtime requirements exceed their package bound")
    if not result:
        raise ValueError("The selected runtime has no registry requirements")
    return "\n".join(result) + "\n"


def target_wheel_tags(architecture, glibc_minor):
    if architecture not in {"x86_64", "aarch64"} or type(glibc_minor) is not int or not 17 <= glibc_minor <= 99:
        raise ValueError("Optional Python runtime needs a supported Linux/glibc target")
    platforms = []
    legacy = {17: "manylinux2014", 12: "manylinux2010", 5: "manylinux1"}
    for minor in range(glibc_minor, 4 if architecture == "x86_64" else 16, -1):
        platforms.append(f"manylinux_2_{minor}_{architecture}")
        if minor in legacy:
            platforms.append(legacy[minor] + "_" + architecture)
    platforms.append("linux_" + architecture)
    return list(dict.fromkeys(chain(
        cpython_tags(python_version=(3, 12), abis=["cp312"], platforms=platforms),
        compatible_tags(python_version=(3, 12), interpreter="cp312", platforms=platforms))))


def locked_wheel_closure(payload, *, architecture, glibc_minor, required_packages, size_resolver=None,
                         direct_wheel_urls=frozenset(), python_version=PYTHON_VERSION):
    """Select one compatible, hashed official wheel for every resolved package."""
    if not isinstance(payload, bytes) or len(payload) > 8 * 1024**2:
        raise ValueError("Resolved wheel metadata exceeds its bound")
    from .python_engine_jit_support import CUDA_TILE_URL, CUDA_TILE_SHA256, CUDA_TILE_BYTES
    if not isinstance(direct_wheel_urls, frozenset) or any(not (url == CUDA_TILE_URL or
            url.startswith("https://github.com/turboderp-org/exllamav3/releases/download/")
            or url.startswith("https://download.pytorch.org/whl/cu130/torch-")) for url in direct_wheel_urls):
        raise ValueError("Only the known source-paired official wheels may bypass registry selection")
    document = tomllib.loads(payload.decode("utf-8"))
    rows = document.get("packages")
    if document.get("lock-version") != "1.0" or not isinstance(rows, list) or not 1 <= len(rows) <= MAX_PACKAGES:
        raise ValueError("Resolved wheel closure has invalid package records")
    ranking = {tag: index for index, tag in enumerate(target_wheel_tags(architecture, glibc_minor))}
    environment = default_environment()
    environment.update(os_name="posix", sys_platform="linux", platform_machine=architecture, platform_system="Linux",
        implementation_name="cpython", platform_python_implementation="CPython",
        python_version="3.12", python_full_version=python_version, implementation_version=python_version, extra="")
    packages, wheels, total = {}, [], 0
    for row in rows:
        if isinstance(row, dict) and isinstance(row.get("archive"), dict) and row["archive"].get("url") in direct_wheel_urls:
            # Only a source-recipe's exact official wheel URL may become a
            # wheel record. Arbitrary source archives and VCS remain refused.
            frozen = row["archive"]
            row = {**row, "wheels": [{key:frozen[key] for key in ("url", "hashes", "size") if key in frozen}]}
            del row["archive"]
        if not isinstance(row, dict) or any(key in row for key in ("directory", "vcs", "archive")):
            raise ValueError("Source trees and arbitrary URLs are not an offline wheel closure")
        marker = row.get("marker")
        if marker is not None:
            from packaging.markers import Marker
            if not Marker(marker).evaluate(environment):
                continue
        name, version = row.get("name"), row.get("version")
        if not isinstance(name, str) or canonicalize_name(name) != name or not _NAME.fullmatch(name) or name in packages:
            raise ValueError("Resolved packages have invalid or repeated names")
        if not isinstance(version, str) or len(version) > 96:
            raise ValueError("Resolved package version is invalid")
        parsed_version = Version(version)
        choices = row.get("wheels")
        if not isinstance(choices, list) or not 1 <= len(choices) <= 4096:
            raise ValueError("A compatible prebuilt wheel is required; no source build was run")
        candidates = []
        for wheel in choices:
            if not isinstance(wheel, dict) or "path" in wheel:
                raise ValueError("Wheel metadata must identify its official registry URL")
            url = wheel.get("url")
            if not isinstance(url, str) or len(url) > 4096:
                raise ValueError("Wheel URL is invalid")
            parsed = urlsplit(url)
            filename = unquote(parsed.path.rsplit("/", 1)[-1])
            if (parsed.scheme != "https" or (parsed.hostname not in _WHEEL_HOSTS and url not in direct_wheel_urls) or parsed.port not in (None, 443)
                    or parsed.username or parsed.password or parsed.fragment or parsed.query
                    or "/" in filename or "\\" in filename or len(filename) > 255):
                raise ValueError("Wheel download left the known public registries")
            wheel_name, wheel_version, build, tags = parse_wheel_filename(filename)
            if wheel_name != name or wheel_version != parsed_version or wheel.get("name", filename) != filename:
                raise ValueError("Wheel filename differs from its resolved package")
            matching = [ranking[tag] for tag in tags if tag in ranking]
            if not matching:
                continue
            size, digest = wheel.get("size"), wheel.get("hashes", {}).get("sha256")
            if url == CUDA_TILE_URL and (url not in direct_wheel_urls or digest != CUDA_TILE_SHA256 or size not in (None, CUDA_TILE_BYTES)):
                raise ValueError("The code-owned SGLang NVIDIA wheel differs from its exact size or hash")
            if ((size is not None and (type(size) is not int or not 1 <= size <= 16 * 1024**3))
                    or not isinstance(digest, str) or not _SHA.fullmatch(digest)):
                raise ValueError("Compatible wheel lacks its exact byte count and SHA-256")
            candidates.append((min(matching), filename, {"name": name, "version": version,
                "filename": filename, "url": url, "bytes": size, "sha256": digest}))
        if not candidates:
            raise ValueError(f"This release has no compatible Python/Linux wheel for {name}=={version}")
        candidates.sort(key=lambda item: (item[0], item[1]))
        selected = candidates[0][2]
        if selected["bytes"] is None:
            if size_resolver is None:
                raise ValueError("Selected wheel needs its exact byte count: " + name)
            selected["bytes"] = size_resolver(selected["url"])
            if type(selected["bytes"]) is not int or not 1 <= selected["bytes"] <= 16 * 1024**3:
                raise ValueError("Selected wheel byte count is outside its bound")
        total += selected["bytes"]
        if total > MAX_DOWNLOAD_BYTES:
            raise ValueError("Resolved dependencies exceed the reviewed download limit")
        packages[name] = version
        wheels.append(selected)
    if not packages or any(packages.get(name) != version for name, version in required_packages.items()):
        raise ValueError("Resolved dependency closure changed the exact requested runtime")
    wheels.sort(key=lambda item: item["name"])
    requirements = "".join(f"{item['name']}=={item['version']} --hash=sha256:{item['sha256']}\n" for item in wheels)
    return {"packages": packages, "wheels": wheels, "download_bytes": total, "requirements": requirements}


def resolve_wheel_size(url, *, deadline, cancelled, direct_wheel_urls=frozenset()):
    """Some official indexes omit size; freeze HEAD metadata before download."""
    import urllib.request
    from .native_artifact_acquisition import _BoundedHttpsRedirectHandler
    from .native_release_preparation import _check
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or (parsed.hostname not in _WHEEL_HOSTS and url not in direct_wheel_urls) or parsed.port not in (None, 443)
            or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise ValueError("Wheel metadata left the known public registries")
    _check(cancelled, deadline)
    from .python_engine_jit_support import CUDA_TILE_URL, CUDA_TILE_BYTES
    if url == CUDA_TILE_URL and url in direct_wheel_urls:
        return CUDA_TILE_BYTES
    hosts = _direct_wheel_hosts(url, direct_wheel_urls)
    opener = urllib.request.build_opener(_BoundedHttpsRedirectHandler(hosts))
    request = urllib.request.Request(url, method="HEAD", headers={"Accept-Encoding": "identity"})
    with opener.open(request, timeout=min(5, max(1, deadline - time.monotonic()))) as response:
        length = response.headers.get("Content-Length")
        if response.status != 200 or length is None or not length.isdecimal():
            raise ValueError("Official wheel metadata did not provide its exact byte count")
        result = int(length)
    _check(cancelled, deadline)
    if not 1 <= result <= 16 * 1024**3:
        raise ValueError("Official wheel byte count is outside its bound")
    return result


def python_preparation_review(release, *, architecture):
    from .upstream_component_releases import validate_resolved_release
    source = validate_resolved_release(release)
    if source["component_id"] not in PYTHON_ENGINES or architecture != "x86_64":
        raise ValueError("This runtime needs its engine/architecture-specific preparation recipe")
    if source["component_id"] == "inference.strata":
        from .strata_release_preparation import component_review
        return component_review(source, architecture=architecture)
    if source["component_id"] not in {"omni.comfyui", "inference.exllamav3", "inference.hyperqwen"}:
        # Published wheel versions must identify the exact reviewed source tag.
        # An arbitrary moving source branch is not a registry distribution.
        if source["channel"] != "stable":
            raise ValueError("Python engine wheels require an exact stable upstream release")
        Version(source["version"])
    return {"schema_version": 1, "release": source, "architecture": architecture,
        "recipe": "isolated-python-wheels", "cuda": source["component_id"] != "omni.comfyui", "asset": None,
        "python_version": PYTHON_VERSION, "download_bytes_upper_bound": MAX_DOWNLOAD_BYTES,
        "expanded_bytes_upper_bound": MAX_EXPANDED_BYTES, "may_compile": False,
        "working_runtime_unchanged_during_preparation": True}


def validate_python_preparation_review(review):
    if not isinstance(review, dict) or review != python_preparation_review(
            review.get("release"), architecture=review.get("architecture")):
        raise ValueError("Python preparation review differs from its known recipe")
    return review


def _digest_bridge():
    return hashlib.sha256(Path(__file__).with_name("exllamav3_launch_bridge.py").read_bytes()).hexdigest()


def python_source_identity(review):
    source = review["release"]
    from .python_engine_jit_support import COMPONENTS, source_identity
    if source["component_id"] in COMPONENTS:
        return json.dumps({key:source[key] for key in ("component_id", "version", "revision", "source_url")}
            | {"architecture":review["architecture"], "python_version":review["python_version"],
                "support_inputs":source_identity(source["component_id"])},sort_keys=True,separators=(",", ":")).encode()
    if source["component_id"] == "inference.hyperqwen":
        from .hyperqwen_release_preparation import source_identity, RECIPE
        return json.dumps({key:source[key] for key in ("component_id", "version", "revision", "source_url")}
            | {"architecture":review["architecture"], "python_version":review["python_version"],
                "support_inputs":source_identity(), "post_install":RECIPE}, sort_keys=True, separators=(",", ":")).encode()
    if source["component_id"] == "inference.exllamav3":
        from .tabby_release_preparation import support_lock
        lock = support_lock()
        support = next(r for r in lock["files"] if r["relative_path"] == lock["isolated_runtime"]["support_archive"])
        return json.dumps({key:source[key] for key in ("component_id", "version", "revision", "source_url")}
            | {"architecture":review["architecture"], "python_version":review["python_version"],
                "compiler_sha256":support["sha256"], "bridge_sha256":_digest_bridge()}, sort_keys=True, separators=(",", ":")).encode()
    if review["recipe"] in {"magnitude-linux-asset", "tqllm-cmake", "maya-cmake"}:
        from .native_pack_release_preparation import source_identity
        return source_identity(review)
    if review["recipe"] == "strata-release-components":
        return json.dumps({key: source[key] for key in ("component_id", "version", "revision", "source_url")}
            | {"architecture": review["architecture"], "python_family": review["python_family"],
               "engine_sha256": review["asset"]["sha256"], "control_sha256": review["control_asset"]["sha256"],
               **({"native_build": review["native_build"]} if review.get("native_build") else {}),
               "adapter_sha256": review["adapter_sha256"]}, sort_keys=True, separators=(",", ":")).encode()
    return json.dumps({key: source[key] for key in ("component_id", "version", "revision", "source_url")}
        | {"architecture": review["architecture"], "python_version": review["python_version"]},
        sort_keys=True, separators=(",", ":")).encode()


def validate_current_preparation_review(review):
    from .native_release_preparation import validate_native_preparation_review
    if isinstance(review, dict) and review.get("recipe") in {"magnitude-linux-asset", "tqllm-cmake", "maya-cmake"}:
        from .native_pack_release_preparation import validate_review
        return validate_review(review)
    if isinstance(review, dict) and review.get("recipe") == "strata-release-components":
        from .strata_release_preparation import validate_component_review
        return validate_component_review(review)
    if isinstance(review, dict) and review.get("recipe") == "isolated-python-wheels":
        return validate_python_preparation_review(review)
    return validate_native_preparation_review(review)


class OptionalRuntimePreparer:
    """Known preparation families; never model-authored installation commands."""
    def __init__(self, *, runner=None, request_factory=None):
        from .native_release_preparation import NativeReleasePreparer
        self.native = NativeReleasePreparer(runner=runner, request_factory=request_factory)
        self.python = PythonReleasePreparer(runner=runner, request_factory=request_factory)
        from .native_pack_release_preparation import NativePackReleasePreparer
        self.native_pack = NativePackReleasePreparer(runner=runner, request_factory=request_factory)

    def review(self, release, *, architecture):
        from .native_pack_release_preparation import COMPONENTS
        preparer = self.native_pack if release["component_id"] in COMPONENTS else self.python if release["component_id"] in PYTHON_ENGINES else self.native
        return preparer.review(release, architecture=architecture)

    def prepare(self, review, directory, **kwargs):
        validate_current_preparation_review(review)
        preparer = (
            self.native_pack
            if review["recipe"] in {"magnitude-linux-asset", "tqllm-cmake", "maya-cmake"}
            else self.python if review["recipe"] in PACK_PREPARATION_RECIPES
            else self.native
        )
        return preparer.prepare(review, directory, **kwargs)


class PythonReleasePreparer:
    def __init__(self, *, runner, request_factory, downloader=None):
        from .native_release_preparation import download_release_input
        self.runner, self.request_factory = runner, request_factory
        self.downloader = downloader or download_release_input

    review = staticmethod(python_preparation_review)

    def prepare(self, reviewed, directory, *, architecture, cancellation, timeout_seconds=1800,
                max_build_jobs=1, progress=lambda **_: None):
        from .bounded_json import read_bounded_bytes
        from .component_packs import validate_component_pack_lock
        from .native_release_preparation import _check, _digest_file, unpack_release_source
        from .product_source import resolve_product_source_root
        validate_current_preparation_review(reviewed)
        from .native_install_limits import native_preparation_timeout_limit
        if architecture != reviewed["architecture"] or type(timeout_seconds) is not int or not 1 <= timeout_seconds <= max(3600, native_preparation_timeout_limit(reviewed)):
            raise ValueError("Python preparation architecture or time bound is invalid")
        directory = Path(directory).absolute()
        if directory.exists() or directory.is_symlink() or any(p.is_symlink() for p in directory.parents):
            raise ValueError("Python preparation requires fresh owned staging")
        if reviewed["recipe"] == "strata-release-components":
            # Refuse before downloading/expanding either publisher component.
            parent = next(p for p in directory.parents if p.exists())
            required_space = reviewed["download_bytes_upper_bound"] + reviewed["expanded_bytes_upper_bound"] * 2 + 1024**3
            if shutil.disk_usage(parent).free < required_space:
                raise RuntimeError("Insufficient disk headroom for reviewed Strata staging and installation; no component was downloaded")
        directory.mkdir(mode=0o700, parents=True)
        deadline, cancelled = time.monotonic() + timeout_seconds, cancellation.is_set
        inputs = directory / "inputs"
        inputs.mkdir()
        files, paths = [], {}
        license_id = "upstream-runtime-notices"

        def add(path, relative, source, *, role="content", executable=False):
            _check(cancelled, deadline)
            digest = _digest_file(path)
            row = {"relative_path": relative, "sha256": digest, "size_bytes": path.stat().st_size,
                "media_type": "application/octet-stream", "role": role, "license_id": license_id,
                "source_uri": source, "executable": executable}
            files.append(row)
            paths[digest] = str(path)
            return row

        def generated(name, value, *, role="content", executable=False):
            path = inputs / ("generated-" + str(len(files)))
            path.write_bytes(value)
            source = "ar-bundled://product/config/product/component-pack-assets/" + _digest_file(path) + ".blob"
            return add(path, name, source, role=role, executable=executable)

        def derived(path, relative, derivation, *, role="content"):
            row = add(path, relative, "ar-derived:sha256:" + _digest_file(path), role=role)
            generated("preparation/derivation-" + str(len(files)) + ".json", json.dumps({
                "schema_version": 1, "output_sha256": row["sha256"], "output_path": relative,
                "inputs": derivation, "normalizer_sha256": _digest_file(Path(__file__)),
            }, sort_keys=True).encode())
            return row

        source = reviewed["release"]
        engine = PYTHON_ENGINES[source["component_id"]]
        support = None
        required = {}
        python_version = PYTHON_VERSION
        strata = tabby = hyper = jit = None
        direct_wheel_urls = frozenset()
        if engine == "strata":
            from .strata_release_preparation import component_inputs
            strata = component_inputs(reviewed, directory, downloader=self.downloader, cancelled=cancelled,
                deadline=deadline, progress=progress, runner=self.runner, request_factory=self.request_factory,
                cancellation=cancellation, max_build_jobs=max_build_jobs)
            python_version = strata["python_version"]
            support = strata["support_archive"]
            required = strata["required_packages"]
            derivation = strata["normalization"]
            derived(strata["python_archive"], "inputs/python.tar.gz", derivation)
            derived(support, "inputs/source-support.tar.gz", derivation, role="source")
        bootstrap = resolve_product_source_root() / "config/product/component-packs/inference.vllm-isolated-linux-x86_64.json"
        base = validate_component_pack_lock(json.loads(read_bounded_bytes(bootstrap, max_bytes=4 * 1024**2)))
        spec = base["isolated_runtime"]
        if base["python"]["version"] != PYTHON_VERSION:
            raise ValueError("Python preparation bootstrap ABI differs from its reviewed recipe")
        for relative in ((spec["installer_archive"],) if strata else (spec["interpreter_archive"], spec["installer_archive"])):
            original = next(row for row in base["files"] if row["relative_path"] == relative)
            path = inputs / Path(relative).name
            self.downloader(original["source_uri"], path, maximum_bytes=128 * 1024**2,
                expected_bytes=original["size_bytes"], expected_sha256=original["sha256"], deadline=deadline,
                cancelled=cancelled, progress=progress)
            add(path, relative, original["source_uri"])
        tools = directory / "tools"
        unpack_release_source(inputs / "uv.tar.gz", tools, cancelled=cancelled, deadline=deadline, allow_file_links=True)
        uv = tools / "uv"
        if uv.is_symlink() or not uv.is_file():
            raise ValueError("The verified dependency resolver executable is unavailable")
        if strata:
            requirements = strata["requirements"]
        elif engine == "exllamav3":
            from .tabby_release_preparation import prepare_support
            tabby = prepare_support(reviewed, directory, downloader=self.downloader, cancelled=cancelled,
                deadline=deadline, progress=progress)
            support, requirements, required = tabby["support"], tabby["requirements"], tabby["required"]
            direct_wheel_urls = tabby["direct"]
            derived(support, "inputs/source-support.tar.gz", tabby["derivation"], role="source")
        elif source["component_id"] == "inference.hyperqwen":
            from .hyperqwen_release_preparation import prepare_support
            hyper = prepare_support(reviewed, directory, downloader=self.downloader, cancelled=cancelled,
                deadline=deadline, progress=progress)
            support, requirements, required = hyper["support"], hyper["requirements"], hyper["required"]
            derived(support, "inputs/source-support.tar.gz", hyper["derivation"], role="source")
        elif engine == "comfyui":
            archive = directory / "source.tar.gz"
            self.downloader(source["source_url"], archive, maximum_bytes=512 * 1024**2,
                deadline=deadline, cancelled=cancelled, progress=progress)
            tree = directory / "source"
            unpack_release_source(archive, tree, cancelled=cancelled, deadline=deadline)
            requirements = registry_requirements(read_bounded_bytes(tree / "requirements.txt", max_bytes=65536).decode("utf-8"))
            # These packages travel with the chosen Comfy source, rather than
            # following independent newest frontend/templates/docs versions.
            for line in requirements.splitlines():
                requirement = Requirement(line)
                if canonicalize_name(requirement.name).startswith("comfyui-"):
                    pins = list(requirement.specifier)
                    if len(pins) != 1 or pins[0].operator != "==":
                        raise ValueError("Current ComfyUI UI assets need exact source-aligned pins")
                    required[canonicalize_name(requirement.name)] = pins[0].version
            support = inputs / "source-support.tar.gz"
            with tarfile.open(support, "w:gz", compresslevel=1) as output:
                for path in sorted(tree.rglob("*")):
                    _check(cancelled, deadline)
                    if path.is_file():
                        output.add(path, arcname="source/" + path.relative_to(tree).as_posix(), recursive=False)
            derived(support, "inputs/source-support.tar.gz", {"source_uri": source["source_url"],
                "source_sha256": _digest_file(archive)}, role="source")
        else:
            required[engine] = source["version"]
            requirements = engine + "==" + source["version"] + "\n"
            from .python_engine_jit_support import COMPONENTS, prepare_support
            if source['component_id'] in COMPONENTS:
                jit=prepare_support(source['component_id'],directory,cancelled=cancelled,deadline=deadline)
                support=jit['support'];requirements+=jit['requirements'];required.update(jit['required'])
                direct_wheel_urls=jit['direct']
                derived(support,"inputs/source-support.tar.gz",jit['derivation'],role="source")
        requirements += "pip\n"
        request = directory / "requirements.in"
        request.write_text(requirements, encoding="utf-8")
        lock_path = directory / "pylock.toml"
        progress(phase="resolving", message="Resolving current compatible prebuilt Python dependencies")
        libc, libc_version = platform.libc_ver()
        if libc != "glibc" or re.fullmatch(r"2\.[0-9]+", libc_version) is None:
            raise ValueError("Current Python wheels require a detected supported glibc runtime")
        glibc_minor = int(libc_version.split(".")[1])
        arguments = [str(uv), "pip", "compile", str(request), "--format", "pylock.toml",
            "--output-file", str(lock_path), "--python-version", python_version,
            "--python-platform", architecture + "-manylinux_2_" + str(glibc_minor), "--only-binary", ":all:",
            "--no-config", "--no-python-downloads", "--no-progress",
            "--default-index", "https://pypi.org/simple", "--torch-backend", "cu130" if hyper or jit else "auto",
            "--cache-dir", str(directory / "resolver-cache")]
        result = self.runner.run(self.request_factory("python-resolve", max(1, int(deadline - time.monotonic()))),
            arguments, cwd=directory, timeout_seconds=max(1, int(deadline - time.monotonic())), cancellation=cancellation)
        if result.status != "completed" or result.returncode != 0:
            raise RuntimeError("Current compatible Python wheels could not be resolved; inspect the preparation log. No source build or app-environment update was performed.")
        closure = locked_wheel_closure(read_bounded_bytes(lock_path, max_bytes=8 * 1024**2),
            architecture=architecture, glibc_minor=glibc_minor, required_packages=required,
            size_resolver=lambda url: resolve_wheel_size(url, deadline=deadline, cancelled=cancelled, direct_wheel_urls=direct_wheel_urls),
            direct_wheel_urls=direct_wheel_urls, python_version=python_version)
        if strata:
            input_bytes = reviewed["asset"]["bytes"] + reviewed["control_asset"]["bytes"] + strata["auxiliary_download_bytes"]
            installer_bytes = next(row["size_bytes"] for row in base["files"] if row["relative_path"] == spec["installer_archive"])
            if input_bytes + installer_bytes + closure["download_bytes"] > reviewed["download_bytes_upper_bound"]:
                raise ValueError("Current Strata dependencies exceed the reviewed download bound; request a new compatible recipe")
        if shutil.disk_usage(directory).free < closure["download_bytes"] * 4 + 1024**3:
            raise RuntimeError("Insufficient disk headroom for the current dependency closure; working runtimes are unchanged")
        wheels = inputs / "wheels"
        wheels.mkdir()
        for item in closure["wheels"]:
            path = wheels / item["filename"]
            self.downloader(item["url"], path, maximum_bytes=item["bytes"], expected_bytes=item["bytes"],
                expected_sha256=item["sha256"], deadline=deadline, cancelled=cancelled, progress=progress,
                allowed_hosts=_direct_wheel_hosts(item["url"],direct_wheel_urls))
            add(path, "inputs/wheels/" + item["filename"], item["url"], role="python-wheel")
        generated("inputs/requirements.txt", closure["requirements"].encode())
        generated("preparation/source-release.json", python_source_identity(reviewed))
        notice = ("Runtime source: " + source["source_url"] + "\nExact packages:\n"
            + "".join(name + "==" + version + "\n" for name, version in sorted(closure["packages"].items()))
            + "\nEach dependency wheel retains its own upstream license and notices.\n").encode()
        if tabby:
            notice += b"\nCurrent Tabby and compiler support:\n" + tabby["notice"]
        if strata:
            notice += strata['native_notices']
        if hyper:
            notice += b"\nCurrent HyperQwen core patches/KVarN and compiler support (optional FA2/PTH kernels disabled):\n" + hyper["notice"]
        if jit:
            notice += b"\nReused portable JIT compiler-support notices (including original bundle attributions):\n"+jit['notice']
        notice_row = generated("licenses/runtime-notices.txt", notice, role="license")
        sbom = generated("sbom.json", json.dumps({"bomFormat": "CycloneDX", "specVersion": "1.5", "version": 1,
            "components": [{"type": "library", "name": name, "version": version}
                for name, version in sorted(closure["packages"].items())]}, sort_keys=True).encode(), role="sbom")
        if strata:
            generated("bin/strata", strata["launcher"], executable=True)
        elif tabby:
            generated("bin/exllamav3", tabby["launcher"], executable=True)
        elif hyper:
            generated("bin/vllm", hyper["launcher"], executable=True)
        elif jit:
            generated("bin/"+engine,jit['launcher'],executable=True)
        elif engine != "comfyui":
            module = {"vllm": "vllm.entrypoints.cli.main", "sglang": "sglang.launch_server"}[engine]
            launcher = ('#!/bin/sh\nR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)\n'
                'export VLLM_PLUGINS=""\nexec "$R/runtime/python/bin/python3.12" -I -B -m ' + module + ' "$@"\n').encode()
            generated("bin/" + engine, launcher, executable=True)
        expanded_bytes, expanded_file_bound = runtime_expansion_metadata(
            (inputs / "python.tar.gz", inputs / "uv.tar.gz", *([support] if support else [])),
            wheels.glob("*.whl"), cancelled=cancelled, deadline=deadline)
        expansion = max(512 * 1024**2, expanded_bytes * 5 // 4 + 128 * 1024**2)
        if expansion > min(MAX_EXPANDED_BYTES, reviewed["expanded_bytes_upper_bound"]):
            raise ValueError("Current wheel closure exceeds the reviewed expansion bounds")
        runtime_spec = {"engine": engine, "interpreter_archive": "inputs/python.tar.gz",
            "interpreter_path": "python/bin/python3.12", "installer_archive": "inputs/uv.tar.gz",
            "installer_path": spec["installer_path"], "requirements_path": "inputs/requirements.txt",
            "wheel_directory": "inputs/wheels", "support_archive": "inputs/source-support.tar.gz" if support else None,
            "packages": closure["packages"], "max_expanded_files": max(40000, expanded_file_bound),
            "max_expanded_bytes": expansion, "timeout_seconds": min(timeout_seconds, 1800)}
        if hyper:
            from .hyperqwen_release_preparation import RECIPE
            runtime_spec["post_install"] = RECIPE
        evidence = hashlib.sha256(json.dumps({"release": source, "files": files,
            "resolver_output_sha256": _digest_file(lock_path)}, sort_keys=True).encode()).hexdigest()
        lock = {"schema_version": 1, "entry_category": "component", "entry_id": source["component_id"],
            "version": source["version"], "ref": source["revision"], "activation": "isolated_python_runtime",
            "python": {"version": python_version, "installation_mode": "isolated", "virtual_environment": False},
            "files": files, "licenses": [{"id": license_id, "spdx_expression": "LicenseRef-Upstream-Runtime-Notices",
                "acceptance_required": True, "notice_sha256": notice_row["sha256"]}],
            "sbom": {"file": "sbom.json", "format": "cyclonedx-json", "sha256": sbom["sha256"]},
            "qualification_evidence_sha256": evidence, "gpu_execution_required": engine != "comfyui", "isolated_runtime": runtime_spec}
        return {"lock": validate_component_pack_lock(lock), "paths_by_sha256": paths,
            "resolution": {"release": source, "packages": closure["packages"], "download_bytes": closure["download_bytes"],
                "pylock_sha256": _digest_file(lock_path)}, "process_evidence": [result.as_dict()]}
