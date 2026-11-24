"""Completed pack input caches must not crowd out the desktop or live workers."""
import hashlib
import os
from pathlib import Path

import pytest

from agent_rocko import component_packs as packs
from .test_component_packs import _runtime


@pytest.mark.parametrize("hint_fails", [False, True])
def test_install_retires_finished_input_and_projection_cache(tmp_path, monkeypatch, hint_fails):
    manager, authority, artifacts, lock, payload, _ = _runtime(tmp_path)
    advised = []

    def advise(fd, offset, length, advice):
        advised.append((os.fstat(fd).st_size, offset, length, advice))
        if hint_fails:
            raise OSError("filesystem does not support this hint")

    monkeypatch.setattr(packs, "MIN_PACK_CACHE_RELEASE_BYTES", 1, raising=False)
    monkeypatch.setattr(os, "posix_fadvise", advise, raising=False)
    monkeypatch.setattr(os, "POSIX_FADV_DONTNEED", 4, raising=False)
    review = manager.review(["cli.codex"], confirm_expensive=True)
    manager.install(review, accepted_license_sha256=review["required_license_acceptances"],
                    confirmed=True, operation_id="cache-reclaim")
    # Two lock entries, each with a finished download input and CAS input.
    # Final projections are released only after transaction verification and cleanup.
    assert len(advised) == 6
    assert all(row[1:] == (0, 0, 4) for row in advised)
    target = tmp_path / "installed/components/cli.codex/bin/codex"
    assert target.read_bytes() == payload
    assert (tmp_path / "payload.bin").read_bytes() == payload
    assert artifacts.verify("sha256:" + hashlib.sha256(payload).hexdigest()).size_bytes == len(payload)


@pytest.mark.parametrize("failure_point", ["_project_file", "_ensure_reference"])
def test_failed_prepare_releases_inputs_without_masking_failure(tmp_path, monkeypatch, failure_point):
    manager, *_ = _runtime(tmp_path)
    driver = manager._driver("cli.codex")
    seen = []
    monkeypatch.setattr(packs, "_release_pack_read_cache", lambda path: seen.append(Path(path)), raising=False)
    def fail(*args, **kwargs):
        raise packs.ComponentDriverError("projection failure")
    receipt = driver.initialize(transaction_id="tx-" + "a" * 32, step={
        "id": "cli.codex", "category": "component", "target": {
            "version": manager.locks["cli.codex"]["version"],
            "ref": manager.locks["cli.codex"]["ref"],
        },
    })
    monkeypatch.setattr(driver, failure_point, fail)
    with pytest.raises(packs.ComponentDriverError, match="projection failure"):
        driver.prepare(receipt)
    assert len(seen) == 2
    assert seen[0] == tmp_path / "payload.bin"
    assert all(path.is_file() for path in seen)


def test_cache_hint_skips_small_files_and_unsupported_platforms(tmp_path, monkeypatch):
    file = tmp_path / "small"
    file.write_bytes(b"keep")
    def unexpected(*args):
        pytest.fail("small file must stay cached")
    monkeypatch.setattr(os, "posix_fadvise", unexpected, raising=False)
    monkeypatch.setattr(os, "POSIX_FADV_DONTNEED", 4, raising=False)
    packs._release_pack_read_cache(file)
    monkeypatch.delattr(os, "posix_fadvise")
    monkeypatch.setattr(packs, "MIN_PACK_CACHE_RELEASE_BYTES", 1)
    packs._release_pack_read_cache(file)
    assert file.read_bytes() == b"keep"

def test_final_projection_cache_is_released_after_verification(tmp_path, monkeypatch):
    manager, _, _, _, payload, _ = _runtime(tmp_path)
    events = []
    original = packs.SharedBlobPackInstallDriver.verify_committed
    def verified(self, receipt):
        original(self, receipt)
        events.append("verified")
    def release(path):
        path = Path(path)
        if path.is_relative_to(tmp_path / "installed/components"):
            assert "verified" in events
            events.append(path)
    monkeypatch.setattr(packs.SharedBlobPackInstallDriver, "verify_committed", verified)
    monkeypatch.setattr(packs, "_release_pack_read_cache", release)
    review = manager.review(["cli.codex"], confirm_expensive=True)
    manager.install(review, accepted_license_sha256=review["required_license_acceptances"],
                             confirmed=True, operation_id="final-cache-reclaim")
    verifications = [index for index, event in enumerate(events) if event == "verified"]
    releases = [index for index, event in enumerate(events) if isinstance(event, Path)]
    assert len(verifications) == 2
    assert releases and max(verifications) < min(releases)
    targets = [event for event in events if isinstance(event, Path)]
    assert set(targets) == {tmp_path / "installed/components/cli.codex/bin/codex",
                           tmp_path / "installed/components/cli.codex/sbom/cyclonedx.json"}
    assert (tmp_path / "installed/components/cli.codex/bin/codex").read_bytes() == payload


def test_finished_download_is_retired_before_next_large_copy(tmp_path, monkeypatch):
    manager, _, artifacts, _, payload, _ = _runtime(tmp_path)
    retired = set()
    real_copy = packs.SharedBlobPackInstallDriver._ensure_shared_projection
    def release(path):
        retired.add(Path(path))
    def copy(self, blob, entry):
        source = self.artifact_provider.resolve(entry)
        assert source in retired, "finished download still competes with the next copy for RAM"
        assert blob not in retired, "the active copy source was prematurely retired"
        assert source.is_file() and blob.is_file()
        return real_copy(self, blob, entry)
    monkeypatch.setattr(packs, "_release_pack_read_cache", release)
    monkeypatch.setattr(packs.SharedBlobPackInstallDriver, "_ensure_shared_projection", copy)
    review = manager.review(["cli.codex"], confirm_expensive=True)
    manager.install(review, accepted_license_sha256=review["required_license_acceptances"],
                    confirmed=True, operation_id="early-input-cache")
    assert (tmp_path / "installed/components/cli.codex/bin/codex").read_bytes() == payload
    assert artifacts.verify("sha256:" + hashlib.sha256(payload).hexdigest()).size_bytes == len(payload)


def test_failed_import_retires_only_finished_input_and_never_starts_copy(tmp_path, monkeypatch):
    manager, *_ = _runtime(tmp_path)
    driver = manager._driver("cli.codex")
    seen = []
    monkeypatch.setattr(packs, "_release_pack_read_cache", lambda path: seen.append(Path(path)))
    def fail(*args, **kwargs):
        raise packs.ComponentDriverError("import failed")
    monkeypatch.setattr(driver, "_artifact_for", fail)
    monkeypatch.setattr(driver, "_ensure_shared_projection", lambda *args: pytest.fail("copy started after failed import"))
    receipt = driver.initialize(transaction_id="tx-" + "b" * 32, step={
        "id": "cli.codex", "category": "component", "target": {
            "version": manager.locks["cli.codex"]["version"],
            "ref": manager.locks["cli.codex"]["ref"],
        },
    })
    with pytest.raises(packs.ComponentDriverError, match="import failed"):
        driver.prepare(receipt)
    assert seen == [tmp_path / "payload.bin"]
    assert seen[0].is_file()
