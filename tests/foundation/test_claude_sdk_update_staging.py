"""Cross-platform updater sequencing with real records and modeled flock leases.

The existing Linux-only runtime tests cover kernel leases. These fixtures cover
staging and failure paths without invoking pip, WSL, providers, or any process.
"""
from contextlib import ExitStack, contextmanager
import hashlib
import json

import pytest

from agent_rocko import claude_sdk_upgrade_worker as worker
from agent_rocko.claude_sdk_runtime import ClaudeSdkRuntimeStore


def installed(tree, version):
    python = tree / 'bin/python'
    cli = tree / 'lib/python3.14/site-packages/claude_agent_sdk/_bundled/claude'
    for path in (python, cli):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'fixture-executable')
    return {'directory': tree.name, 'sdk_version': version, 'cli_version': '2.1.283',
            'cli_path': cli.relative_to(tree).as_posix(), 'cli_bytes': cli.stat().st_size,
            'cli_sha256': hashlib.sha256(cli.read_bytes()).hexdigest()}


class LeaseStore(ClaudeSdkRuntimeStore):
    readers = 0
    writer = False
    updater = False

    @contextmanager
    def lock(self, component='cli.claude', *, writer=False, update=False):
        if update:
            assert writer
            if self.updater:
                raise BlockingIOError('updater busy')
            self.updater = True
        elif writer:
            if self.readers or self.writer:
                raise BlockingIOError('execution busy')
            self.writer = True
        else:
            if self.writer:
                raise BlockingIOError('execution writer busy')
            self.readers += 1
        try:
            yield
        finally:
            if update:
                self.updater = False
            elif writer:
                self.writer = False
            else:
                self.readers -= 1

    def clean(self, keep):
        assert self.updater and self.writer
        super().clean(keep)

    def activate(self, entry):
        # Publishing needs only the update lock; a running call keeps its own release folder (Source51).
        assert self.updater
        super().activate(entry)


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    store = LeaseStore(tmp_path)
    tree = store.directory() / ('release-' + 'a' * 32)
    with store.lock(update=True, writer=True), store.lock(writer=True):
        store.activate(installed(tree, '0.2.160'))
    monkeypatch.setattr(worker, 'latest_version', lambda: '0.2.161')
    monkeypatch.setattr(worker, 'install', installed)
    return store


def status(store):
    return json.loads((store.root / 'status.json').read_text())


def releases(store):
    return {path.name for path in store.root.glob('release-*')}


def test_active_runtime_remains_usable_through_staging_and_validation(runtime, monkeypatch):
    before = runtime.record()

    def install(tree, version):
        assert runtime.updater
        with runtime.execution() as paths:
            assert runtime.record() == before
            assert all(path.is_file() for path in paths)
            candidate = installed(tree, version)
        return candidate

    monkeypatch.setattr(worker, 'install', install)
    worker.update(runtime)
    after = runtime.record()
    assert after['current']['sdk_version'] == '0.2.161'
    assert after['previous'] == before['current']
    assert releases(runtime) == {after[key]['directory'] for key in ('current', 'previous')}
    assert status(runtime)['phase'] == 'updated'
    assert status(runtime)['notice'] == "Claude's software is installed (version 0.2.161)."


@pytest.mark.parametrize('reader_start', ['before_update', 'during_install'])
def test_a_live_call_does_not_hold_back_activation_and_keeps_its_release(runtime, monkeypatch, reader_start):
    before = runtime.record()
    held = []
    with ExitStack() as calls:
        if reader_start == 'before_update':
            held.append(calls.enter_context(runtime.execution()))

        def install(tree, version):
            if reader_start == 'during_install':
                held.append(calls.enter_context(runtime.execution()))
            return installed(tree, version)

        monkeypatch.setattr(worker, 'install', install)
        worker.update(runtime)
        after = runtime.record()
        assert after['current']['sdk_version'] == '0.2.161' and after['previous'] == before['current']
        assert status(runtime)['phase'] == 'updated'
        paths, = held
        assert all(path.is_file() for path in paths)  # The running call's own release is untouched.
        assert before['current']['directory'] in releases(runtime)


def test_install_failure_removes_partial_stage_without_interrupting_reader(runtime, monkeypatch):
    before = runtime.record()

    def failed(tree, version):
        (tree / 'partial').write_bytes(b'partial')
        raise RuntimeError('fixture failure')

    monkeypatch.setattr(worker, 'install', failed)
    with runtime.execution() as paths:
        with pytest.raises(RuntimeError, match='fixture failure'):
            worker.update(runtime)
        assert all(path.is_file() for path in paths)
    assert runtime.record() == before
    assert releases(runtime) == {before['current']['directory']}
    assert status(runtime)['phase'] == 'failed'
    assert status(runtime)['notice'] == "The software update for Claude could not be finished."


def test_update_serialization_still_refuses_a_second_installer(runtime, monkeypatch):
    installs = []

    def install(tree, version):
        installs.append(tree.name)
        worker.update(runtime)
        assert status(runtime)['phase'] == 'deferred'
        return installed(tree, version)

    monkeypatch.setattr(worker, 'install', install)
    worker.update(runtime)
    assert len(installs) == 1
    assert status(runtime)['phase'] == 'updated'


@pytest.mark.parametrize('error_type', [OSError, BlockingIOError])
def test_post_publication_error_preserves_durably_referenced_stage(runtime, monkeypatch, error_type):
    previous = runtime.record()['current']
    activate = runtime.activate

    def interrupted(entry):
        activate(entry)
        raise error_type('fixture fsync failure after replace')

    monkeypatch.setattr(runtime, 'activate', interrupted)
    worker.update(runtime)
    assert status(runtime)['notice'] == (
        "Claude's software is installed (version 0.2.161). The last update step did not finish."
    )
    assert 'A final update step failed' in status(runtime)['detail']
    saved = runtime.record()
    assert saved['current']['sdk_version'] == '0.2.161'
    assert saved['previous'] == previous
    assert releases(runtime) == {saved[key]['directory'] for key in ('current', 'previous')}
    with runtime.execution() as paths:
        assert all(path.is_file() for path in paths)
    assert status(runtime)['phase'] == 'updated'


def test_post_install_cleanup_waits_for_the_next_update(runtime, monkeypatch):
    clean = runtime.clean
    def fail_after_install(keep):
        if runtime.record()['current']['sdk_version'] == '0.2.161':
            raise OSError("cleanup fault")
        clean(keep)

    monkeypatch.setattr(runtime, 'clean', fail_after_install)
    worker.update(runtime)
    saved = status(runtime)
    assert saved['phase'] == 'updated'
    assert "Release cleanup did not finish." in saved['detail']
    assert saved['notice'] == (
        "Claude's software is installed (version 0.2.161) and works. "
        "Cleaning up the older copy did not finish; AR will try again at the next update."
    )


def test_current_release_is_checked_without_reinstall_or_execution_writer(runtime, monkeypatch):
    worker.update(runtime)
    before = runtime.record()
    checks = []
    monkeypatch.setattr(worker, 'latest_version', lambda: checks.append(1) or '0.2.161')
    monkeypatch.setattr(worker, 'install', lambda *args: pytest.fail('current version reinstalled'))
    with runtime.execution():
        worker.update(runtime)
    assert checks == [1]
    assert runtime.record() == before
    assert status(runtime)['phase'] == 'current'


def test_successful_commit_retires_old_release_and_orphan_under_writer(runtime, monkeypatch):
    worker.update(runtime)
    before = runtime.record()
    orphan = runtime.directory() / ('release-' + 'c' * 32)
    installed(orphan, '0.2.159')
    monkeypatch.setattr(worker, 'latest_version', lambda: '0.2.162')
    worker.update(runtime)
    saved = runtime.record()
    assert saved['previous'] == before['current']
    assert releases(runtime) == {saved[key]['directory'] for key in ('current', 'previous')}


def test_discard_never_removes_current_or_previous(runtime):
    worker.update(runtime)
    before = runtime.record()
    with runtime.lock(update=True, writer=True), runtime.execution():
        for key in ('current', 'previous'):
            runtime.discard_unpublished(runtime.root / before[key]['directory'])
    assert runtime.record() == before
    assert releases(runtime) == {before[key]['directory'] for key in ('current', 'previous')}


@pytest.mark.parametrize('target', ['outside', 'dotdot', 'invalid_name', 'regular_file', 'symlink'])
def test_discard_refuses_unsafe_paths(runtime, tmp_path, target):
    outside = tmp_path / 'outside' / ('release-' + 'd' * 32)
    outside.mkdir(parents=True)
    sentinel = outside / 'sentinel'
    sentinel.write_bytes(b'retained')
    path = runtime.root / ('release-' + 'e' * 32)
    if target == 'outside':
        path = outside
    elif target == 'dotdot':
        path = runtime.root / '..' / path.name
    elif target == 'invalid_name':
        path = runtime.root / 'not-a-release'
        path.mkdir()
    elif target == 'regular_file':
        path.write_bytes(b'retained')
    else:
        try:
            path.symlink_to(outside, target_is_directory=True)
        except OSError:
            pytest.skip('directory symlink creation unavailable')
    with runtime.lock(update=True, writer=True), pytest.raises(ValueError, match='unsafe SDK'):
        runtime.discard_unpublished(path)
    assert sentinel.read_bytes() == b'retained'


def test_explicit_retry_sweeps_orphans_before_network_even_above_old_bound(runtime, monkeypatch):
    before = runtime.record()
    for idx in range(38):
        (runtime.root / ("release-" + f"{idx:032x}")).mkdir()
    def unavailable():
        assert releases(runtime) == {before["current"]["directory"]}
        raise RuntimeError("offline fixture")
    monkeypatch.setattr(worker, "latest_version", unavailable)
    with pytest.raises(RuntimeError, match="offline fixture"):
        worker.update(runtime)
    assert runtime.record() == before


def test_crashed_candidate_swept_with_active_reader(runtime, monkeypatch):
    name = "release-" + "4"*32
    (runtime.root / name).mkdir()
    worker.write_document(runtime.root / "pending.json", {"directory": name})
    with runtime.execution():
        worker.update(runtime)
        assert not (runtime.root / name).exists()
    assert not (runtime.root / "pending.json").exists()
