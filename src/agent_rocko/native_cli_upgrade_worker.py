"""One bounded CLI install or update, run on request inside an owned resource process."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
import urllib.request

from .bounded_json import read_bounded_json
from .native_artifact_acquisition import _BoundedHttpsRedirectHandler
from .native_cli_compatibility import EVIDENCE_PREFIX, probe_help, qualified
from .native_cli_runtime import (CLI_NAMES, MAX_RELEASE_BYTES, NativeCliRuntimeStore,
                                copy_hashed, sync_directory, write_document)
from .native_cli_updates import (BoundedNativeCliUpdateFetcher, _SOURCES,
                                 _latest_version, _version_key)
from .qualified_native_component import (MAX_NATIVE_COMPONENT_PAYLOADS,
                                         validate_qualified_native_component_lock,
                                         verify_qualified_native_component_tree)

MAX_ARCHIVE_BYTES = 256 * 1024 * 1024
MAX_MEMBERS = 256
RELEASE_CLEANUP_INCOMPLETE = " Release cleanup did not finish."


def account_update_notice(component, outcome, version=None):
    account = {
        "cli.codex": "Codex",
        "cli.grok": "Grok",
        "cli.claude": "Claude",
        "cli.antigravity": "Antigravity",
    }[component]
    release = f" (version {version})" if version else ""
    return {
        "installed": f"{account}'s software is installed{release}.",
        "current": f"{account}'s software is already up to date{release}.",
        "installed_cleanup_pending": f"{account}'s software is installed{release} and works."
                                     " Cleaning up the older copy did not finish; AR will try again at the next update.",
        "current_cleanup_pending": f"{account}'s software is already up to date{release}."
                                   " Cleaning up the older copy did not finish; AR will try again at the next update.",
        "switched": f"{account} is back on its previous software{release}.",
        "update_failed": f"The software update for {account} could not be finished.",
        "check_failed": f"Could not check for new software for {account}.",
        "switch_failed": f"Could not switch {account} back to its previous software.",
        "busy": f"An update for {account} is already running.",
        "stopped": f"The software update for {account} stopped.",
    }[outcome]


def status(store, component, phase, *, latest=None, checked=0, detail="", notice=None):
    write_document(store.directory(component) / "status.json", {
        "phase": phase, "latest_version": latest, "checked_at_ns": checked,
        "detail": detail,
        **({"notice": notice} if notice is not None else {}),
    })


def release_asset(component: str, payload: bytes) -> tuple[str, str, int | None, str | None]:
    version = _latest_version(component, payload)
    if component == "cli.grok":
        return version, f"https://x.ai/cli/grok-{version}-linux-x86_64.gz", None, None
    document = json.loads(payload)
    if component == "cli.antigravity":
        from urllib.parse import unquote, urlsplit
        url = document.get("url")
        sha512 = document.get("sha512")
        if (
            not isinstance(url, str)
            or not isinstance(sha512, str)
            or re.fullmatch(r"[0-9a-f]{128}", sha512) is None
        ):
            raise ValueError("Antigravity release manifest lacks a valid URL or SHA-512 digest")
        parsed = urlsplit(url)
        prefix = "/antigravity-public/antigravity-cli/"
        suffix = "/linux-x64/cli_linux_x64.tar.gz"
        middle = (
            parsed.path[len(prefix) : -len(suffix)]
            if parsed.path.startswith(prefix)
            and parsed.path.endswith(suffix)
            and len(parsed.path) > len(prefix) + len(suffix)
            else ""
        )
        segments = middle.split("/") if middle else []
        if (
            parsed.scheme != "https"
            or parsed.hostname != "storage.googleapis.com"
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port not in (None, 443)
            or parsed.query
            or parsed.fragment
            or "%" in parsed.path
            or "\\" in parsed.path
            or unquote(parsed.path) != parsed.path
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in url)
            or not segments
            or any(
                not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", seg)
                or seg in {".", ".."}
                for seg in segments
            )
        ):
            raise ValueError("Antigravity release URL is outside the official Google storage path")
        return version, url, None, "sha512:" + sha512
    name = "codex-package-x86_64-unknown-linux-musl.tar.gz"
    assets = document.get("assets", [])
    if not isinstance(assets, list) or len(assets) > 1024:
        raise ValueError("invalid Codex asset list")
    matches = [a for a in assets if isinstance(a, dict) and a.get("name") == name]
    if len(matches) != 1:
        raise ValueError("current Codex release has no unique Linux package")
    asset = matches[0]
    url = f"https://github.com/openai/codex/releases/download/rust-v{version}/{name}"
    digest = asset.get("digest")
    size = asset.get("size")
    if (asset.get("browser_download_url") != url or not isinstance(digest, str)
            or re.fullmatch(r"sha256:[0-9a-f]{64}", digest) is None
            or type(size) is not int or not 0 < size <= MAX_ARCHIVE_BYTES):
        raise ValueError("Codex release lacks an exact official asset digest/size")
    return version, url, size, digest[7:]


def _verify_digest(path: Path, actual_sha256: str, expected_digest: str | None) -> bool:
    if expected_digest is None:
        return True
    if expected_digest.startswith("sha512:"):
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha512").hexdigest() == expected_digest[7:]
    return actual_sha256 == expected_digest


def download(url: str, destination: Path, size: int | None, digest: str | None):
    if url.startswith("https://github.com/"):
        hosts = ("github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com")
    elif url.startswith("https://storage.googleapis.com/"):
        hosts = ("storage.googleapis.com",)
    else:
        hosts = ("x.ai",)
    opener = urllib.request.build_opener(_BoundedHttpsRedirectHandler(hosts))
    request = urllib.request.Request(url, headers={"Accept-Encoding": "identity", "User-Agent": "Agent-Rocko-CLI-updater/2"})
    # The outer owned process imposes the total deadline, including DNS. Socket
    # timeouts detect stalled reads earlier; they are not claimed as a DNS bound.
    with opener.open(request, timeout=15) as response:
        if response.status != 200:
            raise ValueError("CLI download did not return HTTP 200")
        length = response.headers.get("Content-Length")
        if length is not None:
            length = int(length)
            if not 0 < length <= MAX_ARCHIVE_BYTES or (size is not None and size != length):
                raise ValueError("CLI download length differs from release metadata")
        actual_size, actual_digest = copy_hashed(response, destination, size or MAX_ARCHIVE_BYTES)
    if ((size is not None and actual_size != size) or
            (length is not None and length != actual_size) or
            not _verify_digest(destination, actual_digest, digest)):
        raise ValueError("CLI download failed integrity verification")
    return actual_size, actual_digest


def extract(component: str, version: str, archive: Path, tree: Path) -> list[dict]:
    tree.mkdir(mode=0o700)
    payloads = []
    total = 0
    seen = set()

    def save(source, name, mode, expected=None, archive_name=None):
        nonlocal total
        parts = PurePosixPath(name)
        if (not name or str(parts) != name or parts.is_absolute() or
                any(p in {".", ".."} for p in parts.parts) or "\\" in name or
                name in seen or len(name) > 512 or len(payloads) >= MAX_NATIVE_COMPONENT_PAYLOADS):
            raise ValueError("unsafe or duplicate CLI package member")
        seen.add(name)
        target = tree.joinpath(*parts.parts)
        count, digest = copy_hashed(source, target, MAX_RELEASE_BYTES - total)
        if expected is not None and count != expected:
            raise ValueError("CLI member length differs from its archive")
        os.chmod(target, mode)
        with target.open("rb") as stream:
            os.fsync(stream.fileno())
        total += count
        payloads.append({"archive_path": archive_name or name, "install_path": name,
                         "bytes": count, "sha256": digest, "mode": mode})

    if component == "cli.grok":
        with gzip.open(archive, "rb") as source:
            save(source, "bin/grok", 0o755, archive_name=f"grok-{version}-linux-x86_64")
    elif component == "cli.antigravity":
        with tarfile.open(archive, "r|gz") as source:
            for index, member in enumerate(source):
                if index >= MAX_MEMBERS:
                    raise ValueError("CLI archive exceeds its member bound")
                if member.isdir():
                    name = member.name.rstrip("/")
                    path = PurePosixPath(name)
                    if path.is_absolute() or ".." in path.parts or "\\" in name:
                        raise ValueError("unsafe CLI archive directory")
                    continue
                if not member.isfile() or member.mode & 0o7000 or member.size <= 0:
                    raise ValueError("CLI archive contains unsupported members")
                normalized = member.name.removeprefix("./")
                if normalized != "antigravity":
                    raise ValueError("Antigravity archive contains unexpected members")
                with source.extractfile(member) as data:
                    save(data, "bin/agy", 0o755, member.size, archive_name=normalized)
        if seen != {"bin/agy"}:
            raise ValueError("Antigravity package lacks its executable layout")
    else:
        with tarfile.open(archive, "r|gz") as source:
            for index, member in enumerate(source):
                if index >= MAX_MEMBERS:
                    raise ValueError("CLI archive exceeds its member bound")
                if member.isdir():
                    name = member.name.rstrip("/")
                    path = PurePosixPath(name)
                    if path.is_absolute() or ".." in path.parts or "\\" in name:
                        raise ValueError("unsafe CLI archive directory")
                    continue
                if not member.isfile() or member.mode & 0o7000 or member.size <= 0:
                    raise ValueError("CLI archive contains unsupported members")
                with source.extractfile(member) as data:
                    save(data, member.name, 0o755 if member.mode & 0o111 else 0o644, member.size)
        required = {"bin/codex", "bin/codex-code-mode-host", "codex-package.json"}
        if not required.issubset(seen):
            raise ValueError("Codex package lacks its executable/host/manifest layout")
    # Files were fsynced as written. Persist directory entries before publication.
    for directory, _dirs, _files in os.walk(tree, topdown=False):
        sync_directory(Path(directory))
    return payloads


def probe_version(executable: Path, component: str, version: str, work: Path) -> str:
    # No authentication, model inference, shell, or inherited user's CLI config.
    probe_home = work / "probe-home"
    probe_home.mkdir(mode=0o700)
    (probe_home / ".codex").mkdir(mode=0o700)
    (probe_home / ".grok").mkdir(mode=0o700)
    (probe_home / ".gemini").mkdir(mode=0o700)
    environment = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(probe_home),
                   "CODEX_HOME": str(probe_home / ".codex"), "GROK_HOME": str(probe_home / ".grok"),
                   "AGY_CLI_DISABLE_AUTO_UPDATE": "1", "NO_COLOR": "1"}
    with tempfile.TemporaryFile(dir=work) as output, tempfile.TemporaryFile(dir=work) as errors:
        process = subprocess.Popen([str(executable), "--version"], cwd=probe_home,
                                   env=environment, stdin=subprocess.DEVNULL,
                                   stdout=output, stderr=errors, shell=False)
        # Inherit the updater's owned process group so shutdown includes probes.
        try:
            deadline = time.monotonic() + 15
            while process.poll() is None:
                if time.monotonic() >= deadline or os.fstat(output.fileno()).st_size + os.fstat(errors.fileno()).st_size > 65536:
                    raise RuntimeError("CLI version probe exceeded its bound")
                time.sleep(0.05)
            output.seek(0)
            errors.seek(0)
            text = output.read(2049).decode("utf-8")
            stderr = errors.read(2049)
            if component == "cli.codex":
                pattern = rf"codex-cli {re.escape(version)}\n"
            elif component == "cli.antigravity":
                pattern = rf"{re.escape(version)}\n"
            else:
                pattern = rf"grok {re.escape(version)}(?: \([0-9a-f]{{6,64}}\))?\n"
            if process.returncode != 0 or stderr or re.fullmatch(pattern, text) is None:
                write_document(work / "probe-result.json", {"returncode": process.returncode,
                    "stdout": text[:2048], "stderr": stderr[:2048].decode("utf-8", "replace")})
                raise ValueError("CLI version probe disagrees with the current release")
            return text
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)


def cached_download(work: Path, url: str, size: int | None, digest: str | None):
    """Reuse a complete failed-attempt download only after checking its bytes.

    Source241 retained downloads before it had a receipt. A published Codex
    digest/size is sufficient to verify that exact file as well.
    """
    archive = work / "download"
    if work.is_symlink() or archive.is_symlink() or not archive.is_file():
        return None
    try:
        expected_digest = digest
        if size is None or digest is None or digest.startswith("sha512:"):
            receipt_path = work / "download.json"
            if receipt_path.is_symlink():
                return None
            receipt = read_bounded_json(receipt_path, max_bytes=4096)
            if set(receipt) != {"url", "bytes", "sha256"} or receipt["url"] != url:
                return None
            size = receipt["bytes"] if size is None else size
            receipt_sha256 = receipt["sha256"]
        else:
            receipt_sha256 = digest
        if type(size) is not int or not 0 < size <= MAX_ARCHIVE_BYTES or archive.stat().st_size != size:
            return None
        with archive.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual == receipt_sha256 and _verify_digest(archive, actual, expected_digest):
            return size, actual
    except (OSError, ValueError, TypeError):
        pass
    return None



def _requalify_active(store: NativeCliRuntimeStore, component: str, record):
    lock = validate_qualified_native_component_lock(record["current"]["lock"])
    executable = store.directory(component) / record["current"]["directory"] / lock.probe_executable
    # Legacy releases or a changed adapter contract need one
    # local requalification, not a download or reactivation.
    # Runs under the update lock; a live call on this release doesn't stop it.
    store.clean_staging(component)
    work = store.directory(component) / "staging"
    work.mkdir(mode=0o700)
    try:
        status(store, component, "verifying",
               detail="Checking the installed release's adapter compatibility.")
        verify_qualified_native_component_tree(lock, store.directory(component) / record["current"]["directory"])
        evidence = probe_help(executable, component, work)
        verify_qualified_native_component_tree(lock, store.directory(component) / record["current"]["directory"])
        refreshed = lock.as_dict()
        refreshed["qualification"]["evidence"] = [
            row for row in refreshed["qualification"]["evidence"]
            if not row.startswith(EVIDENCE_PREFIX)
        ] + [evidence]
        refreshed["qualification"]["qualified_at"] = datetime.now(timezone.utc).isoformat()
        record["current"]["lock"] = validate_qualified_native_component_lock(refreshed).as_dict()
        write_document(store.directory(component) / "active.json", record)
    finally:
        store.clean_staging(component)
    return record


def update(store: NativeCliRuntimeStore, component: str):
    latest = None
    checked = 0
    comparison = ""
    candidate = None
    compatibility_scope = ("advertised adapter options and offline arguments" if component == "cli.grok"
                           else "advertised adapter options")
    try:
        with store.lock(component, writer=True, update=True):
            # Adapter/source changes need a local check even when upstream is
            # offline or a newer candidate is rejected. Never reactivate or
            # disable the retained release merely to refresh this evidence.
            record = store.record(component)
            keep = {entry["directory"] for key, entry in (record or {}).items() if key in {"current", "previous"} and entry}
            store.prune(component, keep | {"staging"})
            store.clean_staging(component, keep_download=True)
            if record is not None and not qualified(record["current"]["lock"]["qualification"]["evidence"], component):
                record = _requalify_active(store, component, record)
            status(store, component, "checking", detail="Checking the official stable release.")
            payload = BoundedNativeCliUpdateFetcher().fetch(_SOURCES[component][0], accept=_SOURCES[component][1], timeout_seconds=3)
            latest, url, size, digest = release_asset(component, payload)
            checked = time.time_ns()
            record = store.record(component)
            if record is not None and _version_key(record["current"]["lock"]["target"]["version"]) >= _version_key(latest):
                lock = validate_qualified_native_component_lock(record["current"]["lock"])
                # No download or repeated whole-tree hashing when already current.
                executable = store.directory(component) / record["current"]["directory"] / lock.probe_executable
                if not executable.is_file() or executable.stat().st_size != next(p.bytes for p in lock.payloads if p.install_path == lock.probe_executable):
                    raise ValueError("active CLI executable differs from its receipt")
                # Nothing else clears a release left behind by an update made during a live call.
                cleaned = store.prune(component, {entry["directory"] for entry in (record["current"], record["previous"])
                                                  if entry is not None})
                status(store, component, "current", latest=latest, checked=checked,
                       notice=account_update_notice(component, "current" if cleaned else "current_cleanup_pending",
                                                    lock.target_version),
                       detail=f"Current release has verified package bytes and {compatibility_scope}; authenticated protocol and model support are not checked."
                              + ("" if cleaned else RELEASE_CLEANUP_INCOMPLETE))
                return
            # Only staging leftovers go here. A live call doesn't hold this up:
            # publishing leaves its release folder in place.
            work = store.directory(component) / "staging"
            rejected_path = work.parent / "rejected.json"
            rejected = (read_bounded_json(rejected_path, max_bytes=4096) if component == "cli.grok"
                        and rejected_path.is_file() else {})
            cached = None if rejected.get("version") == latest else cached_download(work, url, size, digest)
            store.clean_staging(component, keep_download=cached is not None)
            if shutil.disk_usage(work.parent).free < MAX_ARCHIVE_BYTES + MAX_RELEASE_BYTES + 64 * 1024 * 1024:
                raise RuntimeError("insufficient space to stage a CLI release safely")
            work.mkdir(mode=0o700, exist_ok=cached is not None)
            archive = work / "download"
            status(store, component, "downloading", latest=latest, checked=checked, detail=f"Downloading {CLI_NAMES[component]} {latest}.")
            actual_size, actual_digest = cached or download(url, archive, size, digest)
            write_document(work / "download.json", {"url": url, "bytes": actual_size, "sha256": actual_digest})
            status(store, component, "verifying", latest=latest, checked=checked, detail="Checking package integrity, executable version and adapter compatibility.")
            tree = work / "tree"
            if rejected.get("version") == latest:
                comparison = (" The maker's file changed." if actual_digest != rejected["sha256"]
                              else " The maker's file is unchanged.")
            try:
                payloads = extract(component, latest, archive, tree)
                stdout = probe_version(tree / "bin" / CLI_NAMES[component], component, latest, work)
                evidence = probe_help(tree / "bin" / CLI_NAMES[component], component, work)
            except Exception:
                if component == "cli.grok":
                    write_document(rejected_path, {"version": latest, "sha256": actual_digest})
                raise
            lock = validate_qualified_native_component_lock({
                "schema_version": "1.0.0", "component_id": component, "platform": "linux", "architecture": "x86_64",
                "target": {"version": latest, "ref": ("rust-v" if component == "cli.codex"
                                                      else "v" if component == "cli.antigravity"
                                                      else "stable-") + latest},
                "artifact": {"file_name": url.rsplit("/", 1)[1], "url": url, "bytes": actual_size,
                             "sha256": actual_digest,
                             "format": "gzip" if component == "cli.grok" else "tar.gz", "member_policy": "exact_members"},
                "payloads": payloads,
                "probe": {"executable": "bin/" + CLI_NAMES[component], "arguments": ["--version"], "expected_stdout_utf8": stdout, "timeout_seconds": 15},
                "qualification": {"status": "qualified", "qualified_at": datetime.now(timezone.utc).isoformat(),
                                  "source_authority": _SOURCES[component][0], "evidence": [
                                      "Automatic no-auth package and version qualification; no model reliability claim.",
                                      ("Published Google Antigravity SHA-512 verified; local SHA-256 recorded."
                                       if component == "cli.antigravity"
                                       else "Published GitHub SHA-256 verified." if digest
                                       else "Official x.ai HTTPS download; local SHA-256 and gzip integrity recorded. No independently published digest claimed."),
                                      evidence,
                                  ]},
            })
            verify_qualified_native_component_tree(lock, tree)
            status(store, component, "activating", latest=latest, checked=checked, detail="Activating the verified release; existing calls retain their version.")
            candidate = "release-" + actual_digest
            cleaned = store.activate(component, tree, lock.as_dict())
            status(store, component, "updated", latest=latest, checked=checked,
                   notice=account_update_notice(component, "installed" if cleaned else "installed_cleanup_pending", latest),
                   detail=f"{CLI_NAMES[component]} {latest} was installed and selected. Package, version and {compatibility_scope} checked. Previous release retained. Authenticated protocol and model support are not checked."
                          + comparison + ("" if cleaned else RELEASE_CLEANUP_INCOMPLETE))
    except Exception as error:
        if candidate and (store.record(component) or {}).get("current", {}).get("directory") == candidate:
            try:
                status(store, component, "updated", latest=latest, checked=checked,
                       notice=account_update_notice(component, "installed", latest) + " The last update step did not finish.",
                       detail=f"{CLI_NAMES[component]} {latest} was installed and selected. A final update step failed." + comparison)
            except OSError:
                pass
            return
        if isinstance(error, BlockingIOError):
            status(store, component, "deferred", latest=latest, checked=checked,
                   notice=account_update_notice(component, "busy"),
                   detail="Another update of this CLI is active. Retry from Runtime updates.")
            return
        status(store, component, "failed", latest=latest, checked=checked,
               notice=account_update_notice(component, "update_failed" if latest else "check_failed"),
               detail=(f"{CLI_NAMES[component]} {latest} failed its installation checks. The current release was kept."
                if latest else f"Could not check the current {CLI_NAMES[component]} release.") + comparison)
        # Nothing retries by itself any more, so don't leave an unpacked tree behind.
        try:
            with store.lock(component, writer=True, update=True):
                store.clean_staging(component, keep_download=True)
        except (OSError, ValueError):
            pass  # The next requested update clears it.
        raise


def last_check(store, component):
    """The last known latest version, so a switched-back CLI still shows a newer release exists."""
    try:
        saved = read_bounded_json(store.directory(component) / "status.json", max_bytes=128 * 1024)
        return saved.get("latest_version"), saved.get("checked_at_ns", 0)
    except (OSError, ValueError):
        return None, 0


def switch_back(store: NativeCliRuntimeStore, component: str):
    """Make the retained previous release current. No download, so it works offline.

    It's checked like an installed release first, so one the adapter can't drive any
    more is refused and the working release stays. The release it replaces becomes
    previous, so this can be undone the same way. Running calls keep their own folder.
    """
    latest, checked = last_check(store, component)
    try:
        with store.lock(component, writer=True, update=True):
            record = store.record(component)
            if record is None or record["previous"] is None:
                raise ValueError("no previous release is kept")
            version = record["previous"]["lock"]["target"]["version"]
            _requalify_active(store, component, {**record, "current": record["previous"], "previous": record["current"]})
            status(store, component, "updated", latest=latest, checked=checked,
                   notice=account_update_notice(component, "switched", version),
                   detail=f"Switched to {CLI_NAMES[component]} {version}: package and adapter options checked. "
                          "The other release is kept, so this can be undone. Authenticated protocol and model support are not checked.")
    except BlockingIOError:
        status(store, component, "deferred", latest=latest, checked=checked,
               notice=account_update_notice(component, "busy"),
               detail="Another update of this CLI is active. Retry from Runtime updates.")
    except Exception as error:
        status(store, component, "failed", latest=latest, checked=checked,
               notice=account_update_notice(component, "switch_failed"),
               detail=f"Switch failed: {str(error)[:512]}. The current release is unchanged.")
        raise


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--state-root", type=Path, required=True)
    from .claude_sdk_runtime import COMPONENT as CLAUDE_COMPONENT, CODEX_COMPONENT, ClaudeSdkRuntimeStore, CodexSdkRuntimeStore
    parser.add_argument("--component", choices=(*CLI_NAMES, CLAUDE_COMPONENT), required=True)
    parser.add_argument("--refresh-catalog", action="store_true", help="Refresh model choices even within the daily cache window")
    parser.add_argument("--switch-back", action="store_true", help="Make the previous release current; no download")
    args = parser.parse_args()
    if os.name != "posix" or os.uname().machine != "x86_64":
        raise RuntimeError("CLI updates require the AR Linux x86_64 runtime")
    if args.component in (CLAUDE_COMPONENT, CODEX_COMPONENT):
        from .claude_sdk_upgrade_worker import switch_back as switch_sdk_back, update as update_sdk
        store = (CodexSdkRuntimeStore if args.component == CODEX_COMPONENT else ClaudeSdkRuntimeStore)(args.state_root)
        try:
            (switch_sdk_back if args.switch_back else update_sdk)(store)
        finally:
            from .native_cli_model_catalog_store import refresh_cli_model_catalog
            refresh_cli_model_catalog(store, args.component, force=args.refresh_catalog)
        return
    store = NativeCliRuntimeStore(args.state_root)
    try:
        (switch_back if args.switch_back else update)(store, args.component)
    finally:
        # Optional catalog discovery is local/no-auth and remains inside this
        # owned updater's resource/time/shutdown boundary. A failed update can
        # still expose the retained working release's advertised models.
        from .native_cli_model_catalog_store import refresh_cli_model_catalog
        refresh_cli_model_catalog(store, args.component, force=args.refresh_catalog)


if __name__ == "__main__":
    main()
