from pathlib import Path

import pytest

from agent_rocko.native_component_release import NativeComponentReleaser
from agent_rocko.native_component_usage import NativeComponentInUse, claim_native_runtime_use, release_native_runtime_use
from agent_rocko.operation_debug_log import OperationDebugLog
from .test_native_component_release import _installed
from .test_native_component_runtime_use import _use


class InterruptedRelease(BaseException):
    pass


def test_crash_at_directory_creation_blocks_only_its_engine_and_recovers(tmp_path, monkeypatch):
    lock, state, releaser, target, _source = _installed(tmp_path)
    original_mkdir = Path.mkdir

    def crash_after_directory(path, *args, **kwargs):
        result = original_mkdir(path, *args, **kwargs)
        if path.parent == releaser.work_root:
            raise InterruptedRelease("crash just after directory creation")
        return result

    with monkeypatch.context() as patch:
        patch.setattr(Path, "mkdir", crash_after_directory)
        with pytest.raises(InterruptedRelease):
            releaser.release(lock, releaser.plan(lock), confirmed=True, operation_id="interrupted-mkdir")
    assert target.is_dir()
    same, other = _use(releaser.install_root), _use(releaser.install_root, "cli.grok")
    with pytest.raises(NativeComponentInUse):
        claim_native_runtime_use(same, lambda: "2" * 64)
    claim_native_runtime_use(other, lambda: "2" * 64)
    release_native_runtime_use(other)
    fresh = NativeComponentReleaser(state_authority=state, operation_log=OperationDebugLog(tmp_path / "recovery"),
                                    install_root=releaser.install_root)
    assert len(fresh.recover(lock)) == 1
    assert all(row["phase"] == "rolled_back" for row in fresh.journals.list())
    claim_native_runtime_use(same, lambda: "2" * 64)
    release_native_runtime_use(same)


@pytest.mark.parametrize("boundary", ["prepared", "staged"])
def test_recover_legacy_journal_paths_with_and_without_staged_payloads(tmp_path, monkeypatch, boundary):
    lock, state, current, target, qualified_source = _installed(tmp_path)
    # Produce the published legacy path layout, without depending on archived
    # maintenance source files in a normal checkout/test installation.
    class LegacyReleaser(NativeComponentReleaser):
        def _paths(self, lock, release_id, *, legacy=False):
            return super()._paths(lock, release_id, legacy=True)

    old = LegacyReleaser(state_authority=state,
        operation_log=OperationDebugLog(tmp_path / "old-log"), install_root=current.install_root)
    original_save = old._save

    def crash_after_save(journal, phase):
        result = original_save(journal, phase)
        if phase == boundary:
            raise InterruptedRelease("after " + phase)
        return result

    monkeypatch.setattr(old, "_save", crash_after_save)
    with pytest.raises(InterruptedRelease):
        old.release(lock, old.plan(lock), confirmed=True, operation_id="legacy-interruption")
    journal = old.journals.list()[0]
    assert Path(journal["target_backup_path"]).parent.name == journal["release_id"]
    assert len(current.recover(lock)) == 1
    assert target.is_dir() and qualified_source.is_dir()
    assert not current.work_root.exists() or not list(current.work_root.iterdir())


def test_unmarked_legacy_or_malformed_staging_is_still_unknown(tmp_path):
    work = tmp_path / ".component-releases" / "release-unknown"
    work.mkdir(parents=True)
    with pytest.raises(NativeComponentInUse):
        claim_native_runtime_use(_use(tmp_path), lambda: "2" * 64)


def test_recovery_rejects_foreign_owner_paths_before_touching_files(tmp_path, monkeypatch):
    from agent_rocko.native_component_release import NativeComponentReleaseError

    lock, _state, releaser, target, source = _installed(tmp_path)
    original_save = releaser._save

    def interrupt(journal, phase):
        original_save(journal, phase)
        raise InterruptedRelease("prepared")

    monkeypatch.setattr(releaser, "_save", interrupt)
    with pytest.raises(InterruptedRelease):
        releaser.release(lock, releaser.plan(lock), confirmed=True, operation_id="wrong-namespace")
    journal = releaser.journals.list()[0]
    foreign = releaser.work_root / ("cli.grok--" + journal["release_id"])
    foreign.mkdir(parents=True)
    sentinel = foreign / "component"
    sentinel.mkdir()
    (sentinel / "owned").write_bytes(b"other owner's data")
    journal["target_backup_path"] = str(sentinel)
    journal["qualified_source_backup_path"] = str(foreign / "qualified-source")
    releaser.journals.write(journal)
    with pytest.raises(NativeComponentReleaseError, match="canonical"):
        releaser.recover(lock)
    assert target.is_dir() and source.is_dir()
    assert (sentinel / "owned").read_bytes() == b"other owner's data"
