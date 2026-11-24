"""An installed flag requires exact package files and an unchanged review."""

import base64
import csv
import hashlib
import io
import os
import sys
import zipfile
from types import SimpleNamespace

import pytest

from agent_rocko import preinstalled_vllm as subject
from agent_rocko.optional_components import OptionalComponentStateAuthority


def wheel_fixture(tmp_path, *, name="vllm/__init__.py", content=b"# installed\n"):
    root = tmp_path / "packages"
    root.mkdir()
    if ".." not in name and not name.startswith("/"):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    record = "vllm-1.dist-info/RECORD"
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow((name, "sha256=" + base64.urlsafe_b64encode(
        hashlib.sha256(content).digest()).decode().rstrip("="), len(content)))
    writer.writerow((record, "", ""))
    wheel = tmp_path / "vllm.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr(name, content)
        archive.writestr(record, output.getvalue())
    return wheel, root


def test_wheel_requires_exact_installed_content(tmp_path):
    wheel, root = wheel_fixture(tmp_path)
    assert subject.verify_installed_wheel(wheel, root)["files"] == 1
    (root / "vllm/__init__.py").write_bytes(b"# corrupted\n")
    with pytest.raises(subject.PreinstalledVllmError, match="differs"):
        subject.verify_installed_wheel(wheel, root)


def test_missing_payload_refuses_registration(tmp_path):
    wheel, root = wheel_fixture(tmp_path)
    (root / "vllm/__init__.py").unlink()
    with pytest.raises(FileNotFoundError):
        subject.verify_installed_wheel(wheel, root)


@pytest.mark.parametrize("name", ["../outside.py", "/absolute.py", "package.data/file.py"])
def test_wheel_paths_cannot_escape_or_change_install_scheme(tmp_path, name):
    wheel, root = wheel_fixture(tmp_path, name=name)
    with pytest.raises(subject.PreinstalledVllmError, match="path"):
        subject.verify_installed_wheel(wheel, root)


def test_linked_package_refused(tmp_path):
    wheel, root = wheel_fixture(tmp_path)
    path = root / "vllm/__init__.py"
    outside = tmp_path / "outside.py"
    outside.write_bytes(path.read_bytes())
    path.unlink()
    try:
        path.symlink_to(outside)
    except OSError:
        pytest.skip("symlink creation unavailable")
    with pytest.raises(subject.PreinstalledVllmError, match="links"):
        subject.verify_installed_wheel(wheel, root)


@pytest.fixture
def installation(tmp_path, monkeypatch):
    wheel, root = wheel_fixture(tmp_path)
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "vllm").write_text(f"#!{sys.executable}\nimport sys\n"
        "from vllm.entrypoints.cli.main import main\n"
        "if __name__ == '__main__':\n    sys.exit(main())\n", encoding="utf-8")
    authority = OptionalComponentStateAuthority(tmp_path / "state")
    group_updates = {group["id"]: {"installed_version": group["target"]["version"],
                                  "installed_ref": group["target"]["ref"],
                                  "shared_dependency_groups": []}
                     for group in authority.catalog["shared_dependency_groups"]
                     if group["id"] in subject.GROUPS}
    authority.apply_install_transaction(expected_revision=0, operation_id="fixture-groups",
                                       component_updates={}, dependency_group_updates=group_updates)
    target = next(row["target"] for row in authority.catalog["components"]
                  if row["id"] == subject.COMPONENT)
    distribution = SimpleNamespace(version=target["version"], locate_file=lambda _: root,
                                   entry_points=[SimpleNamespace(group="console_scripts", name="vllm",
                                                                 value="vllm.entrypoints.cli.main:main")])
    monkeypatch.setattr(subject.metadata, "distribution", lambda _: distribution)
    monkeypatch.setattr(subject.sysconfig, "get_path", lambda name: str(root if name == "purelib" else scripts))
    monkeypatch.setattr(subject, "os", SimpleNamespace(name="posix", fstat=os.fstat, stat_result=os.stat_result,
                                                       X_OK=os.X_OK, access=lambda *_: True))
    graph = SimpleNamespace(observe=lambda _: {"environment_ready": True, "plan_digest": "exact-graph"},
                            plan=lambda _: {}, verified_wheel_paths=lambda _: {"vllm": wheel})
    monkeypatch.setattr(subject, "SharedPythonGraph", lambda: graph)
    return authority, root, distribution, graph


def test_registration_is_reviewed_and_preserves_other_component_state(installation):
    authority, _, _, _ = installation
    before = authority.load()
    review = subject.review_preinstalled_vllm(authority)
    assert authority.load() == before
    result = subject.register_preinstalled_vllm(authority, review["review_sha256"])
    after = authority.load()
    assert result["component"]["status"] == "installed"
    assert result["revision"] == before["revision"] + 1
    assert after["shared_dependency_groups"] == before["shared_dependency_groups"]
    assert {k: v for k, v in after["components"].items() if k != subject.COMPONENT} == before["components"]


def test_changed_revision_refuses_stale_confirmation(installation):
    authority, _, _, _ = installation
    review = subject.review_preinstalled_vllm(authority)
    before = authority.load()
    group_id = subject.GROUPS[0]
    entry = before["shared_dependency_groups"][group_id]
    authority.apply_install_transaction(expected_revision=before["revision"], operation_id="concurrent-change",
        component_updates={}, dependency_group_updates={group_id: {key: entry[key] for key in
            ("installed_version", "installed_ref", "shared_dependency_groups")}})
    with pytest.raises(subject.PreinstalledVllmError, match="review changed"):
        subject.register_preinstalled_vllm(authority, review["review_sha256"])
    assert subject.COMPONENT not in authority.load()["components"]


def test_changed_payload_refuses_confirmation(installation):
    authority, root, _, _ = installation
    review = subject.review_preinstalled_vllm(authority)
    before = authority.load()
    (root / "vllm/__init__.py").write_bytes(b"# tampered\n")
    with pytest.raises(subject.PreinstalledVllmError, match="differs"):
        subject.register_preinstalled_vllm(authority, review["review_sha256"])
    assert authority.load() == before


@pytest.mark.parametrize("failure", ["wrong_version", "missing_group", "unready_graph"])
def test_incomplete_installation_never_changes_state(installation, failure, monkeypatch):
    authority, _, distribution, graph = installation
    before = authority.load()
    if failure == "wrong_version":
        distribution.version = "unqualified"
    elif failure == "unready_graph":
        graph.observe = lambda _: {"environment_ready": False}
    else:
        observe = authority.observe
        def missing():
            state = observe()
            state["shared_dependency_groups"].pop(subject.GROUPS[0])
            return state
        monkeypatch.setattr(authority, "observe", missing)
    with pytest.raises(subject.PreinstalledVllmError):
        subject.review_preinstalled_vllm(authority)
    assert authority.load() == before
