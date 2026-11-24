from dataclasses import replace

import pytest

from agent_rocko.inference_model_fleet import InferenceModelFleetError
from agent_rocko.model_provider import ModelMessage, ModelRequest
from .test_inference_model_fleet import (
    _composition, _configuration, _manager, _model_result, _port, _ready_record, fleet_module,
)


def test_oversized_request_cannot_leak_capacity_or_prevent_normal_release(tmp_path, monkeypatch):
    configuration = replace(_configuration(_port()), capacity=1)
    composition = _composition(tmp_path)
    manager = _manager(tmp_path, composition)
    record = _ready_record(configuration)
    manager._save_record(record)
    calls = []

    class Adapter:
        def __init__(self, *args, **kwargs):
            pass

        def execute(self, request, **kwargs):
            calls.append(request)
            return _model_result(request)

    with monkeypatch.context() as patches:
        patches.setattr(manager, "status", lambda *args, **kwargs: {
            "published": True, "active_health": True,
            "worker_generation": record["worker_generation"],
            "configuration_sha256": record["configuration_sha256"],
        })
        patches.setattr(fleet_module, "OpenAICompatibleModelAdapter", Adapter)
        oversized = ModelRequest("oversized", tuple(ModelMessage("user", "x" * (256 * 1024))
                                                    for _ in range(65)), stream=False)
        with pytest.raises(InferenceModelFleetError, match="bound"):
            manager.infer(configuration.route_ref, oversized, idempotency_scope="cleanup")
        assert manager._active_invocations_by_instance.get(configuration.instance_id, 0) == 0
        assert calls == []
        with manager._connection() as connection:
            assert connection.execute("SELECT COUNT(*) FROM inference_model_invocations").fetchone()[0] == 0
        ordinary = ModelRequest("ordinary", (ModelMessage("user", "respond"),), stream=False)
        assert not manager.infer(configuration.route_ref, ordinary, idempotency_scope="cleanup").replayed
        assert calls == [ordinary]
    released = manager.release(configuration.instance_id, idempotency_key="release-after-oversize",
                               operation_id="release-after-oversize", confirmed=True)
    assert released["route"]["state"] == "stopped"
    assert composition[1].active() == ()
