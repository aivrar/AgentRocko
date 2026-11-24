from __future__ import annotations

import json
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    AdmissionClass,
    GlobalResourceRequest,
)
from agent_rocko.mediated_backend_tools import MediatedBackendToolCatalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_tool_contracts import MediatedToolContext
from agent_rocko.mediated_web_requests import (
    MAX_MEDIATED_WEB_RESPONSE_BYTES,
    MediatedWebRequestCancelled,
    MediatedWebRequestError,
    MediatedWebRequestRunner,
    MediatedWebTransportResponse,
    PinnedHttpsWebTransport,
    ReviewedWebTarget,
    ReviewedWebTargetCatalog,
)
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector


ROOT = Path(__file__).resolve().parents[2]
PUBLIC_ADDRESS = "93.184.216.34"


def _vector(*, network_receive: int = 0, network_send: int = 0) -> ResourceVector:
    return ResourceVector(
        cpu_millicores=100,
        ram_bytes=8 * 1024 * 1024,
        process_slots=1,
        io_read_bytes_per_second=0,
        io_write_bytes_per_second=0,
        vram_bytes_by_device={},
        network_receive_bytes_per_second=network_receive,
        network_send_bytes_per_second=network_send,
    )


def _target(**changes) -> ReviewedWebTarget:
    values = {
        "target_id": "search.example",
        "version": "1.0.0",
        "description": "One reviewed provider-neutral search endpoint.",
        "endpoint_url": "https://search.example.test/v1/search",
        "query_parameter": "q",
        "allowed_redirect_hosts": ("search.example.test",),
        "allowed_content_types": ("application/json",),
        "max_response_bytes": 4096,
        "timeout_seconds": 5.0,
        "max_redirects": 0,
    }
    values.update(changes)
    return ReviewedWebTarget(**values)


class _Transport:
    def __init__(self, response: MediatedWebTransportResponse | None = None) -> None:
        self.response = response or MediatedWebTransportResponse(
            200,
            "https://search.example.test/v1/search?q=rocko",
            "application/json",
            b'{"items":[{"title":"Agent Rocko"}]}',
            0,
            (PUBLIC_ADDRESS,),
        )
        self.calls = []

    def fetch(self, target, url, *, cancellation=None):
        self.calls.append((target, url, cancellation))
        return self.response


def _admitted(
    tmp_path: Path,
    *,
    network_receive: int = 1000,
    network_send: int = 1000,
    lease_seconds: int = 120,
):
    total = _vector(network_receive=10_000, network_send=10_000)
    zero = ResourceVector(0, 0, 0, 0, 0, {})
    broker = GlobalResourceBroker(
        tmp_path / "broker.sqlite3",
        ResourceBudget(total, zero, zero),
    )
    now_ns = time.time_ns()
    request = GlobalResourceRequest(
        GLOBAL_RESOURCE_SCHEMA_VERSION,
        "request-web-1",
        "operation-web-1",
        "workload-web-1",
        "tool",
        "capsule-web-1",
        AdmissionClass("batch"),
        _vector(
            network_receive=network_receive,
            network_send=network_send,
        ),
        now_ns,
        lease_seconds * 1_000_000_000,
        500,
        True,
    )
    outcome = broker.admit(request, now_ns=now_ns)
    assert outcome.receipt is not None
    receipt = outcome.receipt
    context = MediatedToolContext(
        tmp_path,
        request.operation_id,
        request.workload_id,
        "invocation-web-1",
        receipt.lease_id,
        receipt.fencing_token,
        now_ns + 1,
    )
    return broker, receipt, context, now_ns


def _validator(name: str) -> Draft202012Validator:
    resources = {}
    schemas = {}
    for path in (ROOT / "contracts" / "product").glob("*.schema.json"):
        schema = json.loads(path.read_text(encoding="utf-8"))
        resource = Resource.from_contents(schema, default_specification=DRAFT202012)
        resources[path.name] = resource
        resources[schema["$id"]] = resource
        schemas[path.name] = schema
    return Draft202012Validator(
        schemas[name],
        registry=Registry().with_resources(resources.items()),
    )


def test_reviewed_target_catalog_and_backend_binding_are_exact_and_schema_valid(
    tmp_path,
):
    target = _target()
    catalog = ReviewedWebTargetCatalog((target,))
    zero = ResourceVector(0, 0, 0, 0, 0, {})
    broker = GlobalResourceBroker(
        tmp_path / "broker.sqlite3",
        ResourceBudget(_vector(network_receive=10, network_send=10), zero, zero),
    )
    runner = MediatedWebRequestRunner(broker, catalog, _Transport())
    binding = runner.binding()

    _validator("mediated-web-request.schema.json").validate(target.as_dict())
    _validator("mediated-web-request.schema.json").validate(catalog.as_dict())
    _validator("mediated-backend-tool-binding.schema.json").validate(binding.as_dict())
    assert binding.definition.implementation_sha256 == runner.configuration_sha256
    assert binding.backend_configuration_sha256 == runner.configuration_sha256
    assert binding.definition.argument_schema["properties"]["target_id"]["enum"] == (
        "search.example",
    )
    registry = default_mediated_tool_registry(
        backend_tool_catalog=MediatedBackendToolCatalog((binding,))
    )
    assert registry.resolve("web.fetch", "1.0.0").definition == binding.definition


def test_web_runner_uses_only_reviewed_query_url_and_closes_exact_h2_activity(tmp_path):
    broker, receipt, context, now_ns = _admitted(tmp_path)
    transport = _Transport()
    runner = MediatedWebRequestRunner(
        broker,
        ReviewedWebTargetCatalog((_target(),)),
        transport,
        clock_ns=lambda: now_ns + 1,
    )

    result = runner(context, {"target_id": "search.example", "query": "rocko & tq"})

    assert transport.calls[0][1] == (
        "https://search.example.test/v1/search?q=rocko+%26+tq"
    )
    assert result["content"] == '{"items":[{"title":"Agent Rocko"}]}'
    assert result["lease_id"] == receipt.lease_id
    assert result["arbitrary_url_used"] is False
    assert result["environment_proxy_used"] is False
    _validator("mediated-web-request.schema.json").validate(result)
    assert broker.activity_bindings(active_only=True) == ()
    activities = broker.activity_bindings()
    assert len(activities) == 1
    assert activities[0].activity_kind == "provider_request"
    assert activities[0].status == "stopped"
    assert broker.lease_view(receipt.lease_id).status == "active"


@pytest.mark.parametrize(
    ("network_receive", "network_send"),
    ((0, 1000), (1000, 0)),
)
def test_web_runner_rejects_missing_h2_network_capacity_before_transport(
    tmp_path,
    network_receive,
    network_send,
):
    broker, _receipt, context, now_ns = _admitted(
        tmp_path,
        network_receive=network_receive,
        network_send=network_send,
    )
    transport = _Transport()
    runner = MediatedWebRequestRunner(
        broker,
        ReviewedWebTargetCatalog((_target(),)),
        transport,
        clock_ns=lambda: now_ns + 1,
    )

    with pytest.raises(MediatedWebRequestError, match="network receive and send"):
        runner(context, {"target_id": "search.example"})
    assert transport.calls == []
    assert broker.activity_bindings() == ()


def test_web_runner_rejects_stale_fence_short_lease_and_pre_cancellation(tmp_path):
    broker, _receipt, context, now_ns = _admitted(tmp_path / "fence")
    transport = _Transport()
    runner = MediatedWebRequestRunner(
        broker,
        ReviewedWebTargetCatalog((_target(),)),
        transport,
        clock_ns=lambda: now_ns + 1,
    )
    with pytest.raises(MediatedWebRequestError, match="exact active H2 lease"):
        runner(
            replace(context, fencing_token=context.fencing_token + 1),
            {"target_id": "search.example"},
        )

    short_broker, _short_receipt, short_context, short_now = _admitted(
        tmp_path / "short",
        lease_seconds=3,
    )
    short_runner = MediatedWebRequestRunner(
        short_broker,
        ReviewedWebTargetCatalog((_target(timeout_seconds=5),)),
        transport,
        clock_ns=lambda: short_now + 1,
    )
    with pytest.raises(MediatedWebRequestError, match="does not cover"):
        short_runner(short_context, {"target_id": "search.example"})

    cancellation = threading.Event()
    cancellation.set()
    with pytest.raises(MediatedWebRequestCancelled, match="before start"):
        runner(
            replace(context, cancellation=cancellation),
            {"target_id": "search.example"},
        )
    assert transport.calls == []


def test_web_runner_revalidates_typed_transport_response_and_closes_activity(tmp_path):
    broker, _receipt, context, now_ns = _admitted(tmp_path)
    response = MediatedWebTransportResponse(
        200,
        "https://search.example.test/v1/search",
        "text/html",
        b"x" * MAX_MEDIATED_WEB_RESPONSE_BYTES,
        0,
        (PUBLIC_ADDRESS,),
    )
    runner = MediatedWebRequestRunner(
        broker,
        ReviewedWebTargetCatalog((_target(max_response_bytes=100),)),
        _Transport(response),
        clock_ns=lambda: now_ns + 1,
    )

    with pytest.raises(MediatedWebRequestError, match="unreviewed content type"):
        runner(context, {"target_id": "search.example"})
    assert broker.activity_bindings(active_only=True) == ()
    assert broker.activity_bindings()[0].status == "stopped"


def test_pinned_https_transport_rejects_private_dns_before_connecting():
    transport = PinnedHttpsWebTransport(
        resolver=lambda _host, _port: ("127.0.0.1",),
    )
    with pytest.raises(MediatedWebRequestError, match="globally routable"):
        transport.fetch(_target(), "https://search.example.test/v1/search")


def test_web_target_rejects_arbitrary_url_and_policy_expansion():
    with pytest.raises(ValueError, match="HTTPS target boundary"):
        _target(endpoint_url="http://search.example.test/v1/search")
    with pytest.raises(ValueError, match="must not contain a query"):
        _target(endpoint_url="https://search.example.test/v1/search?admin=true")
    with pytest.raises(ValueError, match="IP literal"):
        _target(
            endpoint_url="https://93.184.216.34/search",
            allowed_redirect_hosts=("93.184.216.34",),
        )
    with pytest.raises(ValueError, match="max_redirects"):
        _target(max_redirects=4)
