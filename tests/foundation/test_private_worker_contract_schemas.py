from __future__ import annotations

import json
import time
from pathlib import Path

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from agent_rocko.distro_containment import DistroProcessContainment
from agent_rocko.private_worker_lifecycle import (
    PrivateWorkerDefinition,
    PrivateWorkerLifecycleAuthority,
    minimax_music3_worker_definition,
    tts_gateway_worker_definition,
)


ROOT = Path(__file__).resolve().parents[2]
CATALOG_PATH = ROOT / "config" / "product" / "private-workers.json"
SCHEMA_ROOT = ROOT / "contracts" / "product"


def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_private_worker_catalog_is_strict_unique_and_matches_runtime_factories():
    catalog_schema = _json(SCHEMA_ROOT / "private-worker-catalog.schema.json")
    lifecycle_schema = _json(
        SCHEMA_ROOT / "private-worker-lifecycle.schema.json"
    )
    Draft202012Validator.check_schema(catalog_schema)
    Draft202012Validator.check_schema(lifecycle_schema)
    catalog = _json(CATALOG_PATH)
    Draft202012Validator(catalog_schema).validate(catalog)
    definitions = tuple(
        PrivateWorkerDefinition.from_dict(worker) for worker in catalog["workers"]
    )
    assert definitions == (
        tts_gateway_worker_definition(18190),
        minimax_music3_worker_definition(18291, resource_governed=True),
    )
    assert len({worker.worker_id for worker in definitions}) == len(definitions)
    assert len({worker.port for worker in definitions}) == len(definitions)
    assert all(worker.port != catalog["public_ingress_port"] for worker in definitions)


def test_runtime_worker_snapshot_matches_published_lifecycle_schema(tmp_path):
    catalog_schema = _json(SCHEMA_ROOT / "private-worker-catalog.schema.json")
    lifecycle_schema = _json(
        SCHEMA_ROOT / "private-worker-lifecycle.schema.json"
    )
    registry = Registry().with_resource(
        catalog_schema["$id"], Resource.from_contents(catalog_schema)
    )
    containment = DistroProcessContainment(
        tmp_path / "containment.sqlite3",
        distro_instance_id="distro-worker-schema-test",
    )
    authority = PrivateWorkerLifecycleAuthority(
        tmp_path / "private-workers.sqlite3",
        containment=containment,
        build_id="build-test",
        instance_id="distro-worker-schema-test",
    )
    snapshot = authority.reserve(
        tts_gateway_worker_definition(18190),
        holder_id="runtime-supervisor",
        operation_id="runtime-tts-engine",
        command_id="reserve-worker-schema-test",
        observed_at_ns=max(time.time_ns(), 1),
    )
    Draft202012Validator(lifecycle_schema, registry=registry).validate(
        snapshot.as_dict()
    )
