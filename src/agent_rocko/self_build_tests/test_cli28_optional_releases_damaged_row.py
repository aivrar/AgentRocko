"""CLI28: damaged or malformed optional release records never break catalog or review scans.

OptionalReleaseScopes.read_view() reads through enumerate_current_checked: a selection row that
fails the store's integrity check (hash mismatch or truncated JSON), is not a mapping with a
non-empty string component_id, fails self.selected(component_id) (malformed record or corrupted
on-disk prepared.json), or fails authority(scope_id).observe() (for example truncated
installed-state.json) is noted as optional_release_scopes.record_unreadable with its checked
document ID, left as saved, and skipped before applying its replacement so healthy selected
components still project. Direct selected(damaged_component_id), authority(scope_id).observe(),
and store.load(...) stay fail-closed.

OptionalNativeReleases.review() checks the 64-record review history capacity through
enumerate_current_checked: unrelated damaged review rows are noted as
optional_native_releases.record_unreadable, left as saved, do not crash review() below the limit,
and still hold their slot toward the 64-row cap. Exact read(damaged_ref, owner_id=...) stays
fail-closed.

Fixtures are real saved rows in a temporary store; damage is real stored corruption written
directly to SQLite or on-disk scope files. Syntactically invalid JSON cannot be written while the
store's owner expression index exists, so the fixture drops job_document_owner_created first.
Failure notes are observed by patching each module's note_failure attribute for the test only
(never mutating private log_failure_note globals). No network.
"""

from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent_rocko import optional_native_releases, optional_release_scopes
from agent_rocko.job_document_store import (
    DurableJobDocumentStore,
    JobDocumentError,
    JobDocumentIntegrityError,
)
from agent_rocko.native_release_preparation import _MAX_EXPANDED, _MAX_SOURCE
from agent_rocko.optional_components import (
    OptionalComponentStateAuthority,
    OptionalComponentStateError,
    load_optional_component_catalog,
)
from agent_rocko.optional_native_releases import OptionalNativeReleases
from agent_rocko.optional_release_scopes import OptionalReleaseScopes

SELECTION_SCHEMA = "components.selected-release"
REVIEW_SCHEMA = "components.optional-release-review"
SCOPE_UNREADABLE = "optional_release_scopes.record_unreadable"
REVIEW_UNREADABLE = "optional_native_releases.record_unreadable"
SCAN_ERRORS = (
    JobDocumentError,
    ValueError,
    KeyError,
    TypeError,
    AttributeError,
    OSError,
    sqlite3.Error,
)
TRUNCATED_JSON = b'{"component_id":'
TRUNCATED_REVIEW_JSON = b'{"owner_id":'
TRUNCATED_STATE_JSON = b'{"schema_version":'
OWNER = "capsule/cli28-owner"
MAX_REVIEWS = 64
# The review's byte bounds are the code-owned recipe's own; a stale copy is refused as a changed recipe.
MAX_SOURCE_BYTES = _MAX_SOURCE
MAX_EXPANDED_BYTES = _MAX_EXPANDED

_REPOS = {
    "inference.llama-cpp.stock": "ggml-org/llama.cpp",
    "inference.llama-cpp.stock-cuda": "ggml-org/llama.cpp",
    "inference.llamampere": "JakeATX/llamAmpere",
    "inference.llama-cpp.buun": "spiritbuun/buun-llama-cpp",
    "inference.llama-cpp.rotor": "johndpope/llama-cpp-turboquant",
    "inference.llama-cpp.prism": "PrismML-Eng/llama.cpp",
}


def _canonical_sha256(value):
    payload = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _resolved_release(component_id, *, version, revision_seed, checked_at_ns=1_700_000_000_000_000_000):
    repo = _REPOS[component_id]
    revision = hashlib.sha256(revision_seed.encode("utf-8")).hexdigest()[:40]
    document = {
        "schema_version": 1,
        "component_id": component_id,
        "channel": "stable",
        "version": version,
        "revision": revision,
        "upstream_ref": "v" + version,
        "source_url": f"https://github.com/{repo}/archive/{revision}.tar.gz",
        "checked_at_ns": checked_at_ns,
        "metadata_sha256": hashlib.sha256(("meta:" + revision_seed).encode("utf-8")).hexdigest(),
    }
    document["resolution_sha256"] = _canonical_sha256(document)
    return document


def _native_lock(release):
    component_id = release["component_id"]
    archive_sha = hashlib.sha256(("archive:" + release["revision"]).encode("utf-8")).hexdigest()
    binary_sha = hashlib.sha256(("binary:" + release["revision"]).encode("utf-8")).hexdigest()
    return {
        "schema_version": "1.0.0",
        "component_id": component_id,
        "platform": "linux",
        "architecture": "x86_64",
        "target": {
            "version": release["version"],
            "ref": release["revision"],
        },
        "artifact": {
            "file_name": f"{component_id}-{release['version']}.tar.gz",
            "url": release["source_url"],
            "bytes": 1024,
            "sha256": archive_sha,
            "format": "tar.gz",
            "member_policy": "selected_members",
        },
        "payloads": [
            {
                "archive_path": "release/llama-server",
                "install_path": "bin/llama-server",
                "bytes": 256,
                "sha256": binary_sha,
                "mode": 493,
            }
        ],
        "probe": {
            "executable": "bin/llama-server",
            "arguments": ["--version"],
            "expected_stdout_utf8": f"version: {release['version']}\n",
            "timeout_seconds": 15,
        },
        "qualification": {
            "status": "qualified",
            "qualified_at": "2026-10-01T00:00:00+00:00",
            "source_authority": release["source_url"],
            "evidence": ["CLI28 offline deterministic lock fixture."],
        },
    }


def _native_preparation(release, *, architecture="x86_64"):
    return {
        "schema_version": 1,
        "release": release,
        "architecture": architecture,
        "recipe": "llama-cmake",
        "cuda": release["component_id"] != "inference.llama-cpp.stock",
        "asset": None,
        "download_bytes_upper_bound": MAX_SOURCE_BYTES,
        "expanded_bytes_upper_bound": MAX_EXPANDED_BYTES,
        "may_compile": True,
        "working_runtime_unchanged_during_preparation": True,
    }


class _OfflineResolver:
    def __init__(self):
        self._counter = 0

    def resolve(self, component_id, *, ref=None, cancelled=lambda: False):
        self._counter += 1
        version = f"0.95.{self._counter}"
        return _resolved_release(
            component_id,
            version=version,
            revision_seed=f"cli28-resolve-{component_id}-{self._counter}",
        )


class _OfflinePreparer:
    def review(self, release, *, architecture):
        return _native_preparation(release, architecture=architecture)


class _DamagedRowTestBase(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.base = Path(self._temporary.name).resolve()
        self.catalog = load_optional_component_catalog()
        self.notes = []

        def record(event_type, words, **fields):
            self.notes.append(
                {
                    "event_type": event_type,
                    "words": words,
                    "component": fields.get("component"),
                    "error": fields.get("error"),
                    "code": fields.get("code"),
                    "correlation": dict(fields.get("correlation") or {}),
                }
            )

        for module in (optional_release_scopes, optional_native_releases):
            patcher = mock.patch.object(module, "note_failure", side_effect=record, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)

    @staticmethod
    def _get_raw(store, document_id):
        connection = sqlite3.connect(store.database_path)
        try:
            return connection.execute(
                "SELECT current_json, current_sha256, revision, deleted FROM job_documents "
                "WHERE document_id=?",
                (document_id,),
            ).fetchone()
        finally:
            connection.close()

    def _set_raw(self, store, document_id, raw):
        connection = sqlite3.connect(store.database_path)
        try:
            with connection:
                connection.execute("DROP INDEX IF EXISTS job_document_owner_created")
                connection.execute(
                    "UPDATE job_documents SET current_json=? WHERE document_id=?",
                    (raw, document_id),
                )
        finally:
            connection.close()
        self.assertEqual(
            bytes(self._get_raw(store, document_id)[0]),
            raw,
            "fixture did not persist the exact damaged bytes",
        )

    def _hash_damage(self, store, document_id):
        current = bytes(self._get_raw(store, document_id)[0])
        self._set_raw(store, document_id, current + b" ")

    def _noted_rows(self, event_type, component):
        matched = [row for row in self.notes if row["event_type"] == event_type]
        for row in matched:
            self.assertEqual(row["component"], component)
            self.assertEqual(row["code"], event_type)
            self.assertIsInstance(row["words"], str)
            self.assertTrue(row["words"].strip())
            self.assertIsInstance(row["error"], Exception)
        return matched


class OptionalReleaseScopesDamagedRowTest(_DamagedRowTestBase):
    def setUp(self):
        super().setUp()
        self.base_authority = OptionalComponentStateAuthority(
            self.base / "base-state",
            catalog=self.catalog,
        )
        self.scopes = OptionalReleaseScopes(
            self.base / "state",
            self.base / "components",
            catalog=self.catalog,
        )

    def _select_prepared(self, component_id, *, version, seed):
        release = _resolved_release(component_id, version=version, revision_seed=seed)
        lock = _native_lock(release)
        scope_id = self.scopes.prepare(release, lock)
        doc_id = "selected-" + component_id
        self.scopes.store.create(
            doc_id,
            {
                "scope_id": scope_id,
                "component_id": component_id,
                "selected_at_ns": 1_700_000_000_000_000_123,
            },
            document_schema=SELECTION_SCHEMA,
            document_schema_version=1,
            command_id=f"cli28-select-{component_id}",
        )
        return doc_id, scope_id, release

    def _read_view(self):
        try:
            return self.scopes.read_view(self.base_authority)
        except SCAN_ERRORS as exc:
            self.fail(f"read_view() failed on a damaged or malformed selection row: {type(exc).__name__}: {exc}")

    def test_read_view_skips_damaged_malformed_and_corrupted_scope_rows(self):
        _, _, healthy_a = self._select_prepared(
            "inference.llama-cpp.stock",
            version="0.91.0",
            seed="cli28-healthy-stock",
        )
        _, _, healthy_b = self._select_prepared(
            "inference.llama-cpp.prism",
            version="0.92.0",
            seed="cli28-healthy-prism",
        )

        # Integrity-damaged rows: hash mismatch and truncated invalid JSON.
        hash_doc, _, _ = self._select_prepared(
            "inference.llama-cpp.stock-cuda",
            version="0.93.0",
            seed="cli28-hash-damaged",
        )
        self._hash_damage(self.scopes.store, hash_doc)
        hash_before = self._get_raw(self.scopes.store, hash_doc)

        trunc_doc, _, _ = self._select_prepared(
            "inference.llamampere",
            version="0.94.0",
            seed="cli28-trunc-damaged",
        )
        self._set_raw(self.scopes.store, trunc_doc, TRUNCATED_JSON)
        trunc_before = self._get_raw(self.scopes.store, trunc_doc)

        # Corrupted on-disk prepared.json (tampered JSON and missing file) for known components.
        tampered_doc, tampered_scope, _ = self._select_prepared(
            "inference.llama-cpp.buun",
            version="0.95.0",
            seed="cli28-tampered-scope",
        )
        tampered_path = self.scopes.root / tampered_scope / "prepared.json"
        tampered_path.write_text('{"corrupted": true}', encoding="utf-8")

        missing_doc, missing_scope, _ = self._select_prepared(
            "inference.llama-cpp.rotor",
            version="0.96.0",
            seed="cli28-missing-scope",
        )
        (self.scopes.root / missing_scope / "prepared.json").unlink()

        # Known component whose selection record lacks required fields (fails inside self.selected()).
        invalid_selected_doc = "selected-inference.ik-llama"
        self.scopes.store.create(
            invalid_selected_doc,
            {"component_id": "inference.ik-llama"},
            document_schema=SELECTION_SCHEMA,
            document_schema_version=1,
            command_id="cli28-invalid-selected",
        )

        # Malformed selection documents (missing/null/empty/non-string component_id).
        malformed_docs = {
            "selected-malformed-null-id": {"component_id": None, "scope_id": None, "selected_at_ns": 1},
            "selected-malformed-missing-id": {"scope_id": None, "selected_at_ns": 1},
            "selected-malformed-empty-id": {"component_id": "", "scope_id": None, "selected_at_ns": 1},
            "selected-malformed-int-id": {"component_id": 123, "scope_id": None, "selected_at_ns": 1},
        }
        for doc_id, body in malformed_docs.items():
            self.scopes.store.create(
                doc_id,
                body,
                document_schema=SELECTION_SCHEMA,
                document_schema_version=1,
                command_id="cli28-" + doc_id,
            )

        # Unknown component outside the active catalog: warned and skipped, NOT note_failure.
        unknown_doc = "selected-inference.unknown-cli28"
        self.scopes.store.create(
            unknown_doc,
            {"component_id": "inference.unknown-cli28", "scope_id": None, "selected_at_ns": 1},
            document_schema=SELECTION_SCHEMA,
            document_schema_version=1,
            command_id="cli28-unknown-component",
        )

        base_by_id = {row["id"]: row for row in self.catalog["components"]}
        with self.assertLogs("agent_rocko.optional_release_scopes", level="WARNING") as warnings:
            view_catalog, view_state = self._read_view()
        self.assertTrue(
            any("inference.unknown-cli28" in message for message in warnings.output),
            f"expected unknown-catalog warning, got: {warnings.output}",
        )
        view_by_id = {row["id"]: row for row in view_catalog["components"]}

        # Healthy selected components are projected.
        self.assertEqual(view_by_id["inference.llama-cpp.stock"]["target"]["version"], healthy_a["version"])
        self.assertEqual(view_by_id["inference.llama-cpp.stock"]["target"]["ref"], healthy_a["revision"])
        self.assertEqual(view_by_id["inference.llama-cpp.prism"]["target"]["version"], healthy_b["version"])
        self.assertEqual(view_by_id["inference.llama-cpp.prism"]["target"]["ref"], healthy_b["revision"])

        # Damaged and corrupted-scope components retain their base catalog definitions.
        for skipped_id in (
            "inference.llama-cpp.stock-cuda",
            "inference.llamampere",
            "inference.llama-cpp.buun",
            "inference.llama-cpp.rotor",
            "inference.ik-llama",
        ):
            self.assertEqual(view_by_id[skipped_id]["target"], base_by_id[skipped_id]["target"])

        self.assertNotEqual(view_state["catalog_fingerprint"], self.base_authority.observe()["catalog_fingerprint"])

        # Every unreadable row is noted; healthy and unknown-catalog rows are not.
        noted = self._noted_rows(SCOPE_UNREADABLE, "optional_release_scopes")
        noted_ids = sorted(row["correlation"].get("document_id") for row in noted)
        expected_ids = sorted(
            [
                hash_doc,
                trunc_doc,
                tampered_doc,
                missing_doc,
                invalid_selected_doc,
                *malformed_docs.keys(),
            ]
        )
        self.assertEqual(noted_ids, expected_ids)

        # Integrity-damaged rows were left untouched on disk.
        self.assertEqual(self._get_raw(self.scopes.store, hash_doc), hash_before)
        self.assertEqual(self._get_raw(self.scopes.store, trunc_doc), trunc_before)

    def test_read_view_skips_scope_with_damaged_installed_state_and_projects_healthy(self):
        _, _, healthy_before = self._select_prepared(
            "inference.llama-cpp.stock",
            version="0.91.2",
            seed="cli28-healthy-before-bad-state",
        )
        damaged_doc, damaged_scope, _ = self._select_prepared(
            "inference.llama-cpp.prism",
            version="0.97.0",
            seed="cli28-damaged-installed-state",
        )
        _, _, healthy_after = self._select_prepared(
            "inference.llama-cpp.buun",
            version="0.98.0",
            seed="cli28-healthy-after-bad-state",
        )

        # prepared.json stays valid so selected() succeeds, while installed-state.json is truncated.
        damaged_state_path = self.scopes.authority(damaged_scope).path
        damaged_state_path.parent.mkdir(parents=True, exist_ok=True)
        damaged_state_path.write_bytes(TRUNCATED_STATE_JSON)

        selected_damaged = self.scopes.selected("inference.llama-cpp.prism")
        self.assertIsNotNone(selected_damaged)
        self.assertEqual(selected_damaged["scope_id"], damaged_scope)
        with self.assertRaises(OptionalComponentStateError):
            self.scopes.authority(damaged_scope).observe()

        base_state = self.base_authority.observe()
        base_by_id = {row["id"]: row for row in self.catalog["components"]}

        view_catalog, view_state = self._read_view()
        view_by_id = {row["id"]: row for row in view_catalog["components"]}

        # Healthy selections both before and after the damaged scope still project.
        self.assertEqual(view_by_id["inference.llama-cpp.stock"]["target"]["version"], healthy_before["version"])
        self.assertEqual(view_by_id["inference.llama-cpp.stock"]["target"]["ref"], healthy_before["revision"])
        self.assertEqual(view_by_id["inference.llama-cpp.buun"]["target"]["version"], healthy_after["version"])
        self.assertEqual(view_by_id["inference.llama-cpp.buun"]["target"]["ref"], healthy_after["revision"])

        # The scope with truncated installed-state.json is skipped before applying its replacement.
        self.assertEqual(
            view_by_id["inference.llama-cpp.prism"]["target"],
            base_by_id["inference.llama-cpp.prism"]["target"],
        )
        self.assertEqual(
            view_state["components"].get("inference.llama-cpp.prism"),
            base_state["components"].get("inference.llama-cpp.prism"),
        )
        self.assertNotEqual(view_state["catalog_fingerprint"], base_state["catalog_fingerprint"])

        noted = self._noted_rows(SCOPE_UNREADABLE, "optional_release_scopes")
        self.assertEqual([row["correlation"].get("document_id") for row in noted], [damaged_doc])
        self.assertIsInstance(noted[0]["error"], OptionalComponentStateError)

        # The damaged installed-state.json file was left untouched on disk and direct observe() stays fail-closed.
        self.assertEqual(damaged_state_path.read_bytes(), TRUNCATED_STATE_JSON)
        with self.assertRaises(OptionalComponentStateError):
            self.scopes.authority(damaged_scope).observe()

    def test_read_view_skips_sole_scope_with_damaged_installed_state(self):
        damaged_doc, damaged_scope, _ = self._select_prepared(
            "inference.llama-cpp.prism",
            version="0.97.1",
            seed="cli28-sole-damaged-installed-state",
        )
        damaged_state_path = self.scopes.authority(damaged_scope).path
        damaged_state_path.parent.mkdir(parents=True, exist_ok=True)
        damaged_state_path.write_bytes(TRUNCATED_STATE_JSON)

        base_catalog = self.base_authority.catalog
        base_state = self.base_authority.observe()

        view_catalog, view_state = self._read_view()
        self.assertEqual(view_catalog, base_catalog)
        self.assertEqual(view_state, base_state)

        noted = self._noted_rows(SCOPE_UNREADABLE, "optional_release_scopes")
        self.assertEqual([row["correlation"].get("document_id") for row in noted], [damaged_doc])
        self.assertIsInstance(noted[0]["error"], OptionalComponentStateError)
        self.assertEqual(damaged_state_path.read_bytes(), TRUNCATED_STATE_JSON)

    def test_read_view_healthy_only_emits_no_failure_notes(self):
        _, _, healthy = self._select_prepared(
            "inference.llama-cpp.stock",
            version="0.91.1",
            seed="cli28-healthy-only",
        )
        view_catalog, _ = self._read_view()
        stock = next(row for row in view_catalog["components"] if row["id"] == "inference.llama-cpp.stock")
        self.assertEqual(stock["target"]["version"], healthy["version"])
        self.assertEqual(self.notes, [])

    def test_direct_selected_and_store_load_fail_closed(self):
        hash_doc, _, _ = self._select_prepared(
            "inference.llama-cpp.stock-cuda",
            version="0.93.1",
            seed="cli28-direct-hash",
        )
        self._hash_damage(self.scopes.store, hash_doc)
        hash_before = self._get_raw(self.scopes.store, hash_doc)

        trunc_doc, _, _ = self._select_prepared(
            "inference.llamampere",
            version="0.94.1",
            seed="cli28-direct-trunc",
        )
        self._set_raw(self.scopes.store, trunc_doc, TRUNCATED_JSON)
        trunc_before = self._get_raw(self.scopes.store, trunc_doc)

        _, tampered_scope, _ = self._select_prepared(
            "inference.llama-cpp.buun",
            version="0.95.1",
            seed="cli28-direct-tampered",
        )
        (self.scopes.root / tampered_scope / "prepared.json").write_text('{"bad": 1}', encoding="utf-8")

        with self.assertRaises(JobDocumentIntegrityError):
            self.scopes.selected("inference.llama-cpp.stock-cuda")
        with self.assertRaises(JobDocumentIntegrityError):
            self.scopes.store.load(hash_doc)

        with self.assertRaises(JobDocumentIntegrityError):
            self.scopes.selected("inference.llamampere")
        with self.assertRaises(JobDocumentIntegrityError):
            self.scopes.store.load(trunc_doc)

        with self.assertRaises(ValueError):
            self.scopes.selected("inference.llama-cpp.buun")

        self.assertEqual(self._get_raw(self.scopes.store, hash_doc), hash_before)
        self.assertEqual(self._get_raw(self.scopes.store, trunc_doc), trunc_before)


class OptionalNativeReleasesDamagedRowTest(_DamagedRowTestBase):
    def setUp(self):
        super().setUp()
        self.store = DurableJobDocumentStore(self.base / "reviews.sqlite3")
        self.scopes = OptionalReleaseScopes(
            self.base / "state",
            self.base / "components",
            catalog=self.catalog,
        )
        self.releases = OptionalNativeReleases(
            store=self.store,
            scopes=self.scopes,
            resolver=_OfflineResolver(),
            preparer=_OfflinePreparer(),
            architecture="x86_64",
        )

    @staticmethod
    def _review_ids(owner_id, operation_id):
        identity = _canonical_sha256([owner_id, operation_id])
        return "optional-review-" + identity, "optional-release-review-" + identity

    def _seed_review_row(self, operation_id, *, owner_id=OWNER, component_id="inference.llama-cpp.stock"):
        doc_id, ref = self._review_ids(owner_id, operation_id)
        release = _resolved_release(
            component_id,
            version="0.90.0",
            revision_seed=f"cli28-seed-{owner_id}-{operation_id}",
        )
        body = {
            "schema_version": 1,
            "owner_id": owner_id,
            "operation_id": operation_id,
            "preparation": _native_preparation(release, architecture="x86_64"),
            "selection_revision": 0,
        }
        self.store.create(
            doc_id,
            body,
            document_schema=REVIEW_SCHEMA,
            document_schema_version=1,
            command_id="seed-" + doc_id,
        )
        return doc_id, ref

    def test_review_succeeds_with_unrelated_damaged_rows_below_limit(self):
        hash_doc, _ = self._seed_review_row("op-damaged-hash")
        self._hash_damage(self.store, hash_doc)
        hash_before = self._get_raw(self.store, hash_doc)

        trunc_doc, _ = self._seed_review_row("op-damaged-trunc")
        self._set_raw(self.store, trunc_doc, TRUNCATED_REVIEW_JSON)
        trunc_before = self._get_raw(self.store, trunc_doc)

        try:
            view = self.releases.review(
                owner_id=OWNER,
                operation_id="op-new-healthy",
                component_id="inference.llama-cpp.stock",
            )
        except SCAN_ERRORS as exc:
            self.fail(f"review() failed on an unrelated damaged row below limit: {type(exc).__name__}: {exc}")

        self.assertEqual(view["component_id"], "inference.llama-cpp.stock")
        saved = self.releases.read(view["review_reference"], owner_id=OWNER)
        self.assertEqual(saved["operation_id"], "op-new-healthy")

        noted = self._noted_rows(REVIEW_UNREADABLE, "optional_native_releases")
        self.assertEqual(
            sorted(row["correlation"].get("document_id") for row in noted),
            sorted([hash_doc, trunc_doc]),
        )
        for row in noted:
            self.assertIsInstance(row["error"], JobDocumentIntegrityError)

        self.assertEqual(self._get_raw(self.store, hash_doc), hash_before)
        self.assertEqual(self._get_raw(self.store, trunc_doc), trunc_before)

    def test_review_counts_damaged_rows_toward_64_row_limit(self):
        for index in range(MAX_REVIEWS - 2):
            self._seed_review_row(f"op-healthy-{index:03d}")

        hash_doc, _ = self._seed_review_row("op-slot-63-hash")
        self._hash_damage(self.store, hash_doc)
        hash_before = self._get_raw(self.store, hash_doc)

        trunc_doc, _ = self._seed_review_row("op-slot-64-trunc")
        self._set_raw(self.store, trunc_doc, TRUNCATED_REVIEW_JSON)
        trunc_before = self._get_raw(self.store, trunc_doc)

        overflow_doc, _ = self._review_ids(OWNER, "op-slot-65-overflow")
        caught = None
        try:
            self.releases.review(
                owner_id=OWNER,
                operation_id="op-slot-65-overflow",
                component_id="inference.llama-cpp.stock",
            )
        except ValueError as exc:
            caught = exc
        except SCAN_ERRORS as exc:
            self.fail(f"review() crashed instead of enforcing 64-row limit with damaged rows: {type(exc).__name__}: {exc}")

        self.assertIsNotNone(caught, "review() admitted a 65th record past the 64-row limit")
        self.assertEqual(
            str(caught),
            "Optional release review history is full; remove finished update records first",
        )
        with self.assertRaises(KeyError):
            self.store.load(overflow_doc)

        noted = self._noted_rows(REVIEW_UNREADABLE, "optional_native_releases")
        self.assertEqual(
            sorted(row["correlation"].get("document_id") for row in noted),
            sorted([hash_doc, trunc_doc]),
        )
        self.assertEqual(self._get_raw(self.store, hash_doc), hash_before)
        self.assertEqual(self._get_raw(self.store, trunc_doc), trunc_before)

    def test_review_healthy_only_emits_no_failure_notes(self):
        view = self.releases.review(
            owner_id=OWNER,
            operation_id="op-clean",
            component_id="inference.llama-cpp.stock",
        )
        self.assertEqual(view["component_id"], "inference.llama-cpp.stock")
        self.assertEqual(self.notes, [])

    def test_direct_read_and_same_operation_review_fail_closed(self):
        hash_doc, hash_ref = self._seed_review_row("op-exact-hash")
        self._hash_damage(self.store, hash_doc)
        hash_before = self._get_raw(self.store, hash_doc)

        trunc_doc, trunc_ref = self._seed_review_row("op-exact-trunc")
        self._set_raw(self.store, trunc_doc, TRUNCATED_REVIEW_JSON)
        trunc_before = self._get_raw(self.store, trunc_doc)

        for op_id, doc_id, ref, before in (
            ("op-exact-hash", hash_doc, hash_ref, hash_before),
            ("op-exact-trunc", trunc_doc, trunc_ref, trunc_before),
        ):
            with self.assertRaises(JobDocumentIntegrityError):
                self.releases.read(ref, owner_id=OWNER)
            with self.assertRaises(JobDocumentIntegrityError):
                self.store.load(doc_id)
            with self.assertRaises(JobDocumentIntegrityError):
                self.releases.review(
                    owner_id=OWNER,
                    operation_id=op_id,
                    component_id="inference.llama-cpp.stock",
                )
            self.assertEqual(self._get_raw(self.store, doc_id), before)


def test_cli28_optional_releases_damaged_rows():
    """Plain entry point: the whole CLI28 suite passes with no failure and no error."""
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite(
        [
            loader.loadTestsFromTestCase(OptionalReleaseScopesDamagedRowTest),
            loader.loadTestsFromTestCase(OptionalNativeReleasesDamagedRowTest),
        ]
    )
    result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
    assert result.wasSuccessful(), [str(test) for test, _ in (*result.failures, *result.errors)]


if __name__ == "__main__":
    unittest.main()
