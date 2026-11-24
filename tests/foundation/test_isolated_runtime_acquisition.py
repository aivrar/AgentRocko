from __future__ import annotations

import json

import pytest

from agent_rocko.component_pack_acquisition import ComponentPackAcquisitionError, HttpsComponentPackDownloader
from .test_component_pack_acquisition import _runtime, _ScriptedHttpsResponse


@pytest.mark.parametrize("source_host,cdn,accepted", [
    ("github.com", "release-assets.githubusercontent.com", True),
    ("github.com", "release-assets.githubusercontent.com.attacker.test", False),
    ("packages.example.test", "release-assets.githubusercontent.com", False),
])
def test_runtime_release_cdn_is_allowed_only_for_reviewed_github_input(tmp_path, source_host, cdn, accepted):
    manager, acquirer, broker, log, _, _, payload, _ = _runtime(
        tmp_path, source_host=source_host, bundled_sbom=True)
    hosts_seen = []
    connections = []
    class Connection:
        def __init__(self, host):
            self.host, self.closed = host, False
            connections.append(self)
        def set_io_timeout(self, value):
            assert 0 < value <= 5
        def request(self, method, resource, body=None, headers=None):
            assert "Authorization" not in headers
        def getresponse(self):
            response = _ScriptedHttpsResponse(payload, lambda _count: None)
            if self.host == source_host:
                response.status = 302
                response.getheader = lambda name, default=None: (
                    f"https://{cdn}/release?signature=private-transient" if name == "Location" else default)
            return response
        def close(self):
            self.closed = True
    def factory(hosts):
        hosts_seen.extend(hosts)
        return HttpsComponentPackDownloader(allowed_redirect_hosts=hosts,
            connection_factory=lambda host, **kwargs: Connection(host))
    acquirer.downloader_factory = factory
    review = manager.review(["cli.codex"], confirm_expensive=True)
    def acquire():
        return manager.acquire(review, accepted_license_sha256=review["required_license_acceptances"],
            confirmed=True, operation_id="runtime-cdn", timeout_seconds=30)
    if accepted:
        assert acquire()["downloaded_blob_count"] == 1
    else:
        with pytest.raises(ComponentPackAcquisitionError, match="redirect"):
            acquire()
        assert len(connections) == 1
    assert ("release-assets.githubusercontent.com" in hosts_seen) == (source_host == "github.com")
    assert all(connection.closed for connection in connections)
    assert broker.snapshot()["active_count"] == 0
    assert "private-transient" not in json.dumps(log.tail(limit=100))
