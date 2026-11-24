"""Real address admission failures remain distinguishable without vendor text."""
import socket

import pytest

from agent_rocko.browser_connection_proxy import BrowserConnectionProxy
from agent_rocko.browser_control import BrowserNavigationPolicy, _BoundedDnsResolver
from .test_browser_connection_proxy import _request


@pytest.mark.parametrize("outcome, expected", [
    ("dns_error", "dns_failed"),
    ("empty", "dns_result_invalid"),
    ("private", "policy_rejected"),
])
def test_real_dns_and_policy_refusals_keep_safe_distinct_reasons(monkeypatch, outcome, expected):
    original = socket.getaddrinfo

    def lookup(host, port, *args, **kwargs):
        # Preserve the test client's loopback connection, but never use real DNS.
        if host == "127.0.0.1":
            return original(host, port, *args, **kwargs)
        if outcome == "dns_error":
            raise socket.gaierror("secret=do-not-retain resolver private detail")
        if outcome == "empty":
            return []
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.2", port))]

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    policy = BrowserNavigationPolicy(resolver=_BoundedDnsResolver())
    proxy = BrowserConnectionProxy(policy.connection_addresses)
    proxy.set_policy("public")
    connects = []

    def unexpected_connect(*args):
        connects.append(args)
        raise AssertionError("a rejected address must never connect")

    proxy._connect = unexpected_connect
    try:
        client, response = _request(proxy, "secret-host.test", 443)
        client.close()
        assert response[:2] == b"\x05\x02"
        row, = proxy.failure_journal()["entries"]
        assert row["phase"] == "address_admission_failed"
        assert row["admission_reason"] == expected
        assert not connects
        assert "secret" not in str(row) and "127.0.0.2" not in str(row)
    finally:
        assert proxy.close()


def test_untyped_vendor_error_cannot_supply_an_admission_reason():
    class VendorError(RuntimeError):
        admission_reason = "dns_failed"

    def resolve(*args):
        raise VendorError("secret=vendor-detail")

    proxy = BrowserConnectionProxy(resolve)
    proxy.set_policy("public")
    try:
        client, response = _request(proxy, "secret-host.test", 443)
        client.close()
        assert response[:2] == b"\x05\x02"
        row, = proxy.failure_journal()["entries"]
        assert row["phase"] == "address_admission_failed"
        assert "admission_reason" not in row
        assert "secret" not in str(row)
    finally:
        assert proxy.close()
