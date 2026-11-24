from __future__ import annotations

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.product_operation_contracts import ProductOperationProjectionDirectory
from agent_rocko.product_state import (
    ProductArtifactStoreStateProvider,
    ProductOperationDirectoryStateProvider,
    ProductStateProjection,
    ProductStateReadRequest,
)
from agent_rocko.product_state_domain_providers import (
    GlobalResourceStateProvider,
    ModelRouteStateProvider,
    ObservabilityTelemetryStateProvider,
    OptionalComponentStateProvider,
    OrchestratorGraphStateProvider,
    PrivateWorkerStateProvider,
    SelfBuildStatusStateProvider,
    VmeProjectInventoryStateProvider,
)
from agent_rocko.vme_project_store import (
    VmeProjectInventoryEntry,
    VmeProjectInventoryPage,
)


class _Graph:
    def __init__(self) -> None:
        self._snapshot = SimpleNamespace(
            graph_id="agent-rocko-graph",
            revision=0,
            capsules=(
                SimpleNamespace(
                    capsule_id="rocko-master",
                    capsule_kind="master_orchestrator",
                    status="active",
                    revision=0,
                    parent_capsule_id=None,
                    isolation_level="logical",
                    project_ids=("private-project-name",),
                    capability_ids=("orchestrators.read",),
                    can_create_children=True,
                    updated_at_ns=10,
                    name="PRIVATE CAPSULE NAME",
                    objective="PRIVATE CAPSULE OBJECTIVE",
                ),
            ),
            goals=(
                SimpleNamespace(
                    goal_id="goal-safe-id",
                    owner_capsule_id="rocko-master",
                    parent_goal_id=None,
                    state="planned",
                    revision=0,
                    acceptance_check_ids=("check-one",),
                    created_at_ns=10,
                    deadline_at_ns=None,
                    objective="PRIVATE GOAL OBJECTIVE",
                ),
            ),
            teams=(
                SimpleNamespace(
                    team_id="team-safe-id",
                    name="PRIVATE TEAM NAME",
                    coordinator_capsule_id="rocko-master",
                    member_capsule_ids=("rocko-master", "PRIVATE MEMBER ID"),
                    project_ids=("PRIVATE TEAM PROJECT",),
                    revision=0,
                ),
            ),
            schedules=(
                SimpleNamespace(
                    schedule_id="schedule-safe-id",
                    owner_capsule_id="rocko-master",
                    goal_id="goal-safe-id",
                    schedule_kind="once",
                    revision=0,
                    enabled=True,
                    next_due_at_ns=20,
                    interval_ns=None,
                    private_payload="PRIVATE SCHEDULE PAYLOAD",
                ),
            ),
        )

    def snapshot(self):
        return self._snapshot


class _Fabric:
    def __init__(self) -> None:
        self.agent_graph = _Graph()


class _Components:
    def __init__(
        self, component_ids=("alpha", "beta"), *, catalog_changed: bool = False
    ) -> None:
        self.catalog = {
            "components": [
                {
                    "id": component_id,
                    "display_name": f"PRIVATE COMPONENT {component_id}",
                    "description": "PRIVATE COMPONENT DESCRIPTION",
                }
                for component_id in component_ids
            ],
            "shared_dependency_groups": [
                {"id": "shared-python", "display_name": "PRIVATE GROUP NAME"}
            ],
        }
        self._components = {
            component_ids[0]: {
                "status": "installed",
                "installed_ref": "PRIVATE INSTALL REF",
                "failure_summary": "PRIVATE FAILURE DETAIL",
                "shared_dependency_groups": ["shared-python"],
            }
        }
        self._catalog_changed = catalog_changed

    def observe(self):
        return {
            "revision": 0,
            "change_token": "components:sha256:" + "a" * 24,
            "catalog_changed": self._catalog_changed,
            "components": self._components,
            "shared_dependency_groups": {},
            "private_state": "PRIVATE COMPONENT STATE",
        }


class _Workers:
    def list(self, *, include_terminal: bool):
        assert include_terminal is True
        definition = SimpleNamespace(
            component_id="tts-engine",
            capability_id="tts.synthesize",
            warm_policy="on_demand",
            supports_load=True,
            supports_unload=True,
            supports_cancel=True,
            readiness_target="/PRIVATE/READINESS/PATH",
        )
        return (
            SimpleNamespace(
                worker_id="tts-worker",
                definition=definition,
                operation_id="worker-operation",
                state="ready",
                generation=1,
                updated_at_ns=77,
                cleanup_verified=False,
                failure_code=None,
                process={"private_pid": 999},
            ),
        )


class _PagedWorkers:
    def __init__(self) -> None:
        template = _Workers().list(include_terminal=True)[0]
        self.workers = (
            template,
            SimpleNamespace(
                **{
                    **vars(template),
                    "worker_id": "z" * 256,
                    "operation_id": "long-worker-operation",
                    "generation": 2,
                }
            ),
        )
        self.calls: list[tuple[str | None, int]] = []

    def inventory_page(self, *, after_worker_id=None, limit=100):
        self.calls.append((after_worker_id, limit))
        eligible = tuple(
            worker
            for worker in self.workers
            if after_worker_id is None or worker.worker_id > after_worker_id
        )
        return SimpleNamespace(
            revision=9,
            workers=eligible[:limit],
            has_more=len(eligible) > limit,
        )

    def list(self, *, include_terminal: bool):
        raise AssertionError(
            "paged product state must not request the full worker list"
        )


class _Resources:
    def snapshot(self):
        return {
            "broker_id": "agent-rocko.global-resource-broker/1",
            "revision": 0,
            "budget_sha256": "b" * 64,
            "active_count": 1,
            "cleanup_required_count": 0,
            "active_process_count": 1,
            "active_activity_count": 0,
            "provider_quota_count": 0,
            "provider_quota_reservation_count": 0,
            "budget": {"private_capacity_detail": "PRIVATE BUDGET"},
            "active_leases": [
                {
                    "status": "active",
                    "terminal_reason": "PRIVATE TERMINAL REASON",
                    "receipt": {
                        "lease_id": "lease-one",
                        "fencing_token": 1,
                        "broker_revision": 1,
                        "expires_at_ns": 100,
                        "request": {
                            "operation_id": "operation-one",
                            "workload_id": "workload-one",
                            "workload_kind": "model",
                            "owner_instance_id": "instance-one",
                            "admission_class": {"name": "batch"},
                            "preemptible": True,
                            "private_prompt": "PRIVATE RESOURCE PROMPT",
                        },
                    },
                }
            ],
        }


class _PagedResources:
    def __init__(self) -> None:
        self.calls: list[tuple[str | None, int]] = []

    def active_lease_page(self, *, after_lease_id=None, limit=100):
        self.calls.append((after_lease_id, limit))
        source = _Resources().snapshot()
        leases = [] if after_lease_id is not None else source["active_leases"]
        return {
            "broker_id": source["broker_id"],
            "revision": source["revision"],
            "active_count": source["active_count"],
            "cleanup_required_count": source["cleanup_required_count"],
            "active_process_count": source["active_process_count"],
            "active_activity_count": source["active_activity_count"],
            "provider_quota_count": source["provider_quota_count"],
            "provider_quota_reservation_count": source[
                "provider_quota_reservation_count"
            ],
            "active_leases": leases,
            "has_more": False,
        }

    def snapshot(self):
        raise AssertionError("paged product state must not request the full snapshot")


class _VmeProjects:
    def inventory_page(self, *, after_item_id=None, limit=100):
        item = VmeProjectInventoryEntry(
            item_id="vme-project-hmac:" + "a" * 64,
            project_kind="named",
            state="available",
            revision=0,
            size_bytes=123,
            modified_at_ns=100,
            recovered=False,
            change_token="vme-project-metadata:hmac-sha256:" + "c" * 64,
        )
        projects = () if after_item_id is not None else (item,)
        return VmeProjectInventoryPage(
            revision=1,
            change_token="vme-inventory:hmac-sha256:" + "d" * 64,
            after_item_id=after_item_id,
            next_item_id=projects[-1].item_id if projects else after_item_id,
            requested_limit=limit,
            projects=projects,
            has_more=False,
            truncated=False,
            unavailable_count=0,
        )


class _Policy:
    def sha256(self):
        return "d" * 64


class _SelfBuild:
    available = False
    build_id = "release-0.1.0"
    dependency_lock_sha256 = "e" * 64
    policy = _Policy()
    private_candidate = "PRIVATE SELF BUILD CANDIDATE"


class _Observability:
    def __init__(self, *, accepted_events: int = 3) -> None:
        self.accepted_events = accepted_events

    def generation(self):
        return "observability-generation"

    def collectors(self, *, now_ns: int):
        assert now_ns > 0
        return (
            {
                "collector_id": "private-collector-id",
                "state": "healthy",
                "freshness": "fresh",
                "completeness": "complete",
                "accepted_events": self.accepted_events,
                "dropped_events": 0,
                "rejected_events": 0,
                "error_code": "PRIVATE TELEMETRY ERROR",
                "watermark": "PRIVATE SOURCE CURSOR",
            },
        )


class _ModelHarness:
    def __init__(self, *, worker_model: str = "worker model") -> None:
        self.runtime = SimpleNamespace(
            worker=SimpleNamespace(
                route=SimpleNamespace(
                    provider_id="local.worker",
                    model=worker_model,
                    privacy="local_only",
                    endpoint="http://127.0.0.1:9000/v1",
                    credential="PRIVATE WORKER CREDENTIAL",
                )
            ),
            reviewer=SimpleNamespace(
                route=SimpleNamespace(
                    provider_id="remote.reviewer",
                    model="reviewer model",
                    privacy="remote_allowed",
                    endpoint="https://models.example.invalid/v1",
                    credential="PRIVATE REVIEWER CREDENTIAL",
                )
            ),
        )


class _ModelFleet:
    def configured_model_routes(self):
        return (
            {
                "route_ref": "local.creative-model",
                "provider_id": "agent-rocko-local",
                "model": "local/creative-model",
                "privacy": "local",
                "transport": "OpenAICompatiblePrivateWorker",
                "supported_roles": ["media", "reviewer"],
                "capacity": 2,
            },
        )


def _base_projection(tmp_path, supplemental):
    directory = ProductOperationProjectionDirectory()
    return ProductStateProjection(
        ProductOperationDirectoryStateProvider(directory),
        ProductArtifactStoreStateProvider(ProductArtifactStore(tmp_path / "artifacts")),
        supplemental_providers=supplemental,
        clock_ns=lambda: 100,
    )


def _providers():
    return (
        OrchestratorGraphStateProvider(_Fabric()),
        OptionalComponentStateProvider(_Components()),
        PrivateWorkerStateProvider(_Workers()),
        GlobalResourceStateProvider(_Resources()),
        ModelRouteStateProvider(_ModelHarness()),
        VmeProjectInventoryStateProvider(_VmeProjects()),
        SelfBuildStatusStateProvider(_SelfBuild()),
        ObservabilityTelemetryStateProvider(_Observability()),
    )


def test_orchestrator_provider_materializes_only_the_requested_page():
    def capsule(index: int):
        return SimpleNamespace(
            capsule_id=f"capsule-{index:04d}",
            capsule_kind="worker",
            status="active",
            revision=index,
            parent_capsule_id="rocko-master",
            isolation_level="logical",
            project_ids=(),
            capability_ids=(),
            can_create_children=False,
            updated_at_ns=10 + index,
        )

    capsules = tuple(capsule(index) for index in range(3)) + tuple(
        SimpleNamespace(capsule_id=f"capsule-{index:04d}") for index in range(3, 2_048)
    )
    graph = SimpleNamespace(
        snapshot=lambda: SimpleNamespace(
            graph_id="bounded-graph",
            revision=7,
            last_event_hash="a" * 64,
            capsules=capsules,
            goals=(),
            schedules=(),
            teams=(),
        )
    )
    provider = OrchestratorGraphStateProvider(SimpleNamespace(agent_graph=graph))

    first = provider.read_supplemental(after_item_id=None, limit=1, observed_at_ns=100)
    second = provider.read_supplemental(
        after_item_id=first.next_item_id, limit=1, observed_at_ns=101
    )

    assert first.items[0].item_id == "capsule:capsule-0000"
    assert second.items[0].item_id == "capsule:capsule-0001"
    assert first.has_more is second.has_more is True
    assert first.watermark.revision == second.watermark.revision == 7
    assert first.watermark.change_token == second.watermark.change_token == "a" * 64


def test_private_worker_provider_uses_native_page_and_reversible_source_cursor():
    authority = _PagedWorkers()
    provider = PrivateWorkerStateProvider(authority)

    first = provider.read_supplemental(after_item_id=None, limit=1, observed_at_ns=100)
    second = provider.read_supplemental(
        after_item_id=first.next_item_id, limit=1, observed_at_ns=101
    )

    assert first.items[0].item_id == first.items[0].worker_id == "tts-worker"
    assert second.items[0].item_id == second.items[0].worker_id == "z" * 256
    assert first.has_more is True
    assert second.has_more is False
    assert first.watermark.revision == second.watermark.revision == 9
    assert first.watermark.change_token is None
    assert authority.calls == [(None, 2), ("tts-worker", 2)]


def test_supplemental_providers_are_typed_bounded_and_least_privilege(tmp_path):
    projection = _base_projection(tmp_path, _providers())

    snapshot = projection.read(ProductStateReadRequest(supplemental_limit=10))

    expected_provider_ids = tuple(
        sorted(provider.provider_id for provider in _providers())
    )
    assert tuple(section.provider_id for section in snapshot.supplemental) == (
        expected_provider_ids
    )
    assert tuple(
        item.provider_id for item in snapshot.vector_watermark.providers
    ) == tuple(
        sorted(
            (
                "product-operation-directory",
                "product-artifact-store",
                *expected_provider_ids,
            )
        )
    )
    operation_watermark = snapshot.vector_watermark.for_provider(
        "product-operation-directory"
    )
    assert operation_watermark.generation.startswith("operation-directory:")
    assert operation_watermark.revision == 0
    assert operation_watermark.change_token is None
    assert snapshot.vector_watermark.for_provider("orchestrator-graph").revision == 0
    assert snapshot.vector_watermark.for_provider("optional-components").revision == 0
    serialized = snapshot.as_dict()
    product_state_schema = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "contracts"
            / "product"
            / "product-state-snapshot.schema.json"
        ).read_text(encoding="utf-8")
    )
    Draft202012Validator(product_state_schema).validate(serialized)
    encoded = json.dumps(serialized, ensure_ascii=False)
    for forbidden in (
        "PRIVATE CAPSULE NAME",
        "PRIVATE CAPSULE OBJECTIVE",
        "PRIVATE GOAL OBJECTIVE",
        "PRIVATE SCHEDULE PAYLOAD",
        "PRIVATE TEAM NAME",
        "PRIVATE MEMBER ID",
        "PRIVATE TEAM PROJECT",
        "PRIVATE COMPONENT",
        "PRIVATE INSTALL REF",
        "PRIVATE FAILURE DETAIL",
        "PRIVATE COMPONENT STATE",
        "/PRIVATE/READINESS/PATH",
        "private_pid",
        "PRIVATE BUDGET",
        "PRIVATE TERMINAL REASON",
        "PRIVATE RESOURCE PROMPT",
        "PRIVATE FILM NAME",
        "PRIVATE PROJECT PATH",
        "PRIVATE SELF BUILD CANDIDATE",
        "private-collector-id",
        "PRIVATE TELEMETRY ERROR",
        "PRIVATE SOURCE CURSOR",
        "PRIVATE WORKER CREDENTIAL",
        "PRIVATE REVIEWER CREDENTIAL",
        "127.0.0.1:9000",
        "models.example.invalid",
    ):
        assert forbidden not in encoded
    project = serialized["supplemental"]["vme-projects"]["items"][0]
    assert project["project_name_included"] is False
    assert project["item_id"].startswith("vme-project-hmac:")
    telemetry = serialized["supplemental"]["observability-telemetry"]["items"][0]
    assert telemetry["telemetry_only"] is True
    assert telemetry["lifecycle_truth"] is False
    graph_items = serialized["supplemental"]["orchestrator-graph"]["items"]
    team = next(item for item in graph_items if item["entity_kind"] == "team")
    assert team == {
        "schema_version": 1,
        "item_id": "team:team-safe-id",
        "entity_kind": "team",
        "team_id": "team-safe-id",
        "coordinator_capsule_id": "rocko-master",
        "member_count": 2,
        "project_count": 1,
        "revision": 0,
    }
    routes = serialized["supplemental"]["model-routes"]["items"]
    assert [route["remote_endpoint"] for route in routes] == [True, False]
    resource_items = serialized["supplemental"]["global-resources"]["items"]
    encoded_resources = json.dumps(resource_items, sort_keys=True)
    for private_field in ("budget_sha256", "owner_instance_id", "fencing_token"):
        assert private_field not in encoded_resources
    workers = next(
        section
        for section in snapshot.supplemental
        if section.provider_id == "private-workers"
    )
    assert workers.items[0].updated_at_ns == 77
    assert workers.watermark.item_watermarks[0].sequence is None
    assert workers.watermark.item_watermarks[0].change_token.startswith(
        "private-worker:sha256:"
    )
    assert workers.watermark.sequence is None
    assert workers.watermark.change_token.startswith("private-workers:sha256:")
    assert (
        snapshot.vector_watermark.for_provider("observability-telemetry").change_token
        is not None
    )


def test_supplemental_keyset_pages_are_reachable_and_provider_scoped(tmp_path):
    components = OptionalComponentStateProvider(
        _Components(("alpha", "beta", "charlie", "delta"))
    )
    workers = PrivateWorkerStateProvider(_Workers())
    projection = _base_projection(tmp_path, (components, workers))

    first = projection.read(ProductStateReadRequest(supplemental_limit=2))
    first_components = next(
        item for item in first.supplemental if item.provider_id == "optional-components"
    )
    first_workers = next(
        item for item in first.supplemental if item.provider_id == "private-workers"
    )
    assert len(first_components.items) == 2
    assert first_components.has_more is True

    second = projection.read(
        ProductStateReadRequest(
            supplemental_provider="optional-components",
            supplemental_after=first_components.next_item_id,
            supplemental_limit=2,
        )
    )
    second_components = next(
        item
        for item in second.supplemental
        if item.provider_id == "optional-components"
    )
    assert tuple(item.provider_id for item in second.supplemental) == (
        "optional-components",
    )
    assert second_components.after_item_id == first_components.next_item_id
    assert not {item.item_id for item in first_components.items} & {
        item.item_id for item in second_components.items
    }
    assert first_workers.after_item_id is None

    third = projection.read(
        ProductStateReadRequest(
            supplemental_provider="optional-components",
            supplemental_after=second_components.next_item_id,
            supplemental_limit=2,
        )
    )
    third_components = next(
        item for item in third.supplemental if item.provider_id == "optional-components"
    )
    all_ids = tuple(
        item.item_id
        for section in (first_components, second_components, third_components)
        for item in section.items
    )
    assert len(all_ids) == 5
    assert len(set(all_ids)) == 5
    assert third_components.has_more is False


def test_private_worker_tokens_identify_state_changes_with_reused_timestamp():
    original = _Workers().list(include_terminal=True)[0]

    class _WorkerAuthority:
        def __init__(self, state):
            self.state = state

        def list(self, *, include_terminal: bool):
            assert include_terminal is True
            return (SimpleNamespace(**{**vars(original), "state": self.state}),)

    ready = PrivateWorkerStateProvider(_WorkerAuthority("ready")).read_supplemental(
        after_item_id=None,
        limit=10,
        observed_at_ns=100,
    )
    draining = PrivateWorkerStateProvider(
        _WorkerAuthority("draining")
    ).read_supplemental(
        after_item_id=None,
        limit=10,
        observed_at_ns=100,
    )

    assert ready.items[0].generation == draining.items[0].generation
    assert ready.items[0].updated_at_ns == draining.items[0].updated_at_ns
    assert ready.watermark.change_token != draining.watermark.change_token
    assert (
        ready.watermark.item_watermarks[0].change_token
        != draining.watermark.item_watermarks[0].change_token
    )


def test_supplemental_cursor_contract_rejects_unpaired_or_unknown_provider(tmp_path):
    ProductStateReadRequest(supplemental_provider="optional-components")
    with pytest.raises(ValueError, match="requires supplemental_provider"):
        ProductStateReadRequest(supplemental_after="component:alpha")
    projection = _base_projection(
        tmp_path, (OptionalComponentStateProvider(_Components()),)
    )
    with pytest.raises(ValueError, match="not registered"):
        projection.read(
            ProductStateReadRequest(
                supplemental_provider="missing-provider",
                supplemental_after="component:alpha",
            )
        )


def test_targeted_first_page_reads_only_selected_provider(tmp_path):
    projection = _base_projection(
        tmp_path,
        (
            OptionalComponentStateProvider(_Components()),
            PrivateWorkerStateProvider(_Workers()),
        ),
    )

    snapshot = projection.read(
        ProductStateReadRequest(supplemental_provider="private-workers")
    )

    assert tuple(item.provider_id for item in snapshot.supplemental) == (
        "private-workers",
    )


def test_projection_can_filter_supplemental_providers_at_the_service_boundary(
    tmp_path,
):
    projection = _base_projection(
        tmp_path,
        (
            OptionalComponentStateProvider(_Components()),
            PrivateWorkerStateProvider(_Workers()),
        ),
    )

    filtered = projection.read(supplemental_provider_ids=("private-workers",))
    assert tuple(item.provider_id for item in filtered.supplemental) == (
        "private-workers",
    )
    core_only = projection.read(supplemental_provider_ids=())
    assert core_only.supplemental == ()

    with pytest.raises(ValueError, match="must be unique"):
        projection.read(
            supplemental_provider_ids=("private-workers", "private-workers")
        )
    with pytest.raises(ValueError, match="unregistered"):
        projection.read(supplemental_provider_ids=("missing-provider",))
    with pytest.raises(ValueError, match="not selected"):
        projection.read(
            ProductStateReadRequest(supplemental_provider="optional-components"),
            supplemental_provider_ids=("private-workers",),
        )


class _BrokenProvider:
    provider_id = "broken-domain"

    def read_supplemental(self, **_kwargs):
        raise RuntimeError("PRIVATE PROVIDER EXCEPTION")


def test_supplemental_failure_is_isolated_and_concurrent_order_is_stable(tmp_path):
    projection = _base_projection(
        tmp_path,
        (
            OptionalComponentStateProvider(_Components()),
            _BrokenProvider(),
            PrivateWorkerStateProvider(_Workers()),
        ),
    )

    snapshot = projection.read()
    broken = next(
        item for item in snapshot.supplemental if item.provider_id == "broken-domain"
    )
    components = next(
        item
        for item in snapshot.supplemental
        if item.provider_id == "optional-components"
    )
    assert broken.health.state == "unavailable"
    assert broken.health.safe_error_code == "product_state.supplemental_unavailable"
    assert components.health.state == "available"
    assert "PRIVATE PROVIDER EXCEPTION" not in json.dumps(snapshot.as_dict())

    with ThreadPoolExecutor(max_workers=8) as executor:
        snapshots = tuple(executor.map(lambda _index: projection.read(), range(32)))
    orders = {
        tuple(section.provider_id for section in result.supplemental)
        for result in snapshots
    }
    assert orders == {("broken-domain", "optional-components", "private-workers")}


def test_configured_off_global_resources_are_known_without_degrading_product_state(
    tmp_path,
):
    projection = _base_projection(tmp_path, (GlobalResourceStateProvider(None),))

    snapshot = projection.read()
    resources = snapshot.supplemental[0]

    assert resources.provider_id == "global-resources"
    assert resources.items == ()
    assert resources.health.state == "available"
    assert resources.health.freshness == "fresh"
    assert resources.health.completeness == "complete"
    assert resources.health.safe_error_code is None
    assert resources.watermark.change_token == "global-resources:configured-off"
    assert snapshot.health.state == "available"


def test_global_resources_use_source_native_pages_without_full_snapshot():
    authority = _PagedResources()
    provider = GlobalResourceStateProvider(authority)

    first = provider.read_supplemental(after_item_id=None, limit=1, observed_at_ns=100)
    second = provider.read_supplemental(
        after_item_id=first.next_item_id, limit=1, observed_at_ns=101
    )
    exhausted = provider.read_supplemental(
        after_item_id=second.next_item_id, limit=1, observed_at_ns=102
    )

    assert tuple(item.as_dict()["entity_kind"] for item in first.items) == (
        "resource_broker",
    )
    assert tuple(item.as_dict()["entity_kind"] for item in second.items) == (
        "resource_lease",
    )
    assert exhausted.items == ()
    assert first.has_more is True
    assert second.has_more is False
    assert authority.calls == [(None, 2), (None, 2), ("lease-one", 2)]
    assert first.watermark.revision == second.watermark.revision
    assert second.watermark.revision == exhausted.watermark.revision
    assert first.watermark.generation.startswith("global-resource-provider:")
    assert first.watermark.generation == second.watermark.generation
    assert second.watermark.generation == exhausted.watermark.generation
    assert first.watermark.change_token is None
    assert second.watermark.change_token is None
    assert exhausted.watermark.change_token is None
    restarted = GlobalResourceStateProvider(authority).read_supplemental(
        after_item_id=None, limit=1, observed_at_ns=103
    )
    assert restarted.watermark.generation != first.watermark.generation


def test_global_resource_token_uses_only_the_published_safe_summary():
    baseline_authority = _Resources()
    hidden_changed_authority = _Resources()
    hidden_changed_snapshot = hidden_changed_authority.snapshot()
    hidden_changed_snapshot["budget_sha256"] = "f" * 64
    hidden_changed_authority.snapshot = lambda: hidden_changed_snapshot
    safe_changed_authority = _Resources()
    safe_changed_snapshot = safe_changed_authority.snapshot()
    safe_changed_snapshot["active_process_count"] = 2
    safe_changed_authority.snapshot = lambda: safe_changed_snapshot

    baseline = GlobalResourceStateProvider(baseline_authority).read_supplemental(
        after_item_id=None, limit=10, observed_at_ns=100
    )
    hidden_changed = GlobalResourceStateProvider(
        hidden_changed_authority
    ).read_supplemental(after_item_id=None, limit=10, observed_at_ns=100)
    safe_changed = GlobalResourceStateProvider(
        safe_changed_authority
    ).read_supplemental(after_item_id=None, limit=10, observed_at_ns=100)

    assert baseline.watermark.change_token == hidden_changed.watermark.change_token
    assert baseline.watermark.change_token != safe_changed.watermark.change_token


def test_catalog_change_is_honestly_partial_and_telemetry_token_changes(tmp_path):
    projection = _base_projection(
        tmp_path,
        (
            OptionalComponentStateProvider(_Components(catalog_changed=True)),
            ObservabilityTelemetryStateProvider(_Observability(accepted_events=3)),
        ),
    )

    snapshot = projection.read()
    components = next(
        item
        for item in snapshot.supplemental
        if item.provider_id == "optional-components"
    )
    initial_token = snapshot.vector_watermark.for_provider(
        "observability-telemetry"
    ).change_token

    changed = _base_projection(
        tmp_path,
        (ObservabilityTelemetryStateProvider(_Observability(accepted_events=4)),),
    ).read()
    changed_token = changed.vector_watermark.for_provider(
        "observability-telemetry"
    ).change_token

    assert components.health.state == "partial"
    assert components.health.freshness == "stale"
    assert components.health.safe_error_code == (
        "product_state.component_catalog_changed"
    )
    assert initial_token != changed_token


def test_component_token_covers_off_page_catalog_drift():
    first = OptionalComponentStateProvider(
        _Components(("alpha", "beta", "charlie"), catalog_changed=True)
    ).read_supplemental(after_item_id=None, limit=1, observed_at_ns=100)
    off_page_changed = OptionalComponentStateProvider(
        _Components(("alpha", "beta", "delta"), catalog_changed=True)
    ).read_supplemental(after_item_id=None, limit=1, observed_at_ns=100)

    assert first.items == off_page_changed.items
    assert first.health.as_dict() == off_page_changed.health.as_dict()
    assert first.watermark.revision == off_page_changed.watermark.revision
    assert first.watermark.change_token != off_page_changed.watermark.change_token


def test_narrow_supplemental_read_does_not_collect_core_sections():
    class ForbiddenOperations:
        provider_id = "forbidden-operations"

        def read_operations(self, **_kwargs):
            raise AssertionError("narrow supplemental read collected operations")

    class ForbiddenArtifacts:
        provider_id = "forbidden-artifacts"

        def read_artifacts(self, **_kwargs):
            raise AssertionError("narrow supplemental read collected artifacts")

    projection = ProductStateProjection(
        ForbiddenOperations(),
        ForbiddenArtifacts(),
        supplemental_providers=(OptionalComponentStateProvider(_Components()),),
        clock_ns=lambda: 100,
    )

    snapshot = projection.read_supplemental_page("optional-components", limit=1)

    assert snapshot.section.provider_id == "optional-components"
    assert len(snapshot.section.items) == 1
    assert snapshot.section.has_more is True
    assert snapshot.as_dict()["section"] == snapshot.section.as_dict()


def test_model_route_provider_is_bounded_pageable_and_configured_off_is_known(tmp_path):
    provider = ModelRouteStateProvider(_ModelHarness())
    first = provider.read_supplemental(after_item_id=None, limit=1, observed_at_ns=100)
    second = provider.read_supplemental(
        after_item_id=first.next_item_id, limit=1, observed_at_ns=100
    )
    disabled = ModelRouteStateProvider(None).read_supplemental(
        after_item_id=None, limit=1, observed_at_ns=100
    )
    changed = ModelRouteStateProvider(
        _ModelHarness(worker_model="changed model")
    ).read_supplemental(after_item_id=None, limit=2, observed_at_ns=100)
    endpoint_changed_harness = _ModelHarness()
    endpoint_changed_harness.runtime.worker.route.endpoint = (
        "http://user:PRIVATE-SECRET@127.0.0.1:9001/private?token=PRIVATE"
    )
    endpoint_changed = ModelRouteStateProvider(
        endpoint_changed_harness
    ).read_supplemental(after_item_id=None, limit=2, observed_at_ns=100)

    assert len(first.items) == len(second.items) == 1
    assert first.has_more is True
    assert second.has_more is False
    assert {first.items[0].role, second.items[0].role} == {"worker", "reviewer"}
    assert first.watermark.change_token != changed.watermark.change_token
    assert first.watermark.change_token == endpoint_changed.watermark.change_token
    assert disabled.health.state == "available"
    assert disabled.health.freshness == "fresh"
    assert disabled.health.completeness == "complete"
    assert disabled.health.safe_error_code is None
    assert disabled.watermark.change_token == "model-routes:configured-off"
    disabled_snapshot = _base_projection(
        tmp_path, (ModelRouteStateProvider(None),)
    ).read()
    assert disabled_snapshot.health.state == "available"
    assert "PRIVATE-SECRET" not in json.dumps(endpoint_changed.as_dict())


def test_model_route_provider_projects_private_fleet_routes_without_endpoints():
    section = ModelRouteStateProvider(None, _ModelFleet()).read_supplemental(
        after_item_id=None,
        limit=10,
        observed_at_ns=100,
    )

    assert [item.role for item in section.items] == ["reviewer", "worker"]
    assert {item.model for item in section.items} == {"local/creative-model"}
    assert all(item.privacy == "local_only" for item in section.items)
    assert all(item.remote_endpoint is False for item in section.items)
    forbidden_endpoint_fields = {
        "endpoint",
        "endpoint_origin",
        "endpoint_url",
        "base_url",
    }
    assert all(
        forbidden_endpoint_fields.isdisjoint(item)
        for item in section.as_dict()["items"]
    )


def _vme_project_entry(name: str, *, revision: int = 0):
    digest = hashlib.sha256(name.encode()).hexdigest()
    return VmeProjectInventoryEntry(
        item_id="vme-project-hmac:" + digest,
        project_kind="named",
        state="available",
        revision=revision,
        size_bytes=123,
        modified_at_ns=100,
        recovered=False,
        change_token="vme-project-metadata:hmac-sha256:" + digest,
    )


class _VmeInventory:
    def __init__(self, projects, *, truncated: bool = False) -> None:
        self.projects = tuple(sorted(projects, key=lambda item: item.item_id))
        self.truncated = truncated

    def inventory_page(self, *, after_item_id=None, limit=100):
        eligible = tuple(
            item
            for item in self.projects
            if after_item_id is None or item.item_id > after_item_id
        )
        selected = eligible[:limit]
        token_input = "|".join(item.item_id for item in self.projects)
        token_input += f"|truncated={self.truncated}"
        return VmeProjectInventoryPage(
            revision=len(self.projects) + int(self.truncated),
            change_token="vme-inventory:hmac-sha256:"
            + hashlib.sha256(token_input.encode()).hexdigest(),
            after_item_id=after_item_id,
            next_item_id=selected[-1].item_id if selected else after_item_id,
            requested_limit=limit,
            projects=selected,
            has_more=len(eligible) > limit,
            truncated=self.truncated,
            unavailable_count=0,
        )


def test_vme_collection_token_covers_off_page_inventory_and_truncation_truth():
    first = VmeProjectInventoryStateProvider(
        _VmeInventory(
            (_vme_project_entry("PRIVATE A"), _vme_project_entry("PRIVATE B"))
        )
    ).read_supplemental(after_item_id=None, limit=1, observed_at_ns=100)
    added_off_page = VmeProjectInventoryStateProvider(
        _VmeInventory(
            (
                _vme_project_entry("PRIVATE A"),
                _vme_project_entry("PRIVATE B"),
                _vme_project_entry("PRIVATE C"),
            )
        )
    ).read_supplemental(after_item_id=None, limit=1, observed_at_ns=100)
    truncated = VmeProjectInventoryStateProvider(
        _VmeInventory(
            (_vme_project_entry("PRIVATE A"), _vme_project_entry("PRIVATE B")),
            truncated=True,
        )
    ).read_supplemental(after_item_id=None, limit=1, observed_at_ns=100)

    assert len(first.items) == len(added_off_page.items) == 1
    assert first.watermark.change_token != added_off_page.watermark.change_token
    assert first.watermark.change_token != truncated.watermark.change_token
    assert truncated.health.state == "partial"
    assert truncated.health.safe_error_code == (
        "product_state.vme_project_inventory_truncated"
    )
    assert "PRIVATE" not in json.dumps(first.as_dict())


class _BrokenOperationProvider:
    provider_id = "product-operation-directory"

    def read_operations(self, **_kwargs):
        raise RuntimeError("PRIVATE OPERATION FAILURE")


class _BrokenArtifactProvider:
    provider_id = "product-artifact-store"

    def read_artifacts(self, **_kwargs):
        raise RuntimeError("PRIVATE ARTIFACT FAILURE")


def test_provider_failure_sink_is_best_effort_and_covers_all_provider_kinds():
    failures = []

    def failing_sink(provider_id, error, observed_at_ns):
        failures.append((provider_id, type(error).__name__, observed_at_ns))
        raise RuntimeError("sink failure")

    projection = ProductStateProjection(
        _BrokenOperationProvider(),
        _BrokenArtifactProvider(),
        supplemental_providers=(_BrokenProvider(),),
        clock_ns=lambda: 100,
        provider_failure_sink=failing_sink,
    )

    snapshot = projection.read()

    assert snapshot.health.state == "unavailable"
    assert [item[0] for item in failures] == [
        "product-operation-directory",
        "product-artifact-store",
        "broken-domain",
    ]
    assert all(item[1] == "RuntimeError" for item in failures)
