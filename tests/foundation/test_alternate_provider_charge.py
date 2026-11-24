from pathlib import Path

from agent_rocko.global_resource_broker import GlobalResourceBroker
from agent_rocko.model_provider import ModelMessage, ModelRequest, ModelRoute
from agent_rocko.resource_contracts import ResourceBudget, ResourceVector
from agent_rocko.resource_governed_execution import HarnessResourceGovernor


def _budget(cpu: int = 100) -> ResourceBudget:
    return ResourceBudget(
        ResourceVector(cpu, 0, 10, 0, 0, {}),
        ResourceVector(10, 0, 1, 0, 0, {}),
        ResourceVector(10, 0, 1, 0, 0, {}),
    )


def _model_request(request_id: str = "request-1") -> ModelRequest:
    return ModelRequest(request_id, (ModelMessage("user", "hello"),))


def _phase_vector(provider_slots: dict[str, int]) -> ResourceVector:
    return ResourceVector(
        cpu_millicores=50,
        ram_bytes=0,
        process_slots=1,
        io_read_bytes_per_second=0,
        io_write_bytes_per_second=0,
        vram_bytes_by_device={},
        provider_slots_by_provider=provider_slots,
    )


class _Executor:
    def __init__(self, route: ModelRoute) -> None:
        self.route = route

    def execute(self, request, *, cancellation=None, on_stream_event=None):
        raise AssertionError("resource_request must not execute the model")


def _governor(tmp_path: Path, phase_vector: ResourceVector) -> HarnessResourceGovernor:
    return HarnessResourceGovernor(
        GlobalResourceBroker(tmp_path / "resource.sqlite3", _budget()),
        owner_instance_id="instance-1",
        phase_resources={
            "chat": phase_vector,
            "worker": phase_vector,
            "reviewer": phase_vector,
        },
    )


def _host(vector: ResourceVector) -> tuple:
    return (
        vector.cpu_millicores,
        vector.ram_bytes,
        vector.process_slots,
        vector.io_read_bytes_per_second,
        vector.io_write_bytes_per_second,
        dict(vector.vram_bytes_by_device),
        vector.network_receive_bytes_per_second,
        vector.network_send_bytes_per_second,
    )


def test_remote_alternate_grok_chat_charges_actual_provider_and_keeps_host_fields(
    tmp_path: Path,
) -> None:
    grok = "xai.grok-cli"
    phase_vector = _phase_vector({"openai.codex": 1})
    built = _governor(tmp_path, phase_vector).resource_request(
        _Executor(
            ModelRoute(grok, "https://example.com/grok", "grok", "remote_allowed")
        ),
        _model_request("grok-chat"),
        phase="chat",
        operation_id="chat-operation",
        workload_id="chat-workload",
    )

    assert built.requested.provider_slots_by_provider == {grok: 1}
    assert _host(built.requested) == _host(phase_vector)


def test_remote_preserves_matching_configured_count_above_one(tmp_path: Path) -> None:
    grok = "xai.grok-cli"
    phase_vector = _phase_vector({grok: 2})
    built = _governor(tmp_path, phase_vector).resource_request(
        _Executor(
            ModelRoute(grok, "https://example.com/grok", "grok", "remote_allowed")
        ),
        _model_request("configured-two"),
        phase="chat",
        operation_id="operation-2",
        workload_id="workload-2",
    )

    assert built.requested.provider_slots_by_provider == {grok: 2}


def test_remote_configured_zero_becomes_one(tmp_path: Path) -> None:
    grok = "xai.grok-cli"
    phase_vector = _phase_vector({grok: 0})
    built = _governor(tmp_path, phase_vector).resource_request(
        _Executor(
            ModelRoute(grok, "https://example.com/grok", "grok", "remote_allowed")
        ),
        _model_request("configured-zero"),
        phase="chat",
        operation_id="operation-zero",
        workload_id="workload-zero",
    )

    assert built.requested.provider_slots_by_provider == {grok: 1}


def test_unknown_remote_provider_remains_requested(tmp_path: Path) -> None:
    unknown = "unknown.remote"
    phase_vector = _phase_vector({"openai.codex": 1})
    built = _governor(tmp_path, phase_vector).resource_request(
        _Executor(
            ModelRoute(
                unknown,
                "https://example.com/unknown",
                "unknown",
                "remote_allowed",
            )
        ),
        _model_request("unknown-remote"),
        phase="chat",
        operation_id="operation-unknown",
        workload_id="workload-unknown",
    )

    assert built.requested.provider_slots_by_provider == {unknown: 1}


def test_local_absent_provider_stays_uncharged(tmp_path: Path) -> None:
    phase_vector = _phase_vector({"xai.grok-cli": 1})
    built = _governor(tmp_path, phase_vector).resource_request(
        _Executor(
            ModelRoute(
                "agent-rocko-local",
                "http://127.0.0.1:18500/v1",
                "local-model",
            )
        ),
        _model_request("local-absent"),
        phase="worker",
        operation_id="local-operation",
        workload_id="local-workload",
    )

    assert built.requested.provider_slots_by_provider == {}


def test_local_matching_configured_slot_is_preserved(tmp_path: Path) -> None:
    local_provider = "agent-rocko-local"
    phase_vector = _phase_vector({local_provider: 1})
    built = _governor(tmp_path, phase_vector).resource_request(
        _Executor(
            ModelRoute(
                local_provider,
                "http://127.0.0.1:18500/v1",
                "local-model",
            )
        ),
        _model_request("local-matching"),
        phase="worker",
        operation_id="local-matching-operation",
        workload_id="local-matching-workload",
    )

    assert built.requested.provider_slots_by_provider == {local_provider: 1}
