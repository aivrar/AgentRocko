"""A declared SGLang window cannot bypass the loaded scheduler's limits."""
from dataclasses import replace

import pytest

from agent_rocko.inference_model_fleet import InferenceModelFleetError
from agent_rocko.inference_model_worker import (
    InferenceModelWorkerProtocolError, InferenceModelWorkerSupervisor,
    InferencePrivateClient,
)
from .test_inference_model_fleet import _composition, _manager, _ready_record
from .test_inference_model_worker import _owners, _runtime_and_model
from .test_sglang_inference_contracts import _sglang_config


def _server_info():
    return {
        "status": "ready", "served_model_name": "test/model",
        "context_length": 32768, "max_req_input_len": 32762,
        "max_total_num_tokens": 65536, "max_running_requests": 8,
        "internal_states": [{"effective_max_running_requests_per_dp": 8}],
    }


def test_sglang_scheduler_readback_binds_generation_and_limits_context(tmp_path, monkeypatch):
    config = replace(_sglang_config(), served_model_id="test/model")
    runtime, model = _runtime_and_model(tmp_path, config)
    owner, containment, lifecycle, broker = _owners(tmp_path)
    supervisor = InferenceModelWorkerSupervisor(
        config, runtime=runtime, model=model, cache_root=tmp_path / "cache",
        run_root=tmp_path / "run", log_root=tmp_path / "log", containment=containment,
        worker_lifecycle=lifecycle, resource_broker=broker,
        resource_owner_instance_id=owner, require_linux=False,
    )
    paths = []
    def read(path):
        paths.append(path)
        return _server_info()
    monkeypatch.setattr(supervisor._client, "_get_json", read)
    supervisor._read_context(3)
    observed = supervisor.context_status(generation=3)
    assert paths == ["/server_info"]
    assert observed["request_context_tokens"] == 32762
    assert observed["runtime_capacity"] == 8
    assert observed["runtime_total_token_pool"] == 65536
    assert observed["source"] == "runtime_server_info"
    assert supervisor.context_status(generation=4) is None
    # Discovery and a subsequent model call use the same reduced request limit.
    manager = _manager(tmp_path / "fleet", _composition(tmp_path / "fleet"))
    monkeypatch.setattr(manager, "_record_for_route", lambda _: _ready_record(config))
    monkeypatch.setattr(manager, "status", lambda *a, **kw: {
        "published": True, "worker_generation": 3,
        "request_context_tokens": observed["request_context_tokens"],
    })
    binding = manager.execution_binding(config.route_ref)
    assert binding.context_tokens == 32762
    assert binding.configuration_sha256 == config.semantic_sha256


@pytest.mark.parametrize("field,value", [
    ("status", "starting"), ("served_model_name", "other/model"),
    ("context_length", None), ("context_length", True),
    ("max_req_input_len", 256), ("max_req_input_len", 32769),
    ("max_total_num_tokens", 1024), ("max_total_num_tokens", True),
    ("max_running_requests", 4), ("max_running_requests", True),
    ("internal_states", []),
    ("internal_states", [{"effective_max_running_requests_per_dp": 4}]),
    ("internal_states", [{"effective_max_running_requests_per_dp": True}]),
])
def test_sglang_refuses_unverified_scheduler_identity_and_capacity(monkeypatch, field, value):
    client = InferencePrivateClient(port=18501, served_model_id="test/model")
    monkeypatch.setattr(client, "_get_json", lambda _: {**_server_info(), field: value})
    with pytest.raises(InferenceModelWorkerProtocolError, match="SGLang context readback"):
        client.sglang_context(capacity=8)


@pytest.mark.parametrize("observed", [None, True, 256, 32769])
def test_sglang_execution_binding_refuses_missing_or_inflated_readback(tmp_path, monkeypatch, observed):
    config = _sglang_config()
    manager = _manager(tmp_path, _composition(tmp_path))
    monkeypatch.setattr(manager, "_record_for_route", lambda _: _ready_record(config))
    monkeypatch.setattr(manager, "status", lambda *a, **kw: {
        "published": True, "worker_generation": 1, "request_context_tokens": observed,
    })
    with pytest.raises(InferenceModelFleetError, match="runtime context readback"):
        manager.execution_binding(config.route_ref)
