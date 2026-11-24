"""Symbolic submission reaches the existing durable Comfy boundary safely."""

import copy
import threading

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    build_application_service_registry,
)
from agent_rocko.comfy_api import ComfyPrivateApiClient
from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
from agent_rocko.comfy_symbolic_compiler import compile_comfy_symbolic_plan

from .test_comfy_api import _server
from .test_comfy_workflow_runtime import _runtime


SCHEMAS = {
    "EmptyImage": {
        "input": {"required": {
            "width": ["INT", {}], "height": ["INT", {}],
            "batch_size": ["INT", {}], "color": ["INT", {}],
        }},
        "output": ["IMAGE"], "output_name": ["IMAGE"],
    },
    "SaveImage": {
        "input": {"required": {
            "images": ["IMAGE", {}], "filename_prefix": ["STRING", {}],
        }},
        "output": [], "output_node": True,
    },
}
PLAN = {
    "nodes": [
        {"key": "card", "class": "EmptyImage", "params": {
            "width": 512, "height": 512, "batch_size": 1, "color": 2573968,
        }},
        {"key": "save", "class": "SaveImage", "params": {
            "filename_prefix": "agent-rocko/card",
        }},
    ],
    "connections": [{"from": "card.IMAGE", "to": "save.images"}],
}


def _context(event=None):
    return ApplicationServiceContext("symbolic-submit", ApplicationPrincipal.internal(
        "operator-one", ("comfy:invoke",)), cancel_event=event)


def _request(**changes):
    return dict(action="submit", plan=copy.deepcopy(PLAN), operation_id="symbolic-card",
                idempotency_key="symbolic-card", **changes)


def test_symbolic_submission_pins_instance_replays_once_and_preserves_raw_graph(tmp_path, monkeypatch):
    monkeypatch.setattr(ComfyPrivateApiClient, "object_info", lambda _self: copy.deepcopy(SCHEMAS))
    with _server() as (state, port):
        runtime, _directory = _runtime(tmp_path, port)
        registry = build_application_service_registry(build_comfy_application_service_bindings(runtime))
        graph = compile_comfy_symbolic_plan(PLAN, SCHEMAS)["workflow"]
        state.expected_prompt = graph
        # A compile may resolve the default; submission must use that exact ID.
        resolves = []
        resolve = runtime.instances.resolve

        def tracked(instance_id=None):
            resolves.append(instance_id)
            return resolve(instance_id)

        monkeypatch.setattr(runtime.instances, "resolve", tracked)
        request = _request()
        first = registry.invoke("comfy.workflows", _context(), request)
        assert first.ok, first.as_dict()
        assert resolves == [None, "comfyui.fixture"]
        assert registry.invoke("comfy.workflows", _context(), request).result == first.result
        raw = dict(request, workflow=graph)
        del raw["plan"]
        assert registry.invoke("comfy.workflows", _context(), raw).result == first.result
        changed = copy.deepcopy(request)
        changed["plan"]["nodes"][0]["params"]["color"] += 1
        assert registry.invoke("comfy.workflows", _context(), changed).status == 409
        assert state.prompt_count == 1


@pytest.mark.parametrize("changes", [{"plan": None}, {"workflow": {}}, {"plan": []}])
def test_ambiguous_or_invalid_symbolic_input_never_submits(tmp_path, monkeypatch, changes):
    def unexpected_schema(_self):
        pytest.fail("invalid submission must be refused before fetching a schema")

    monkeypatch.setattr(ComfyPrivateApiClient, "object_info", unexpected_schema)
    with _server() as (state, port):
        runtime, _directory = _runtime(tmp_path, port)
        registry = build_application_service_registry(build_comfy_application_service_bindings(runtime))
        request = _request()
        request.update(changes)
        assert registry.invoke("comfy.workflows", _context(), request).status == 400
        assert state.prompt_count == 0


def test_symbolic_submission_refuses_unavailable_instance(tmp_path, monkeypatch):
    monkeypatch.setattr(ComfyPrivateApiClient, "object_info", lambda _self: copy.deepcopy(SCHEMAS))
    with _server() as (state, port):
        runtime, _directory = _runtime(tmp_path, port)
        registry = build_application_service_registry(build_comfy_application_service_bindings(runtime))
        result = registry.invoke("comfy.workflows", _context(), _request(instance_id="other-instance"))
        assert result.status == 409
        assert state.prompt_count == 0


def test_symbolic_submission_rechecks_cancellation_after_compiling(tmp_path, monkeypatch):
    stopped = threading.Event()

    def schema_then_cancel(_self):
        stopped.set()
        return copy.deepcopy(SCHEMAS)

    monkeypatch.setattr(ComfyPrivateApiClient, "object_info", schema_then_cancel)
    with _server() as (state, port):
        runtime, _directory = _runtime(tmp_path, port)
        registry = build_application_service_registry(build_comfy_application_service_bindings(runtime))
        result = registry.invoke("comfy.workflows", _context(stopped), _request())
        assert result.status == 409 and result.error_code == "comfy.cancelled"
        assert state.prompt_count == 0


def test_symbolic_plan_cannot_bypass_omni_bridge_permission(tmp_path, monkeypatch):
    schemas = {"OmniChat": {
        "input": {"required": {
            "model": ["STRING", {}], "worker_id": ["STRING", {}], "prompt": ["STRING", {}],
        }}, "output": ["STRING"], "output_node": True,
    }}
    monkeypatch.setattr(ComfyPrivateApiClient, "object_info", lambda _self: schemas)
    with _server() as (state, port):
        runtime, _directory = _runtime(tmp_path, port)
        registry = build_application_service_registry(build_comfy_application_service_bindings(runtime))
        request = _request()
        request["plan"] = {"nodes": [{"key": "chat", "class": "OmniChat", "params": {
            "model": "minicpm_o", "worker_id": "omni.minicpm_o.fixture", "prompt": "Hello",
        }}], "connections": []}
        result = registry.invoke("comfy.workflows", _context(), request)
        assert result.status == 403, result.as_dict()
        assert state.prompt_count == 0
