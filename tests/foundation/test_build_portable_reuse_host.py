"""Baby step 8, step 5 (S7): build-portable.ps1 -ReuseNativeHost uses the existing build\\windows-host only when its
receipt proves today's native/windows_host sources and binaries (Assert-NativeBuildIdentity), refuses otherwise, and
says which it did; without the switch the host builder runs as before. The build's own two blocks run in PowerShell
with stand-ins for the host build folder, the sources and the host builder."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BUILD = (ROOT / "packaging/build-portable.ps1").read_bytes().decode("utf-8")  # Its CRLF kept.
pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows packaging boundary")


def _block(start: str, end: str) -> str:
    first = BUILD.index(start)
    return BUILD[first:BUILD.index(end, first) + len(end)]


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _fixture(tmp_path: Path) -> dict[str, Path]:
    source = tmp_path / "repo"
    (source / "native/windows_host").mkdir(parents=True)
    (source / "native/windows_host/host.c").write_text("int main(void) { return 0; }\n", encoding="utf-8")
    host = tmp_path / "build/windows-host"
    (host / "Release").mkdir(parents=True)
    (host / "_deps/webview-build/core/Release").mkdir(parents=True)
    exe, dll = host / "Release/AgentRockoRuntime.exe", host / "_deps/webview-build/core/Release/webview.dll"
    exe.write_bytes(b"MZ runtime")
    dll.write_bytes(b"MZ webview")
    receipt = host / "native-host-build.json"
    receipt.write_text(json.dumps({
        "schema_version": 1, "tests_passed": True,
        "source_files": [{"path": "host.c", "sha256": _sha(source / "native/windows_host/host.c")}],
        "files": [{"path": "Release/AgentRockoRuntime.exe", "bytes": exe.stat().st_size, "sha256": _sha(exe)},
                  {"path": "_deps/webview-build/core/Release/webview.dll", "bytes": dll.stat().st_size,
                   "sha256": _sha(dll)}]}), encoding="utf-8")
    scripts = tmp_path / "packaging"
    (scripts / "windows").mkdir(parents=True)
    marker = tmp_path / "host-builder-ran"
    (scripts / "windows/build_native_host.ps1").write_text(
        f"Set-Content -LiteralPath '{marker}' -Value built\n", encoding="utf-8")
    return {"source": source, "exe": exe, "dll": dll, "receipt": receipt, "scripts": scripts, "marker": marker}


def _run(tmp_path: Path, paths: dict[str, Path], reuse: bool) -> subprocess.CompletedProcess:
    body = (f". '{ROOT / 'packaging/windows/native_source_identity.ps1'}'\n"
            "$ErrorActionPreference = 'Stop'\n"
            f"$PSScriptRoot = '{paths['scripts']}'\n$refresh = $null\n"
            f"$ReuseNativeHost = ${'true' if reuse else 'false'}\n"
            f"$nativeBuildReceipt = '{paths['receipt']}'\n$nativeSourceRoot = '{paths['source']}'\n"
            f"$hostExe = '{paths['exe']}'\n$webViewDll = '{paths['dll']}'\n"
            + _block("if ($null -eq $refresh) {\r\n    if ($ReuseNativeHost)", "}\r\n}\r\n")
            + _block("try {\r\n    $nativeReceiptHash = Assert-NativeBuildIdentity", "reused; its receipt matches "
                     "today''s native/windows_host sources, AgentRockoRuntime.exe and webview.dll.'\r\n}\r\n"))
    script = tmp_path / "run.ps1"
    script.write_text(body, encoding="utf-8")
    return subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                           str(script)], capture_output=True, text=True, timeout=60, check=False)


def test_s7_reuse_native_host_only_when_the_receipt_proves_todays_sources(tmp_path):
    paths = _fixture(tmp_path)
    reused = _run(tmp_path, paths, reuse=True)
    assert reused.returncode == 0, reused.stderr
    assert "Native host: not rebuilt (-ReuseNativeHost)" in reused.stdout and "Native host: reused;" in reused.stdout
    assert not paths["marker"].exists()  # No host build: no cmake, no download, no ctest.
    (paths["source"] / "native/windows_host/host.c").write_text("int main(void) { return 1; }\n", encoding="utf-8")
    refused = _run(tmp_path, paths, reuse=True)
    assert refused.returncode != 0 and "Refusing -ReuseNativeHost" in refused.stdout + refused.stderr
    assert "Native source differs from tested receipt: host.c" in refused.stdout + refused.stderr
    assert not paths["marker"].exists()
    built = _run(tmp_path, paths, reuse=False)  # Without the switch: the host builder runs, as before.
    assert paths["marker"].exists() and "Native host:" not in built.stdout
    assert "$ReuseNativeHost -or" in BUILD[BUILD.index("if ($StageOnly -or $KeepBuildDistro"):][:120]  # Not with refresh.
