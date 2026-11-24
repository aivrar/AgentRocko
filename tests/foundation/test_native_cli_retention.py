"""Real filesystem/lock tests; no live CLI or user data."""
import os
from pathlib import Path
import time
import uuid
import tempfile
import unittest

from agent_rocko.native_cli_retention import (
    grok_profile_use, maintain_grok_profiles, LOG_LIMIT_BYTES, LOG_TAIL_BYTES, SESSION_AGE_NS,
)

def setup(tmp_path):
    home = tmp_path / 'harness/native-cli/worker/home/.grok'
    home.mkdir(parents=True)
    (home / 'logs').mkdir()
    (home / 'sessions' / '%2Fowned-workspace').mkdir(parents=True)
    (home / 'auth.json').write_text('must survive')
    return home


def session(home, *, old=True, name=None):
    root = home / 'sessions/%2Fowned-workspace' / (name or str(uuid.uuid4()))
    root.mkdir()
    path = root / 'events.jsonl'
    path.write_bytes(b'duplicate transcript\n')
    if old:
        at = time.time_ns() - 2 * SESSION_AGE_NS
        os.utime(path, ns=(at, at))
        os.utime(root, ns=(at, at))
    return root


def idle_cleanup_preserves_auth_recent_sessions_and_progresses_in_small_batches(tmp_path):
    home = setup(tmp_path)
    old = [session(home) for _ in range(3)]
    recent = session(home, old=False)
    first = maintain_grok_profiles(tmp_path, force=True, batch_size=1)
    assert first['examined_sessions'] == 1
    for _ in range(6):
        maintain_grok_profiles(tmp_path, force=True, batch_size=1)
    assert all(not root.exists() for root in old)
    assert recent.exists() and (home / 'auth.json').read_text() == 'must survive'
    assert maintain_grok_profiles(tmp_path)['status'] == 'throttled'


def active_profile_is_never_trimmed(tmp_path):
    home = setup(tmp_path)
    root = session(home)
    with grok_profile_use(str(home)):
        report = maintain_grok_profiles(tmp_path, force=True)
    assert report['busy_profiles'] == 1 and root.exists()
    report = maintain_grok_profiles(tmp_path, force=True)
    assert report['removed_sessions'] == 1


def cleanup_keeps_recent_log_tail_without_reading_the_whole_log(tmp_path):
    home = setup(tmp_path)
    log = home / 'logs/agent-rocko.jsonl'
    with log.open('wb') as stream:
        stream.truncate(LOG_LIMIT_BYTES + 1)
        stream.seek(0, 2)
        stream.write(b'\n{"recent":true}\n')
    report = maintain_grok_profiles(tmp_path, force=True)
    assert report['reclaimed_bytes'] > 0
    assert log.stat().st_size <= LOG_TAIL_BYTES
    assert log.read_bytes().endswith(b'{"recent":true}\n')


def linked_or_nested_session_cannot_delete_outside_files(tmp_path):
    home = setup(tmp_path)
    external = tmp_path / 'external'
    external.write_text('must survive')
    linked = session(home)
    (linked / 'escape').symlink_to(external)
    nested = session(home)
    (nested / 'attachments').mkdir()
    hardlinked = session(home)
    os.link(external, hardlinked / 'linked')
    for path in (linked, nested, hardlinked):
        at = time.time_ns() - 2 * SESSION_AGE_NS
        os.utime(path, ns=(at, at))
    maintain_grok_profiles(tmp_path, force=True)
    assert external.read_text() == 'must survive'
    assert all(path.exists() for path in (linked, nested, hardlinked))


def profile_symlink_is_rejected_before_deleting_anything(tmp_path):
    home = setup(tmp_path)
    target = tmp_path / 'outside'
    home.rename(target)
    home.symlink_to(target, target_is_directory=True)
    with unittest.TestCase().assertRaisesRegex(ValueError, 'real directories'):
        maintain_grok_profiles(tmp_path, force=True)
    assert (target / 'auth.json').exists()


@unittest.skipUnless(os.name == 'posix', 'Linux managed CLI profiles')
class NativeCliRetentionTests(unittest.TestCase):
    """Stdlib runner also works in the installed distro without pytest."""

    def setUp(self):
        parent = os.environ.get('AR_TEST_ROOT')
        if parent:
            Path(parent).mkdir(parents=True, exist_ok=True)
        self.work = tempfile.TemporaryDirectory(prefix='cli-retention-', dir=parent)
        self.addCleanup(self.work.cleanup)
        self.path = Path(self.work.name)

    def test_idle_cleanup(self):
        idle_cleanup_preserves_auth_recent_sessions_and_progresses_in_small_batches(self.path)

    def test_active_profile(self):
        active_profile_is_never_trimmed(self.path)

    def test_inventory_does_not_hold_the_inference_lock(self):
        from unittest.mock import patch
        from agent_rocko import native_cli_retention as retention
        home = setup(self.path)
        session(home)
        original = retention._children
        observed = []
        def inventory(path):
            if path in {home/'sessions', home/'sessions/%2Fowned-workspace'}:
                with grok_profile_use(str(home)):
                    observed.append(path)
            yield from original(path)
        with patch.object(retention, '_children', inventory):
            report = maintain_grok_profiles(self.path, force=True)
        assert observed and report['removed_sessions'] == 1

    def test_noise_is_a_page_boundary_not_a_permanent_inventory_failure(self):
        from unittest.mock import patch
        from agent_rocko import native_cli_retention as retention
        home = setup(self.path)
        old = session(home)
        original = retention._children
        def inventory(path):
            if path == old.parent:
                for index in range(513):
                    yield path / ('not-a-session-' + str(index))
            yield from original(path)
        with patch.object(retention, '_children', inventory):
            first = maintain_grok_profiles(self.path, force=True)
            assert first['scanned_entries'] <= 256 and old.exists()
            for _ in range(3):
                maintain_grok_profiles(self.path, force=True)
        assert not old.exists()

    def test_log_tail(self):
        cleanup_keeps_recent_log_tail_without_reading_the_whole_log(self.path)

    def test_links(self):
        linked_or_nested_session_cannot_delete_outside_files(self.path)

    def test_profile_link(self):
        profile_symlink_is_rejected_before_deleting_anything(self.path)

    def test_redundant_prompt_history_is_bounded_too(self):
        home = setup(self.path)
        session(home)
        history = home / 'sessions/%2Fowned-workspace/prompt_history.jsonl'
        with history.open('wb') as stream:
            stream.truncate(LOG_LIMIT_BYTES + 1)
            stream.seek(0, 2)
            stream.write(b'\n{"recent":"prompt"}\n')
        maintain_grok_profiles(self.path, force=True)
        assert history.stat().st_size <= LOG_TAIL_BYTES
        assert history.read_bytes().endswith(b'{"recent":"prompt"}\n')
