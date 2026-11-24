from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import shutil
import threading
import time
from types import SimpleNamespace
import tarfile

import pytest

from agent_rocko.native_release_preparation import (
    NativeReleasePreparer, unpack_release_source, validate_native_preparation_review,
    download_release_input,
)
from agent_rocko.qualified_native_component import validate_qualified_native_component_lock
from agent_rocko.upstream_component_releases import _digest


def test_download_retries_one_temporary_dns_error_and_keeps_exact_verification(tmp_path,monkeypatch):
    import socket
    from urllib.error import URLError
    from agent_rocko import native_release_preparation as module
    calls=[];payload=b'verified release';events=[]
    def open_request(request,**options):
        calls.append(options)
        if len(calls)==1:raise URLError(socket.gaierror(-3,'temporary name resolution failure'))
        stream=io.BytesIO(payload);stream.status=200;stream.headers={'Content-Length':str(len(payload))};return stream
    monkeypatch.setattr(module.urllib.request,'build_opener',lambda *a:SimpleNamespace(open=open_request))
    out=tmp_path/'input'
    result=download_release_input('https://github.com/owner/repo/archive/ref.tar.gz',out,maximum_bytes=100,
        expected_bytes=len(payload),expected_sha256=hashlib.sha256(payload).hexdigest(),deadline=time.monotonic()+10,
        cancelled=lambda:False,progress=lambda **x:events.append(x))
    assert len(calls)==2 and out.read_bytes()==payload and result['bytes']==len(payload)
    assert any('retrying once' in event.get('message','')for event in events)


@pytest.mark.parametrize('failure',['http-refusal','digest','cancelled','two-dns-errors'])
def test_download_never_retries_refusal_integrity_or_cancellation_and_bounds_transport(tmp_path,monkeypatch,failure):
    import socket
    from urllib.error import URLError,HTTPError
    from agent_rocko import native_release_preparation as module
    calls=[];cancel=[False]
    def open_request(request,**options):
        calls.append(options)
        if failure=='http-refusal':raise HTTPError(request.full_url,503,'unavailable',{},None)
        if failure in {'cancelled','two-dns-errors'}:
            cancel[0]=failure=='cancelled'
            raise URLError(socket.gaierror(-3,'temporary name resolution failure'))
        stream=io.BytesIO(b'bad');stream.status=200;stream.headers={};return stream
    monkeypatch.setattr(module.urllib.request,'build_opener',lambda *a:SimpleNamespace(open=open_request))
    with pytest.raises((OSError,ValueError,RuntimeError)):
        download_release_input('https://github.com/owner/repo/archive/ref.tar.gz',tmp_path/'input',maximum_bytes=100,
            expected_sha256='a'*64,deadline=time.monotonic()+10,cancelled=lambda:cancel[0])
    assert len(calls)==(2 if failure=='two-dns-errors' else 1)
    assert not(tmp_path/'input').exists()


def test_download_does_not_delete_a_file_created_by_another_writer_before_exclusive_open(tmp_path,monkeypatch):
    from agent_rocko import native_release_preparation as module
    out=tmp_path/'input'
    def open_request(request,**options):
        out.write_bytes(b'other writer')
        stream=io.BytesIO(b'data');stream.status=200;stream.headers={};return stream
    monkeypatch.setattr(module.urllib.request,'build_opener',lambda *a:SimpleNamespace(open=open_request))
    with pytest.raises(FileExistsError):
        download_release_input('https://github.com/owner/repo/archive/ref.tar.gz',out,maximum_bytes=100,
            deadline=time.monotonic()+10,cancelled=lambda:False)
    assert out.read_bytes()==b'other writer'


def test_download_restarts_its_own_partial_transfer_and_rechecks_the_final_digest(tmp_path,monkeypatch):
    from agent_rocko import native_release_preparation as module
    calls=[];payload=b'complete verified bytes'
    class Partial(io.BytesIO):
        status=200;headers={}
        def read(self,size=-1):
            if self.tell():raise TimeoutError('temporary read timeout')
            return super().read(size)
    def open_request(request,**options):
        calls.append(options)
        if len(calls)==1:return Partial(b'partial')
        stream=io.BytesIO(payload);stream.status=200;stream.headers={};return stream
    monkeypatch.setattr(module.urllib.request,'build_opener',lambda *a:SimpleNamespace(open=open_request))
    out=tmp_path/'input'
    result=download_release_input('https://github.com/owner/repo/archive/ref.tar.gz',out,maximum_bytes=100,
        expected_sha256=hashlib.sha256(payload).hexdigest(),expected_bytes=len(payload),
        deadline=time.monotonic()+10,cancelled=lambda:False)
    assert len(calls)==2 and out.read_bytes()==payload and result['sha256']==hashlib.sha256(payload).hexdigest()


def archive_at(path, rows):
    with tarfile.open(path, "w:gz") as output:
        for name, data, kind in rows:
            member = tarfile.TarInfo(name)
            member.mode = 0o755 if name.endswith("llama-server") else 0o644
            if kind == "file":
                member.size = len(data)
                output.addfile(member, io.BytesIO(data))
            else:
                member.type = tarfile.SYMTYPE
                member.linkname = data
                output.addfile(member)


def fixture(tmp_path):
    source = tmp_path / "upstream.tar.gz"
    archive_at(source, [("release/bin/llama-server", b"fixture server", "file"),
        ("release/bin/libllama.so.0", b"fixture library", "file"),
        ("release/bin/libllama.so", "libllama.so.0", "link")])
    revision = "a" * 40
    release = {"schema_version": 1, "component_id": "inference.llama-cpp.stock", "channel": "stable",
        "version": "0.7.0", "revision": revision, "upstream_ref": "v0.7.0", "source_url": f"https://github.com/ggml-org/llama.cpp/archive/{revision}.tar.gz",
        "checked_at_ns": 1, "metadata_sha256": "b" * 64}
    release["resolution_sha256"] = _digest(release)
    asset = {"name": "llama-v0.7.0-bin-ubuntu-x64.tar.gz", "size": source.stat().st_size,
        "digest": "sha256:" + hashlib.sha256(source.read_bytes()).hexdigest(),
        "browser_download_url": "https://github.com/ggml-org/llama.cpp/releases/download/v0.7.0/llama-v0.7.0-bin-ubuntu-x64.tar.gz"}

    class Fetcher:
        def fetch(self, url, **kwargs):
            assert url.endswith("/releases/tags/v0.7.0")
            return json.dumps({"tag_name": "v0.7.0", "draft": False, "prerelease": False, "assets": [asset]}).encode()

    class Runner:
        phases = []
        def run(self, request, arguments, **kwargs):
            self.phases.append(request)
            output = b"fixture current version\n" if arguments[-1] == "--version" else b"--model --host --port --ctx-size --parallel\n"
            path = tmp_path / (request + ".log")
            path.write_bytes(output)
            return SimpleNamespace(status="completed", returncode=0, log_path=str(path),
                log_sha256=hashlib.sha256(output).hexdigest(), as_dict=lambda: {"phase": request})

    def download(url, target, **kwargs):
        assert url == asset["browser_download_url"]
        assert kwargs["expected_sha256"] == asset["digest"][7:]
        assert kwargs["expected_bytes"] == asset["size"]
        shutil.copyfile(source, target)
        return {"sha256": asset["digest"][7:], "bytes": asset["size"], "source_url": url}

    service = NativeReleasePreparer(runner=Runner(), request_factory=lambda phase, _: phase,
        metadata_fetcher=Fetcher(), downloader=download)
    return service, release, asset


def test_current_prebuilt_becomes_exact_relocation_safe_native_lock(tmp_path):
    service, release, _ = fixture(tmp_path)
    review = service.review(release, architecture="x86_64")
    assert review["may_compile"] is False
    prepared = service.prepare(review, tmp_path / "work", architecture="x86_64",
        max_build_jobs=1, cancellation=threading.Event())
    lock = validate_qualified_native_component_lock(prepared["lock"])
    assert lock.target_ref == release["revision"]
    assert lock.target_version == "0.7.0"
    assert lock.probe_expected_stdout_utf8 == "fixture current version\n"
    assert lock.artifact_sha256 == hashlib.sha256(Path(prepared["artifact_path"]).read_bytes()).hexdigest()
    with tarfile.open(prepared["artifact_path"], "r:gz") as archive:
        assert {row.name for row in archive} == {row.install_path for row in lock.payloads}
        for row in lock.payloads:
            data = archive.extractfile(row.archive_path).read()
            assert hashlib.sha256(data).hexdigest() == row.sha256
            assert len(data) == row.bytes
        assert archive.extractfile("bin/libllama.so").read() == b"fixture library"
    assert service.runner.phases == ["version-probe", "help-probe"]


@pytest.mark.parametrize("alter", ["source", "digest", "cuda", "bound"])
def test_review_tampering_is_refused_before_any_download_or_directory(tmp_path, alter):
    service, release, _ = fixture(tmp_path)
    review = service.review(release, architecture="x86_64")
    if alter == "source":
        review["asset"]["url"] = review["asset"]["url"].replace("ggml-org/llama.cpp", "other/repository")
    elif alter == "digest":
        review["asset"]["sha256"] = "missing"
    elif alter == "cuda":
        review["cuda"] = True
    else:
        review["expanded_bytes_upper_bound"] *= 2
    with pytest.raises(ValueError):
        service.prepare(review, tmp_path / "work", architecture="x86_64", max_build_jobs=1, cancellation=threading.Event())
    assert not (tmp_path / "work").exists()
    assert not service.runner.phases


@pytest.mark.parametrize("rows, allow_links", [
    ([("root/../escape", b"x", "file")], False),
    ([("root/a", "../../escape", "link")], True),
    ([("root/a", "b", "link"), ("root/b", "a", "link")], True),
    ([("root/a", b"one", "file"), ("root/a", b"two", "file")], False),
])
def test_source_archive_cannot_escape_or_hide_duplicate_and_cyclic_entries(tmp_path, rows, allow_links):
    archive = tmp_path / "input.tar.gz"
    archive_at(archive, rows)
    with pytest.raises(ValueError):
        unpack_release_source(archive, tmp_path / "tree", cancelled=lambda: False,
            deadline=time.monotonic() + 5, allow_file_links=allow_links)
    assert not (tmp_path / "escape").exists()


def test_source_build_is_declared_without_any_compilation_on_review(tmp_path):
    service, release, _ = fixture(tmp_path)
    release["component_id"] = "inference.llama-cpp.buun"
    release["source_url"] = "https://github.com/spiritbuun/buun-llama-cpp/archive/" + release["revision"] + ".tar.gz"
    release["resolution_sha256"] = _digest({k: v for k, v in release.items() if k != "resolution_sha256"})
    review = service.review(release, architecture="x86_64")
    assert review["may_compile"] is True and review["recipe"] == "llama-cmake" and review["cuda"] is True
    assert service.runner.phases == []


def test_download_refuses_nonofficial_host_before_network(tmp_path):
    with pytest.raises(ValueError, match="official"):
        download_release_input("https://example.org/binary", tmp_path / "input", maximum_bytes=100,
            deadline=time.monotonic() + 2, cancelled=lambda: False)
    assert not (tmp_path / "input").exists()


@pytest.mark.parametrize("same_source", [True, False])
def test_official_version_pointer_can_only_select_binary_for_same_source(tmp_path, same_source):
    service, release, asset = fixture(tmp_path)
    alias_asset = dict(asset)
    alias_asset["name"] = "llama-b11669-bin-ubuntu-x64.tar.gz"
    alias_asset["browser_download_url"] = "https://github.com/ggml-org/llama.cpp/releases/download/b11669/" + alias_asset["name"]
    pointer = {"name": "nightly-tag.txt", "size": 7, "digest": "sha256:" + "e" * 64,
        "browser_download_url": "https://github.com/ggml-org/llama.cpp/releases/download/v0.7.0/nightly-tag.txt"}

    class AliasFetcher:
        def fetch(self, url, **kwargs):
            if url.endswith("/commits/b11669"):
                return json.dumps({"sha": release["revision"] if same_source else "c" * 40}).encode()
            alias = url.endswith("/releases/tags/b11669")
            return json.dumps({"tag_name": "b11669" if alias else "v0.7.0", "draft": False,
                "prerelease": alias, "assets": [alias_asset] if alias else [pointer]}).encode()

    service.fetcher = AliasFetcher()
    service.pointer_reader = lambda _: "b11669"
    if same_source:
        review = service.review(release, architecture="x86_64")
        assert review["may_compile"] is False
        assert review["asset"]["release_ref"] == "b11669"
        assert review["asset"]["release_prerelease"] is True
        assert review["asset"]["url"] == alias_asset["browser_download_url"]
    else:
        with pytest.raises(ValueError, match="changed source"):
            service.review(release, architecture="x86_64")
    assert not service.runner.phases


@pytest.mark.parametrize("output, expected", [
    (b"8.6\n8.6\n", "86"), (b"10.0\n8.6\n9.0\n", "86;90;100"),
])
def test_cuda_targets_use_all_distinct_detected_capabilities(output, expected):
    from agent_rocko.native_release_preparation import cuda_architectures
    assert cuda_architectures(output) == expected


@pytest.mark.parametrize("output", [b"", b"N/A\n", b"8.6;90\n", b"8.60\n", b"8.6\nerror\n"])
def test_cuda_targets_refuse_missing_or_malformed_capabilities(output):
    from agent_rocko.native_release_preparation import cuda_architectures
    with pytest.raises(ValueError):
        cuda_architectures(output)


@pytest.mark.parametrize("missing", ["cmake", "nvcc"])
def test_missing_build_tools_fail_before_source_download(tmp_path, monkeypatch, missing):
    service, release, _ = fixture(tmp_path)
    release["component_id"] = "inference.llama-cpp.buun"
    release["source_url"] = "https://github.com/spiritbuun/buun-llama-cpp/archive/" + release["revision"] + ".tar.gz"
    release["resolution_sha256"] = _digest({k: v for k, v in release.items() if k != "resolution_sha256"})
    review = service.review(release, architecture="x86_64")
    monkeypatch.setattr(shutil, "which", lambda name: None if name == missing else "/usr/bin/" + name)
    from agent_rocko import optional_native_build_tools
    def unavailable(**kwargs):
        raise RuntimeError("The optional CUDA compiler toolkit is unavailable")
    monkeypatch.setattr(optional_native_build_tools, "preflight", unavailable)
    with pytest.raises(RuntimeError, match="compiler"):
        service.prepare(review, tmp_path / "work", architecture="x86_64",
            max_build_jobs=1, cancellation=threading.Event())
    assert not (tmp_path / "work").exists()
    assert service.runner.phases == []


@pytest.mark.parametrize("timeout_seconds", [1800, 7200])
@pytest.mark.parametrize("component",["inference.llama-cpp.buun","inference.beellama"])
def test_cuda_source_build_uses_explicit_gpu_targets_inside_masked_worker(tmp_path, monkeypatch, timeout_seconds,component):
    service, release, _ = fixture(tmp_path)
    release["component_id"] = component
    repository='Anbeeld/beellama.cpp'if component=='inference.beellama'else'spiritbuun/buun-llama-cpp'
    release["source_url"] = "https://github.com/"+repository+"/archive/" + release["revision"] + ".tar.gz"
    release["resolution_sha256"] = _digest({k: v for k, v in release.items() if k != "resolution_sha256"})
    review = service.review(release, architecture="x86_64")
    original_run = service.runner.run
    commands = []
    def run(phase, arguments, **kwargs):
        commands.append((phase, arguments, kwargs["timeout_seconds"]))
        if phase == "configure":
            alias=tmp_path/'work/source/spm-headers/fixture.h'
            assert alias.read_bytes()==b'fixture header' and not alias.is_symlink()
        if phase == "hardware-probe":
            path = tmp_path / "hardware.log"
            path.write_bytes(b"8.6\n10.0\n8.6\n")
            return SimpleNamespace(status="completed", returncode=0, log_path=str(path))
        if phase == "build":
            binary = Path(arguments[2]) / "bin/llama-server"
            binary.parent.mkdir(parents=True)
            binary.write_bytes(b"fixture compiled server")
            library = Path(arguments[2]) / "examples/mtmd/libmtmd.so.1.2"
            library.parent.mkdir(parents=True)
            library.write_bytes(b"fixture split library")
            (library.parent/"libmtmd.so.1").write_bytes(library.read_bytes())
            (library.parent/"libmtmd.so").write_bytes(library.read_bytes())
        if phase == "version-probe":
            for name in ("libmtmd.so", "libmtmd.so.1", "libmtmd.so.1.2"):
                library=tmp_path/'work/build/bin'/name
                assert library.read_bytes()==b"fixture split library" and not library.is_symlink()
        return original_run(phase, arguments, **kwargs)
    def download(url, target, **kwargs):
        assert url == release["source_url"] and kwargs["expected_sha256"] is None
        archive_at(target, [("source/CMakeLists.txt", b"fixture", "file"),
                            ("source/LICENSE", b"source fixture license", "file"),
                            ("source/spm-headers/fixture.h", "../include/fixture.h", "link"),
                            ("source/include/fixture.h", b"fixture header", "file")])
        return {"sha256": hashlib.sha256(target.read_bytes()).hexdigest(), "bytes": target.stat().st_size}
    service.runner.run, service.downloader = run, download
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "")
    import importlib.metadata
    monkeypatch.setattr(importlib.metadata, "distribution", lambda name: pytest.fail("Local-toolchain builds copy no CUDA wheel libraries"))
    # Retain coverage of saved source reviews that use an existing toolchain.
    # New reviews use their exact owned compiler closure instead.
    review.pop("runtime_support_sha256")
    prepared = service.prepare(review, tmp_path / "work", architecture="x86_64",
        max_build_jobs=2, cancellation=threading.Event(), timeout_seconds=timeout_seconds)
    configure = next(arguments for phase, arguments, _ in commands if phase == "configure")
    assert "-DCMAKE_CUDA_ARCHITECTURES=86;100" in configure
    assert ('-DGGML_CUDA_KVARN=ON' in configure)is(component=='inference.beellama')
    assert not any("ARCHITECTURES=native" in argument for argument in configure)
    hardware = next(row for row in commands if row[0] == "hardware-probe")
    assert hardware[1] == ["/usr/bin/nvidia-smi", "--query-gpu=compute_cap", "--format=csv,noheader"]
    assert 1 <= hardware[2] <= 10
    assert all(timeout <= 1800 for phase, _, timeout in commands if phase != "build")
    build_timeout = next(timeout for phase, _, timeout in commands if phase == "build")
    assert 1 <= build_timeout <= timeout_seconds
    if timeout_seconds == 7200:
        assert build_timeout > 1800
    import os
    assert os.environ["CUDA_VISIBLE_DEVICES"] == ""
    assert prepared["lock"]["target"]["ref"] == release["revision"]
    notices = {row["install_path"]: row for row in prepared["lock"]["payloads"] if row["install_path"].startswith("notices/")}
    assert notices["notices/upstream-LICENSE.txt"]["sha256"] == hashlib.sha256(b"source fixture license").hexdigest()
    assert "notices/NVIDIA-License.txt" not in notices
    assert len(prepared["lock"]["payloads"]) <= 62


@pytest.mark.parametrize("license_data", [None, b"", b"x" * (256 * 1024 + 1)])
def test_source_notice_failure_is_reported_before_configure_or_build(tmp_path, monkeypatch, license_data):
    service, release, _ = fixture(tmp_path)
    release["component_id"] = "inference.llama-cpp.buun"
    release["source_url"] = "https://github.com/spiritbuun/buun-llama-cpp/archive/" + release["revision"] + ".tar.gz"
    release["resolution_sha256"] = _digest({k: v for k, v in release.items() if k != "resolution_sha256"})
    reviewed = service.review(release, architecture="x86_64")
    reviewed.pop("runtime_support_sha256")
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/" + name)
    def download(url, target, **kwargs):
        rows = [("source/CMakeLists.txt", b"fixture", "file")]
        if license_data is not None:
            rows.append(("source/LICENSE", license_data, "file"))
        archive_at(target, rows)
        return {"sha256": hashlib.sha256(target.read_bytes()).hexdigest(), "bytes": target.stat().st_size}
    service.downloader = download
    with pytest.raises(ValueError):
        service.prepare(reviewed, tmp_path / "work", architecture="x86_64", max_build_jobs=1, cancellation=threading.Event())
    assert not service.runner.phases
    assert not (tmp_path / "work/build").exists()


def test_cpu_source_keeps_upstream_notice_without_reading_cuda_packages(tmp_path, monkeypatch):
    import importlib.metadata
    from agent_rocko.native_release_preparation import source_runtime_notices
    (tmp_path / "LICENSE").write_bytes(b"upstream notice")
    def unexpected(name):
        pytest.fail("CPU preparation must not require CUDA packages")
    monkeypatch.setattr(importlib.metadata, "distribution", unexpected)
    assert source_runtime_notices(tmp_path, cuda=False, build_tools=None) == {"upstream-LICENSE.txt": b"upstream notice"}


def test_owned_cuda_notice_uses_downloaded_runtime_and_installed_math_license(tmp_path, monkeypatch):
    import importlib.metadata
    from agent_rocko.native_release_preparation import source_runtime_notices
    (tmp_path / "LICENSE").write_bytes(b"upstream notice")
    math_license = tmp_path / "math-License.txt"
    math_license.write_bytes(b"math license")
    toolkit = tmp_path / "toolkit"
    (toolkit / "lib").mkdir(parents=True)
    for name in ("libcublas.so.13", "libcublasLt.so.13"):
        (toolkit / "lib" / name).write_bytes(b"fixture math library")
    requested = []
    def distribution(name):
        requested.append(name)
        return SimpleNamespace(files=["LICENSE.txt", "libcublas.so.13", "libcublasLt.so.13"],
            locate_file=lambda entry: math_license if entry == "LICENSE.txt" else toolkit / "lib" / entry)
    monkeypatch.setattr(importlib.metadata, "distribution", distribution)
    notices = source_runtime_notices(tmp_path, cuda=True, build_tools={"toolkit": str(toolkit), "notice_items": [
        ("inputs/wheels/nvidia_cuda_runtime-13.whl", b"downloaded runtime license"),
        ("cmake.whl", b"build-tool-only license")]})
    assert requested == ["nvidia-cublas"]
    assert b"downloaded runtime license" in notices["NVIDIA-License.txt"]
    assert b"math license" in notices["NVIDIA-License.txt"]
    assert b"build-tool-only license" not in notices["NVIDIA-License.txt"]
    wrong = tmp_path / "other-libcublas.so.13"
    wrong.write_bytes(b"another installation")
    monkeypatch.setattr(importlib.metadata, "distribution", lambda _: SimpleNamespace(
        files=["LICENSE.txt", "libcublas.so.13", "libcublasLt.so.13"],
        locate_file=lambda entry: math_license if entry == "LICENSE.txt" else wrong))
    with pytest.raises(ValueError, match="provenance"):
        source_runtime_notices(tmp_path, cuda=True, build_tools={"toolkit": str(toolkit),
            "notice_items": [("nvidia_cuda_runtime-13.whl", b"runtime license")]})


def test_binary_release_refuses_long_compile_budget_before_effects(tmp_path):
    service, release, _ = fixture(tmp_path)
    review = service.review(release, architecture="x86_64")
    assert review["may_compile"] is False
    with pytest.raises(ValueError, match="resource bounds"):
        service.prepare(review, tmp_path / "work", architecture="x86_64",
            max_build_jobs=1, cancellation=threading.Event(), timeout_seconds=7200)
    assert not (tmp_path / "work").exists()
    assert service.runner.phases == []


def cuda_fixture(tmp_path):
    service, release, asset = fixture(tmp_path)
    release["component_id"] = "inference.llama-cpp.stock-cuda"
    release["resolution_sha256"] = _digest({k:v for k,v in release.items() if k != "resolution_sha256"})
    asset["name"] = "llama-v0.7.0-bin-ubuntu-cuda-12.8-x64.tar.gz"
    asset["browser_download_url"] = "https://github.com/ggml-org/llama.cpp/releases/download/v0.7.0/" + asset["name"]
    runtime = tmp_path / "runtime.tar.gz"
    archive_at(runtime, [("cuda/lib/libcudart.so.12", b"cuda runtime", "file")])
    companion = {"name":"cudart-" + asset["name"], "size":runtime.stat().st_size,
        "digest":"sha256:" + hashlib.sha256(runtime.read_bytes()).hexdigest(),
        "browser_download_url":asset["browser_download_url"].rsplit("/",1)[0] + "/cudart-" + asset["name"]}
    calls=[]
    service.fetcher=SimpleNamespace(fetch=lambda *a,**k: json.dumps({"tag_name":"v0.7.0","draft":False,
        "prerelease":False,"assets":[asset,companion]}).encode())
    def download(url,target,**kwargs):
        chosen = companion if url == companion["browser_download_url"] else asset
        assert url == chosen["browser_download_url"]
        assert kwargs["expected_sha256"] == chosen["digest"][7:]
        assert kwargs["expected_bytes"] == chosen["size"]
        calls.append(url)
        shutil.copyfile(runtime if chosen is companion else tmp_path / "upstream.tar.gz",target)
        return {"sha256":chosen["digest"][7:],"bytes":chosen["size"],"source_url":url}
    service.downloader=download
    return service,release,companion,calls


def test_official_cuda_pairs_frozen_binary_and_runtime_without_a_compiler(tmp_path,monkeypatch):
    service,release,companion,calls=cuda_fixture(tmp_path)
    review=service.review(release,architecture="x86_64")
    assert review["recipe"] == "llama-linux-cuda-asset" and not review["may_compile"]
    monkeypatch.setattr(shutil,"which",lambda _:None)
    prepared=service.prepare(review,tmp_path / "work",architecture="x86_64",max_build_jobs=1,cancellation=threading.Event())
    assert len(calls)==2
    lock=validate_qualified_native_component_lock(prepared["lock"])
    assert any(p.install_path == "bin/libcudart.so.12" for p in lock.payloads)
    assert "prepared-runtime-sha256:" + companion["digest"][7:] in prepared["lock"]["qualification"]["evidence"]
    assert service.runner.phases == ["version-probe","help-probe"]


@pytest.mark.parametrize("alter",["different_build","different_host","unpaired"])
def test_cuda_runtime_cannot_be_substituted_or_used_alone(tmp_path,alter):
    service,release,_,calls=cuda_fixture(tmp_path)
    review=service.review(release,architecture="x86_64")
    if alter == "different_build": review["runtime_asset"]["release_ref"]="b99999"
    elif alter == "different_host": review["runtime_asset"]["url"]=review["runtime_asset"]["url"].replace("github.com","example.org")
    else: review["asset"]=None
    with pytest.raises(ValueError):
        service.prepare(review,tmp_path / "work",architecture="x86_64",max_build_jobs=1,cancellation=threading.Event())
    assert calls == [] and not (tmp_path / "work").exists()
