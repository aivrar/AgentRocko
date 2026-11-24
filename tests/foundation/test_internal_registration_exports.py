"""Focused tests for the internal listener and registration export surfaces.

Verifies that the completed internal listener lease, capability registration,
listener authority, and registration store symbols resolve consistently through
both the contract-spine and top-level package export surfaces without changing
existing discovery, supervision, resource, or runtime-isolation behavior.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from agent_rocko import legacy_api as agent_rocko
import agent_rocko.contract_spine as contract_spine
import agent_rocko.capability_directory as capability_directory
from agent_rocko.contract_spine.ingress import (
    CAPABILITY_REGISTRATION_SCHEMA_VERSION as INGRESS_CAPABILITY_VERSION,
    LISTENER_LEASE_SCHEMA_VERSION as INGRESS_LISTENER_VERSION,
    CapabilityRegistration as IngressCapabilityRegistration,
    InternalListenerLease as IngressInternalListenerLease,
    ListenerLease as IngressListenerLease,
    validate_capability_registration as ingress_validate_capability,
    validate_internal_listener_lease as ingress_validate_listener,
    validate_listener_endpoint as ingress_validate_endpoint,
    validate_listener_lease as ingress_validate_lease_alias,
)
from agent_rocko.internal_listener_authority import (
    InternalListenerAuthorityState as AuthorityState,
    ListenerAuthorityOutcome as AuthorityOutcome,
    ListenerReservation as AuthorityReservation,
    ReadyEvidence as AuthorityReadyEvidence,
    commit_listener as authority_commit,
    discover_listeners as authority_discover,
    release_listener as authority_release,
    renew_listener as authority_renew,
    reserve_listener as authority_reserve,
)
from agent_rocko.internal_registration_store import (
    SNAPSHOT_SCHEMA_VERSION as STORE_SNAPSHOT_VERSION,
    ReconcileResult as StoreReconcileResult,
    RegistrationSnapshot as StoreRegistrationSnapshot,
    SnapshotRegistration as StoreSnapshotRegistration,
    persist_snapshot_atomic as store_persist,
    quarantine_registrations as store_quarantine,
    reconcile_registrations as store_reconcile,
    restore_registrations as store_restore,
    snapshot_from_authority as store_snapshot_from_authority,
)


class InternalRegistrationExportTests(unittest.TestCase):
    """Public symbols resolve consistently through both export surfaces."""

    def test_ingress_contracts_resolve_through_contract_spine(self) -> None:
        self.assertIs(
            contract_spine.CAPABILITY_REGISTRATION_SCHEMA_VERSION,
            INGRESS_CAPABILITY_VERSION,
        )
        self.assertIs(
            contract_spine.LISTENER_LEASE_SCHEMA_VERSION,
            INGRESS_LISTENER_VERSION,
        )
        self.assertIs(contract_spine.CapabilityRegistration, IngressCapabilityRegistration)
        self.assertIs(contract_spine.InternalListenerLease, IngressInternalListenerLease)
        self.assertIs(contract_spine.ListenerLease, IngressListenerLease)
        self.assertIs(
            contract_spine.validate_capability_registration,
            ingress_validate_capability,
        )
        self.assertIs(
            contract_spine.validate_internal_listener_lease,
            ingress_validate_listener,
        )
        self.assertIs(
            contract_spine.validate_listener_endpoint,
            ingress_validate_endpoint,
        )
        self.assertIs(
            contract_spine.validate_listener_lease,
            ingress_validate_lease_alias,
        )

    def test_ingress_contracts_resolve_through_top_level_package(self) -> None:
        self.assertIs(
            agent_rocko.CAPABILITY_REGISTRATION_SCHEMA_VERSION,
            INGRESS_CAPABILITY_VERSION,
        )
        self.assertIs(
            agent_rocko.LISTENER_LEASE_SCHEMA_VERSION,
            INGRESS_LISTENER_VERSION,
        )
        self.assertIs(agent_rocko.CapabilityRegistration, IngressCapabilityRegistration)
        self.assertIs(agent_rocko.InternalListenerLease, IngressInternalListenerLease)
        self.assertIs(agent_rocko.ListenerLease, IngressListenerLease)
        self.assertIs(
            agent_rocko.validate_capability_registration,
            ingress_validate_capability,
        )
        self.assertIs(
            agent_rocko.validate_internal_listener_lease,
            ingress_validate_listener,
        )
        self.assertIs(
            agent_rocko.validate_listener_endpoint,
            ingress_validate_endpoint,
        )
        self.assertIs(
            agent_rocko.validate_listener_lease,
            ingress_validate_lease_alias,
        )

    def test_listener_authority_resolves_through_top_level_package(self) -> None:
        self.assertIs(agent_rocko.InternalListenerAuthorityState, AuthorityState)
        self.assertIs(agent_rocko.ListenerAuthorityOutcome, AuthorityOutcome)
        self.assertIs(agent_rocko.ListenerReservation, AuthorityReservation)
        self.assertIs(agent_rocko.ReadyEvidence, AuthorityReadyEvidence)
        self.assertIs(agent_rocko.reserve_listener, authority_reserve)
        self.assertIs(agent_rocko.renew_listener, authority_renew)
        self.assertIs(agent_rocko.commit_listener, authority_commit)
        self.assertIs(agent_rocko.release_listener, authority_release)
        self.assertIs(agent_rocko.discover_listeners, authority_discover)

    def test_registration_store_resolves_through_top_level_package(self) -> None:
        self.assertIs(agent_rocko.SNAPSHOT_SCHEMA_VERSION, STORE_SNAPSHOT_VERSION)
        self.assertIs(agent_rocko.ReconcileResult, StoreReconcileResult)
        self.assertIs(agent_rocko.RegistrationSnapshot, StoreRegistrationSnapshot)
        self.assertIs(agent_rocko.SnapshotRegistration, StoreSnapshotRegistration)
        self.assertIs(agent_rocko.persist_snapshot_atomic, store_persist)
        self.assertIs(agent_rocko.quarantine_registrations, store_quarantine)
        self.assertIs(agent_rocko.reconcile_registrations, store_reconcile)
        self.assertIs(agent_rocko.restore_registrations, store_restore)
        self.assertIs(agent_rocko.snapshot_from_authority, store_snapshot_from_authority)

    def test_authority_short_aliases_resolve_through_top_level_package(self) -> None:
        self.assertIs(agent_rocko.reserve_listener, authority_reserve)
        self.assertIs(agent_rocko.renew_listener, authority_renew)
        self.assertIs(agent_rocko.commit_listener, authority_commit)
        self.assertIs(agent_rocko.release_listener, authority_release)
        self.assertIs(agent_rocko.discover_listeners, authority_discover)

    def test_top_level_reserve_release_retain_resource_authority_behavior(self) -> None:
        # Existing top-level reserve/release must remain resource-authority
        # operations, while the explicit *_listener names resolve to the
        # internal listener authority.
        self.assertIs(agent_rocko.reserve, agent_rocko.resource_reserve)
        self.assertIs(agent_rocko.release, agent_rocko.resource_release)
        self.assertIs(agent_rocko.resource_reserve, agent_rocko.reserve)
        self.assertIs(agent_rocko.resource_release, agent_rocko.release)
        self.assertIsNot(agent_rocko.reserve, authority_reserve)
        self.assertIsNot(agent_rocko.release, authority_release)

    def test_existing_export_surfaces_remain_intact(self) -> None:
        # Discovery, supervision, resource, and runtime-isolation symbols that
        # predate this change must still resolve through the top-level package.
        self.assertTrue(hasattr(agent_rocko, "discover_listeners"))
        self.assertTrue(hasattr(agent_rocko, "LifecycleCommand"))
        self.assertTrue(hasattr(agent_rocko, "ResourceAuthorityState"))
        self.assertTrue(hasattr(agent_rocko, "ConversationAuthorityState"))
        self.assertTrue(hasattr(agent_rocko, "OperationAuthorityState"))
        self.assertTrue(hasattr(agent_rocko, "ReceiptAuthorityState"))
        self.assertTrue(hasattr(agent_rocko, "load_product_manifest"))
        self.assertTrue(hasattr(agent_rocko, "validate_product_manifest"))
        self.assertEqual(agent_rocko.AGENT_ROCKO_SERVICE_ID, "agent_rocko")
        self.assertEqual(agent_rocko.DEFAULT_AGENT_ROCKO_PORT, 10190)

    def test_capability_directory_exports_resolve_by_identity_through_top_level_package(self) -> None:
        self.assertIs(
            agent_rocko.CAPABILITY_LOOKUP_SUCCESS,
            capability_directory.CAPABILITY_LOOKUP_SUCCESS,
        )
        self.assertIs(
            agent_rocko.CAPABILITY_LOOKUP_MISSING,
            capability_directory.CAPABILITY_LOOKUP_MISSING,
        )
        self.assertIs(
            agent_rocko.CAPABILITY_LOOKUP_AMBIGUOUS,
            capability_directory.CAPABILITY_LOOKUP_AMBIGUOUS,
        )
        self.assertIs(
            agent_rocko.CapabilityLookupOutcome,
            capability_directory.CapabilityLookupOutcome,
        )
        self.assertIs(
            agent_rocko.project_capability_directory,
            capability_directory.project_capability_directory,
        )
        self.assertIs(
            agent_rocko.list_capabilities,
            capability_directory.list_capabilities,
        )
        self.assertIs(agent_rocko.lookup_capability, capability_directory.lookup_capability)
        self.assertIs(
            agent_rocko.lookup_capability_map,
            capability_directory.lookup_capability_map,
        )
        self.assertIs(
            agent_rocko.resolve_capability,
            capability_directory.resolve_capability,
        )
        self.assertIs(
            agent_rocko.project_capability_discovery,
            capability_directory.project_capability_discovery,
        )
        self.assertIs(
            agent_rocko.serialize_capability_discovery,
            capability_directory.serialize_capability_discovery,
        )


if __name__ == "__main__":
    unittest.main()
