"""Install one hash-bound Chromium payload into a disposable Linux image."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tarfile
import tempfile


LOCK_NAME = "chromium-headless-shell-1223.json"
ROOT_NAME = "chromium_headless_shell-1223"
MAX_ARCHIVE_BYTES = 160 * 1024 * 1024
MAX_EXTRACTED_BYTES = 320 * 1024 * 1024


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def install(source: Path, destination: Path) -> dict[str, str]:
    if not sys.platform.startswith("linux") or os.geteuid() != 0 or os.environ.get("AR_IMAGE_BUILD") != "1":
        raise RuntimeError("browser payload installation requires a disposable Linux image build")
    lock_path = source / LOCK_NAME
    if lock_path.is_symlink() or not lock_path.is_file() or lock_path.stat().st_size > 4096:
        raise RuntimeError("browser payload lock is unavailable")
    try:
        lock = json.loads(lock_path.read_bytes())
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("browser payload lock is unavailable") from exc
    if not isinstance(lock, dict):
        raise RuntimeError("browser payload lock is unavailable")
    if (type(lock.get("schema_version")) is not int or lock.get("schema_version") != 1
            or lock.get("browser") != "chromium-headless-shell"
            or lock.get("playwright_version") != "1.60.0" or lock.get("revision") != "1223"
            or lock.get("archive") != "chromium-headless-shell-1223.tar.gz"
            or lock.get("executable_relative_path") != f"{ROOT_NAME}/chrome-headless-shell-linux64/chrome-headless-shell"):
        raise RuntimeError("browser payload lock differs from the qualified selection")
    archive = source / lock["archive"]
    if (archive.is_symlink() or not archive.is_file()
            or type(lock.get("archive_bytes")) is not int
            or archive.stat().st_size != lock.get("archive_bytes")
            or archive.stat().st_size > MAX_ARCHIVE_BYTES or not re.fullmatch(r"[0-9a-f]{64}", str(lock.get("archive_sha256")))
            or _sha256(archive) != lock["archive_sha256"]):
        raise RuntimeError("browser payload archive differs from its exact lock")
    if not re.fullmatch(r"[0-9a-f]{64}", str(lock.get("executable_sha256"))):
        raise RuntimeError("browser executable lock is invalid")
    destination.mkdir(parents=True, exist_ok=True)
    final = destination / ROOT_NAME
    with tempfile.TemporaryDirectory(prefix=".browser-candidate-", dir=destination) as temporary:
        stage = Path(temporary)
        with tarfile.open(archive, "r:gz") as package:
            members = package.getmembers()
            if not 1 <= len(members) <= 512 or sum(item.size for item in members) > MAX_EXTRACTED_BYTES:
                raise RuntimeError("browser payload exceeds its extraction bounds")
            seen: set[str] = set()
            for member in members:
                path = PurePosixPath(member.name)
                if (path.is_absolute() or not path.parts or path.parts[0] != ROOT_NAME or ".." in path.parts
                        or member.name in seen or not (member.isdir() or member.isfile())):
                    raise RuntimeError("browser payload has an unsafe archive entry")
                seen.add(member.name)
            package.extractall(stage, filter="data")
        executable = stage / lock["executable_relative_path"]
        if executable.is_symlink() or not executable.is_file() or _sha256(executable) != lock["executable_sha256"]:
            raise RuntimeError("browser executable differs from its exact lock")
        executable.chmod(0o755)
        dependencies = subprocess.run(["ldd", os.fspath(executable)], capture_output=True, text=True, check=True)
        if "not found" in dependencies.stdout:
            raise RuntimeError("browser executable has missing Linux libraries")
        if final.exists():
            installed = final / "chrome-headless-shell-linux64/chrome-headless-shell"
            if installed.is_symlink() or not installed.is_file() or _sha256(installed) != lock["executable_sha256"]:
                raise RuntimeError("existing browser payload differs from the qualified revision")
        else:
            os.replace(stage / ROOT_NAME, final)
    return {"browser": "chromium-headless-shell", "revision": "1223", "executable_sha256": lock["executable_sha256"]}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(install(args.source, args.destination), sort_keys=True))


if __name__ == "__main__":
    main()
