import copy
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, ValidationError
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from agent_rocko.resource_contracts import AdmissionClass, ResourceBudget, ResourceVector
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    GlobalProviderQuotaLimit,
    GlobalResourceActivityBinding,
    GlobalResourceProcessBinding,
    GlobalResourceRequest,
)
from agent_rocko.global_resource_configuration import GlobalResourceConfiguration
from agent_rocko.global_resource_broker import GlobalResourceBroker


ROOT = Path(__file__).resolve().parents[2]


def _vector(cpu: int, *, process_slots: int = 1) -> ResourceVector:
    return ResourceVector(cpu, cpu * 10, process_slots, 0, 0, {})


def _request() -> GlobalResourceRequest:
    return GlobalResourceRequest(
        GLOBAL_RESOURCE_SCHEMA_VERSION,
        "request-1",
        "operation-1",
        "workload-1",
        "model",
        "instance-1",
        AdmissionClass("batch"),
        _vector(10),
        100,
        100,
        10,
        True,
    )


def test_global_resource_runtime_values_match_published_contract(tmp_path: Path):
    schema = json.loads(
        (ROOT / "contracts/product/global-resource-broker.schema.json").read_text(
            encoding="utf-8"
        )
    )
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    budget = ResourceBudget(
        _vector(100, process_slots=10),
        _vector(10),
        _vector(10),
    )
    broker = GlobalResourceBroker(tmp_path / "resource.sqlite3", budget)
    request = _request()
    outcome = broker.admit(request, now_ns=100)
    assert outcome.receipt is not None
    view = broker.lease_view(outcome.receipt.lease_id)
    process_binding = GlobalResourceProcessBinding(
        schema_version=1,
        lease_id=outcome.receipt.lease_id,
        fencing_token=outcome.receipt.fencing_token,
        owner_instance_id="instance-1",
        operation_id="operation-1",
        workload_id="workload-1",
        pid=123,
        process_start_token="start-1",
        bound_at_ns=100,
        status="active",
        stopped_at_ns=None,
        stop_reason=None,
    )

    validator.validate(request.as_dict())
    validator.validate(outcome.receipt.as_dict())
    validator.validate(outcome.as_dict())
    validator.validate(view.as_dict())
    validator.validate(process_binding.as_dict())
    activity_binding = GlobalResourceActivityBinding(
        schema_version=1,
        lease_id=outcome.receipt.lease_id,
        fencing_token=outcome.receipt.fencing_token,
        owner_instance_id="instance-1",
        operation_id="operation-1",
        workload_id="workload-1",
        activity_kind="tts_job",
        activity_id="tts-job-1",
        bound_at_ns=100,
        status="active",
        stopped_at_ns=None,
        stop_reason=None,
    )
    validator.validate(activity_binding.as_dict())
    assert GlobalResourceProcessBinding.from_json(process_binding.to_json()) == (
        process_binding
    )


def test_global_resource_contract_rejects_ambiguous_or_inconsistent_values():
    schema = json.loads(
        (ROOT / "contracts/product/global-resource-broker.schema.json").read_text(
            encoding="utf-8"
        )
    )
    validator = Draft202012Validator(schema)
    request = _request().as_dict()
    request["unknown"] = True
    with pytest.raises(ValidationError):
        validator.validate(request)

    rejected = {
        "schema_version": 1,
        "admitted": False,
        "reason": "insufficient_resources",
        "receipt": None,
        "replayed": True,
    }
    with pytest.raises(ValidationError):
        validator.validate(rejected)


def test_provider_quota_runtime_values_match_global_resource_contract(
    tmp_path: Path,
):
    schema = json.loads(
        (ROOT / "contracts/product/global-resource-broker.schema.json").read_text(
            encoding="utf-8"
        )
    )
    validator = Draft202012Validator(schema)
    provider_id = "hosted.test"
    vector = ResourceVector(
        10,
        100,
        1,
        0,
        0,
        {},
        provider_slots_by_provider={provider_id: 1},
    )
    request = GlobalResourceRequest(
        GLOBAL_RESOURCE_SCHEMA_VERSION,
        "request-quota",
        "operation-quota",
        "workload-quota",
        "model",
        "instance-1",
        AdmissionClass("batch"),
        vector,
        100,
        1_000,
        100,
        True,
        {provider_id: 50},
        {provider_id: 500},
    )
    limit = GlobalProviderQuotaLimit(
        GLOBAL_RESOURCE_SCHEMA_VERSION,
        provider_id,
        1_000,
        100,
        1_000,
    )
    budget = ResourceBudget(
        ResourceVector(
            100,
            1_000,
            10,
            0,
            0,
            {},
            provider_slots_by_provider={provider_id: 2},
        ),
        ResourceVector(0, 0, 0, 0, 0, {}),
        ResourceVector(0, 0, 0, 0, 0, {}),
    )
    broker = GlobalResourceBroker(
        tmp_path / "quota.sqlite3",
        budget,
        provider_quota_limits={provider_id: limit},
    )
    outcome = broker.admit(request, now_ns=100)
    assert outcome.receipt is not None
    usage = broker.provider_quota_usage(now_ns=101)[0]

    validator.validate(request.as_dict())
    validator.validate(limit.as_dict())
    validator.validate(usage.as_dict())


def test_global_resource_configuration_schema_is_strict():
    schema = json.loads(
        (
            ROOT / "contracts/product/global-resource-configuration.schema.json"
        ).read_text(encoding="utf-8")
    )
    Draft202012Validator.check_schema(schema)
    vector = _vector(10).as_dict()
    value = {
        "schema_version": 1,
        "broker_id": "agent-rocko.resource/1",
        "owner_instance_id": "instance-1",
        "lease_duration_seconds": 120,
        "budget": {
            "total": _vector(100, process_slots=10).as_dict(),
            "interactive_reserve": vector,
            "recovery_reserve": vector,
        },
        "phase_resources": {
            "chat": vector,
            "worker": vector,
            "reviewer": vector,
        },
    }
    validator = Draft202012Validator(schema)
    validator.validate(value)
    value["unknown"] = True
    with pytest.raises(ValidationError):
        validator.validate(value)


def test_global_resource_configuration_quota_extension_roundtrips_and_validates():
    schema = json.loads(
        (
            ROOT / "contracts/product/global-resource-configuration.schema.json"
        ).read_text(encoding="utf-8")
    )
    broker_schema = json.loads(
        (ROOT / "contracts/product/global-resource-broker.schema.json").read_text(
            encoding="utf-8"
        )
    )
    registry = Registry().with_resource(
        "contracts/product/global-resource-broker.schema.json",
        Resource.from_contents(broker_schema, default_specification=DRAFT202012),
    )
    provider_id = "hosted.test"
    empty = ResourceVector(0, 0, 0, 0, 0, {}).as_dict()
    phase = ResourceVector(
        10,
        100,
        1,
        0,
        0,
        {},
        provider_slots_by_provider={provider_id: 1},
    ).as_dict()
    value = {
        "schema_version": 1,
        "broker_id": "agent-rocko.resource/1",
        "owner_instance_id": "instance-1",
        "lease_duration_seconds": 120,
        "budget": {
            "total": ResourceVector(
                100,
                1_000,
                10,
                0,
                0,
                {},
                provider_slots_by_provider={provider_id: 4},
            ).as_dict(),
            "interactive_reserve": phase,
            "recovery_reserve": empty,
        },
        "phase_resources": {
            "chat": phase,
            "worker": phase,
            "reviewer": phase,
        },
        "provider_quota_limits": {
            provider_id: GlobalProviderQuotaLimit(
                GLOBAL_RESOURCE_SCHEMA_VERSION,
                provider_id,
                60_000_000_000,
                100_000,
                1_000_000,
            ).as_dict()
        },
        "provider_cost_microunits_per_token": {provider_id: 5},
    }

    configuration = GlobalResourceConfiguration.from_dict(value)
    assert GlobalResourceConfiguration.from_json(configuration.to_json()) == (
        configuration
    )
    Draft202012Validator(schema, registry=registry).validate(
        configuration.as_dict()
    )


def test_global_resource_configuration_qualifies_component_activity_profiles():
    empty = ResourceVector(0, 0, 0, 0, 0, {})
    total = ResourceVector(
        1_000,
        1_000_000_000,
        8,
        10_000_000,
        10_000_000,
        {},
        network_receive_bytes_per_second=10_000_000,
    )
    phase = ResourceVector(10, 100, 1, 0, 0, {})
    download = ResourceVector(
        10,
        1_000_000,
        0,
        0,
        1_000_000,
        {},
        network_receive_bytes_per_second=1_000_000,
    )
    probe = ResourceVector(100, 64_000_000, 1, 1_000_000, 1_000_000, {})
    release = ResourceVector(10, 1_000_000, 0, 1_000_000, 1_000_000, {})
    value = {
        "schema_version": 1,
        "broker_id": "agent-rocko.resource/1",
        "owner_instance_id": "instance-1",
        "lease_duration_seconds": 120,
        "budget": {
            "total": total.as_dict(),
            "interactive_reserve": phase.as_dict(),
            "recovery_reserve": empty.as_dict(),
        },
        "phase_resources": {
            "chat": phase.as_dict(),
            "worker": phase.as_dict(),
            "reviewer": phase.as_dict(),
        },
        "activity_resources": {
            "component_download": download.as_dict(),
            "component_probe": probe.as_dict(),
            "component_release": release.as_dict(),
        },
    }
    configuration = GlobalResourceConfiguration.from_dict(value)
    assert configuration.activity_resources["component_download"] == download
    assert configuration.activity_resources["component_probe"] == probe
    assert configuration.activity_resources["component_release"] == release
    assert GlobalResourceConfiguration.from_json(configuration.to_json()) == configuration

    invalid = copy.deepcopy(value)
    invalid["activity_resources"]["component_download"] = empty.as_dict()
    with pytest.raises(ValueError, match="network receive"):
        GlobalResourceConfiguration.from_dict(invalid)
