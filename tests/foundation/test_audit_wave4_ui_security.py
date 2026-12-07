"""Wave 4 M-P1-01: artifact content responses never run as the same-origin UI."""

from __future__ import annotations

import json
import threading
from http.client import HTTPConnection

import pytest

from agent_rocko.application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceDefinition,
    ApplicationServiceRegistry,
    ApplicationServiceRoute,
)
from agent_rocko.contract_spine import SESSION_IDENTITY_SCHEMA_VERSION, SessionIdentity
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.repository_vertical_slice import RepositoryVerticalSliceOperation
from agent_rocko.served_ui import (
    _artifact_content_disposition,
    _artifact_media_class,
    make_server,
)


class _Running:
    def __init__(self, server):
        self.server = server
        self.thread = threading.Thread(target=server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def get(self, path, headers):
        connection = HTTPConnection(*self.server.server_address[:2], timeout=2)
        connection.request("GET", path, None, headers)
        response = connection.getresponse()
        result = (
            response.status,
            response.read(),
            {name.casefold(): value for name, value in response.getheaders()},
        )
        connection.close()
        return result


def _driver(tmp_path):
    session = SessionIdentity(
        SESSION_IDENTITY_SCHEMA_VERSION, "tq", "build", "instance", "wave4-ui-security"
    )
    return RepositoryVerticalSliceOperation.create(
        tmp_path / "repository-slice.json", session, repository_root="E:/AgentRocko"
    )


def _registry():
    registry = ApplicationServiceRegistry()
    registry.register(
        ApplicationServiceDefinition(
            "artifacts.content",
            "Serve one authorized artifact body.",
            routes=(
                ApplicationServiceRoute("GET", "/api/v1/artifacts/{artifact_id}/content"),
            ),
            required_scopes=("system:read",),
        ),
        lambda _context, payload: dict(payload),
        lambda: ApplicationCapabilityStatus(
            "artifacts.content", "available", "ready", "verified", True
        ),
    )
    registry.freeze()
    return registry


@pytest.fixture
def served(tmp_path):
    artifacts = ProductArtifactStore(tmp_path / "artifacts")
    stored = {
        "html": artifacts.put_bytes(
            b"<!doctype html><script>fetch('/api/ui/v1/x')</script>",
            media_type="text/html; charset=utf-8",
            producer="wave4-test",
        ),
        "svg": artifacts.put_bytes(
            b'<svg xmlns="http://www.w3.org/2000/svg"><script>1</script></svg>',
            media_type="image/svg+xml",
            producer="wave4-test",
        ),
        "png": artifacts.put_bytes(
            b"\x89PNG\r\n\x1a\nwave4", media_type="image/png", producer="wave4-test"
        ),
        "mp4": artifacts.put_bytes(
            b"\x00\x00\x00\x18ftypmp42wave4",
            media_type="video/mp4",
            producer="wave4-test",
        ),
        "pdf": artifacts.put_bytes(
            b"%PDF-1.4\n%wave4\n", media_type="application/pdf", producer="wave4-test"
        ),
    }
    server = make_server(
        _driver(tmp_path),
        port=0,
        application_services=_registry(),
        artifact_store=artifacts,
    )
    with _Running(server) as running:
        connection = HTTPConnection(*server.server_address[:2], timeout=2)
        connection.request(
            "GET",
            "/api/ui/session",
            None,
            {
                "X-Agent-Rocko-UI-Request": "1",
                "X-Agent-Rocko-Request-Id": "wave4-session",
                "Sec-Fetch-Site": "same-origin",
            },
        )
        response = connection.getresponse()
        assert response.status == 200
        response.read()
        cookie = response.getheader("Set-Cookie").split(";", 1)[0]
        connection.close()

        def fetch(kind, mode, destination):
            path = f"/api/ui/v1/artifacts/{stored[kind].artifact_id}/content"
            return running.get(
                path,
                {
                    "Cookie": cookie,
                    "Sec-Fetch-Site": "same-origin",
                    "Sec-Fetch-Mode": mode,
                    "Sec-Fetch-Dest": destination,
                },
            )

        yield fetch


@pytest.mark.parametrize("kind", ["html", "svg"])
def test_active_artifact_navigation_is_sandboxed_and_downloaded(served, kind):
    status, _body, headers = served(kind, "navigate", "document")
    assert status == 200
    assert "sandbox" in headers["content-security-policy"]
    assert "default-src 'none'" in headers["content-security-policy"]
    assert "style-src 'unsafe-inline'" not in headers["content-security-policy"]
    assert headers["x-frame-options"] == "DENY"
    assert headers["cross-origin-resource-policy"] == "same-origin"
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["content-disposition"].startswith("attachment;")


@pytest.mark.parametrize("kind,destination", [("png", "image"), ("mp4", "video")])
def test_passive_media_stays_inline_but_isolated(served, kind, destination):
    status, _body, headers = served(kind, "no-cors", destination)
    assert status == 200
    assert "content-disposition" not in headers
    assert headers["cross-origin-resource-policy"] == "same-origin"
    assert "sandbox" in headers["content-security-policy"]
    assert "style-src 'unsafe-inline'" not in headers["content-security-policy"]
    assert headers["x-frame-options"] == "DENY"


def test_pdf_may_be_framed_by_the_ui_only(served):
    status, body, headers = served("pdf", "navigate", "iframe")
    assert status == 200
    assert body.startswith(b"%PDF")
    csp = headers["content-security-policy"]
    assert "frame-ancestors 'self'" in csp
    assert "default-src 'none'" in csp
    assert "sandbox" not in csp
    assert headers["x-frame-options"] == "SAMEORIGIN"
    assert headers["cross-origin-resource-policy"] == "same-origin"
    assert headers["content-disposition"].startswith("inline;")


@pytest.mark.parametrize("kind", ["html", "svg", "png"])
def test_non_pdf_artifacts_are_refused_in_a_frame(served, kind):
    status, body, _headers = served(kind, "navigate", "iframe")
    assert status == 403
    assert json.loads(body)["error"]["code"] == "artifacts.frame_forbidden"


def test_media_classification_and_safe_disposition():
    assert _artifact_media_class("image/PNG") == "passive"
    assert _artifact_media_class("text/plain; charset=utf-8") == "passive"
    assert _artifact_media_class("application/json") == "passive"
    assert _artifact_media_class("audio/wav") == "passive"
    for active in (
        "text/html",
        "image/svg+xml",
        "Image/SVG+XML; charset=utf-8",
        "application/xhtml+xml",
        "text/xml",
        "application/xml",
        "application/javascript",
        "text/javascript",
        "application/ecmascript",
        "application/octet-stream",
        "",
    ):
        assert _artifact_media_class(active) == "active", active
    assert _artifact_media_class("application/pdf") == "pdf"

    class _Manifest:
        sha256 = "ab" * 32
        metadata = {"filename": '../evil"\r\nSet-Cookie: x=1;\u00e9.html'}

    value = _artifact_content_disposition("attachment", _Manifest())
    assert "\r" not in value and "\n" not in value
    filename = value.split('filename="', 1)[1].split('"', 1)[0]
    assert "/" not in filename and '"' not in filename and ";" not in filename
    assert "filename*=UTF-8''" in value
