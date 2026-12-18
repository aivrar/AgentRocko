import hashlib
import importlib.util
import json
import os
import shutil
from contextlib import contextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "packaging/windows/atomic_exe_updater.py"
SPEC = importlib.util.spec_from_file_location("updater", SCRIPT)
u = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(u)

A, B, C = "AgentRocko.exe", "AgentRockoRuntime.exe", "webview.dll"
FILES = (A, B, C, "AgentRockoSetup.exe")


def old(name):
    return b"MZold" + name.encode()


def new(name):
    return b"MZnew" + name.encode()


def sums(bundle, names):
    lines = [
        f"{hashlib.sha256((bundle / n).read_bytes()).hexdigest()}  {n}"
        for n in names
    ]
    (bundle / u.SUMS).write_bytes(("\r\n".join(lines) + "\r\n").encode())


def replace(target, source, backup):
    if backup is not None:
        shutil.copyfile(target, backup)
    os.replace(source, target)


@pytest.fixture
def tree(tmp_path):
    root, bundle = tmp_path / "installation", tmp_path / "bundle"
    root.mkdir()
    bundle.mkdir()
    for name in FILES:
        (root / name).write_bytes(old(name))
        (bundle / name).write_bytes(new(name))
    sums(bundle, FILES)
    return root, bundle, root / "guardian-state/exe-update/journal.json"


def run(tree, action="apply", swap=replace, mutex=nullcontext):
    root, bundle, _ = tree
    return u.run(action, root, bundle, mutex=mutex, swap=swap)


def verify(tree, version):
    for name in FILES:
        assert (tree[0] / name).read_bytes() == version(name)


def test_plan_and_status(tree, capsys):
    root, bundle, _ = tree
    args = ["--installation", str(root)]
    assert u.main(["status", *args]) == 0
    assert json.loads(capsys.readouterr().out)["phase"] == "idle"
    assert u.main(["plan", *args, "--bundle", str(bundle)]) == 0
    assert json.loads(capsys.readouterr().out)["phase"] == "planned"
    assert u.main(["apply", *args]) == 1
    assert not json.loads(capsys.readouterr().out)["ok"]
    assert not (root / "guardian-state").exists()
    verify(tree, old)


def test_commit_and_rollback(tree):
    _, _, journal = tree

    def inspect(target, source, backup):
        doc = json.loads(journal.read_bytes())
        assert doc["phase"] == "applying"
        item = next(i for i in doc["files"] if i["name"] == target.name)
        assert not item["swapped"]
        assert journal.parent / item["staged_path"] == source
        assert journal.parent / item["backup_path"] == backup
        assert source.is_relative_to(journal.parent)
        assert source.stat().st_dev == target.stat().st_dev
        assert item["original_sha256"] == hashlib.sha256(target.read_bytes()).hexdigest()
        assert item["target_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
        replace(target, source, backup)

    doc = run(tree, swap=inspect)
    assert doc["phase"] == "committed"
    assert all(item["swapped"] for item in doc["files"])
    assert run(tree, "status") == run(tree, "recover") == doc
    verify(tree, new)
    assert run(tree, "rollback")["phase"] == "rolled_back"
    verify(tree, old)


@pytest.mark.parametrize(
    "bad",
    [
        "checksum",
        "magic",
        "oversize",
        "extra",
        "duplicate",
        "unknown",
        "../AgentRocko.exe",
        r"..\AgentRocko.exe",
        "case",
        "blank",
        "empty",
        "uppercase",
    ],
)
def test_bad_bundle(tree, bad):
    _, bundle, _ = tree
    path = bundle / A
    manifest = bundle / u.SUMS
    if bad == "checksum":
        path.write_bytes(b"MZother")
    elif bad == "magic":
        path.write_bytes(b"XX")
        sums(bundle, FILES)
    elif bad == "oversize":
        with path.open("r+b") as stream:
            stream.truncate(u.LIMIT + 1)
    elif bad == "extra":
        (bundle / "extra.exe").touch()
    elif bad == "duplicate":
        sums(bundle, (*FILES, A))
    elif bad == "blank":
        manifest.write_bytes(manifest.read_bytes() + b"\n")
    elif bad == "empty":
        manifest.write_bytes(b"")
    elif bad == "uppercase":
        data = manifest.read_bytes()
        manifest.write_bytes(data[:64].upper() + data[64:])
    else:
        name = A.lower() if bad == "case" else bad
        manifest.write_bytes(manifest.read_bytes().replace(A.encode(), name.encode()))
    with pytest.raises(ValueError):
        run(tree)
    verify(tree, old)


def link(path, other):
    path.rename(other)
    try:
        path.symlink_to(other, target_is_directory=other.is_dir())
    except OSError as exc:
        pytest.skip(f"Cannot create symlinks: {exc}")


@pytest.mark.parametrize("location", ["candidate", "installed", "manifest", "bundle"])
def test_link(tree, location):
    root, bundle, _ = tree
    path = {
        "candidate": bundle / A,
        "installed": root / A,
        "manifest": bundle / u.SUMS,
        "bundle": bundle,
    }[location]
    link(path, root.parent / "outside")
    with pytest.raises(ValueError, match="Link"):
        run(tree)


def test_reparse_attribute(tree, monkeypatch):
    original = Path.lstat
    candidate = tree[1] / A

    def lstat(path):
        info = original(path)
        if path == candidate:
            return SimpleNamespace(
                st_mode=info.st_mode,
                st_nlink=info.st_nlink,
                st_file_attributes=0x400,
            )
        return info

    monkeypatch.setattr(Path, "lstat", lstat)
    with pytest.raises(ValueError, match="Link"):
        run(tree)
    verify(tree, old)


def test_traversal_root(tree):
    root, bundle, _ = tree
    with pytest.raises(ValueError, match="Traversal"):
        u.run("plan", root / ".." / root.name, bundle)


def test_second_swap_fails(tree):
    calls = []
    (tree[1] / FILES[-1]).unlink()
    sums(tree[1], (A, B, C))

    def fail(target, source, backup):
        calls.append(target.name)
        if target.name == B:
            raise OSError("busy")
        replace(target, source, backup)

    with pytest.raises(OSError, match="busy"):
        run(tree, swap=fail)
    assert calls == [A, B, A]
    verify(tree, old)
    assert run(tree, "status")["phase"] == "rolled_back"


def test_post_swap_damage(tree):
    restored = []

    def corrupt(target, source, backup):
        replace(target, source, backup)
        if backup is None:
            restored.append(target.name)
        elif target.name == C:
            (tree[0] / A).write_bytes(b"MZdamage")

    with pytest.raises(ValueError, match="SHA256"):
        run(tree, swap=corrupt)
    assert restored == list(reversed(FILES))
    verify(tree, old)


def test_staged_change(tree):
    def tamper(target, source, backup):
        replace(target, source, backup)
        if backup is not None:
            assert target.name == A
            (source.parent / f"{B}.new").write_bytes(b"MZtampered")

    with pytest.raises(ValueError, match="SHA256"):
        run(tree, swap=tamper)
    verify(tree, old)


def test_partial_native_failure(tree):
    def partial(target, source, backup):
        if backup is not None:
            target.unlink()
            raise OSError("partial replacement")
        replace(target, source, backup)

    with pytest.raises(OSError, match="partial replacement"):
        run(tree, swap=partial)
    verify(tree, old)
    assert run(tree, "status")["phase"] == "rolled_back"


def interrupt(tree):
    def crash(target, source, backup):
        replace(target, source, backup)
        raise SystemExit

    with pytest.raises(SystemExit):
        run(tree, swap=crash)
    doc = run(tree, "status")
    assert doc["phase"] == "applying" and not doc["files"][0]["swapped"]
    assert (tree[0] / A).read_bytes() == new(A)
    return doc


def test_recover(tree):
    interrupt(tree)
    with pytest.raises(ValueError, match="recover"):
        run(tree)

    def fail(*args):
        raise OSError("blocked")

    with pytest.raises(RuntimeError, match="blocked"):
        run(tree, "recover", fail)
    assert run(tree, "status")["phase"] == "rollback_failed"
    assert run(tree, "recover")["phase"] == "rolled_back"
    verify(tree, old)


def test_verifying_interruption(tree, monkeypatch):
    original = u.save

    def stop(journal, doc, phase):
        original(journal, doc, phase)
        if phase == "verifying":
            raise SystemExit

    monkeypatch.setattr(u, "save", stop)
    with pytest.raises(SystemExit):
        run(tree)
    verify(tree, new)
    with pytest.raises(ValueError, match="recover"):
        run(tree)
    assert run(tree, "recover")["phase"] == "rolled_back"
    verify(tree, old)


@pytest.mark.parametrize(
    "field",
    ["backup_path", "staged_path", "name", "token", "link", "swapped", "hash"],
)
def test_reject_unsafe_recovery(tree, field):
    root, _, journal = tree
    doc = interrupt(tree)
    item = doc["files"][0]
    if field == "link":
        link(journal.parent / item["backup_path"], root.parent / "outside")
    else:
        if field == "swapped":
            item[field] = 1
        elif field == "hash":
            item["original_sha256"] = "invalid"
        else:
            obj = doc if field == "token" else item
            obj[field] = "../outside"
        journal.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ValueError):
        run(tree, "recover")
    assert (root / A).read_bytes() == new(A)


def test_corrupt_recovery_copies(tree):
    doc = interrupt(tree)
    item = doc["files"][0]
    backup = tree[2].parent / item["backup_path"]
    backup.write_bytes(b"MZcorrupt")
    (backup.parent / f"{A}.prior").write_bytes(b"MZcorrupt")
    with pytest.raises(RuntimeError, match="recover"):
        run(tree, "recover")
    assert run(tree, "status")["phase"] == "rollback_failed"
    assert (tree[0] / A).read_bytes() == new(A)


def test_active(tree):
    @contextmanager
    def busy(root):
        raise ValueError("active")
        yield

    with pytest.raises(ValueError, match="active"):
        run(tree, mutex=busy)
    assert not tree[2].exists()
    verify(tree, old)
