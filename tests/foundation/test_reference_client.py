"""Independent stdlib client checks against the real authenticated ingress."""

from __future__ import annotations

import hashlib
import threading
from pathlib import Path

import pytest

from agent_rocko.api_contracts import build_api_contract_application_service_binding
from agent_rocko.application_services import (
    ApplicationCapabilityStatus,
    ApplicationServiceDefinition,
    ApplicationServiceRegistry,
    ApplicationServiceRoute,
    ApplicationServiceStreamEvent,
)
from agent_rocko.product_application_services import (
    build_core_product_application_services,
)
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.durable_operation_graph import DurableOperationGraphAuthority
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    AdmissionClass,
    GlobalResourceRequest,
)
from agent_rocko.global_work_scheduler import (
    GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
    GlobalScheduledWork,
    GlobalWorkGraph,
)
from agent_rocko.harness_artifacts import ImmutableHarnessArtifactStore
from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.product_operation_contracts import (
    DurableGraphProjectionSource,
    ProductOperationProjectionDirectory,
)
from agent_rocko.resource_contracts import ResourceVector
from agent_rocko.reference_client import (
    AgentRockoClient,
    AgentRockoClientError,
)
from agent_rocko.remote_ingress import RemoteIngressAuthority
from agent_rocko.repository_vertical_slice import RepositoryVerticalSliceOperation
from agent_rocko.contract_spine import SessionIdentity
from agent_rocko.served_ui import make_server


class _RunningServer:
    def __init__(self, server):
        self.server = server
        self.thread = threading.Thread(target=server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        if self.thread.is_alive():
            self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    @property
    def base_url(self):
        host, port = self.server.server_address
        return f"http://{host}:{port}"


def _driver(tmp_path: Path):
    return RepositoryVerticalSliceOperation.create(
        tmp_path / "repository-slice.json",
        SessionIdentity(
            1,
            "agent_rocko",
            "build-reference-client",
            "instance-reference-client",
            "session-reference-client",
        ),
        repository_root=str(tmp_path),
    )


def _operation_directory(tmp_path: Path) -> ProductOperationProjectionDirectory:
    session = SessionIdentity(
        1,
        "agent_rocko",
        "build-reference-client",
        "instance-reference-client",
        "session-operation-client",
    )
    request = GlobalResourceRequest(
        schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
        request_id="request-reference-job",
        operation_id="operation-reference-client",
        workload_id="job-reference-client",
        workload_kind="model",
        owner_instance_id="capsule-reference-client",
        admission_class=AdmissionClass("batch"),
        requested=ResourceVector(100, 1000, 1, 0, 0, {}),
        submitted_at_ns=100,
        lease_duration_ns=10_000,
        priority=100,
        preemptible=True,
    )
    graph = GlobalWorkGraph(
        schema_version=GLOBAL_WORK_GRAPH_SCHEMA_VERSION,
        graph_id="graph-reference-client",
        revision=1,
        items=(GlobalScheduledWork(request, (), 1, ()),),
    )
    authority = DurableOperationGraphAuthority(
        HarnessEventStore(tmp_path / "operation-events.sqlite3"),
        ImmutableHarnessArtifactStore(tmp_path / "operation-artifacts"),
        session=session,
        operation_id="operation-reference-client",
    )
    authority.create(
        graph,
        owner_capsule_id="capsule-reference-client",
        created_at_ns=100,
        command_id="create-reference-operation",
    )
    return ProductOperationProjectionDirectory(
        (DurableGraphProjectionSource(authority),)
    )


def test_client_discovers_contracts_and_resumes_verified_artifact_ranges(tmp_path):
    content = (b"agent-rocko-range-" * 140_000) + b"done"
    store = ProductArtifactStore(tmp_path / "artifacts")
    artifact = store.put_bytes(
        content,
        media_type="application/octet-stream",
        producer="reference-client-test",
    )
    registry = build_core_product_application_services(
        lambda: {"status": "ready", "service_id": "agent_rocko"},
        artifact_store=store,
        additional_bindings=(build_api_contract_application_service_binding(),),
    )
    authority = RemoteIngressAuthority(tmp_path / "remote-ingress.sqlite3")
    token = authority.issue_credential(
        "reference.client",
        "operator-one",
        ("artifacts:read", "capabilities:read", "contracts:read"),
    ).bearer_token
    server = make_server(
        _driver(tmp_path),
        port=0,
        application_services=registry,
        artifact_store=store,
        remote_ingress_authority=authority,
    )

    destination = tmp_path / "downloads" / "artifact.bin"
    destination.parent.mkdir()
    partial = destination.with_name(destination.name + ".part")
    partial.write_bytes(content[:12345])
    with _RunningServer(server) as running:
        client = AgentRockoClient(token, base_url=running.base_url)
        assert token not in repr(client)
        discovery = client.discover(include_unavailable=False)
        discovered = {item["capability_id"] for item in discovery["capabilities"]}
        assert {"artifacts.content", "artifacts.read", "contracts.read"} <= discovered
        assert client.contracts("manifest")["api_version"] == "v1"
        assert (
            client.contracts("schema", schema_id="artifact-range.schema.json")[
                "schema"
            ]["title"]
            == "Agent Rocko bounded artifact range"
        )
        receipt = client.download_artifact(artifact.artifact_id, destination)

    assert receipt.resumed_from_bytes == 12345
    assert receipt.ranges_downloaded == 1
    assert destination.read_bytes() == content
    assert receipt.sha256 == hashlib.sha256(content).hexdigest()
    assert not partial.exists()


def test_client_streams_semantic_events_and_terminal_receipt(tmp_path):
    registry = ApplicationServiceRegistry()

    def stream(_context, _payload, emit):
        assert emit(ApplicationServiceStreamEvent(1, "content.delta", {"text": "a"}))
        assert emit(ApplicationServiceStreamEvent(2, "content.delta", {"text": "b"}))
        return {"finish_reason": "stop"}

    registry.register(
        ApplicationServiceDefinition(
            "harness.chat",
            "Reference client stream fixture.",
            routes=(ApplicationServiceRoute("POST", "/api/v1/harness/chat"),),
            required_scopes=("harness:chat",),
            execution_boundaries=("external_provider",),
            operation_modes=("streaming",),
        ),
        lambda _context, _payload: {},
        lambda: ApplicationCapabilityStatus(
            "harness.chat", "available", "ready", "verified", True
        ),
        stream,
    )
    registry.freeze()
    authority = RemoteIngressAuthority(tmp_path / "remote-ingress.sqlite3")
    token = authority.issue_credential(
        "reference.client", "operator-one", ("harness:chat",)
    ).bearer_token
    server = make_server(
        _driver(tmp_path),
        port=0,
        application_services=registry,
        remote_ingress_authority=authority,
    )

    with _RunningServer(server) as running:
        result = AgentRockoClient(token, base_url=running.base_url).collect_stream(
            "POST", "/api/v1/harness/chat", {"prompt": "hello"}
        )
    assert [event["event_id"] for event in result["events"]] == [1, 2]
    assert result["terminal"]["result"] == {"finish_reason": "stop"}


def test_client_replays_durable_operation_by_generation_and_cursor(tmp_path):
    registry = build_core_product_application_services(
        lambda: {"status": "ready"},
        operation_directory=_operation_directory(tmp_path),
    )
    authority = RemoteIngressAuthority(tmp_path / "remote-ingress.sqlite3")
    token = authority.issue_credential(
        "reference.client", "operator-one", ("operations:read",)
    ).bearer_token
    server = make_server(
        _driver(tmp_path),
        port=0,
        application_services=registry,
        remote_ingress_authority=authority,
    )
    with _RunningServer(server) as running:
        client = AgentRockoClient(token, base_url=running.base_url)
        replay = client.replay_operation("operation-reference-client")
        replacement = client.replay_operation(
            "operation-reference-client", generation="wrong-generation"
        )

    assert replay["snapshot"]["operation_id"] == "operation-reference-client"
    assert len(replay["events"]) == 1
    assert replay["next_cursor"] == 1
    assert len(replacement["events"]) == 1
    assert replacement["generation"] == replay["generation"]


def test_client_rejects_insecure_remote_origin_and_missing_stream_receipt():
    with pytest.raises(ValueError, match="loopback"):
        AgentRockoClient("secret", base_url="http://192.0.2.10:10190")
    with pytest.raises(ValueError, match="origin"):
        AgentRockoClient("secret", base_url="http://127.0.0.1:10190/api")

    client = AgentRockoClient("secret")
    client.stream = lambda *_args, **_kwargs: iter(())
    with pytest.raises(AgentRockoClientError, match="without a receipt"):
        client.collect_stream("GET", "/api/v1/operations/operation-example")
