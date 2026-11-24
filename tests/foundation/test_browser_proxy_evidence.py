"""Real SOCKS refusals retain bounded per-session facts without raw errors."""
import hashlib
import threading

import pytest

from agent_rocko import browser_connection_proxy as module
from agent_rocko.browser_connection_proxy import BrowserConnectionProxy
from .test_browser_connection_proxy import _read, _request
from .test_browser_control_extras import _driver_without_browser


def deny(*args):
    raise ValueError('secret=must-not-retain address/token')


@pytest.mark.parametrize('phase', ['address_admission_failed', 'connect_failed'])
def test_real_socks_failure_identifies_boundary_without_copying_error_text(phase):
    proxy = BrowserConnectionProxy(deny if phase == 'address_admission_failed' else lambda *_: ('1.1.1.1',))
    proxy.set_policy('public')
    if phase == 'connect_failed':
        proxy._connect = deny
    try:
        client, response = _request(proxy, 'Example.TEST', 443)
        with client:
            assert response[:2] == b'\x05\x02'
        report = proxy.failure_journal()
        assert len(report['entries']) == 1
        row = report['entries'][0]
        assert row['phase'] == phase and row['policy_generation'] == 1
        assert row['target_sha256'] == hashlib.sha256(b'example.test:443').hexdigest()
        assert 'secret' not in str(report) and 'Example' not in str(report)
        assert row['port'] == 443
    finally:
        assert proxy.close()


def test_journal_remains_bounded_clearable_and_cannot_mutate_owned_records(monkeypatch):
    monkeypatch.setattr(module, 'MAX_FAILURE_RECORDS', 3)
    proxy = BrowserConnectionProxy(deny)
    proxy.set_policy('public')
    try:
        for _ in range(6):
            client, _ = _request(proxy, 'denied.test', 443)
            client.close()
        report = proxy.failure_journal()
        assert [r['connection_id'] for r in report['entries']] == [4, 5, 6]
        assert report['dropped'] == 3
        report['entries'][0]['phase'] = 'forged'
        assert proxy.failure_journal()['entries'][0]['phase'] == 'address_admission_failed'
        driver = _driver_without_browser()
        driver._connection_proxy = proxy
        assert driver.journal(clear=False)['connection_failures']['dropped'] == 3
        assert driver.journal(clear=True)['connection_failures']['dropped'] == 3
        assert proxy.failure_journal() == {'entries': [], 'dropped': 0}
    finally:
        assert proxy.close()


def test_late_old_policy_failure_is_not_attributed_to_new_policy_or_other_session():
    entered, release = threading.Event(), threading.Event()

    def delayed(*_):
        entered.set()
        assert release.wait(3)
        from agent_rocko.browser_control import BrowserNavigationRejected
        raise BrowserNavigationRejected('old resolution failed')

    proxy, other = BrowserConnectionProxy(delayed), BrowserConnectionProxy(deny)
    proxy.set_policy('private_exact')
    # Request in a separate thread: the SOCKS response waits on our resolver.
    def request():
        client, _ = _request(proxy, 'old.test', 443)
        client.close()

    worker = threading.Thread(target=request)
    worker.start()
    try:
        assert entered.wait(3)
        proxy.set_policy('public')
        release.set()
        worker.join(3)
        assert not worker.is_alive()
        assert proxy.close()
        row, = proxy.failure_journal()['entries']
        assert row['policy_generation'] == 1 and row['policy'] == 'private_exact'
        assert row['phase'] in {'policy_changed', 'proxy_stopped'}
        assert 'admission_reason' not in row
        assert other.failure_journal() == {'entries': [], 'dropped': 0}
    finally:
        release.set()
        worker.join(3)
        assert proxy.close() and other.close()


def test_malformed_handshake_records_no_unparsed_target():
    import socket
    proxy = BrowserConnectionProxy(deny)
    try:
        with socket.create_connection(('127.0.0.1', proxy.port), timeout=3) as client:
            client.sendall(b'\x04\x00')
            assert _read(client, 10)[:2] == b'\x05\x02'
        row, = proxy.failure_journal()['entries']
        assert row['phase'] == 'handshake_failed'
        assert row['target_sha256'] is None and row['port'] is None
    finally:
        assert proxy.close()
