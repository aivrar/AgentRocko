"""Build the reviewed Project Maya (mw00/project-maya) CUDA source in owned staging."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import tarfile
import time

from .bounded_json import read_bounded_bytes
from .component_packs import validate_component_pack_lock
from .native_install_limits import native_preparation_timeout_limit
from .native_release_preparation import (
    _check,
    _digest_file,
    _HashingReader,
    cuda_architectures,
    download_release_input,
    unpack_release_source,
)
from .optional_native_build_tools import combine_notices, identity as tools_identity, prepare as prepare_tools
from .upstream_component_releases import validate_resolved_release

RECIPE = "maya-cmake"
MAX_DOWNLOAD = 2 * 1024**3
MAX_EXPANDED = 8 * 1024**3


def adapter() -> bytes:
    return Path(__file__).with_name("maya_runtime_launcher.py").read_bytes()


def review(source, *, architecture):
    validate_resolved_release(source)
    if source["component_id"] != "inference.maya" or architecture != "x86_64":
        raise ValueError("The current Project Maya source recipe requires Linux x86_64")
    return {
        "schema_version": 1,
        "release": source,
        "architecture": architecture,
        "recipe": RECIPE,
        "cuda": True,
        "asset": None,
        "adapter_sha256": hashlib.sha256(adapter()).hexdigest(),
        "runtime_support_sha256": tools_identity(),
        "download_bytes_upper_bound": MAX_DOWNLOAD,
        "expanded_bytes_upper_bound": MAX_EXPANDED,
        "may_compile": True,
        "working_runtime_unchanged_during_preparation": True,
    }


def validate_review(value):
    if not isinstance(value, dict) or value != review(value.get("release"), architecture=value.get("architecture")):
        raise ValueError("Current Project Maya preparation differs from its known source/build recipe")
    return value


def source_identity(value):
    source = value["release"]
    return json.dumps(
        {key: source[key] for key in ("component_id", "version", "revision", "source_url")}
        | {key: value[key] for key in ("architecture", "adapter_sha256", "runtime_support_sha256")},
        sort_keys=True,
        separators=(",", ":"),
    ).encode()


class MayaReleasePreparer:
    def __init__(self, *, runner, request_factory, downloader=None):
        self.runner = runner
        self.request_factory = request_factory
        self.downloader = downloader or download_release_input

    def prepare(
        self,
        value,
        directory,
        *,
        architecture,
        cancellation,
        timeout_seconds=1800,
        max_build_jobs=1,
        progress=lambda **_: None,
    ):
        validate_review(value)
        if (
            architecture != "x86_64"
            or type(timeout_seconds) is not int
            or not 1 <= timeout_seconds <= native_preparation_timeout_limit(value)
            or type(max_build_jobs) is not int
            or not 1 <= max_build_jobs <= 128
        ):
            raise ValueError("Project Maya preparation resource or architecture bounds differ")
        directory = Path(directory).absolute()
        if directory.exists() or directory.is_symlink() or any(p.is_symlink() for p in directory.parents):
            raise ValueError("Project Maya source preparation requires fresh owned staging")
        if shutil.disk_usage(next(p for p in directory.parents if p.exists())).free < 3 * MAX_EXPANDED:
            raise RuntimeError("Insufficient disk headroom for the reviewed Project Maya build; nothing was downloaded")
        directory.mkdir(parents=True, mode=0o700)
        deadline = time.monotonic() + timeout_seconds
        cancelled = cancellation.is_set
        tools = prepare_tools(
            directory / "tools",
            downloader=self.downloader,
            cancelled=cancelled,
            deadline=deadline,
            progress=progress,
        )
        archive = directory / "source.tar.gz"
        source = value["release"]
        self.downloader(
            source["source_url"],
            archive,
            maximum_bytes=max(64 * 1024**2, MAX_DOWNLOAD - tools["download_bytes"]),
            deadline=deadline,
            cancelled=cancelled,
            progress=progress,
        )
        tree = directory / "source"
        unpack_release_source(archive, tree, deadline=deadline, cancelled=cancelled, allow_file_links=True)
        license_path = next((tree / name for name in ("LICENSE", "LICENSES.md", "LICENSE.txt") if (tree / name).is_file()), None)
        if license_path is None:
            raise ValueError("Current Project Maya source is missing its license notice")
        notice_items = [
            ("Project Maya", read_bounded_bytes(license_path, max_bytes=256 * 1024)),
            *tools.get("notice_items", [("Portable build tools", tools["notices"])]),
        ]
        if not tools.get("staged_math_libs"):
            import importlib.metadata

            for name in ("nvidia-cuda-runtime", "nvidia-cublas", "nvidia-cusolver", "nvidia-cusparse", "nvidia-nvjitlink"):
                try:
                    distribution = importlib.metadata.distribution(name)
                except importlib.metadata.PackageNotFoundError:
                    continue
                for entry in distribution.files or ():
                    if re.search(r"(?i)(license|copying|copyright)", str(entry).rsplit("/", 1)[-1]):
                        notice_items.append((name, read_bounded_bytes(Path(distribution.locate_file(entry)), max_bytes=256 * 1024)))
        notices = combine_notices(notice_items)
        logs = []

        def command(phase, argv, environment=None, allowed=(0,)):
            _check(cancelled, deadline)
            timeout = min(7200 if phase == "build" else 1800, max(1, int(deadline - time.monotonic())))
            result = self.runner.run(
                self.request_factory(phase, timeout),
                argv,
                cwd=directory,
                timeout_seconds=timeout,
                cancellation=cancellation,
                environment_overrides=environment,
            )
            logs.append(result.as_dict())
            if (result.status != "completed" and not (phase == "help-probe" and result.status == "failed")) or result.returncode not in allowed:
                raise RuntimeError(f"Current Project Maya {phase} failed; inspect its preparation log. The working runtime was retained.")
            return read_bounded_bytes(Path(result.log_path), max_bytes=1024**2) if phase in {"help-probe", "hardware-probe"} else b""

        smi = shutil.which("nvidia-smi") or "/usr/lib/wsl/lib/nvidia-smi"
        architectures = cuda_architectures(command("hardware-probe", [smi, "--query-gpu=compute_cap", "--format=csv,noheader"]))
        from .optional_native_build_tools import probe_arguments

        progress(phase="configuring", message="Checking the matched CUDA compiler and headers before Project Maya build")
        command("configure", probe_arguments(tools, directory, architectures), tools["environment"])
        build = directory / "build"
        options = [
            tools["cmake"],
            "-S", str(tree),
            "-B", str(build),
            "-DCMAKE_BUILD_TYPE=Release",
            "-DMAYA_ENABLE_CUDA=ON",
            "-DMAYA_BUILD_TESTS=OFF",
            "-DCMAKE_CXX_COMPILER=" + tools["cxx"],
            "-DCMAKE_CUDA_COMPILER=" + tools["cuda"],
            "-DCMAKE_CUDA_HOST_COMPILER=" + tools["cxx"],
            "-DCUDAToolkit_ROOT=" + tools["toolkit"],
            "-DCMAKE_CUDA_ARCHITECTURES=" + architectures,
            "-DCMAKE_BUILD_RPATH_USE_ORIGIN=ON",
            "-DCMAKE_BUILD_WITH_INSTALL_RPATH=ON",
            "-DCMAKE_INSTALL_RPATH=$ORIGIN/../lib",
        ]
        options.extend(tools["cuda_options"])
        progress(phase="configuring", message="Configuring Project Maya with the owned CUDA compiler")
        command("configure", options, tools["environment"])
        progress(phase="building", message="Compiling optional Project Maya (maya-ik2); progress and cancellation remain available.")
        command("build", [tools["cmake"], "--build", str(build), "--target", "maya-ik2", "--parallel", str(max_build_jobs)], tools["environment"])
        server = build / "maya-ik2"
        if not server.is_file():
            raise RuntimeError("Project Maya build completed without producing maya-ik2")
        environment = {"LD_LIBRARY_PATH": str(Path(tools["toolkit"]) / "lib") + ":" + tools["environment"]["LD_LIBRARY_PATH"]}
        command("help-probe", [str(server), "--help"], environment, allowed=(0, 1, 2))

        payload = directory / "runtime"
        (payload / "bin").mkdir(parents=True)
        (payload / "lib").mkdir()
        shutil.copyfile(server, payload / "bin/maya-ik2")
        (payload / "bin/maya-ik2").chmod(0o755)
        for folder in ("serve", "tools", "data"):
            src_dir = tree / folder
            if src_dir.is_dir():
                shutil.copytree(src_dir, payload / "source" / folder, symlinks=False)
        (payload / "release.json").write_text(
            json.dumps({"version": source["version"], "revision": source["revision"], "target": "maya-ik2"}, sort_keys=True),
            encoding="utf-8",
        )
        libraries = Path(tools["toolkit"]) / "lib"
        for stem in ("cudart", "cublas", "cublasLt", "cusolver", "cusparse", "nvJitLink", "nvrtc"):
            matches = list(libraries.glob("lib" + stem + ".so.[0-9]*"))
            if matches:
                chosen = min(matches, key=lambda path: len(path.name))
                shutil.copyfile(chosen, payload / "lib" / chosen.name)

        bundle_tar = directory / "maya-runtime.tar.gz"
        members = []
        with tarfile.open(bundle_tar, "w:gz", compresslevel=1) as out:
            for item in sorted(payload.rglob("*")):
                if item.is_dir():
                    continue
                rel = item.relative_to(payload).as_posix()
                mode = 0o755 if rel.startswith("bin/") or rel.endswith(".so") or ".so." in rel else 0o644
                with item.open("rb") as stream:
                    _check(cancelled, deadline)
                    reader = _HashingReader(stream, cancelled, deadline)
                    info = tarfile.TarInfo(rel)
                    info.size = item.stat().st_size
                    info.mode = mode
                    info.uid = info.gid = 0
                    info.uname = info.gname = ""
                    info.mtime = 0
                    out.addfile(info, reader)
                members.append({"source": rel, "path": rel, "bytes": info.size, "sha256": reader.digest.hexdigest(), "mode": mode})

        inputs = directory / "inputs"
        inputs.mkdir()
        files, paths = [], {}

        def add(path, relative, origin, *, role="content", executable=False):
            digest = _digest_file(path)
            files.append({
                "relative_path": relative,
                "source_uri": origin,
                "size_bytes": path.stat().st_size,
                "sha256": digest,
                "role": role,
                "media_type": "application/octet-stream",
                "executable": executable,
                "license_id": "maya-runtime-notices",
            })
            paths[digest] = str(path)
            return digest

        def generated(relative, data, **kwargs):
            path = inputs / str(len(files))
            path.write_bytes(data)
            return add(path, relative, "ar-derived:sha256:" + _digest_file(path), **kwargs)

        add(bundle_tar, "inputs/maya-runtime.tar.gz", "ar-derived:sha256:" + _digest_file(bundle_tar))
        generated("bin/maya", adapter(), executable=True)
        generated("preparation/source-release.json", source_identity(value))
        notice_sha = generated("licenses/runtime-notices.txt", notices, role="license")
        sbom_sha = generated(
            "sbom.json",
            json.dumps({
                "bomFormat": "CycloneDX",
                "specVersion": "1.5",
                "version": 1,
                "components": [{"type": "library", "name": "project-maya", "version": source["version"]}],
            }).encode(),
            role="sbom",
        )
        lock = {
            "schema_version": 1,
            "entry_category": "component",
            "entry_id": source["component_id"],
            "version": source["version"],
            "ref": source["revision"],
            "activation": "native_inference_runtime",
            "python": {"version": "3.14.7", "installation_mode": "direct", "virtual_environment": False},
            "files": files,
            "licenses": [{
                "id": "maya-runtime-notices",
                "spdx_expression": "LicenseRef-Upstream-Runtime-Notices",
                "acceptance_required": True,
                "notice_sha256": notice_sha,
            }],
            "sbom": {"file": "sbom.json", "format": "cyclonedx-json", "sha256": sbom_sha},
            "gpu_execution_required": True,
            "qualification_evidence_sha256": hashlib.sha256(
                json.dumps({"source": source_identity(value).decode(), "members": members, "probes": logs}, sort_keys=True).encode()
            ).hexdigest(),
            "isolated_runtime": {
                "engine": "maya",
                "archives": [{"file": "inputs/maya-runtime.tar.gz", "format": "tar.gz", "members": members}],
                "copies": [],
                "probe": {"path": "bin/maya-ik2", "arguments": ["--help"], "contains": "", "returncodes": [0, 1, 2]},
                "max_expanded_files": len(members) + 512,
                "max_expanded_bytes": sum(r["bytes"] for r in members) + 64 * 1024**2,
                "timeout_seconds": min(timeout_seconds, 1800),
            },
        }
        return {"lock": validate_component_pack_lock(lock), "paths_by_sha256": paths, "process_evidence": logs}
