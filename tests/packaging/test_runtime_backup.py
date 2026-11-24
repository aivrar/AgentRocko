"""Real offline backup/staging decisions with isolated, tiny WSL-export fixtures."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "packaging/windows/runtime_backup.ps1"
HOST = Path(__file__).parent / "fixtures/runtime_backup_host.ps1"
POWERSHELL = shutil.which("powershell.exe")
pytestmark = pytest.mark.skipif(os.name != "nt" or not POWERSHELL, reason="Windows backup helper")
HOST_FILES = (
    "AgentRocko.exe", "AgentRockoRuntime.exe", "app.json", "artifact-manifest.json",
    "webview.dll", "linux/rootfs.setup_hash", "linux/rootfs.tar.gz",
    "guardian-state/active.guard", "guardian-state/wsl-distro.guard",
    "config/product/native-host-build-receipt.json",
)


class Backup:
    def __init__(self, root, *, generation=False, distro="linbox-Agent_Rocko", registered_distro=None, **options):
        self.root = root
        self.install = root / "install"
        for name in HOST_FILES:
            path = self.install / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes((name + " fixture").encode())
        # app.json names the plain distro in every copy and release; the installation's own name is the guard.
        (self.install / "app.json").write_text('{"distro":"linbox-Agent_Rocko"}')
        (self.install / "guardian-state/wsl-distro.guard").write_text(
            f"AGENT_ROCKO_GUARDIAN_WSL\t1\ndistro_name\t{distro}\n")
        base = self.install / "guardian-state/wsl-generations/generation-123" if generation else self.install
        base.mkdir(parents=True, exist_ok=True)
        (base / "ext4.vhdx").write_bytes(b"inert disk fixture")
        self.image = root / "export-image.tar"
        with tarfile.open(self.image, "w"):
            pass
        self.options = dict(action="Backup", install_root=str(self.install),
            base_path=("\\\\?\\" + str(base)) if generation else str(base),
            backup_path=str(root / "backup"), restore_path=str(root / "staged"),
            format="tar", running=False, guardian_active=False, export_mode="complete",
            installation_lock_active=False, owner_root=str(self.install),
            vhd_bytes=0, image_fixture=str(self.image), trace_path=str(root / "trace.json"), distro=distro,
            registered_distro=registered_distro, **options)
        self.sequence = 0

    @property
    def backup(self):
        return Path(self.options["backup_path"])

    def run(self, *, ok=True, script=SCRIPT, **changes):
        self.sequence += 1
        options = {**self.options, **changes}
        path = self.root / f"options-{self.sequence}.json"
        path.write_text(json.dumps(options), encoding="utf-8")
        result = subprocess.run(
            [POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-File", str(HOST), "-Script", str(script), "-OptionsPath", str(path)],
            capture_output=True, text=True, timeout=30,
        )
        self.trace = json.loads(Path(options["trace_path"]).read_text())
        assert (result.returncode == 0) == ok, result.stdout + result.stderr
        if not ok:
            return result.stderr
        try:
            return json.loads(result.stdout)
        except ValueError as error:
            raise AssertionError(result.stdout + result.stderr) from error


def _snapshot(root):
    return {str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in root.rglob("*") if path.is_file()
            and path.relative_to(root).as_posix() != "guardian-state/instance.lock"}


def test_runtime_backup_ownership_uses_file_identity_across_case_aliases(tmp_path):
    fixture = Backup(tmp_path)
    alias = str(fixture.install.with_name('INSTALL'))
    before = _snapshot(fixture.install)
    error = fixture.run(ok=False, installation_lock_active=True, install_root=alias)
    assert "exclusive installation ownership" in error
    assert not fixture.trace["exported"] and not fixture.backup.exists()
    assert _snapshot(fixture.install) == before
    # The released/stale lock pathname is not itself proof of a live owner.
    assert fixture.run(install_root=alias)["completed"]


@pytest.mark.parametrize("mode", ["oversized-race", "oversized-kill-failure"])
def test_runtime_backup_preserves_budget_reason_when_stop_races_or_fails(tmp_path, mode):
    fixture = Backup(tmp_path)
    error = fixture.run(ok=False, export_mode=mode)
    assert "remaining backup byte budget" in error
    assert "WSL service cancellation is unconfirmed" in error
    if mode == "oversized-kill-failure":
        assert "Export client termination is unconfirmed" in error
    assert fixture.trace["exported"]
    assert not (fixture.backup / "runtime-backup.json").exists()


@pytest.mark.parametrize("generation", [False, True])
def test_runtime_backup_accepts_owned_layout_and_tar_ignores_sparse_disk_length(tmp_path, generation):
    fixture = Backup(tmp_path, generation=generation)
    before = _snapshot(fixture.install)
    result = fixture.run(vhd_bytes=150 * 1024**3)
    assert result["completed"] and not result["active_runtime_changed"]
    assert fixture.trace["exported"]
    manifest = json.loads((fixture.backup / "runtime-backup.json").read_text())
    assert {row["path"] for row in manifest["files"]} == {*HOST_FILES, "runtime.tar"}
    assert not manifest["external_projects_included"] and not manifest["automatic_activation"]
    fixture.run(action="Verify")
    fixture.run(action="StageRestore")
    assert _snapshot(fixture.install) == before
    for row in manifest["files"]:
        assert hashlib.sha256((tmp_path / "staged" / row["path"]).read_bytes()).hexdigest() == row["sha256"]


@pytest.mark.parametrize("change, message", [
    ({"base_path": "outside"}, "does not belong"),
    ({"running": True}, "Shut down AR"),
    ({"guardian_active": True}, "guardian is still active"),
    ({"format": "vhd", "vhd_bytes": 150 * 1024**3}, "backup budget"),
])
def test_runtime_backup_refuses_wrong_owner_live_runtime_and_oversized_vhd(tmp_path, change, message):
    fixture = Backup(tmp_path)
    if change.get("base_path") == "outside":
        change = {"base_path": str(tmp_path / "unrelated")}
    before = _snapshot(fixture.install)
    error = fixture.run(ok=False, **change)
    assert message in error
    assert not fixture.trace["exported"] and not fixture.backup.exists()
    assert _snapshot(fixture.install) == before


def test_runtime_backup_checks_required_host_files_before_export(tmp_path):
    fixture = Backup(tmp_path)
    (fixture.install / HOST_FILES[-1]).unlink()
    error = fixture.run(ok=False)
    assert "native-host-build-receipt.json" in error
    assert not fixture.trace["exported"]
    assert not (fixture.backup / "runtime-backup.json").exists()


@pytest.mark.parametrize("mode", ["real-success", "real-failure"])
def test_runtime_backup_keeps_exit_status_of_real_redirected_child(tmp_path, mode):
    fixture = Backup(tmp_path)
    success = mode == "real-success"
    result = fixture.run(export_mode=mode, ok=success)
    assert fixture.trace["exported"]
    assert (fixture.backup / "runtime-backup.json").exists() == success
    if success:
        assert result["completed"]
    else:
        assert "WSL export failed" in result


def test_runtime_backup_vhd_uses_registered_generation_image_and_stages_it(tmp_path):
    fixture = Backup(tmp_path, generation=True)
    result = fixture.run(format="vhd")
    assert result["completed"] and fixture.trace["exported"]
    manifest = json.loads((fixture.backup / "runtime-backup.json").read_text())
    assert manifest["image_format"] == "vhd"
    assert "ext4.vhdx" in {row["path"] for row in manifest["files"]}
    fixture.run(action="StageRestore")
    assert (tmp_path / "staged/ext4.vhdx").read_bytes() == fixture.image.read_bytes()


@pytest.mark.parametrize("mode", ["failed", "oversized"])
def test_runtime_backup_never_qualifies_failed_or_over_budget_export(tmp_path, mode):
    fixture = Backup(tmp_path)
    error = fixture.run(ok=False, export_mode=mode)
    assert "export" in error.lower()
    assert fixture.trace["exported"]
    assert fixture.trace["killed"] == (mode == "oversized")
    assert not (fixture.backup / "runtime-backup.json").exists()


@pytest.mark.parametrize("tamper", ["hash", "traversal", "duplicate"])
def test_runtime_restore_refuses_bad_receipts_without_touching_install(tmp_path, tamper):
    fixture = Backup(tmp_path)
    fixture.run()
    manifest_path = fixture.backup / "runtime-backup.json"
    manifest = json.loads(manifest_path.read_text())
    if tamper == "hash":
        (fixture.backup / "runtime.tar").write_bytes(b"tampered")
    elif tamper == "traversal":
        manifest["files"][0]["path"] = "../escape"
    else:
        manifest["files"][0] = manifest["files"][1]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    before = _snapshot(fixture.install)
    fixture.run(action="StageRestore", ok=False)
    assert not (tmp_path / "staged/runtime-backup.json").exists()
    assert _snapshot(fixture.install) == before


def test_staged_runtime_retains_harness_history_routes_and_bound_credentials(tmp_path):
    from tests.foundation.test_harness_cold_restore import HISTORY_CHILD, _child
    from agent_rocko.endpoint_configuration import EndpointConfigurationStore
    from agent_rocko.provider_credentials import ProviderCredentialAuthority, ProviderCredentialIntegrityError
    from tests.foundation.test_endpoint_configuration import route

    fixture = Backup(tmp_path, generation=True)
    original = tmp_path / "original-harness"
    _child(HISTORY_CHILD, original, "seed")
    config = EndpointConfigurationStore(original)
    expected = config.replace([route()], expected_revision=0, command_id="save-endpoint", actor_id="user")
    vault = ProviderCredentialAuthority(original / "credentials")
    dummy_secret = "synthetic-restore-test-key-not-a-real-account"
    vault.save("openrouter", "test", dummy_secret, base_url="https://openrouter.ai/api/v1")
    with tarfile.open(fixture.image, "w") as archive:
        archive.add(original, arcname="var/lib/agent-rocko")
    fixture.run()
    fixture.run(action="StageRestore")
    original.rename(tmp_path / "offline-original-harness")
    restored_root = tmp_path / "restored-image"
    with tarfile.open(tmp_path / "staged/runtime.tar") as archive:
        archive.extractall(restored_root, filter="data")
    restored = restored_root / "var/lib/agent-rocko"
    assert all(_child(HISTORY_CHILD, restored, "restore").values())
    assert EndpointConfigurationStore(restored).snapshot() == expected
    recovered_vault = ProviderCredentialAuthority(restored / "credentials")
    binding = dict(provider="openrouter", base_url="https://openrouter.ai/api/v1")
    assert recovered_vault.get_for_endpoint("openrouter:test", **binding) == dummy_secret
    assert dummy_secret not in json.dumps(recovered_vault.list())
    with pytest.raises(ValueError, match="base URL"):
        recovered_vault.get_for_endpoint("openrouter:test", provider="openrouter", base_url="https://wrong.example/v1")
    recovered_vault.key_path.unlink()
    with pytest.raises(ProviderCredentialIntegrityError):
        recovered_vault.get_for_endpoint("openrouter:test", **binding)


@pytest.mark.parametrize("distro", ["linbox-Agent_Rocko", "linbox-Agent_Rocko_Release", "linbox-Agent_Rocko_Copy_0123456789ab"])
def test_runtime_backup_acts_on_this_installations_own_distro(tmp_path, distro):
    # The fixture refuses any export or running-list answer that is not for `distro`, so passing proves the name used.
    fixture = Backup(tmp_path, distro=distro)
    assert fixture.run()["completed"] and fixture.trace["exported"]
    manifest = json.loads((fixture.backup / "runtime-backup.json").read_text())
    assert manifest["distro"] == distro
    fixture.run(action="Verify")
    fixture.run(action="StageRestore")
    assert "Shut down AR" in Backup(tmp_path / "again", distro=distro).run(ok=False, running=True)


def test_runtime_backup_refuses_when_only_another_installations_distro_is_registered(tmp_path):
    # A copy whose own distro is not registered must not fall back to the plain name another installation owns.
    fixture = Backup(tmp_path, distro="linbox-Agent_Rocko_Copy_0123456789ab", registered_distro="linbox-Agent_Rocko")
    error = fixture.run(ok=False)
    assert "does not belong to this installation" in error
    assert not fixture.trace["exported"] and not fixture.backup.exists()


def test_runtime_backup_refuses_a_foreign_name_in_the_installations_identity_or_manifest(tmp_path):
    fixture = Backup(tmp_path, distro="linbox-Agent_Rocko")
    (fixture.install / "guardian-state/wsl-distro.guard").write_text("AGENT_ROCKO_GUARDIAN_WSL\t1\ndistro_name\tUbuntu\n")
    assert "Invalid per-copy Linux identity" in fixture.run(ok=False)
    assert not fixture.trace["exported"]
    good = Backup(tmp_path / "good")
    good.run()
    manifest_path = good.backup / "runtime-backup.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["distro"] = "Ubuntu"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    assert "Unsupported runtime backup manifest" in good.run(action="Verify", ok=False)
