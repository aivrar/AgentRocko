"""End-to-end qualification of AgentRockoSetup.exe against a local release (Windows only).

Builds a small synthetic release with release_manifest.py, serves it on 127.0.0.1, and runs
the real setup exe into a folder whose name is not ASCII. Nothing touches WSL or a running
Agent Rocko: rootfs layers are only placed in DIR\\linux, never imported.

Usage:
    python e2e_setup_check.py PATH\\TO\\AgentRockoSetup.exe WORK_DIR
"""

from __future__ import annotations

import functools
import hashlib
import http.server
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
MANIFEST_TOOL = HERE / "release_manifest.py"
results: list[tuple[str, bool, str]] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    results.append((name, bool(condition), detail))
    print(("PASS " if condition else "FAIL ") + name + (f" - {detail}" if detail and not condition else ""))


def tar_bytes(files: dict[str, bytes], mode: str) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode=mode) as archive:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def run_setup(exe: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([str(exe), *args], capture_output=True, text=True, encoding="utf-8", timeout=600)


range_requests: list[str] = []


class RangeHandler(http.server.SimpleHTTPRequestHandler):
    """Static files with single open-ended byte ranges (bytes=N-), like release hosts."""

    def log_message(self, *args):  # noqa: D401 - silence per-request logging
        pass

    def do_GET(self):  # noqa: N802 - http.server naming
        header = self.headers.get("Range")
        path = Path(self.translate_path(self.path))
        if not header or not path.is_file() or not header.startswith("bytes=") or not header.endswith("-"):
            return super().do_GET()
        data = path.read_bytes()
        start = int(header[6:-1])
        if start >= len(data):
            self.send_error(416)
            return
        range_requests.append(f"{path.name}:{start}")
        self.send_response(206)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
        self.send_header("Content-Length", str(len(data) - start))
        self.end_headers()
        self.wfile.write(data[start:])


def main() -> int:
    exe = Path(sys.argv[1]).resolve()
    work = Path(sys.argv[2]).resolve()
    shutil.rmtree(work, ignore_errors=True)
    source = work / "layers"
    release = work / "release"
    source.mkdir(parents=True)
    app_files = {"AgentRocko.exe": b"stand-in guardian\n", "config/product/app.json": b'{"name":"Agent Rocko"}\n',
                 "src/agent_rocko/__init__.py": b"# stand-in\n" * 400,
                 "native/random.bin": os.urandom(5000)}  # incompressible: forces several parts
    (source / "app.tar.gz").write_bytes(tar_bytes(app_files, "w:gz"))
    (source / "rootfs.tar.gz").write_bytes(tar_bytes({"usr/local/bin/python3": os.urandom(6000)}, "w"))
    (source / "vllm.tar.xz").write_bytes(tar_bytes({"usr/local/lib/vllm/x.so": os.urandom(3000)}, "w:xz"))
    build = subprocess.run([sys.executable, str(MANIFEST_TOOL), "build", "--release-id", "ar-e2e-1",
                            "--out", str(release), "--part-bytes", "2048",
                            "--layer", f"id=app,kind=app,path={source / 'app.tar.gz'},requires=",
                            "--layer", f"id=base,kind=rootfs-base,path={source / 'rootfs.tar.gz'},requires=app",
                            "--layer", f"id=vllm,kind=rootfs-layer,install=on-demand,path={source / 'vllm.tar.xz'},requires=base"],
                           capture_output=True, text=True)
    check("release build", build.returncode == 0, build.stderr[-400:])
    manifest = json.loads((release / "release.json").read_text(encoding="utf-8"))
    index_sha = manifest["index_sha256"]
    check("multi-part layers", all(len(layer["parts"]) >= 2 for layer in manifest["layers"][:2]))

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0),
                                             functools.partial(RangeHandler, directory=str(release)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    target = work / "Проверка Агент Рокко"   # non-ASCII install folder
    try:
        refused = run_setup(exe, "install", "--source", "https://example.invalid", "--dir", str(target))
        check("unreachable release source fails cleanly", refused.returncode != 0)
        plain = run_setup(exe, "install", "--source", url, "--dir", str(target))
        check("refuses plain HTTP without the local test flag", plain.returncode != 0
              and "non-HTTPS" in plain.stderr, plain.stderr[-300:])
        wrong = run_setup(exe, "install", "--source", url, "--dir", str(target), "--allow-http-localhost",
                          "--index-sha256", "0" * 64)
        check("refuses a release index with the wrong SHA-256", wrong.returncode != 0 and "tampered" in wrong.stderr)

        # Resume: a correct partial download, and a corrupt one, before the first install.
        downloads = target / ".ar-setup" / "downloads"
        downloads.mkdir(parents=True, exist_ok=True)
        base_parts = next(layer for layer in manifest["layers"] if layer["id"] == "base")["parts"]
        first = (release / base_parts[0]["file"]).read_bytes()
        (downloads / (base_parts[0]["file"] + ".part")).write_bytes(first[:700])
        (downloads / (base_parts[1]["file"] + ".part")).write_bytes(b"\xff" * 500)

        first_run = run_setup(exe, "install", "--source", url, "--dir", str(target), "--allow-http-localhost",
                              "--index-sha256", index_sha)
        check("startup install succeeds", first_run.returncode == 0, first_run.stdout[-500:] + first_run.stderr[-500:])
        check("corrupt partial was detected and downloaded again", "checksum mismatch" in first_run.stdout)
        check("valid partial resumed with a byte range", f"{base_parts[0]['file']}:700" in range_requests,
              ", ".join(range_requests))
        for name, data in app_files.items():
            path = target / name
            check(f"app file extracted: {name}", path.is_file() and path.read_bytes() == data)
        rootfs = target / "linux" / "rootfs.tar.gz"
        check("base rootfs placed for the guardian", rootfs.is_file()
              and hashlib.sha256(rootfs.read_bytes()).hexdigest() == manifest["layers"][1]["sha256"])
        check("on-demand layer not installed at startup", not (target / "linux" / "vllm.tar.xz").exists())
        check("parts cleaned up after joining", not list(downloads.glob("base.part*")))

        on_demand = run_setup(exe, "install", "--source", url, "--dir", str(target), "--allow-http-localhost",
                              "--index-sha256", index_sha, "--layers", "vllm")
        check("on-demand layer installs later", on_demand.returncode == 0 and (target / "linux" / "vllm.tar.xz").is_file(),
              on_demand.stderr[-300:])
        verified = run_setup(exe, "verify", "--dir", str(target))
        check("verify passes on an intact folder", verified.returncode == 0, verified.stdout[-300:])
        rootfs.write_bytes(rootfs.read_bytes()[:-1] + b"X")
        tampered = run_setup(exe, "verify", "--dir", str(target))
        check("verify reports a changed layer file", tampered.returncode != 0 and "changed or missing" in tampered.stdout)

        # Single file: the app layer rides inside the exe; its parts are withheld from the server.
        single = work / "single"
        single.mkdir()
        embedded_exe = single / "AgentRockoSetup.exe"
        embed = subprocess.run([sys.executable, str(MANIFEST_TOOL), "embed", "--exe", str(exe),
                                "--payload", str(source / "app.tar.gz"), "--out", str(embedded_exe)],
                               capture_output=True, text=True)
        check("embed app layer into the setup exe", embed.returncode == 0, embed.stderr[-300:])
        for part in manifest["layers"][0]["parts"]:
            (release / part["file"]).rename(release / (part["file"] + ".withheld"))
        from_exe = run_setup(embedded_exe, "install", "--source", url, "--allow-http-localhost",
                             "--index-sha256", index_sha)
        check("single-file setup installs into its own folder without app downloads",
              from_exe.returncode == 0 and (single / "AgentRocko.exe").is_file()
              and (single / "linux" / "rootfs.tar.gz").is_file(), from_exe.stdout[-400:] + from_exe.stderr[-400:])
        damaged = single / "damaged.exe"
        data = bytearray(embedded_exe.read_bytes())
        data[-400] ^= 0xFF          # inside the payload, before the trailer
        damaged.write_bytes(bytes(data))
        broken = run_setup(damaged, "install", "--source", url, "--allow-http-localhost",
                           "--index-sha256", index_sha, "--dir", str(work / "damaged-target"))
        check("damaged embedded payload is refused", broken.returncode != 0 and "damaged" in broken.stderr,
              broken.stderr[-300:])
    finally:
        server.shutdown()
    passed = sum(1 for _, ok, _ in results if ok)
    print(f"{passed}/{len(results)} checks passed")
    (work / "e2e-results.json").write_text(json.dumps(
        [{"check": name, "passed": ok, "detail": detail} for name, ok, detail in results], ensure_ascii=False, indent=1),
        encoding="utf-8")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
