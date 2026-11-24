import json

import pytest

from agent_rocko.python_release_preparation import locked_wheel_closure, registry_requirements


def lock(*rows):
    return ("lock-version = '1.0'\n" + "\n".join(
        "[[packages]]\nname = '" + row[0] + "'\nversion = '" + row[1] + "'\n"
        + "\n".join("[[packages.wheels]]\nurl = 'https://files.pythonhosted.org/packages/" + filename
            + "'\nsize = 100\n[packages.wheels.hashes]\nsha256 = '" + "a" * 64 + "'\n" for filename in row[2])
        for row in rows)).encode()


def resolve(payload, required=None):
    return locked_wheel_closure(payload, architecture="x86_64", glibc_minor=39,
        required_packages={"example": "1.0"} if required is None else required)


def test_resolution_selects_compatible_linux_wheel_and_freezes_only_its_hash():
    result = resolve(lock(("example", "1.0", ["example-1.0-cp312-cp312-win_amd64.whl",
        "example-1.0-cp312-cp312-manylinux_2_28_x86_64.whl"]),
        ("dependency", "2.0", ["dependency-2.0-py3-none-any.whl"])))
    assert result["packages"] == {"example": "1.0", "dependency": "2.0"}
    assert result["download_bytes"] == 200
    assert "win_amd64" not in json.dumps(result)
    assert result["requirements"] == "".join(f"{name}=={version} --hash=sha256:{'a' * 64}\n"
        for name, version in sorted(result["packages"].items()))


@pytest.mark.parametrize("mutation", ["host", "hash", "size", "source", "version", "duplicate"])
def test_resolution_refuses_substituted_unhashed_source_or_wrong_runtime(mutation):
    payload = lock(("example", "1.0", ["example-1.0-py3-none-any.whl"]))
    if mutation == "host": payload = payload.replace(b"files.pythonhosted.org", b"example.org")
    elif mutation == "hash": payload = payload.replace(b"sha256 =", b"md5 =")
    elif mutation == "size": payload = payload.replace(b"size = 100", b"size = 999999999999")
    elif mutation == "source": payload += b"[packages.vcs]\nurl = 'https://example.org/source'\n"
    elif mutation == "version": payload = payload.replace(b"1.0", b"2.0")
    else: payload = lock(("example", "1.0", ["example-1.0-py3-none-any.whl"]),
        ("example", "1.0", ["example-1.0-py3-none-any.whl"]))
    with pytest.raises(ValueError): resolve(payload)


def test_no_compatible_wheel_refuses_instead_of_building_unreviewed_source():
    with pytest.raises(ValueError, match="compatible"):
        resolve(lock(("example", "1.0", ["example-1.0-cp313-cp313-win_amd64.whl"])))


def test_legacy_manylinux_wheels_remain_compatible_on_current_linux():
    payload = lock(("example", "1.0", ["example-1.0-py3-none-manylinux2010_x86_64.manylinux_2_12_x86_64.whl"]))
    assert resolve(payload)["packages"] == {"example": "1.0"}


def test_missing_optional_registry_size_is_looked_up_only_for_the_selected_wheel():
    payload = lock(("example", "1.0", ["example-1.0-cp312-cp312-win_amd64.whl", "example-1.0-py3-none-any.whl"]))
    payload = payload.replace(b"size = 100\n", b"")
    calls = []
    def size(url):
        calls.append(url)
        return 321
    result = locked_wheel_closure(payload, architecture="x86_64", glibc_minor=39,
        required_packages={"example": "1.0"}, size_resolver=size)
    assert result["download_bytes"] == 321 and len(calls) == 1
    assert calls[0].endswith("example-1.0-py3-none-any.whl")


@pytest.mark.parametrize("text", ["--index-url https://example.org", "-r other.txt",
    "example @ https://example.org/code.whl", "-e .", "example \\\n+--extra-index-url https://example.org"])
def test_upstream_requirements_cannot_change_resolver_commands_or_execute_sources(text):
    with pytest.raises(ValueError): registry_requirements(text)


def test_known_requirements_keep_versions_extras_and_environment_conditions():
    assert registry_requirements("# packages\nexample[a]>=1.0 # comment\nother==2.0; python_version < '3.13'\n") == (
        'example[a]>=1.0\nother==2.0; python_version < "3.13"\n')


@pytest.mark.parametrize("engine", ["sglang", "comfyui"])
def test_preparation_freezes_registry_wheels_and_source_aligned_comfy_assets(tmp_path, monkeypatch, engine):
    import hashlib
    import io
    from pathlib import Path
    import tarfile
    from types import SimpleNamespace
    import zipfile
    import jsonschema
    from agent_rocko import python_release_preparation as module
    from agent_rocko.upstream_component_releases import _digest
    from .test_native_release_preparation import archive_at
    root = Path(__file__).resolve().parents[2]
    component = "omni.comfyui" if engine == "comfyui" else "inference.sglang"
    repo = "Comfy-Org/ComfyUI" if engine == "comfyui" else "sgl-project/sglang"
    release = {"schema_version": 1, "component_id": component, "version": "1.0", "revision": "c" * 40,
        "channel": "stable", "upstream_ref": "v1.0", "source_url": f"https://github.com/{repo}/archive/" + "c" * 40 + ".tar.gz",
        "checked_at_ns": 1, "metadata_sha256": "d" * 64}
    release["resolution_sha256"] = _digest(release)
    packages = {"pip": "1.0", "sglang": "1.0"} if engine == "sglang" else {
        "pip": "1.0", "torch": "1.0", "comfyui-frontend-package": "2.0"}
    if engine=='sglang':
        packages['support-package']='1.0'
        from agent_rocko import python_engine_jit_support
        def jit_support(component,directory,**kwargs):
            assert component=='inference.sglang'
            support=directory/'inputs/source-support.tar.gz'
            archive_at(support,[('support/bin/ar-g++',b'fixture compiler','file')])
            return {'support':support,'requirements':'support-package==1.0\n','required':{'support-package':'1.0'},
                'direct':frozenset(),'launcher':b'#!/bin/sh\nexport CUDA_HOME="$runtime/support/cuda"\n',
                'notice':b'fixture compiler notice','derivation':{'compiler_sha256':'a'*64}}
        monkeypatch.setattr(python_engine_jit_support,'prepare_support',jit_support)
    calls, wheel_bytes = [], {}
    for name, version in packages.items():
        filename = name.replace("-", "_") + "-" + version + "-py3-none-any.whl"
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            archive.writestr(name.replace("-", "_") + ".py", "# fixture\n")
        wheel_bytes[filename] = stream.getvalue()
    def download(url, path, **kwargs):
        calls.append((url, kwargs))
        if url.endswith(".whl"):
            payload = wheel_bytes[url.rsplit("/", 1)[1]]
            assert kwargs["expected_bytes"] == len(payload)
            assert kwargs["expected_sha256"] == hashlib.sha256(payload).hexdigest()
            path.write_bytes(payload)
        elif path.name == "uv.tar.gz":
            assert kwargs["expected_sha256"]
            archive_at(path, [("uv-x86_64-unknown-linux-gnu/uv", b"fixture resolver", "file")])
        elif path.name == "python.tar.gz":
            assert kwargs["expected_sha256"]
            archive_at(path, [("python/bin/python3.12", b"fixture Python", "file")])
        else:
            assert url == release["source_url"]
            archive_at(path, [("source/main.py", b"# source", "file"),
                ("source/requirements.txt", b"torch\ncomfyui-frontend-package==2.0\n", "file")])
        return {"sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "bytes": path.stat().st_size}
    def run(phase, arguments, **kwargs):
        assert phase == "python-resolve"
        assert "--only-binary" in arguments and "--no-build" not in arguments
        request = Path(arguments[3]).read_text()
        if engine == "comfyui": assert "comfyui-frontend-package==2.0" in request
        else:
            assert 'support-package==1.0' in request
            assert arguments[arguments.index('--torch-backend')+1]=='cu130'
        output = Path(arguments[arguments.index("--output-file") + 1])
        rows = ["lock-version = '1.0'"]
        for name, version in packages.items():
            filename = name.replace("-", "_") + "-" + version + "-py3-none-any.whl"
            payload = wheel_bytes[filename]
            rows.append(f"[[packages]]\nname = '{name}'\nversion = '{version}'\n[[packages.wheels]]\n"
                f"url = 'https://files.pythonhosted.org/packages/{filename}'\nsize = {len(payload)}\n"
                f"[packages.wheels.hashes]\nsha256 = '{hashlib.sha256(payload).hexdigest()}'")
        output.write_text("\n".join(rows))
        return SimpleNamespace(status="completed", returncode=0, as_dict=lambda: {"phase": phase})
    monkeypatch.setattr(module.platform, "libc_ver", lambda: ("glibc", "2.39"))
    preparer = module.PythonReleasePreparer(runner=SimpleNamespace(run=run), request_factory=lambda p,t:p, downloader=download)
    import threading
    result = preparer.prepare(preparer.review(release, architecture="x86_64"), tmp_path / "prepare",
        architecture="x86_64", cancellation=threading.Event())
    schema = json.loads((root / "contracts/product/component-pack-lock.schema.json").read_text())
    jsonschema.Draft202012Validator(schema).validate(result["lock"])
    assert result["lock"]["isolated_runtime"]["packages"] == packages
    if engine == "comfyui":
        source = next(row for row in result["lock"]["files"] if row["relative_path"] == "inputs/source-support.tar.gz")
        with tarfile.open(result["paths_by_sha256"][source["sha256"]]) as archive:
            assert "source/main.py" in archive.getnames()
    else:
        assert result['lock']['isolated_runtime']['support_archive']=='inputs/source-support.tar.gz'
        launcher=next(row for row in result['lock']['files']if row['relative_path']=='bin/sglang')
        assert b'CUDA_HOME' in Path(result['paths_by_sha256'][launcher['sha256']]).read_bytes()
    assert len([url for url, _ in calls if url.endswith(".whl")]) == len(packages)
