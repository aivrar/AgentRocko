from dataclasses import replace

import pytest

from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.durable_operation_graph import (
    DurableOperationGraphAuthority,
    DurableOperationGraphConflict,
    DurableOperationGraphIntegrityError,
)
from agent_rocko.global_work_scheduler import (
    GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
    GlobalScheduledWork,
    GlobalWorkGraph,
)
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.harness_event_store import HarnessEventSpec, HarnessEventStore
from agent_rocko.operation_graph_contracts import DURABLE_OPERATION_GRAPH_SCHEMA_VERSION
from agent_rocko.resource_contracts import AdmissionClass, ResourceBudget, ResourceVector
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    GlobalProviderQuotaLimit,
    GlobalResourceRequest,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker


PROVIDER = "hosted.test"
EVENT = "operation_graph.pending_chat_resource_request_replaced"


def _vector(cpu=100, slots=1):
    return ResourceVector(
        cpu, 1024, 1, 0, 0, {},
        provider_slots_by_provider={PROVIDER: slots},
    )


def _request():
    return GlobalResourceRequest(
        schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
        request_id="request-chat",
        operation_id="operation-chat",
        workload_id="chat",
        workload_kind="chat",
        owner_instance_id="parent",
        admission_class=AdmissionClass("interactive"),
        requested=_vector(),
        submitted_at_ns=100,
        lease_duration_ns=10_000,
        priority=100,
        preemptible=True,
        provider_token_budget_by_provider={PROVIDER: 20},
        provider_cost_microunits_budget_by_provider={PROVIDER: 200},
    )


def _increased(request):
    return replace(
        request,
        requested=_vector(cpu=200, slots=2),
        provider_token_budget_by_provider={PROVIDER: 40},
        provider_cost_microunits_budget_by_provider={PROVIDER: 400},
    )


def _authority(root, broker):
    return DurableOperationGraphAuthority(
        HarnessEventStore(root / "events.sqlite3"),
        ImmutableHarnessArtifactStore(root / "artifacts"),
        session=SessionIdentity(1, "agent_rocko", "build-1", "parent", "session-1"),
        operation_id="operation-chat",
        resource_broker=broker,
    )


@pytest.fixture
def env(tmp_path):
    zero = ResourceVector(0, 0, 0, 0, 0, {})
    broker = GlobalResourceBroker(
        tmp_path / "resources.sqlite3",
        ResourceBudget(
            ResourceVector(
                4_000, 1024 * 1024, 20, 0, 0, {},
                provider_slots_by_provider={PROVIDER: 10},
            ),
            ResourceVector(
                4_000, 1024 * 1024, 20, 0, 0, {},
                provider_slots_by_provider={PROVIDER: 10},
            ),
            zero,
        ),
        provider_quota_limits={
            PROVIDER: GlobalProviderQuotaLimit(
                GLOBAL_RESOURCE_SCHEMA_VERSION, PROVIDER, 1_000, 100, 1_000,
            ),
        },
    )
    return _authority(tmp_path, broker), broker, tmp_path


def _create(authority, items=None):
    return authority.create(
        GlobalWorkGraph(
            GLOBAL_WORK_GRAPH_SCHEMA_VERSION, "graph-chat", 1,
            (GlobalScheduledWork(_request(), (), 10, ()),)
            if items is None else items,
        ),
        owner_capsule_id="parent",
        created_at_ns=100,
        attached_client_ids=("client-1",),
        command_id="create",
    ).snapshot


def _args(snapshot, command_id="replace", observed_at_ns=120):
    return dict(
        expected_operation_revision=snapshot.revision,
        expected_graph_sha256=snapshot.graph.sha256(),
        observed_at_ns=observed_at_ns,
        command_id=command_id,
    )


def _events(authority):
    return authority.event_store.read_stream(authority.stream_id)


def _release(broker, receipt, now_ns):
    broker.settle_provider_quota(
        receipt, provider_id=PROVIDER,
        actual_tokens=0, actual_cost_microunits=0, now_ns=now_ns,
    )
    broker.release(
        lease_id=receipt.lease_id,
        fencing_token=receipt.fencing_token,
        owner_instance_id=receipt.request.owner_instance_id,
        operation_id=receipt.request.operation_id,
        now_ns=now_ns + 1,
        reason="test_complete",
    )


@pytest.mark.parametrize("pressure_kind", ["tokens", "cost", "slots"])
def test_denied_projection_is_replaced_and_admitted_with_same_identity(env, pressure_kind):
    authority, broker, root = env
    before = _create(authority)
    pressure = replace(
        _request(),
        request_id="request-pressure",
        operation_id="operation-pressure",
        workload_id="pressure",
        requested=_vector(slots=10 if pressure_kind == "slots" else 1),
        provider_token_budget_by_provider={PROVIDER: 90 if pressure_kind == "tokens" else 1},
        provider_cost_microunits_budget_by_provider={PROVIDER: 900 if pressure_kind == "cost" else 1},
    )
    held = broker.admit(pressure, now_ns=101)
    assert held.admitted and held.receipt is not None
    denied = authority.admit_ready(
        expected_operation_revision=before.revision,
        now_ns=110, command_id="deny", max_admissions=1,
    )
    assert not denied.admission.admitted
    assert denied.admission.backpressured
    assert denied.events == ()
    assert denied.snapshot == before
    assert before.workloads[0].attempt == 0
    assert before.workloads[0].lease_id is None

    request = _increased(before.graph.items[0].request)
    broker_before = broker.snapshot()
    artifacts_before = sorted(p.relative_to(root / "artifacts") for p in (root / "artifacts").rglob("*") if p.is_file())
    changed = authority.replace_pending_chat_resource_request(request, **_args(before))
    assert broker.snapshot() == broker_before
    assert sorted(p.relative_to(root / "artifacts") for p in (root / "artifacts").rglob("*") if p.is_file()) == artifacts_before
    after = changed.snapshot
    assert after.graph.items[0].request == request
    assert after.graph.revision == before.graph.revision + 1
    assert after.revision == before.revision + 1
    assert replace(
        after, graph=before.graph, revision=before.revision,
        updated_at_ns=before.updated_at_ns, last_event_hash=before.last_event_hash,
    ) == before
    assert _authority(root, broker).snapshot() == after
    events = _events(authority)
    assert authority.replace_pending_chat_resource_request(request, **_args(before)).snapshot == after
    assert _events(authority) == events
    with pytest.raises(DurableOperationGraphConflict):
        authority.replace_pending_chat_resource_request(
            replace(request, provider_token_budget_by_provider={PROVIDER: 41}),
            **_args(before),
        )
    assert _events(authority) == events

    _release(broker, held.receipt, 130)
    admitted = authority.admit_ready(
        expected_operation_revision=after.revision,
        now_ns=140, command_id="admit", max_admissions=1,
    )
    assert len(admitted.admission.admitted) == 1
    receipt = admitted.admission.admitted[0]
    assert receipt.request == request
    assert receipt.request.submitted_at_ns == 100
    assert (receipt.request.request_id, receipt.request.workload_id,
            receipt.request.operation_id, receipt.request.owner_instance_id) == (
        "request-chat", "chat", "operation-chat", "parent",
    )
    assert admitted.snapshot.workloads[0].attempt == 1
    assert _authority(root, broker).snapshot() == admitted.snapshot
    # An exact retained command remains a replay even after admission.
    events = _events(authority)
    assert authority.replace_pending_chat_resource_request(request, **_args(before)).snapshot == admitted.snapshot
    assert _events(authority) == events
    _release(broker, receipt, 150)
    assert broker.snapshot()["active_count"] == 0
    with pytest.raises(DurableOperationGraphConflict):
        authority.replace_pending_chat_resource_request(
            request, **_args(admitted.snapshot, "after-release", 160),
        )
    assert _events(authority) == events


@pytest.mark.parametrize("field,value", [
    ("request_id", "other-request"),
    ("workload_id", "other-workload"),
    ("operation_id", "other-operation"),
    ("owner_instance_id", "other-owner"),
    ("priority", 101),
    ("preemptible", False),
    ("lease_duration_ns", 20_000),
    ("submitted_at_ns", 101),
    ("exclusive_workspace_ids", ("workspace-other",)),
    ("admission_class", AdmissionClass("batch")),
    ("schema_version", True),
], ids=["request", "workload", "operation", "owner", "priority", "preempt", "duration", "age", "scope", "class", "schema-bool"])
def test_immutable_request_fields_are_rejected_without_publication(env, field, value):
    authority, broker, root = env
    before = _create(authority)
    events = _events(authority)
    broker_before = broker.snapshot()
    request = replace(_increased(_request()), **{field: value})
    with pytest.raises(DurableOperationGraphConflict):
        authority.replace_pending_chat_resource_request(request, **_args(before))
    assert _events(authority) == events
    assert authority.snapshot() == before
    assert _authority(root, broker).snapshot() == before
    assert broker.snapshot() == broker_before


@pytest.mark.parametrize("case", ["revision", "hash", "time", "bool"])
def test_stale_or_invalid_fences_do_not_publish(env, case):
    authority, broker, root = env
    before = _create(authority)
    args = _args(before)
    if case == "revision":
        args["expected_operation_revision"] += 1
    elif case == "hash":
        args["expected_graph_sha256"] = "0" * 64
    elif case == "time":
        args["observed_at_ns"] = 99
    else:
        args["expected_operation_revision"] = True
    events = _events(authority)
    with pytest.raises(DurableOperationGraphConflict):
        authority.replace_pending_chat_resource_request(_increased(_request()), **args)
    assert _events(authority) == events
    assert _authority(root, broker).snapshot() == before


@pytest.mark.parametrize("case", ["admitted", "cancelled", "failed", "paused", "multi", "deps", "checks", "batch", "model", "review", "build"])
def test_ineligible_graphs_do_not_publish(env, case):
    authority, broker, root = env
    item = GlobalScheduledWork(_request(), (), 10, ())
    items = (item,)
    if case in {"multi", "deps"}:
        other = replace(item, request=replace(_request(), request_id="request-other", workload_id="other"))
        if case == "deps":
            item = replace(item, dependency_workload_ids=("other",))
        items = (item, other)
    elif case == "checks":
        items = (replace(item, acceptance_check_ids=("check",)),)
    elif case == "batch":
        items = (replace(item, request=replace(_request(), admission_class=AdmissionClass("batch"))),)
    elif case in {"model", "review", "build"}:
        items = (replace(item, request=replace(_request(), workload_kind=case)),)
    before = _create(authority, items)
    receipt = None
    if case == "admitted":
        admission = authority.admit_ready(
            expected_operation_revision=before.revision,
            now_ns=110, command_id="admit", max_admissions=1,
        )
        receipt = admission.admission.admitted[0]
        before = admission.snapshot
    elif case in {"cancelled", "failed", "paused"}:
        before = authority.change_status(
            case, expected_operation_revision=before.revision,
            observed_at_ns=110, command_id="status",
        ).snapshot
    events = _events(authority)
    broker_before = broker.snapshot()
    replacement = _increased(before.graph.items[0].request)
    with pytest.raises(DurableOperationGraphConflict):
        authority.replace_pending_chat_resource_request(replacement, **_args(before))
    assert _events(authority) == events
    assert broker.snapshot() == broker_before
    assert _authority(root, broker).snapshot() == before
    if receipt is not None:
        _release(broker, receipt, 130)


@pytest.mark.parametrize("case", ["scope", "hash", "extra", "missing", "bad-request", "bool", "req-schema", "event-schema", "admitted", "model", "review", "build"])
def test_semantically_malformed_canonical_replacement_fails_fresh_replay(env, case):
    authority, broker, root = env
    if case in {"model", "review", "build"}:
        request = replace(_request(), workload_kind=case)
        before = _create(authority, (GlobalScheduledWork(request, (), 10, ()),))
    else:
        before = _create(authority)
    receipt = None
    if case == "admitted":
        admission = authority.admit_ready(
            expected_operation_revision=before.revision,
            now_ns=110, command_id="admit", max_admissions=1,
        )
        receipt = admission.admission.admitted[0]
        before = admission.snapshot
    payload = {
        "schema_version": DURABLE_OPERATION_GRAPH_SCHEMA_VERSION,
        "operation_id": authority.operation_id,
        "expected_operation_revision": before.revision,
        "expected_graph_sha256": before.graph.sha256(),
        "observed_at_ns": 120,
        "resource_request": _increased(before.graph.items[0].request).as_dict(),
    }
    if case == "scope":
        payload["resource_request"]["exclusive_workspace_ids"] = ["other-workspace"]
    elif case == "hash":
        payload["expected_graph_sha256"] = "0" * 64
    elif case == "extra":
        payload["checkpoint_id"] = "forbidden"
    elif case == "missing":
        del payload["resource_request"]
    elif case == "bad-request":
        payload["resource_request"]["requested"] = {}
    elif case == "bool":
        payload["expected_operation_revision"] = True
    elif case == "req-schema":
        payload["resource_request"]["schema_version"] = True
    elif case == "event-schema":
        payload["schema_version"] = True
    authority.event_store.append_command(
        command_id="malformed",
        command={"event_type": EVENT, "payload": payload},
        stream_id=authority.stream_id,
        stream_kind="operation",
        session=authority.session,
        operation_id=authority.operation_id,
        correlation_id="malformed",
        events=(HarnessEventSpec(event_type=EVENT, payload=payload),),
    )
    with pytest.raises((DurableOperationGraphConflict, DurableOperationGraphIntegrityError)):
        _authority(root, broker).snapshot()
    if receipt is not None:
        _release(broker, receipt, 130)
