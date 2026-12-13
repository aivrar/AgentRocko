"""SK4: media cleaned between ``verify()`` and the first streamed chunk answers 410, not 404.

Drives the real ``served_ui.make_server`` over a loopback HTTP GET of
``/api/ui/v1/artifacts/<id>/content`` with a real temp ``ProductArtifactStore``. Only the
first-party session admission (cookie/CSRF) is replaced, so the request reaches the real
``_send_product_artifact`` handler in ``served_ui.py``. The temp store saves a zero
free-space reserve through the real budget API so the tiny import never depends on how
much disk the test host has free.
"""

from __future__ import annotations

import http.client
import json
import tempfile
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from agent_rocko.artifact_budget import budget_status, budget_update
from agent_rocko.first_party_ui import FirstPartyUiHttpAdapter
from agent_rocko.product_application_services import (
    MEDIA_CLEANED_MESSAGE,
    build_core_product_application_services,
)
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.served_ui import make_server

SNAPSHOT = {
    "schema_version": 1,
    "session": {
        "schema_version": 1,
        "service_id": "agent_rocko",
        "build_id": "build-cli63",
        "instance_id": "instance-cli63",
        "session_id": "session-cli63",
    },
    "cursor": {"schema_version": 1, "generation": 1, "sequence": 0},
    "state": {},
}


class _Admission:
    def __init__(self, artifact_id: str) -> None:
        self.payload = {"artifact_id": artifact_id}
        self.context = SimpleNamespace(
            cancelled=lambda: False,
            deadline_expired=lambda: False,
            deadline_monotonic_ns=None,
        )
        self.reports: list[tuple[int, str]] = []
        self.reported = threading.Event()

    def report_response(self, status: int, outcome: str, *args, **kwargs) -> None:
        self.reports.append((int(status), outcome))
        self.reported.set()


def _store_without_free_space_reserve(root: Path) -> ProductArtifactStore:
    store = ProductArtifactStore(root)
    current = budget_status(store)
    saved = budget_update(
        store,
        {**current["policy"], "minimum_free_bytes": 0},
        expected_policy_sha256=current["policy_sha256"],
    )
    assert saved["policy"]["minimum_free_bytes"] == 0
    return store


class CleanedArtifactRange410Test(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store = _store_without_free_space_reserve(Path(self._tmp.name) / "artifacts")
        self.manifest = self.store.put_bytes(
            b"cleaned media bytes " * 64,
            media_type="audio/wav",
            producer="cli63-test",
        )
        self.artifact_id = self.manifest.artifact_id
        self.admissions: list[_Admission] = []

        test = self

        @contextmanager
        def admit(adapter, request, *, expected_capability_id):
            test.assertEqual(expected_capability_id, "artifacts.content")
            admission = _Admission(test.artifact_id)
            test.admissions.append(admission)
            yield admission

        patcher = mock.patch.object(FirstPartyUiHttpAdapter, "admit_native_response", admit)
        patcher.start()
        self.addCleanup(patcher.stop)

        services = build_core_product_application_services(
            lambda: {"status": "ready", "service_id": "agent_rocko"}
        )
        self.server = make_server(
            SNAPSHOT,
            host="127.0.0.1",
            port=0,
            application_services=services,
            artifact_store=self.store,
        )
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()

        def stop() -> None:
            self.server.shutdown()
            self.server.server_close()
            thread.join(5)

        self.addCleanup(stop)

    def _delete(self) -> None:
        self.assertTrue(
            self.store.delete(self.artifact_id, confirmation=f"delete:{self.artifact_id}")
        )
        self.assertIsNotNone(self.store.cleaned_at_ns(self.artifact_id))

    def _get(self) -> tuple[int, dict]:
        host, port = self.server.server_address[:2]
        connection = http.client.HTTPConnection(host, port, timeout=20)
        try:
            connection.request(
                "GET",
                f"/api/ui/v1/artifacts/{self.artifact_id}/content",
                headers={
                    "Host": f"{host}:{port}",
                    "Range": "bytes=0-15",
                    "Sec-Fetch-Site": "same-origin",
                    "Sec-Fetch-Mode": "no-cors",
                    "Sec-Fetch-Dest": "audio",
                },
            )
            response = connection.getresponse()
            body = response.read()
            return response.status, json.loads(body.decode("utf-8"))
        finally:
            connection.close()

    def _wrap_range(self, before_first_chunk) -> list[int]:
        real = self.store.iter_verified_range
        calls: list[int] = []

        def wrapped(manifest, **kwargs):
            calls.append(1)
            before_first_chunk()
            yield from real(manifest, **kwargs)

        patcher = mock.patch.object(self.store, "iter_verified_range", wrapped)
        patcher.start()
        self.addCleanup(patcher.stop)
        return calls

    def test_cleaned_between_verify_and_first_chunk_is_410(self) -> None:
        calls = self._wrap_range(self._delete)
        status, body = self._get()
        self.assertEqual(calls, [1], "the request must pass verify() and reach the range stream")
        self.assertEqual(status, 410)
        self.assertEqual(body["error"]["code"], "artifacts.cleaned")
        self.assertEqual(body["error"]["message"], MEDIA_CLEANED_MESSAGE)
        self.assertTrue(self.admissions[-1].reported.wait(5))
        self.assertEqual(self.admissions[-1].reports, [(410, "rejected")])

    def test_missing_without_cleaned_record_between_verify_and_first_chunk_is_404(self) -> None:
        def vanish() -> None:
            raise KeyError("artifact is missing")

        calls = self._wrap_range(vanish)
        status, body = self._get()
        self.assertEqual(calls, [1], "the request must pass verify() and reach the range stream")
        self.assertIsNone(self.store.cleaned_at_ns(self.artifact_id))
        self.assertEqual(status, 404)
        self.assertEqual(body["error"]["code"], "artifacts.not_found")
        self.assertTrue(self.admissions[-1].reported.wait(5))
        self.assertEqual(self.admissions[-1].reports, [(404, "rejected")])

    def test_cleaned_before_verify_is_410(self) -> None:
        self._delete()
        calls = self._wrap_range(lambda: None)
        status, body = self._get()
        self.assertEqual(calls, [], "verify() must refuse before any range stream starts")
        self.assertEqual(status, 410)
        self.assertEqual(body["error"]["code"], "artifacts.cleaned")
        self.assertEqual(body["error"]["message"], MEDIA_CLEANED_MESSAGE)
        self.assertTrue(self.admissions[-1].reported.wait(5))
        self.assertEqual(self.admissions[-1].reports, [(410, "rejected")])


def test_cleaned_artifact_range_410_suite() -> None:
    result = unittest.TextTestRunner(verbosity=0).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(CleanedArtifactRange410Test)
    )
    assert result.wasSuccessful(), (result.failures, result.errors)


if __name__ == "__main__":
    unittest.main()
