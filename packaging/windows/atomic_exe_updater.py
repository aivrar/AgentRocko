"""Offline atomic Windows updater for a stopped portable installation.

Use a trusted SHA256SUMS.txt and a private installation directory.
The bundle must contain exactly the listed portable binaries and the manifest.
"""

import argparse
import ctypes
import hashlib
import json
import os
import re
import secrets
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path

NAMES = {
    "AgentRocko.exe",
    "AgentRockoRuntime.exe",
    "webview.dll",
    "AgentRockoSetup.exe",
}
LIMIT = 32 * 1024**2
SUMS = "SHA256SUMS.txt"
FINAL = {"committed", "rolled_back"}
PHASES = FINAL | {
    "staged",
    "applying",
    "verifying",
    "rolling_back",
    "rollback_failed",
}
HEX = r"[0-9a-f]{64}"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def plain(path):
    """Reject traversal, symlinks, reparse points and multiply linked files."""
    path = Path(path)
    require(".." not in path.parts, "Traversal refused")
    if os.name == "nt":
        require(
            not path.drive
            or (re.fullmatch("[a-zA-Z]:", path.drive) and path.root),
            "Use a local drive",
        )
        for part in path.parts[bool(path.anchor):]:
            require(
                ":" not in part and not part.endswith((" ", ".")),
                "Unsafe path component",
            )
    path = path.absolute()
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            break
        require(
            not stat.S_ISLNK(info.st_mode)
            and not getattr(info, "st_file_attributes", 0) & 0x400,
            f"Link refused: {part}",
        )
        if not stat.S_ISDIR(info.st_mode):
            require(
                part == path
                and stat.S_ISREG(info.st_mode)
                and info.st_nlink == 1,
                f"Unsafe file: {part}",
            )
    return path


@contextmanager
def installation_mutex(root):
    """Acquire the native guardian mutex and exclusive installation lock."""
    require(os.name == "nt", "Windows required")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    ptr, word, wide = ctypes.c_void_p, ctypes.c_uint, ctypes.c_wchar_p
    kernel.CreateMutexW.argtypes = [ptr, ctypes.c_int, wide]
    kernel.CreateMutexW.restype = ptr
    kernel.CreateFileW.argtypes = [wide, word, word, ptr, word, word, ptr]
    kernel.CreateFileW.restype = ptr
    kernel.ReleaseMutex.argtypes = [ptr]
    kernel.CloseHandle.argtypes = [ptr]
    kernel.GetFileInformationByHandleEx.argtypes = [ptr, word, ptr, word]
    kernel.GetFileInformationByHandleEx.restype = ctypes.c_int

    identity = hashlib.sha256(str(root).encode("utf-8")).hexdigest()
    handle = kernel.CreateMutexW(None, 1, f"Global\\AgentRockoGuardian_{identity}")
    error = ctypes.get_last_error()
    if not handle:
        raise ctypes.WinError(error)
    if error == 183:
        kernel.CloseHandle(handle)
        raise ValueError("Stop the application: guardian active")
    try:
        path = plain(root / "guardian-state/instance.lock")
        # OPEN_ALWAYS, share mode zero, FILE_FLAG_OPEN_REPARSE_POINT.
        lock = kernel.CreateFileW(str(path), 0xC0000000, 0, None, 4, 0x200080, None)
        if lock == ptr(-1).value:
            error = ctypes.get_last_error()
            if error in (32, 33):
                raise ValueError("Installation already owned")
            raise ctypes.WinError(error)
        try:
            attributes = (word * 2)()
            if not kernel.GetFileInformationByHandleEx(
                lock, 9, ctypes.byref(attributes), ctypes.sizeof(attributes)
            ):
                raise ctypes.WinError(ctypes.get_last_error())
            require(not attributes[0] & 0x400, "Reparse lock refused")
            yield
        finally:
            kernel.CloseHandle(lock)
    finally:
        kernel.ReleaseMutex(handle)
        kernel.CloseHandle(handle)


def replace_file(target, source, backup):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    call = kernel.ReplaceFileW
    call.argtypes = [ctypes.c_wchar_p] * 3 + [
        ctypes.c_uint,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    call.restype = ctypes.c_int
    if not call(str(target), str(source), str(backup) if backup else None, 0, None, None):
        raise ctypes.WinError(ctypes.get_last_error())


def read(path, limit=LIMIT):
    path = plain(path)
    before = path.stat()
    require(
        stat.S_ISREG(before.st_mode) and before.st_size <= limit,
        f"Invalid size or type: {path}",
    )
    with path.open("rb") as stream:
        opened = os.fstat(stream.fileno())
        require(os.path.samestat(before, opened), "File identity changed")
        require(opened.st_size <= limit, "File grew before reading")
        data = stream.read(limit + 1)
    require(len(data) == before.st_size, f"Size changed: {path}")
    return data


def digest(data):
    require(data.startswith(b"MZ"), "Missing MZ magic")
    return hashlib.sha256(data).hexdigest()


def check(path, expected):
    require(digest(read(path)) == expected, f"SHA256 mismatch: {path}")


def sync_dir(path):
    if os.name != "nt":
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def write(stream, data):
    stream.write(data)
    stream.flush()
    os.fsync(stream.fileno())


def stage_bytes(path, data, expected):
    with plain(path).open("xb") as stream:
        write(stream, data)
    check(path, expected)


def atomic_json(path, value):
    fd, temporary = tempfile.mkstemp(prefix=".journal-", dir=plain(path.parent))
    try:
        with os.fdopen(fd, "wb") as stream:
            write(stream, json.dumps(value, allow_nan=False).encode("utf-8"))
        os.replace(plain(temporary), plain(path))
        sync_dir(path.parent)
    finally:
        Path(temporary).unlink(missing_ok=True)


def manifest(bundle):
    data = read(bundle / SUMS, 1024).decode("ascii").replace("\r\n", "\n")
    result = {}
    for line in data.removesuffix("\n").split("\n"):
        match = re.fullmatch(f"({HEX}) [ *]([A-Za-z.]+)", line)
        require(match, "Invalid SHA256SUMS line")
        expected, name = match.groups()
        require(name in NAMES and name not in result, "Unknown or duplicate name")
        result[name] = expected
    require(
        {p.name for p in plain(bundle).iterdir()} == set(result) | {SUMS},
        "Bundle inventory differs",
    )
    return result


def paths(root, work, token, item):
    """Derive every filesystem path from validated identifiers."""
    name = item["name"]
    require(name in NAMES, "Unknown name")
    require(re.fullmatch("[0-9a-f]{32}", token), "Invalid transaction")
    staged = f"{token}/{name}.new"
    backup = f"{token}/{name}.old"
    require(
        item["staged_path"] == staged and item["backup_path"] == backup,
        "Invalid journal paths",
    )
    folder = plain(work / token)
    require(
        folder.is_dir() and folder.stat().st_dev == root.stat().st_dev,
        "Missing transaction directory or different volume",
    )
    return (
        plain(root / name),
        plain(work / staged),
        plain(work / backup),
        plain(folder / f"{name}.prior"),
    )


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "Duplicate JSON key")
    return obj


def load(root, journal):
    if not plain(journal).exists():
        return {"phase": "idle"}
    doc = json.loads(read(journal, 16384), object_pairs_hook=unique)
    require(
        isinstance(doc, dict)
        and doc.keys() == {"phase", "token", "files"}
        and isinstance(doc["phase"], str)
        and doc["phase"] in PHASES
        and isinstance(doc["token"], str)
        and re.fullmatch("[0-9a-f]{32}", doc["token"])
        and isinstance(doc["files"], list)
        and 1 <= len(doc["files"]) <= len(NAMES),
        "Invalid journal",
    )
    seen = set()
    fields = {
        "name",
        "original_sha256",
        "target_sha256",
        "staged_path",
        "backup_path",
        "swapped",
    }
    for item in doc["files"]:
        require(
            isinstance(item, dict)
            and item.keys() == fields
            and isinstance(item["name"], str)
            and item["name"] not in seen
            and type(item["swapped"]) is bool
            and all(
                isinstance(item[key], str) and re.fullmatch(HEX, item[key])
                for key in ("original_sha256", "target_sha256")
            ),
            "Invalid journal record",
        )
        paths(root, journal.parent, doc["token"], item)
        seen.add(item["name"])
    if doc["phase"] in {"verifying", "committed"}:
        require(all(i["swapped"] for i in doc["files"]), "Incomplete swap flags")
    if doc["phase"] in {"staged", "rolled_back"}:
        require(not any(i["swapped"] for i in doc["files"]), "Invalid swap flags")
    return doc


def prepare(root, bundle, work, stage):
    token = secrets.token_hex(16)
    files = []
    sums = manifest(bundle)
    folder = plain(work / token)
    if stage:
        folder.mkdir(mode=0o700)
        require(folder.stat().st_dev == root.stat().st_dev, "Different volume")
    for name, expected in sums.items():
        data = read(bundle / name)
        require(digest(data) == expected, f"SHA256 mismatch: {name}")
        original = read(root / name)
        item = {
            "name": name,
            "original_sha256": digest(original),
            "target_sha256": expected,
            "staged_path": f"{token}/{name}.new",
            "backup_path": f"{token}/{name}.old",
            "swapped": False,
        }
        files.append(item)
        if stage:
            _, source, _, prior = paths(root, work, token, item)
            stage_bytes(source, data, expected)
            # Independent copy covers a partially failed native replacement.
            stage_bytes(prior, original, item["original_sha256"])
    if stage:
        sync_dir(folder)
        sync_dir(work)
    return {
        "phase": "staged" if stage else "planned",
        "token": token,
        "files": files,
    }


def save(journal, doc, phase):
    doc["phase"] = phase
    atomic_json(journal, doc)


def restore(root, journal, doc, swap):
    errors = []

    def record(phase):
        try:
            save(journal, doc, phase)
        except Exception as exc:
            errors.append(f"journal: {exc}")

    record("rolling_back")
    for item in reversed(doc["files"]):
        try:
            target, _, backup, prior = paths(
                root, journal.parent, doc["token"], item
            )
            original = item["original_sha256"]
            # A crash may have happened after ReplaceFileW returned but
            # before swapped=True reached the durable journal.
            try:
                check(target, original)
            except (FileNotFoundError, ValueError):
                try:
                    check(backup, original)
                    source = backup
                except (FileNotFoundError, ValueError):
                    check(prior, original)
                    source = prior
                if plain(target).exists():
                    swap(target, source, None)
                else:
                    os.replace(source, target)
                sync_dir(root)
                check(target, original)
            item["swapped"] = False
            record("rolling_back")
        except Exception as exc:
            errors.append(f"{item['name']}: {exc}")

    for item in doc["files"]:
        try:
            check(root / item["name"], item["original_sha256"])
        except Exception as exc:
            errors.append(f"{item['name']}: {exc}")

    record("rollback_failed" if errors else "rolled_back")
    if errors:
        raise RuntimeError("Run recover: " + " | ".join(errors))
    return doc


def apply(root, journal, doc, swap):
    save(journal, doc, "staged")
    save(journal, doc, "applying")
    try:
        for item in doc["files"]:
            target, staged, backup, prior = paths(
                root, journal.parent, doc["token"], item
            )
            require(not backup.exists(), "Backup exists")
            check(prior, item["original_sha256"])
            check(target, item["original_sha256"])
            check(staged, item["target_sha256"])
            swap(target, staged, backup)
            sync_dir(root)
            sync_dir(backup.parent)
            item["swapped"] = True
            save(journal, doc, "applying")
            check(backup, item["original_sha256"])

        save(journal, doc, "verifying")
        for item in doc["files"]:
            check(root / item["name"], item["target_sha256"])
        save(journal, doc, "committed")
    except Exception:
        restore(root, journal, doc, swap)
        raise
    return doc


def run(action, root, bundle=None, *, mutex=installation_mutex, swap=replace_file):
    root = plain(root)
    require(root.is_dir(), "Missing installation")
    state = plain(root / "guardian-state")
    work = plain(state / "exe-update")
    journal = work / "journal.json"

    if action == "status":
        return load(root, journal)
    if action in {"plan", "apply"}:
        require(bundle is not None, "Bundle required")
        bundle = plain(bundle)
        if action == "plan":
            return prepare(root, bundle, work, False)

    require(action in {"apply", "recover", "rollback"}, "Unknown action")
    state.mkdir(mode=0o700, exist_ok=True)
    require(state.stat().st_dev == root.stat().st_dev, "Different state volume")
    with mutex(root):
        doc = load(root, journal)
        phase = doc["phase"]
        if action == "apply":
            require(
                phase in FINAL or phase == "idle",
                "Incomplete update: run recover",
            )
            plain(work).mkdir(mode=0o700, exist_ok=True)
            require(work.stat().st_dev == root.stat().st_dev, "Different volume")
            return apply(root, journal, prepare(root, bundle, work, True), swap)

        if action == "recover" and (phase in FINAL or phase == "idle"):
            return doc

        if action == "rollback":
            require(phase == "committed", "Expected a committed update")
            for item in doc["files"]:
                target, _, backup, _ = paths(root, work, doc["token"], item)
                check(target, item["target_sha256"])
                check(backup, item["original_sha256"])

        return restore(root, journal, doc, swap)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def main(argv=None):
    parser = Parser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for name in ("plan", "apply", "recover", "rollback", "status"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--installation", dest="root", required=True)
        if name in ("plan", "apply"):
            cmd.add_argument("--bundle", required=True)
    try:
        receipt = run(**vars(parser.parse_args(argv)))
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 1
    print(json.dumps({"ok": True, **receipt}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
