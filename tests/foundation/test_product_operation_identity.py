from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from agent_rocko.product_operation_identity import (
    MAX_PRODUCT_OPERATION_IDENTITY_CLAIM_BATCH,
    ProductOperationIdentityClaim,
    ProductOperationIdentityConflict,
    ProductOperationIdentityError,
    ProductOperationIdentityIntegrityError,
    ProductOperationIdentityRegistry,
)
from agent_rocko.product_operation_contracts import (
    ProductOperationProjectionDirectory,
)


class _ProjectionSource:
    def __init__(self, operation_id, source_authority, source_locator):
        self.operation_id = operation_id
        self.source_authority = source_authority
        self.source_locator = source_locator

    def snapshot(self):
        return None

    def events(self, *, after_cursor, limit, generation):
        raise AssertionError("events are not read while registering an identity")


def test_claim_is_immutable_idempotent_and_restart_safe(tmp_path):
    path = tmp_path / "operation-identities.sqlite3"
    registry = ProductOperationIdentityRegistry(path)

    first = registry.claim(
        "operation-one",
        source_authority="comfy.workflow",
        source_locator="comfy-operation-one",
        claimed_at_ns=100,
    )
    replay = ProductOperationIdentityRegistry(path).claim(
        "operation-one",
        source_authority="comfy.workflow",
        source_locator="comfy-operation-one",
        claimed_at_ns=200,
    )

    assert replay == first
    assert replay.claimed_at_ns == 100
    assert registry.require("operation-one") == first


def test_claim_refuses_public_id_and_source_locator_reuse(tmp_path):
    registry = ProductOperationIdentityRegistry(tmp_path / "identities.sqlite3")
    registry.claim(
        "operation-one",
        source_authority="comfy.workflow",
        source_locator="comfy-operation-one",
        claimed_at_ns=100,
    )

    with pytest.raises(ProductOperationIdentityConflict, match="operation_id"):
        registry.claim(
            "operation-one",
            source_authority="finished_media",
            source_locator="media-operation-one",
            claimed_at_ns=200,
        )
    with pytest.raises(ProductOperationIdentityConflict, match="source locator"):
        registry.claim(
            "operation-two",
            source_authority="comfy.workflow",
            source_locator="comfy-operation-one",
            claimed_at_ns=200,
        )


def test_claim_many_is_ordered_idempotent_and_atomic_on_conflict(tmp_path):
    registry = ProductOperationIdentityRegistry(tmp_path / "identities.sqlite3")
    claims = (
        ProductOperationIdentityClaim("operation-b", "source.b", "locator-b"),
        ProductOperationIdentityClaim("operation-a", "source.a", "locator-a"),
    )

    accepted = registry.claim_many(claims, claimed_at_ns=100)
    replay = registry.claim_many(claims, claimed_at_ns=200)

    assert tuple(item.operation_id for item in accepted) == (
        "operation-b",
        "operation-a",
    )
    assert replay == accepted
    registry.claim(
        "operation-conflict",
        source_authority="source.existing",
        source_locator="locator-existing",
        claimed_at_ns=100,
    )
    with pytest.raises(ProductOperationIdentityConflict, match="operation_id"):
        registry.claim_many(
            (
                ProductOperationIdentityClaim(
                    "operation-rolled-back", "source.new", "locator-new"
                ),
                ProductOperationIdentityClaim(
                    "operation-conflict", "source.other", "locator-other"
                ),
            ),
            claimed_at_ns=300,
        )
    assert registry.get("operation-rolled-back") is None


def test_claim_many_validates_batch_shape_before_writing(tmp_path):
    registry = ProductOperationIdentityRegistry(tmp_path / "identities.sqlite3")
    claim = ProductOperationIdentityClaim(
        "operation-one", "source.one", "locator-one"
    )

    with pytest.raises(ValueError, match="between 1"):
        registry.claim_many(())
    with pytest.raises(ValueError, match="between 1"):
        registry.claim_many((claim,) * (MAX_PRODUCT_OPERATION_IDENTITY_CLAIM_BATCH + 1))
    with pytest.raises(ValueError, match="duplicate operation_id"):
        registry.claim_many((claim, claim))
    with pytest.raises(TypeError, match="ProductOperationIdentityClaim"):
        registry.claim_many((claim, object()))

    assert registry.enumerate() == ()


def test_concurrent_cross_instance_batches_leave_no_loser_partial_claims(tmp_path):
    path = tmp_path / "identities.sqlite3"
    first = ProductOperationIdentityRegistry(path)
    second = ProductOperationIdentityRegistry(path)

    def claim_batch(registry, suffix):
        try:
            return registry.claim_many(
                (
                    ProductOperationIdentityClaim(
                        f"operation-private-{suffix}",
                        f"source.{suffix}",
                        f"locator-private-{suffix}",
                    ),
                    ProductOperationIdentityClaim(
                        "operation-shared",
                        f"source.{suffix}",
                        f"locator-shared-{suffix}",
                    ),
                ),
                claimed_at_ns=100,
            )
        except ProductOperationIdentityConflict:
            return None

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = tuple(
            future.result()
            for future in (
                executor.submit(claim_batch, first, "first"),
                executor.submit(claim_batch, second, "second"),
            )
        )

    assert sum(result is not None for result in results) == 1
    claims = first.enumerate(limit=100)
    assert len(claims) == 2
    assert {item.operation_id for item in claims} in (
        {"operation-private-first", "operation-shared"},
        {"operation-private-second", "operation-shared"},
    )


def test_concurrent_cross_instance_claim_has_one_exact_winner(tmp_path):
    path = tmp_path / "identities.sqlite3"
    first = ProductOperationIdentityRegistry(path)
    second = ProductOperationIdentityRegistry(path)

    def claim(registry, authority, locator):
        try:
            return registry.claim(
                "operation-race",
                source_authority=authority,
                source_locator=locator,
                claimed_at_ns=100,
            )
        except ProductOperationIdentityConflict:
            return None

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = tuple(
            future.result()
            for future in (
                executor.submit(claim, first, "comfy.workflow", "comfy-race"),
                executor.submit(claim, second, "finished_media", "media-race"),
            )
        )

    winners = tuple(result for result in results if result is not None)
    assert len(winners) == 1
    assert first.require("operation-race") == winners[0]


def test_enumeration_is_bounded_filtered_binary_keyset_and_restart_safe(tmp_path):
    path = tmp_path / "identities.sqlite3"
    registry = ProductOperationIdentityRegistry(path)
    for operation_id, authority in (
        ("operation-z", "comfy.workflow"),
        ("operation-a", "finished_media"),
        ("operation-m", "comfy.workflow"),
        ("operation-b", "comfy.workflow"),
    ):
        registry.claim(
            operation_id,
            source_authority=authority,
            source_locator=f"locator-{operation_id}",
            claimed_at_ns=100,
        )

    restarted = ProductOperationIdentityRegistry(path)
    first = restarted.enumerate(limit=2)
    second = restarted.enumerate(after_operation_id=first[-1].operation_id, limit=2)
    filtered = restarted.enumerate(source_authority="comfy.workflow")

    assert tuple(item.operation_id for item in first) == (
        "operation-a",
        "operation-b",
    )
    assert tuple(item.operation_id for item in second) == (
        "operation-m",
        "operation-z",
    )
    assert tuple(item.operation_id for item in filtered) == (
        "operation-b",
        "operation-m",
        "operation-z",
    )


def test_corrupted_claim_hash_fails_closed(tmp_path):
    path = tmp_path / "identities.sqlite3"
    registry = ProductOperationIdentityRegistry(path)
    registry.claim(
        "operation-one",
        source_authority="comfy.workflow",
        source_locator="comfy-operation-one",
        claimed_at_ns=100,
    )
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE product_operation_identity SET claim_sha256=? WHERE operation_id=?",
            ("0" * 64, "operation-one"),
        )

    with pytest.raises(ProductOperationIdentityIntegrityError, match="hash mismatch"):
        registry.require("operation-one")


@pytest.mark.parametrize(
    "kwargs",
    (
        {"after_operation_id": ""},
        {"source_authority": "contains space"},
        {"limit": 0},
        {"limit": 101},
        {"limit": True},
    ),
)
def test_enumeration_rejects_invalid_arguments(tmp_path, kwargs):
    registry = ProductOperationIdentityRegistry(tmp_path / "identities.sqlite3")

    with pytest.raises(ValueError):
        registry.enumerate(**kwargs)


def test_get_returns_none_but_require_rejects_missing_identity(tmp_path):
    registry = ProductOperationIdentityRegistry(tmp_path / "identities.sqlite3")

    assert registry.get("operation-missing") is None
    with pytest.raises(KeyError, match="not claimed"):
        registry.require("operation-missing")


def test_projection_directory_claims_and_enforces_durable_global_identity(tmp_path):
    registry = ProductOperationIdentityRegistry(tmp_path / "identities.sqlite3")
    directory = ProductOperationProjectionDirectory(identity_registry=registry)
    directory.register(
        _ProjectionSource("operation-one", "comfy.workflow", "comfy-operation-one")
    )

    assert registry.require("operation-one").source_authority == "comfy.workflow"
    with pytest.raises(ProductOperationIdentityConflict, match="another source"):
        ProductOperationProjectionDirectory(identity_registry=registry).register(
            _ProjectionSource(
                "operation-one", "finished_media", "finished-operation-one"
            )
        )


def test_projection_directory_register_many_uses_one_atomic_identity_batch(
    monkeypatch, tmp_path
):
    registry = ProductOperationIdentityRegistry(tmp_path / "identities.sqlite3")
    calls = []
    claim_many = registry.claim_many

    def recording_claim_many(claims, **kwargs):
        calls.append(tuple(claims))
        return claim_many(claims, **kwargs)

    monkeypatch.setattr(registry, "claim_many", recording_claim_many)
    directory = ProductOperationProjectionDirectory(identity_registry=registry)
    directory.register_many(
        (
            _ProjectionSource("operation-b", "source.b", "locator-b"),
            _ProjectionSource("operation-a", "source.a", "locator-a"),
        )
    )

    assert len(calls) == 1
    assert tuple(claim.operation_id for claim in calls[0]) == (
        "operation-b",
        "operation-a",
    )
    assert directory.operation_ids() == ("operation-a", "operation-b")
    assert tuple(item.operation_id for item in registry.enumerate()) == (
        "operation-a",
        "operation-b",
    )


def test_identity_backed_directory_requires_explicit_source_identity(tmp_path):
    registry = ProductOperationIdentityRegistry(tmp_path / "identities.sqlite3")

    with pytest.raises(ValueError, match="source_authority"):
        ProductOperationProjectionDirectory(identity_registry=registry).register(
            _ProjectionSource("operation-one", None, None)
        )


def test_future_database_version_is_rejected_without_downgrade(tmp_path):
    path = tmp_path / "identities.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA user_version=2")

    with pytest.raises(ProductOperationIdentityError, match="unsupported"):
        ProductOperationIdentityRegistry(path)

    with sqlite3.connect(path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 2


def test_current_database_version_without_table_fails_closed(tmp_path):
    path = tmp_path / "identities.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA user_version=1")

    with pytest.raises(ProductOperationIdentityIntegrityError, match="table is missing"):
        ProductOperationIdentityRegistry(path)
