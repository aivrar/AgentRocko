import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from agent_rocko.resource_contracts import AdmissionClass, ResourceBudget, ResourceVector
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    GlobalProviderQuotaLimit,
    GlobalResourceRequest,
)
from agent_rocko.global_resource_preemption import (
    GlobalPreemptionDispatchResult,
    GlobalResourcePreemptionPlan,
    dispatch_global_resource_preemption,
    plan_global_resource_preemption,
)
from agent_rocko.global_resource_broker import GlobalResourceBroker


def _vector(cpu: int, *, provider_slots: int = 0) -> ResourceVector:
    providers = {"hosted.test": provider_slots} if provider_slots else {}
    return ResourceVector(
        cpu,
        0,
        1,
        0,
        0,
        {},
        provider_slots_by_provider=providers,
    )


def _budget(*, provider_slots: int = 0) -> ResourceBudget:
    return ResourceBudget(
        _vector(100, provider_slots=provider_slots),
        ResourceVector(20, 0, 0, 0, 0, {}),
        ResourceVector(10, 0, 0, 0, 0, {}),
    )


def _request(
    name: str,
    *,
    cpu: int,
    priority: int,
    preemptible: bool,
    submitted_at_ns: int = 100,
    tokens: int = 0,
    exclusive_workspace_ids: tuple[str, ...] = (),
) -> GlobalResourceRequest:
    return GlobalResourceRequest(
        GLOBAL_RESOURCE_SCHEMA_VERSION,
        f"resource/model/{name}",
        f"operation/model/{name}",
        f"model/{name}",
        "model",
        "instance-test",
        AdmissionClass("batch"),
        _vector(cpu, provider_slots=1 if tokens else 0),
        submitted_at_ns,
        10_000,
        priority,
        preemptible,
        {"hosted.test": tokens} if tokens else {},
        {},
        exclusive_workspace_ids,
    )


def test_preemption_selects_exact_lower_priority_preemptible_victim(
    tmp_path: Path,
):
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", _budget())
    low = broker.admit(
        _request("low", cpu=60, priority=100, preemptible=True),
        now_ns=100,
    )
    assert low.receipt is not None
    incoming = _request(
        "foreground-batch",
        cpu=50,
        priority=900,
        preemptible=False,
        submitted_at_ns=110,
    )

    plan = plan_global_resource_preemption(broker, incoming, now_ns=110)

    assert plan.status == "possible"
    assert len(plan.victims) == 1
    assert plan.victims[0].receipt == low.receipt
    assert GlobalResourcePreemptionPlan.from_json(plan.to_json()) == plan
    called = []
    dispatched = dispatch_global_resource_preemption(
        broker,
        plan,
        lambda victim: called.append(victim.receipt.lease_id) is None,
        now_ns=111,
    )
    assert called == [low.receipt.lease_id]
    assert dispatched.items[0].status == "cancellation_accepted"
    assert GlobalPreemptionDispatchResult.from_json(dispatched.to_json()) == (
        dispatched
    )
    assert broker.snapshot()["active_count"] == 1

    root = Path(__file__).resolve().parents[2] / "contracts" / "product"
    schema = json.loads(
        (root / "global-resource-preemption.schema.json").read_text()
    )
    broker_schema = json.loads(
        (root / "global-resource-broker.schema.json").read_text()
    )
    registry = Registry().with_resource(
        "contracts/product/global-resource-broker.schema.json",
        Resource.from_contents(broker_schema, default_specification=DRAFT202012),
    )
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema, registry=registry)
    validator.validate(plan.as_dict())
    validator.validate(dispatched.as_dict())


def test_preemption_never_selects_nonpreemptible_or_protected_work(tmp_path: Path):
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", _budget())
    assert broker.admit(
        _request("nonpreemptible", cpu=60, priority=1, preemptible=False),
        now_ns=100,
    ).admitted

    plan = plan_global_resource_preemption(
        broker,
        _request(
            "incoming",
            cpu=50,
            priority=1_000,
            preemptible=False,
            submitted_at_ns=110,
        ),
        now_ns=110,
    )

    assert plan.status == "blocked"
    assert plan.reason == "insufficient_preemptible_resources"
    assert plan.victims == ()


def test_preemption_can_cooperatively_clear_an_exclusive_workspace_conflict(
    tmp_path: Path,
):
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", _budget())
    first = broker.admit(
        _request(
            "workspace-owner",
            cpu=1,
            priority=100,
            preemptible=True,
            exclusive_workspace_ids=("workspace/repository-a",),
        ),
        now_ns=100,
    )
    assert first.receipt is not None

    plan = plan_global_resource_preemption(
        broker,
        _request(
            "workspace-incoming",
            cpu=1,
            priority=900,
            preemptible=False,
            submitted_at_ns=110,
            exclusive_workspace_ids=("workspace/repository-a",),
        ),
        now_ns=110,
    )

    assert plan.status == "possible"
    assert [victim.receipt.lease_id for victim in plan.victims] == [
        first.receipt.lease_id
    ]


def test_preemption_is_not_requested_when_capacity_is_already_available(
    tmp_path: Path,
):
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", _budget())
    plan = plan_global_resource_preemption(
        broker,
        _request("incoming", cpu=50, priority=900, preemptible=False),
        now_ns=100,
    )

    assert plan.status == "not_required"
    assert plan.victims == ()
    assert plan.broker_revision == 0


def test_preemption_plan_fails_closed_after_any_broker_revision_change(
    tmp_path: Path,
):
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", _budget())
    low = broker.admit(
        _request("low", cpu=60, priority=100, preemptible=True),
        now_ns=100,
    )
    assert low.receipt is not None
    plan = plan_global_resource_preemption(
        broker,
        _request(
            "incoming",
            cpu=50,
            priority=900,
            preemptible=False,
            submitted_at_ns=110,
        ),
        now_ns=110,
    )
    broker.renew(
        lease_id=low.receipt.lease_id,
        fencing_token=low.receipt.fencing_token,
        owner_instance_id="instance-test",
        now_ns=111,
        lease_duration_ns=10_000,
    )

    with pytest.raises(RuntimeError, match="stale"):
        dispatch_global_resource_preemption(
            broker,
            plan,
            lambda _victim: True,
            now_ns=112,
        )


def test_provider_quota_block_never_sacrifices_unrelated_work(tmp_path: Path):
    limit = GlobalProviderQuotaLimit(
        GLOBAL_RESOURCE_SCHEMA_VERSION,
        "hosted.test",
        1_000,
        100,
        0,
    )
    broker = GlobalResourceBroker(
        tmp_path / "resource.sqlite3",
        _budget(provider_slots=2),
        provider_quota_limits={"hosted.test": limit},
    )
    first = broker.admit(
        _request(
            "quota-owner",
            cpu=60,
            priority=100,
            preemptible=True,
            tokens=90,
        ),
        now_ns=100,
    )
    assert first.admitted

    plan = plan_global_resource_preemption(
        broker,
        _request(
            "quota-blocked",
            cpu=50,
            priority=900,
            preemptible=False,
            submitted_at_ns=110,
            tokens=20,
        ),
        now_ns=110,
    )

    assert plan.status == "blocked"
    assert plan.reason == "provider_token_quota_exceeded:hosted.test"
    assert plan.victims == ()
