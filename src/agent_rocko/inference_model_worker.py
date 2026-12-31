"""Owned private-process lifecycle for local inference model servers."""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import signal
import uuid
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, IO

from .bounded_subprocess_output import BoundedSubprocessLogFile
from .distro_containment import ContainedProcessRecord, DistroProcessContainment
from .global_resource_broker import GlobalResourceBroker, GlobalResourceLeaseRejected
from .global_resource_contracts import (
    GLOBAL_RESOURCE_SCHEMA_VERSION,
    GlobalResourceLeaseReceipt,
    GlobalResourceRequest,
)
from .inference_model_contracts import (
    INFERENCE_PRIVATE_HOST,
    InferenceEngineLaunch,
    InferenceModelLaunchConfiguration,
    InferenceResolvedModel,
    InferenceResolvedRuntime,
    compile_inference_engine_launch,
)
from .operation_debug_log import OperationDebugLog
from .inference_model_resolution import validate_inference_load_memory
from .log_failure_note import note_failure
from .private_worker_lifecycle import (
    DEFAULT_PRIVATE_WORKER_HEARTBEAT_SECONDS,
    DEFAULT_PRIVATE_WORKER_LEASE_NS,
    PRIVATE_WORKER_SCHEMA_VERSION,
    PrivateWorkerDefinition,
    PrivateWorkerHeartbeat,
    PrivateWorkerLifecycleAuthority,
    PrivateWorkerSnapshot,
)
from .process_identity import observe_process_identity, process_group_execution_absent
from .runtime_limits import bounded_native_cpu_launch
from .native_component_usage import (
    native_runtime_use_guard, release_native_runtime_use_locked, validate_native_runtime_use,
)
from .resource_contracts import AdmissionClass


INFERENCE_MODEL_WORKER_SCHEMA_VERSION = 1
MAX_INFERENCE_HEALTH_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_INFERENCE_HEALTH_MODELS = 4_096
DEFAULT_INFERENCE_RESOURCE_LEASE_NS = 1_800 * 1_000_000_000
_TERMINAL_STATES = frozenset({"stopped", "failed", "quarantined"})
MAX_STARTUP_RESOURCE_WAIT_SECONDS = 30.0
STARTUP_RESOURCE_RECHECK_SECONDS = 1.0
# localtools1: the whole tools check after a model's start, never longer (one absolute deadline over connect, send and
# read); never more than what is left of the start's own budget less a margin, and skipped when little is left. A
# reasoning model may think first, so the reply room is generous. The reply read is capped.
TOOLS_PROBE_SECONDS = 15.0
TOOLS_PROBE_MARGIN_SECONDS = 5.0
TOOLS_PROBE_MIN_SECONDS = 3.0
TOOLS_PROBE_MAX_TOKENS = 512
TOOLS_PROBE_MAX_REPLY_BYTES = 256 * 1024
_TOOLS_PROBE_NAME = "report_ready"
_TOOLS_PROBE_BODY = {
    "messages": [{"role": "user", "content": (
        "This is a tool-calling check. Call the report_ready tool now with status set to ready. "
        "Do not answer in text; only call the tool.")}],
    "tools": [{"type": "function", "function": {
        "name": _TOOLS_PROBE_NAME, "description": "Report that you are ready. Call it with status ready.",
        "parameters": {"type": "object", "properties": {"status": {"type": "string", "enum": ["ready"]}},
                       "required": ["status"], "additionalProperties": False}}}],
    "tool_choice": "auto", "max_tokens": TOOLS_PROBE_MAX_TOKENS, "temperature": 0, "stream": False,
}
# An OpenAI-style error names the request field it refused in error.param. Only a refusal of the tools field itself is
# a firm "no"; any other 4xx (a small context, an unknown field, a wrong model name) says nothing about tools.
_TOOLS_PARAMS = frozenset({"tools", "tool_choice", "functions", "function_call"})


def local_tool_gate(configuration) -> str | None:
    """localtools1: a firm "no" from AR's own start options, as a route_tools.TOOLS_REASONS code, else None (a tools
    check decides). vLLM and SGLang return tool calls only with a tool-call parser; llama.cpp only with its chat
    template's tool calling (--jinja, engine_options.tool_template). Read from options, never from model names."""
    options = getattr(configuration, "engine_options", None)
    if configuration.engine in ("vllm", "sglang") and getattr(options, "tool_parser", None) is None:
        return "started_without_tool_parser"
    if configuration.engine == "llama_cpp" and getattr(options, "tool_template", False) is not True:
        return "started_without_tool_template"
    return None


def _refused_tools_field(raw: bytes) -> bool:
    try:
        error = json.loads(raw).get("error")
    except (ValueError, UnicodeDecodeError, AttributeError):
        return False
    return isinstance(error, Mapping) and error.get("param") in _TOOLS_PARAMS


# ctxfit1: the context_read row's names for where a window number came from.
_CONTEXT_ROW_SOURCES = {"runtime_props": "props", "runtime_server_info": "server_info",
                        "runtime_health": "health", "runtime_allocation": "allocation"}


_TRANSIENT_STARTUP_PRESSURE = frozenset({
    "host_pressure_cpu", "host_pressure_ram", "host_pressure_commit", "host_pressure_vram",
    "host_pressure_sampling", "host_pressure_loading", "host_pressure_stale",
    "host_pressure_unknown",
})


class InferenceModelWorkerError(RuntimeError):
    """Base error for an AR-owned inference model worker."""


class InferenceModelWorkerConflict(InferenceModelWorkerError):
    """Current durable ownership conflicts with the requested action."""


class InferenceModelWorkerUnavailable(InferenceModelWorkerError):
    """The exact qualified runtime could not become or remain ready."""


class InferenceModelWorkerProtocolError(InferenceModelWorkerError):
    """The private OpenAI-compatible endpoint violated its health contract."""


def _command_id(action: str, *identity: Any) -> str:
    encoded = json.dumps(
        list(identity),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return f"inference-{action}-{hashlib.sha256(encoded).hexdigest()}"


def inference_model_worker_definition(
    configuration: InferenceModelLaunchConfiguration,
) -> PrivateWorkerDefinition:
    """Translate one exact model configuration into the shared H1 contract."""

    if not isinstance(configuration, InferenceModelLaunchConfiguration):
        raise TypeError("configuration must be InferenceModelLaunchConfiguration")
    if not configuration.gpu_uuids:
        placement = ("cpu",)
    elif len(configuration.gpu_uuids) == 1:
        placement = ("dedicated_single_device",)
    else:
        placement = ("tensor_parallel",)
    return PrivateWorkerDefinition(
        schema_version=PRIVATE_WORKER_SCHEMA_VERSION,
        worker_id=configuration.component_id,
        component_id=configuration.component_id,
        capability_id="models.inference",
        host=INFERENCE_PRIVATE_HOST,
        port=configuration.port,
        readiness_kind="http",
        readiness_target="/v1/models",
        warm_policy="on_demand",
        idle_timeout_seconds=None,
        supports_load=True,
        supports_unload=True,
        supports_cancel=False,
        supports_graceful_stop=False,
        supports_hard_release=True,
        supported_placement_families=placement,
        expected_output_kinds=("text", "tool_call"),
        declared_blockers=(),
    )


class InferencePrivateClient:
    """Small bounded client for one loopback OpenAI-compatible model endpoint."""

    def __init__(self, *, port: int, served_model_id: str, require_sglang_warmup: bool = False, specialized_health: str | None = None) -> None:
        if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
            raise ValueError("port is invalid")
        if not isinstance(served_model_id, str) or not served_model_id:
            raise ValueError("served_model_id is invalid")
        if type(require_sglang_warmup) is not bool:
            raise ValueError("require_sglang_warmup must be boolean")
        self.port = port
        self.served_model_id = served_model_id
        self.require_sglang_warmup = require_sglang_warmup
        if specialized_health not in {None, "exllamav3", "ninfer", "strata", "tqllm", "magnitude"}:
            raise ValueError("unsupported specialized health protocol")
        self.specialized_health = specialized_health

    @property
    def endpoint(self) -> str:
        return f"http://{INFERENCE_PRIVATE_HOST}:{self.port}"

    def _get_json(self, path: str, *, timeout_seconds: float = 5.0, allow_empty: bool = False) -> Mapping[str, Any]:
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not 0 < float(timeout_seconds) <= 60
        ):
            raise ValueError("timeout_seconds must be within (0, 60]")
        connection = http.client.HTTPConnection(
            INFERENCE_PRIVATE_HOST,
            self.port,
            timeout=float(timeout_seconds),
        )
        try:
            connection.request(
                "GET",
                path,
                headers={"Accept": "application/json", "Connection": "close"},
            )
            response = connection.getresponse()
            if response.status != 200:
                response.read(min(MAX_INFERENCE_HEALTH_RESPONSE_BYTES, 64 * 1024))
                raise InferenceModelWorkerProtocolError(
                    f"private model endpoint returned HTTP {response.status}"
                )
            body = response.read(MAX_INFERENCE_HEALTH_RESPONSE_BYTES + 1)
        finally:
            connection.close()
        if len(body) > MAX_INFERENCE_HEALTH_RESPONSE_BYTES:
            raise InferenceModelWorkerProtocolError(
                "private model health response exceeds its bound"
            )
        if allow_empty and not body:
            return {}
        try:
            payload = json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise InferenceModelWorkerProtocolError(
                "private model health response is not valid JSON"
            ) from error
        if not isinstance(payload, Mapping):
            raise InferenceModelWorkerProtocolError(
                "private model health response must be an object"
            )
        return payload

    def llama_context(self, *, capacity: int, require_vision: bool = False) -> Mapping[str, Any]:
        payload = self._get_json("/props")
        settings = payload.get("default_generation_settings")
        slot_context = settings.get("n_ctx") if isinstance(settings, Mapping) else None
        slots = payload.get("total_slots")
        if (
            isinstance(slot_context, bool)
            or not isinstance(slot_context, int)
            or not 512 <= slot_context <= 2_097_152
            or isinstance(slots, bool)
            or not isinstance(slots, int)
            or slots != capacity
        ):
            raise InferenceModelWorkerProtocolError(
                "llama.cpp context readback has invalid context or differs from reserved capacity"
            )
        modalities = payload.get("modalities")
        vision = isinstance(modalities, Mapping) and modalities.get("vision") is True
        if require_vision and not vision:
            raise InferenceModelWorkerProtocolError("llama.cpp did not verify vision support for the bound projector")
        result = {"runtime_slot_context_tokens": slot_context, "runtime_capacity": slots}
        if require_vision:
            result["runtime_vision"] = True
        return result

    def sglang_context(self, *, capacity: int) -> Mapping[str, Any]:
        """Read the pinned server's resolved settings and scheduler limits.

        The token pool is shared: it does not promise every concurrent request
        can fill its whole context at once. Do not divide the request limit by
        capacity or publish a larger window than the scheduler can accept.
        """
        payload = self._get_json("/server_info")
        context = payload.get("context_length")
        input_limit = payload.get("max_req_input_len")
        pool = payload.get("max_total_num_tokens")
        slots = payload.get("max_running_requests")
        states = payload.get("internal_states")
        effective = (states[0].get("effective_max_running_requests_per_dp")
                     if isinstance(states, list) and len(states) == 1
                     and isinstance(states[0], Mapping) else None)
        if (payload.get("status") != "ready"
                or payload.get("served_model_name") != self.served_model_id
                or type(context) is not int or not 512 <= context <= 2_097_152
                or type(input_limit) is not int or not min(512, max(1, context - 16)) <= input_limit <= context
                or type(pool) is not int or not input_limit <= pool <= 2_097_152 * 256
                or type(slots) is not int or slots != capacity
                or type(effective) is not int or effective < capacity):
            raise InferenceModelWorkerProtocolError(
                "SGLang context readback has invalid scheduler limits or differs from the reserved model/capacity"
            )
        return {"runtime_slot_context_tokens": min(context, input_limit),
                "runtime_capacity": slots, "runtime_total_token_pool": pool}

    def models(self, *, timeout_seconds: float = 5.0) -> Mapping[str, Any]:
        if self.require_sglang_warmup:
            # /v1/models and scheduler metadata exist before SGLang finishes
            # its startup warmup. /health stays 503 until that boundary passes.
            self._get_json("/health", timeout_seconds=timeout_seconds, allow_empty=True)
        if self.specialized_health == "magnitude":
            instances = self._get_json("/api/v1/instances", timeout_seconds=timeout_seconds).get("instances")
            if (not isinstance(instances, list) or len(instances) != 1
                    or instances[0].get("modelId") != self.served_model_id
                    or instances[0].get("lifecycle", {}).get("_tag") != "Ready"):
                raise InferenceModelWorkerProtocolError("Magnitude selected instance is not ready")
        elif self.specialized_health is not None:
            health = self._get_json("/health", timeout_seconds=timeout_seconds)
            expected = "healthy" if self.specialized_health == "exllamav3" else "ok"
            if (health.get("status") != expected or health.get("issues")
                    or (self.specialized_health == "strata" and health.get("loaded") is not True)):
                raise InferenceModelWorkerProtocolError("specialized runtime has not completed healthy model startup")
            if self.specialized_health == "tqllm" and health.get("fit") != "":
                raise InferenceModelWorkerProtocolError("tqLLM changed the requested memory/context profile; review before use")
        payload = self._get_json("/v1/models", timeout_seconds=timeout_seconds)
        data = payload.get("data")
        if not isinstance(data, list) or len(data) > MAX_INFERENCE_HEALTH_MODELS:
            raise InferenceModelWorkerProtocolError(
                "private model health data is invalid or exceeds its bound"
            )
        model_ids = []
        for index, item in enumerate(data):
            if not isinstance(item, Mapping) or not isinstance(item.get("id"), str):
                raise InferenceModelWorkerProtocolError(
                    f"private model health data[{index}] has no string id"
                )
            model_ids.append(item["id"])
        if self.served_model_id not in model_ids:
            raise InferenceModelWorkerProtocolError(
                "private model endpoint does not advertise the reserved model id"
            )
        return {"object": payload.get("object"), "model_ids": tuple(model_ids)}

    def tools_probe(self, *, timeout_seconds: float = TOOLS_PROBE_SECONDS) -> tuple[str | None, str]:
        """localtools1: one small tool request to this loopback server, all of it (connect, send, every read) inside one
        absolute deadline, the reply capped. Returns (kept, seen): kept is "probe_called_tool", "probe_refused_tools"
        (the server refused the tools field itself) or None (unknown: nothing is kept); seen is a short code for the
        row. No tool runs: AR only reads the reply."""
        if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)) or not 0 < timeout_seconds <= 60:
            raise ValueError("timeout_seconds must be within (0, 60]")
        body = json.dumps({"model": self.served_model_id, **_TOOLS_PROBE_BODY}, separators=(",", ":")).encode("utf-8")
        sent = self._probe_post(body, timeout_seconds)
        if isinstance(sent, str):
            return None, sent
        status, raw = sent
        return _tools_reply(status, raw)

    def thinking_send(self, form, *, timeout_seconds, tags=None, tools=False):
        """thinkfit1 (F3): one probe body to this loopback server, as it is (form None) or with one thinking form, all of
        it inside one absolute deadline. tools=True repeats the tools check with the form (True when it still called
        the tool). Otherwise a model_thinking.ProbeReply from the reported thinking tokens."""
        from .model_provider import _reasoning_summary
        from .model_thinking import PROBE_PROMPT, PROBE_TOKENS, ProbeReply, apply_form, probe_reply
        if tools:
            payload = {"model": self.served_model_id, **_TOOLS_PROBE_BODY}
        else:
            payload = {"model": self.served_model_id, "messages": [{"role": "user", "content": PROBE_PROMPT}],
                       "max_tokens": PROBE_TOKENS, "temperature": 0, "stream": False}
        if form is not None:
            payload = apply_form(payload, form, tags)
        sent = self._probe_post(json.dumps(payload, separators=(",", ":")).encode("utf-8"), timeout_seconds)
        if tools:
            return not isinstance(sent, str) and _tools_reply(*sent)[0] == "probe_called_tool"
        if isinstance(sent, str):
            return ProbeReply("time_up" if sent == "time_up" else "no_answer")
        status, raw = sent
        if status in (400, 422):
            return ProbeReply("refused")
        if status != 200:
            return ProbeReply("no_answer")
        try:
            reply = json.loads(raw)
            choice = reply["choices"][0]
            message = choice["message"]
            usage = reply.get("usage") or {}
            details = usage.get("completion_tokens_details") or {}
            tokens = details.get("reasoning_tokens")
        except (ValueError, UnicodeDecodeError, KeyError, IndexError, TypeError, AttributeError):
            return ProbeReply("no_answer")
        refusal = message.get("refusal")
        finish = choice.get("finish_reason")
        if (isinstance(refusal, str) and refusal.strip()) or finish not in ("stop", "tool_calls", "length"):
            return ProbeReply("cut")  # Codex 1: a refused or otherwise ended reply shows nothing that counts.
        # probefit1: the reply's own reasoning fields count as its shown thinking (the provider's one measure of them).
        measured = probe_reply(message.get("content"), message.get("tool_calls"), tokens, declared=tags,
                               field_chars=_reasoning_summary(message).get("chars"))
        # Codex 1: one cut by its length keeps what it showed; the probe decides what that can tell.
        from dataclasses import replace
        return replace(measured, status="cut") if finish == "length" else measured

    def _probe_post(self, body, timeout_seconds):
        """(status, raw) of one capped POST to /v1/chat/completions inside one absolute deadline, or a short code:
        "time_up", "no_answer", "reply_too_large"."""
        if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)) or not 0 < timeout_seconds <= 60:
            raise ValueError("timeout_seconds must be within (0, 60]")
        deadline = time.monotonic() + float(timeout_seconds)

        def left():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("tools check time is up")
            return remaining
        connection = http.client.HTTPConnection(INFERENCE_PRIVATE_HOST, self.port, timeout=left())
        try:
            connection.connect()
            sock = connection.sock  # kept: http.client lets go of it once a closing reply starts
            sock.settimeout(left())
            connection.request("POST", "/v1/chat/completions", body=body, headers={
                "Content-Type": "application/json", "Accept": "application/json", "Connection": "close"})
            sock.settimeout(left())
            response = connection.getresponse()
            status, parts, size = response.status, [], 0
            while not response.isclosed():  # closed once the whole body is read
                sock.settimeout(left())
                part = response.read1(64 * 1024) if hasattr(response, "read1") else response.read(64 * 1024)
                if not part:
                    break
                size += len(part)
                if size > TOOLS_PROBE_MAX_REPLY_BYTES:
                    return "reply_too_large"
                parts.append(part)
                left()
            raw = b"".join(parts)
        except TimeoutError:
            return "time_up"
        except (OSError, http.client.HTTPException):
            return "no_answer"
        finally:
            connection.close()
        return status, raw

    def ready(self) -> bool:
        try:
            self.models()
        except (InferenceModelWorkerError, OSError, TimeoutError):
            return False
        return True


def _in_line(supervisor, generation, run, *, wait, failed):
    """thinkfit1 (Codex 1): one start check sent to an AR engine through the scheduling of the fleet that owns it
    (supervisor._probe_line: a slot like any request, in the route's line behind protected calls, pinned to this
    generation; wait=True also waits for the route to be published). A bare supervisor has no fleet and so nothing to
    share its engine with: the check goes at once. A changed or stopped route, or any failure, gives `failed`."""
    line = getattr(supervisor, "_probe_line", None)
    if line is None:
        return run()
    try:
        return line(generation, run, wait=wait, stopped=lambda: supervisor._startup_stop_requested.is_set())
    except Exception as noted:
        # A route that changed, stopped or was busy ends its check by a cancelled or busy provider code: normal.
        if getattr(noted, "code", None) not in ("cancelled", "capacity_exhausted"):
            note_failure("inference.worker.start_check_failed",
                         "A start check of a local model could not run; the check gave no answer.",
                         component="inference.model_worker", error=noted, code="start_check_raised",
                         correlation={"instance_id": getattr(getattr(supervisor, "configuration", None),
                                                             "instance_id", None)},
                         generation=generation)
        return failed


def _tools_reply(status, raw):
    """localtools1: (kept, seen) of one tools check reply (moved out of tools_probe unchanged)."""
    if 400 <= status < 500:
        return ("probe_refused_tools", "refused_tools") if _refused_tools_field(raw) else (None, "http_4xx")
    if status != 200:
        return None, "http_other"
    try:
        payload = json.loads(raw)
        choice = payload["choices"][0]
        message = choice["message"]
    except (ValueError, UnicodeDecodeError, KeyError, IndexError, TypeError):
        return None, "unreadable"
    if not isinstance(choice, Mapping) or not isinstance(message, Mapping):
        return None, "unreadable"
    calls = message.get("tool_calls")
    if not calls:
        return None, "cut_off" if choice.get("finish_reason") == "length" else "plain_text"
    for call in calls if isinstance(calls, list) else ():
        function = call.get("function") if isinstance(call, Mapping) else None
        if not isinstance(function, Mapping) or function.get("name") != _TOOLS_PROBE_NAME:
            continue
        try:
            arguments = json.loads(function.get("arguments") or "")
        except (TypeError, ValueError):
            continue
        if isinstance(arguments, Mapping):
            return "probe_called_tool", "called_tool"
    return None, "bad_call"


class InferenceModelWorkerSupervisor:
    """Own one exact engine process, H1 listener generation, and H2 lease."""

    def __init__(
        self,
        configuration: InferenceModelLaunchConfiguration,
        *,
        runtime: InferenceResolvedRuntime,
        model: InferenceResolvedModel,
        cache_root: str | Path,
        run_root: str | Path,
        log_root: str | Path,
        containment: DistroProcessContainment,
        worker_lifecycle: PrivateWorkerLifecycleAuthority,
        resource_broker: GlobalResourceBroker,
        resource_owner_instance_id: str,
        operation_log: OperationDebugLog | None = None,
        startup_timeout_seconds: float = 1_800.0,
        require_linux: bool = True,
        resource_lease_duration_ns: int = DEFAULT_INFERENCE_RESOURCE_LEASE_NS,
        native_runtime_use: Mapping[str, Any] | None = None,
        expected_launch_contract_sha256: str | None = None,
        expected_worker_generation: int | None = None,
    ) -> None:
        if not isinstance(configuration, InferenceModelLaunchConfiguration):
            raise TypeError("configuration must be InferenceModelLaunchConfiguration")
        if not isinstance(runtime, InferenceResolvedRuntime):
            raise TypeError("runtime must be InferenceResolvedRuntime")
        if not isinstance(model, InferenceResolvedModel):
            raise TypeError("model must be InferenceResolvedModel")
        if not isinstance(containment, DistroProcessContainment):
            raise TypeError("containment must be DistroProcessContainment")
        if not isinstance(worker_lifecycle, PrivateWorkerLifecycleAuthority):
            raise TypeError("worker_lifecycle must be PrivateWorkerLifecycleAuthority")
        if worker_lifecycle.containment is not containment:
            raise ValueError("worker lifecycle and supervisor must share containment")
        if not isinstance(resource_broker, GlobalResourceBroker):
            raise TypeError("resource_broker must be GlobalResourceBroker")
        if not isinstance(resource_owner_instance_id, str) or not resource_owner_instance_id:
            raise ValueError("resource_owner_instance_id is invalid")
        if operation_log is not None and not isinstance(operation_log, OperationDebugLog):
            raise TypeError("operation_log must be OperationDebugLog or null")
        if (
            isinstance(startup_timeout_seconds, bool)
            or not isinstance(startup_timeout_seconds, (int, float))
            or not 1 <= float(startup_timeout_seconds) <= 7_200
        ):
            raise ValueError("startup_timeout_seconds must be within [1, 7200]")
        if not isinstance(require_linux, bool):
            raise TypeError("require_linux must be boolean")
        if (
            isinstance(resource_lease_duration_ns, bool)
            or not isinstance(resource_lease_duration_ns, int)
            or resource_lease_duration_ns <= 0
        ):
            raise ValueError("resource_lease_duration_ns must be positive")
        if expected_launch_contract_sha256 is not None and (
                not isinstance(expected_launch_contract_sha256, str)
                or len(expected_launch_contract_sha256) != 64
                or any(c not in "0123456789abcdef" for c in expected_launch_contract_sha256)):
            raise ValueError("invalid expected launch contract")
        if expected_worker_generation is not None and (type(expected_worker_generation) is not int or expected_worker_generation < 1):
            raise ValueError("invalid expected worker generation")
        self._expected_launch_contract_sha256 = expected_launch_contract_sha256
        self._expected_worker_generation = expected_worker_generation
        self._bound_launch_identity: tuple[int, str] | None = None
        self.configuration = configuration
        self.runtime = runtime
        self.native_runtime_use = (None if native_runtime_use is None else
                                   validate_native_runtime_use(dict(native_runtime_use)))
        if self.native_runtime_use is not None and (
                self.native_runtime_use["configuration_sha256"] != configuration.semantic_sha256
                or self.native_runtime_use["runtime_identity_sha256"] != runtime.runtime_identity_sha256
                or self.native_runtime_use["component_id"] != runtime.component_id
                or self.native_runtime_use["install_root"] != str(runtime.native_component_root)):
            raise InferenceModelWorkerConflict("native runtime use differs from this worker")
        self.model = model
        self.cache_root = Path(cache_root).resolve(strict=False)
        self.run_root = Path(run_root).resolve(strict=False)
        self.log_root = Path(log_root).resolve(strict=False)
        self.containment = containment
        self.worker_lifecycle = worker_lifecycle
        self.resource_broker = resource_broker
        self.resource_owner_instance_id = resource_owner_instance_id
        self.operation_log = operation_log
        self.startup_timeout_seconds = float(startup_timeout_seconds)
        self.startup_listener_lease_duration_ns = max(
            DEFAULT_PRIVATE_WORKER_LEASE_NS,
            int(self.startup_timeout_seconds * 1_000_000_000)
            + DEFAULT_PRIVATE_WORKER_LEASE_NS,
        )
        self.require_linux = require_linux
        self.resource_lease_duration_ns = resource_lease_duration_ns
        self._client = InferencePrivateClient(
            port=configuration.port,
            served_model_id=configuration.served_model_id,
            require_sglang_warmup=configuration.engine == "sglang",
            specialized_health=configuration.engine if configuration.engine in {"exllamav3", "ninfer", "strata", "tqllm", "magnitude"} else None,
        )
        self._process: subprocess.Popen[bytes] | None = None
        self._contained_record: ContainedProcessRecord | None = None
        self._worker_snapshot: PrivateWorkerSnapshot | None = None
        self._resource_receipt: GlobalResourceLeaseReceipt | None = None
        self._model_load_phase_token: str | None = None
        self._resource_process_bound = False
        self._resource_launch_guard_id: str | None = None
        self._resource_process_identity: tuple[int, str] | None = None
        self._resource_release_error: str | None = None
        self._heartbeat: PrivateWorkerHeartbeat | None = None
        self._lifecycle_sequence = 0
        self._lifecycle_lock = threading.RLock()
        self._startup_stop_requested = threading.Event()
        self._startup_attempt_lock = threading.Lock()
        self._context_readback: dict[str, Any] | None = None
        self._tools_checked_generation: int | None = None
        self._context_row_generation: int | None = None
        self._startup_deadline: float | None = None
        self._resource_lock = threading.RLock()
        self._child_log_stream: IO[bytes] | None = None
        self._engine_log = BoundedSubprocessLogFile(
            self.log_root / "inference" / f"{configuration.instance_id}.engine.log"
        )

    @property
    def worker_id(self) -> str:
        return self.configuration.component_id

    @property
    def endpoint(self) -> str:
        return self._client.endpoint

    def _read_context(self, generation: int) -> None:
        if self.configuration.engine == "llama_cpp":
            observed = self._client.llama_context(capacity=self.configuration.capacity, require_vision=self.configuration.projector_binding is not None)
            source = "runtime_props"
        elif self.configuration.engine == "magnitude":
            instances = self._client._get_json("/api/v1/instances", timeout_seconds=5.0).get("instances")
            if not isinstance(instances, list) or len(instances) != 1:
                raise InferenceModelWorkerProtocolError("Magnitude instance allocation is unavailable")
            instance = instances[0]
            allocation = instance.get("lifecycle", {}).get("allocation", {})
            expected = "cuda:" + self.configuration.gpu_uuids[0].removeprefix("GPU-")
            if (instance.get("modelId") != self.configuration.served_model_id
                    or instance.get("lifecycle", {}).get("_tag") != "Ready"):
                raise InferenceModelWorkerProtocolError("Magnitude context/GPU allocation differs from its reservation")
            from .native_inference_launcher import validate_magnitude_allocation
            try:
                context = validate_magnitude_allocation(allocation, expected_gpu=expected,
                    vram_bytes=self.configuration.resource_request.vram_bytes_by_device[self.configuration.gpu_uuids[0]],
                    ram_bytes=self.configuration.resource_request.ram_bytes)
            except ValueError as error:
                raise InferenceModelWorkerProtocolError("Magnitude context/memory allocation differs from its reservation: " + str(error)) from error
            observed = {"runtime_slot_context_tokens": context,
                        "runtime_capacity": self.configuration.capacity,
                        "capacity_source": "host_admission_limit", "runtime_total_token_pool": None}
            source = "runtime_allocation"
        elif self.configuration.engine == "strata":
            health = self._client._get_json("/health", timeout_seconds=5.0)
            context = health.get("max_context")
            if (health.get("loaded") is not True or health.get("model") != self.configuration.served_model_id
                    or type(context) is not int or context < 512):
                raise InferenceModelWorkerProtocolError("Strata runtime context readback is invalid")
            slots = health.get("total_slots") or health.get("parallel_slots")
            if type(slots) is not int or slots < 1:
                try:
                    props = self._client._get_json("/props", timeout_seconds=5.0)
                    slots = props.get("total_slots")
                except Exception:
                    slots = None
            if type(slots) is not int or not 1 <= slots <= 8:
                slots = 1
            observed = {"runtime_slot_context_tokens": context, "runtime_capacity": slots,
                        "runtime_total_token_pool": context * slots}
            source = "runtime_health"
        elif self.configuration.engine == "sglang":
            observed = self._client.sglang_context(capacity=self.configuration.capacity)
            source = "runtime_server_info"
        else:
            # ctxfit1: nothing is read from this engine; the row says so (source "configured").
            self._context_row(generation, "configured", None, self.configuration.capacity,
                              self.configuration.request_context_tokens)
            return
        self._context_readback = {
            **observed,
            "generation": generation,
            "source": source,
            "request_context_tokens": min(
                self.configuration.request_context_tokens,
                observed["runtime_slot_context_tokens"],
            ),
        }
        self._context_row(generation, _CONTEXT_ROW_SOURCES[source], observed["runtime_slot_context_tokens"],
                          observed.get("runtime_capacity"), self._context_readback["request_context_tokens"])

    def _context_row(self, generation, source, server_window, slots, request_tokens) -> None:
        """ctxfit1: once per generation, a durable row of the window AR read at ready or adopt and the one it uses per
        request (per sequence). Numbers only: no path, address or model file name. It never stops a start."""
        if getattr(self, "_context_row_generation", None) == generation:
            return
        self._context_row_generation = generation
        try:
            self._emit(level="INFO", event_type="inference.worker.context_read",
                       message=("This local model's context window was read from its server at its start."
                                if source != "configured" else
                                "This engine gives no context readback; AR uses the configured window."),
                       details={"engine": self.configuration.engine, "source": source,
                                "server_window": server_window,
                                "server_window_is": None if server_window is None else "per_sequence",
                                "sequences": slots,
                                "request_context_tokens": request_tokens, "generation": generation,
                                "configuration_sha256": self.configuration.semantic_sha256},
                       outcome="observed", durable=True)
        except Exception:
            pass

    def _start_thinking_check(self) -> None:
        """thinkfit1 (F3): the thinking probe of this generation on a background thread, so no start waits on it."""
        try:
            snapshot = self._worker_snapshot
            generation = None if snapshot is None else snapshot.generation
            if generation is None or getattr(self, "_thinking_checked_generation", None) == generation:
                return
            self._thinking_checked_generation = generation
            threading.Thread(target=self._learn_thinking, args=(generation,), name="engine-thinking-check",
                             daemon=True).start()
        except Exception as noted:
            note_failure("inference.worker.thinking_check_start_failed",
                         "A local model's thinking check could not be started; its thinking switch stays unknown.",
                         component="inference.model_worker", error=noted, code="thinking_thread_failed",
                         correlation={"instance_id": getattr(getattr(self, "configuration", None),
                                                             "instance_id", None)})

    def _learn_thinking(self, generation) -> None:
        """thinkfit1 (F3): once per configuration, whether this engine honours a per-request thinking switch, from the
        thinking tokens its server reports, else the thinking its replies show (probefit1; model_thinking.probe_thinking). Each call's time comes from its reply size
        (model_thinking.probe_seconds). A stop or a new generation during it discards the answer. Never fails a start."""
        try:
            from .model_request_context import _limits_root
            from .model_provider import ModelRoute
            from .model_thinking import FORM_WORDS, ProbeReply, keep_known, needs_probe, probe_seconds, probe_thinking
            from .route_tools import local_tools_key, record_thinking, thinking_verdict
            root = _limits_root()
            key = local_tools_key(self.configuration.semantic_sha256)
            kept = None if root is None else thinking_verdict(root, key)
            if root is None or not needs_probe(kept):
                return
            seconds = probe_seconds(ModelRoute("agent-rocko-local", f"http://127.0.0.1:{self._client.port}/v1",
                                               self._client.served_model_id, "local_only"))
            started = time.monotonic()
            # Each call waits for the published route and takes a slot like any request (Codex 1).
            verdict, seen = probe_thinking(
                lambda form: _in_line(self, generation, lambda: self._client.thinking_send(form, timeout_seconds=seconds),
                                      wait=True, failed=ProbeReply("no_answer")),
                tags=None, tools_send=None)  # AR's engines declare no thinking tags, so no prefill way here.
            current = self._worker_snapshot
            if current is None or current.generation != generation or self._startup_stop_requested.is_set():
                verdict, seen = None, "discarded_restarted"
            verdict = keep_known(verdict, kept)  # Codex 3
            if verdict is not None:
                record_thinking(root, key, verdict, self.configuration.semantic_sha256)
            off = None if verdict is None else verdict["off_form"]
            self._emit(level="INFO", event_type="inference.worker.thinking_probed",
                       message=("This local model's thinking switch was checked once after its start: "
                                + {"off": "thinking turns off with " + FORM_WORDS.get(off or "", "a form"),
                                   "lower": "no form turned thinking off; one lowered it",
                                   "none_honoured": "no form changed its thinking",
                                   "no_thinking": "it did not think on a short check",
                                   "unreported": "its server shows no thinking, neither a token count nor a "
                                                 "reasoning field, so nothing could be decided"
                                   }[verdict["state"]] + "." if verdict is not None else
                                "This local model's thinking check did not finish; it is checked again at its next "
                                "start."),
                       details={"state": None if verdict is None else verdict["state"], "off_form": off,
                                "low_form": None if verdict is None else verdict["low_form"],
                                "seen": seen if verdict is None else verdict["seen"],
                                "baseline_tokens": None if verdict is None else verdict["baseline_tokens"],
                                "measure": None if verdict is None else verdict["measure"],
                                "seconds": round(time.monotonic() - started, 2), "generation": generation,
                                "configuration_sha256": self.configuration.semantic_sha256},
                       outcome="succeeded" if verdict is not None else "unknown", durable=True)
        except Exception as noted:
            note_failure("inference.worker.thinking_check_failed",
                         "A local model's thinking check ended with an error; the start itself is unaffected.",
                         component="inference.model_worker", error=noted, code="thinking_check_raised",
                         correlation={"instance_id": getattr(getattr(self, "configuration", None),
                                                             "instance_id", None)})
            # A thinking check never stops a start.

    def _learn_tools(self, *, budget_seconds: float | None = None) -> None:
        """localtools1: after a start or adopt, with the lifecycle lock released, find out once per generation whether
        this model takes tool calls. A kept answer (route_tools, by this configuration's semantic_sha256) needs no
        check; options that rule tools out need none. The check takes at most TOOLS_PROBE_SECONDS, never more than
        budget_seconds less a margin, and is skipped when that leaves too little. A stop or a new generation during it
        discards the answer. Only "yes" or a server's refusal of the tools field is kept; anything else is "unknown",
        asked again at the next start. It never fails or stops a start."""
        try:
            snapshot = self._worker_snapshot
            generation = None if snapshot is None else snapshot.generation
            if generation is None or self._tools_checked_generation == generation:
                return
            self._tools_checked_generation = generation
            if local_tool_gate(self.configuration) is not None:
                return
            from .model_request_context import _limits_root
            from .route_tools import local_tools_key, record_tools, tools_verdict
            root = _limits_root()
            key = local_tools_key(self.configuration.semantic_sha256)
            if root is None or tools_verdict(root, key) is not None:
                return
            seconds = TOOLS_PROBE_SECONDS
            if budget_seconds is not None:
                seconds = min(seconds, budget_seconds - TOOLS_PROBE_MARGIN_SECONDS)
            started = time.monotonic()
            if seconds < TOOLS_PROBE_MIN_SECONDS:
                kept, seen = None, "skipped_no_time"
            else:
                # Inside its start, before the route is published, so no request can share the engine (Codex 1).
                kept, seen = _in_line(self, generation, lambda: self._client.tools_probe(timeout_seconds=seconds),
                                      wait=False, failed=(None, "route_changed"))
            current = self._worker_snapshot
            if (current is None or current.generation != generation or self._startup_stop_requested.is_set()):
                kept, seen = None, "discarded_restarted"
            if kept is not None:
                record_tools(root, key, kept, self.configuration.semantic_sha256)
            verdict = "unknown" if kept is None else "yes" if kept == "probe_called_tool" else "no"
            self._emit(level="INFO", event_type="inference.worker.tools_probed",
                       message=("This local model's tool calling was checked once after its start."
                                if kept is not None else
                                "This local model's tools check gave no answer to keep; it is checked again at its "
                                "next start."),
                       details={"verdict": verdict, "seen": seen, "seconds": round(time.monotonic() - started, 2),
                                "generation": generation, "configuration_sha256": self.configuration.semantic_sha256},
                       outcome="succeeded" if kept is not None else "unknown", durable=True)
        except Exception as noted:
            note_failure("inference.worker.tools_check_failed",
                         "A local model's tools check ended with an error; the start itself is unaffected.",
                         component="inference.model_worker", error=noted, code="tools_check_raised",
                         correlation={"instance_id": getattr(getattr(self, "configuration", None),
                                                             "instance_id", None)})
            # A tools check never stops a start; the route stays "unknown".

    def context_status(self, *, generation: int | None) -> dict[str, Any] | None:
        """Read the cached capacity of this exact process generation, without I/O."""
        value = self._context_readback
        return dict(value) if value is not None and value["generation"] == generation else None

    def _emit(
        self,
        *,
        level: str,
        event_type: str,
        message: str,
        details: Mapping[str, Any] | None = None,
        outcome: str | None = None,
        durable: bool = False,
    ) -> None:
        if self.operation_log is None:
            return
        self.operation_log.emit(
            level=level,
            event_type=event_type,
            component="inference.model_worker",
            message=message,
            correlation={
                "worker_id": self.worker_id,
                "instance_id": self.configuration.instance_id,
                "route_ref": self.configuration.route_ref,
            },
            details=details,
            outcome=outcome,
            durable=durable,
        )

    def _prepare_runtime(self) -> InferenceEngineLaunch:
        if self.require_linux and sys.platform != "linux":
            raise InferenceModelWorkerUnavailable(
                "local inference workers require the AR Linux distro"
            )
        if self.require_linux and (
            sys.prefix != sys.base_prefix or os.environ.get("VIRTUAL_ENV")
        ):
            raise InferenceModelWorkerUnavailable(
                "local inference workers refuse venv execution"
            )
        validate_inference_load_memory(self.configuration, self.model)
        for directory in (
            self.cache_root / "inference" / self.configuration.engine,
            self.run_root / "inference" / self.configuration.instance_id,
            self.log_root / "inference",
        ):
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            if directory.is_symlink() or not directory.is_dir():
                raise InferenceModelWorkerUnavailable(
                    "inference runtime roots must be real directories"
                )
        return compile_inference_engine_launch(
            self.configuration,
            self.runtime,
            self.model,
            cache_root=self.cache_root,
        )

    def _check_launch_contract(self, launch: InferenceEngineLaunch) -> None:
        if (self._expected_launch_contract_sha256 is not None
                and launch.contract_sha256 != self._expected_launch_contract_sha256):
            raise InferenceModelWorkerConflict("compiled launch differs from the reviewed launch")

    def launch_identity(self, *, generation: int | None) -> str | None:
        value = self._bound_launch_identity
        return value[1] if value is not None and value[0] == generation else None

    def _port_available(self) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind((INFERENCE_PRIVATE_HOST, self.configuration.port))
            except OSError:
                return False
        return True

    def _resource_request(self, snapshot: PrivateWorkerSnapshot) -> GlobalResourceRequest:
        now = max(time.time_ns(), 1)
        return GlobalResourceRequest(
            schema_version=GLOBAL_RESOURCE_SCHEMA_VERSION,
            request_id=f"model-{self.configuration.instance_id}-{snapshot.generation}",
            operation_id=self.configuration.operation_id,
            workload_id=f"{self.worker_id}.{snapshot.generation}",
            workload_kind="model",
            owner_instance_id=self.resource_owner_instance_id,
            admission_class=AdmissionClass("batch"),
            requested=self.configuration.resource_request,
            submitted_at_ns=now,
            lease_duration_ns=self.resource_lease_duration_ns,
            priority=200,
            preemptible=False,
        )

    def _check_startup_interruption(self, cancellation_requested, deadline, request_deadline_expired=None):
        if (self._startup_stop_requested.is_set()
                or (cancellation_requested is not None and cancellation_requested())):
            raise InferenceModelWorkerUnavailable("model startup was cancelled")
        if request_deadline_expired is not None and request_deadline_expired():
            raise InferenceModelWorkerUnavailable("model startup request deadline expired before spawn")
        if time.monotonic() >= deadline:
            raise InferenceModelWorkerUnavailable("model startup deadline expired")

    def _admit_resources(self, snapshot: PrivateWorkerSnapshot, *, deadline, cancellation_requested, request_deadline_expired=None) -> None:
        request = self._resource_request(snapshot)
        wait_until = min(deadline, time.monotonic() + MAX_STARTUP_RESOURCE_WAIT_SECONDS)
        reported = False
        attempted = False
        reason = None
        while True:
            self._check_startup_interruption(cancellation_requested, deadline, request_deadline_expired)
            if attempted and time.monotonic() >= wait_until:
                raise InferenceModelWorkerUnavailable(
                    f"model resource admission was rejected: {reason}; wait deadline expired"
                )
            attempted = True
            outcome = self.resource_broker.admit(request, now_ns=max(time.time_ns(), request.submitted_at_ns))
            if outcome.admitted and outcome.receipt is not None:
                # Capture ownership before checking the elapsed decision: the
                # start failure path must release exactly this returned lease.
                with self._resource_lock:
                    self._resource_receipt = outcome.receipt
                    self._resource_process_bound = False
                    self._resource_process_identity = None
                    self._resource_release_error = None
                if MAX_STARTUP_RESOURCE_WAIT_SECONDS > 0 and time.monotonic() >= wait_until:
                    raise InferenceModelWorkerUnavailable("model resource admission wait deadline expired")
                return
            reason = outcome.reason
            transient = (not outcome.admitted and outcome.receipt is None
                         and isinstance(reason, str) and reason.partition(":")[0] in _TRANSIENT_STARTUP_PRESSURE)
            if not transient or time.monotonic() >= wait_until:
                raise InferenceModelWorkerUnavailable(
                    f"model resource admission was rejected: {reason}"
                )
            if not reported:
                self._emit(level="INFO", event_type="inference.worker.waiting_for_resources",
                    message="Waiting briefly for system headroom before starting the model.",
                    details={"reason": reason[:512], "maximum_wait_seconds": MAX_STARTUP_RESOURCE_WAIT_SECONDS},
                    outcome="waiting")
                reported = True
            next_check = min(wait_until, time.monotonic() + STARTUP_RESOURCE_RECHECK_SECONDS)
            while time.monotonic() < next_check:
                self._check_startup_interruption(cancellation_requested, deadline, request_deadline_expired)
                self._startup_stop_requested.wait(min(0.1, max(0, next_check - time.monotonic())))

    def _acquire_model_load_phase(self, receipt, *, deadline, cancellation_requested, request_deadline_expired=None):
        # Admission and final cold-load headroom are separate fresh checks.
        # The latter may age out or race another cold start without spawning.
        wait_until = min(deadline, time.monotonic() + MAX_STARTUP_RESOURCE_WAIT_SECONDS)
        attempted = False
        reported = False
        reason = None
        while True:
            self._check_startup_interruption(cancellation_requested, deadline, request_deadline_expired)
            if attempted and time.monotonic() >= wait_until:
                raise InferenceModelWorkerUnavailable(f"model load phase rejected: {reason}; wait deadline expired")
            attempted = True
            try:
                token = self.resource_broker.acquire_model_load(receipt, now_ns=max(time.time_ns(), 1))
            except GlobalResourceLeaseRejected as error:
                # The broker removes its own unstarted phase on refusal. Other
                # failures (ownership, capacity, unknown effects) never retry.
                reason = str(error)
                if (reason.partition(":")[0] not in _TRANSIENT_STARTUP_PRESSURE
                        or time.monotonic() >= wait_until):
                    raise InferenceModelWorkerUnavailable(reason) from error
            else:
                # Capture a late success before checking deadlines, so the
                # existing start-failure cleanup can retire this exact phase.
                self._model_load_phase_token = token
                if MAX_STARTUP_RESOURCE_WAIT_SECONDS > 0 and time.monotonic() >= wait_until:
                    raise InferenceModelWorkerUnavailable("model load phase wait deadline expired")
                self._check_startup_interruption(cancellation_requested, deadline, request_deadline_expired)
                return token
            if not reported:
                self._emit(level="INFO", event_type="inference.worker.waiting_for_resources",
                    message="Waiting briefly for fresh headroom before the model's cold load.",
                    details={"reason": reason[:512], "stage": "model_load",
                             "maximum_wait_seconds": MAX_STARTUP_RESOURCE_WAIT_SECONDS}, outcome="waiting")
                reported = True
            next_check = min(wait_until, time.monotonic() + STARTUP_RESOURCE_RECHECK_SECONDS)
            while time.monotonic() < next_check:
                self._check_startup_interruption(cancellation_requested, deadline, request_deadline_expired)
                self._startup_stop_requested.wait(min(0.1, max(0, next_check - time.monotonic())))

    def _bind_resource_process(self, record: ContainedProcessRecord) -> None:
        with self._resource_lock:
            receipt = self._resource_receipt
            if receipt is None:
                raise InferenceModelWorkerConflict("resource receipt is unavailable")
            self.resource_broker.bind_process(
                receipt,
                pid=record.pid,
                process_start_token=record.process_start_token,
                process_group_id=record.process_group_id if os.name == "posix" else None,
                now_ns=max(time.time_ns(), 1),
            )
            self._resource_process_bound = True
            self._resource_process_identity = (
                record.pid,
                record.process_start_token,
            )

    def _renew_resources(self) -> None:
        with self._resource_lock:
            receipt = self._resource_receipt
            if receipt is None:
                raise InferenceModelWorkerConflict("resource receipt is unavailable")
            self._resource_receipt = self.resource_broker.renew(
                lease_id=receipt.lease_id,
                fencing_token=receipt.fencing_token,
                owner_instance_id=receipt.request.owner_instance_id,
                now_ns=max(time.time_ns(), 1),
                lease_duration_ns=self.resource_lease_duration_ns,
            )

    def _recover_resource_receipt(
        self, snapshot: PrivateWorkerSnapshot, *, for_cleanup: bool = False
    ) -> GlobalResourceLeaseReceipt | None:
        request_id = f"model-{self.configuration.instance_id}-{snapshot.generation}"
        matches = [
            view.receipt
            for view in self.resource_broker.active_leases()
            if (view.status == "active" or (for_cleanup and view.status == "cleanup_required"))
            and view.receipt.request.request_id == request_id
            and view.receipt.request.operation_id == self.configuration.operation_id
            and view.receipt.request.owner_instance_id
            == self.resource_owner_instance_id
        ]
        if len(matches) > 1:
            raise InferenceModelWorkerConflict(
                "multiple active resource leases claim one model generation"
            )
        return matches[0] if matches else None

    def _transition(
        self, state: str, *, failure_code: str | None = None
    ) -> PrivateWorkerSnapshot:
        snapshot = self.worker_lifecycle.get(self.worker_id)
        if snapshot is None:
            raise InferenceModelWorkerConflict("worker lifecycle is missing")
        if snapshot.state in _TERMINAL_STATES:
            raise InferenceModelWorkerConflict("worker generation is terminal")
        self._lifecycle_sequence += 1
        updated = self.worker_lifecycle.transition(
            self.worker_id,
            state,
            expected_generation=snapshot.generation,
            command_id=_command_id(
                state,
                self.worker_id,
                snapshot.generation,
                self._lifecycle_sequence,
            ),
            observed_at_ns=max(time.time_ns(), 1),
            failure_code=failure_code,
        )
        self._worker_snapshot = updated
        return updated

    def _start_heartbeat(self, snapshot: PrivateWorkerSnapshot) -> None:
        heartbeat = PrivateWorkerHeartbeat(
            self.worker_lifecycle,
            worker_id=self.worker_id,
            generation=snapshot.generation,
            readiness_probe=self._client.ready,
            heartbeat_callback=self._renew_resources,
        )
        heartbeat.start()
        self._heartbeat = heartbeat

    def adopt_existing(self) -> Mapping[str, Any]:
        """Adopt a healthy exact generation after a control-plane restart."""
        result = self._adopt_held()
        self._learn_tools()  # localtools1: after the lock, so a Stop never waits on it.
        self._start_thinking_check()
        return result

    def _adopt_held(self) -> Mapping[str, Any]:
        with self._lifecycle_lock:
            launch = compile_inference_engine_launch(self.configuration, self.runtime, self.model,
                cache_root=self.cache_root)
            self._check_launch_contract(launch)
            if self._heartbeat is not None and self._heartbeat.running:
                return self.status()
            snapshot = self.worker_lifecycle.get(self.worker_id)
            if snapshot is None or snapshot.state not in {"ready", "loaded", "degraded"}:
                raise InferenceModelWorkerConflict(
                    "no adoptable model-worker generation exists"
                )
            if self._expected_worker_generation is not None and snapshot.generation != self._expected_worker_generation:
                raise InferenceModelWorkerConflict("worker generation differs from the saved launch")
            contained = self.containment.active(
                component_id=self.configuration.component_id
            )
            if len(contained) != 1 or snapshot.process is None:
                raise InferenceModelWorkerConflict(
                    "adoption requires one exact contained process"
                )
            record = contained[0]
            if (
                record.pid != snapshot.process.pid
                or record.process_start_token != snapshot.process.process_start_token
            ):
                raise InferenceModelWorkerConflict(
                    "contained process differs from the H1 generation"
                )
            observation = observe_process_identity(
                record.pid, observed_at_ns=max(time.time_ns(), 1)
            )
            if (
                observation.state != "running"
                or observation.process_start_token != record.process_start_token
                or not self._client.ready()
            ):
                raise InferenceModelWorkerUnavailable(
                    "existing model-worker process is not exactly healthy"
                )
            receipt = self._recover_resource_receipt(snapshot)
            if receipt is None:
                raise InferenceModelWorkerConflict(
                    "existing model worker has no active H2 lease"
                )
            self._read_context(snapshot.generation)
            self._contained_record = record
            self._worker_snapshot = snapshot
            self._bound_launch_identity = (snapshot.generation, launch.contract_sha256)
            self._resource_receipt = receipt
            self._resource_process_bound = True
            self._resource_process_identity = (
                record.pid,
                record.process_start_token,
            )
            self._renew_resources()
            if snapshot.state == "degraded":
                snapshot = self._transition("ready")
            if snapshot.state != "loaded":
                snapshot = self._transition("loaded")
            self._engine_log.start()
            self._start_heartbeat(snapshot)
            self._emit(
                level="INFO",
                event_type="inference.worker.adopted",
                message="Adopted one exact healthy private model-worker generation.",
                details={
                    "generation": snapshot.generation,
                    "pid": record.pid,
                    "configuration_sha256": self.configuration.semantic_sha256,
                },
                outcome="succeeded",
                durable=True,
            )
            return self.status()

    def start(self, *, cancellation_requested: Callable[[], bool] | None = None,
              request_deadline_expired: Callable[[], bool] | None = None) -> Mapping[str, Any]:
        self._startup_deadline = None
        result = self._start_held(cancellation_requested=cancellation_requested,
                                  request_deadline_expired=request_deadline_expired)
        # localtools1: after the lock, within what is left of this start's budget; its time never fails the start.
        try:
            stopped = bool(cancellation_requested is not None and cancellation_requested())
        except Exception as noted:
            note_failure("inference.worker.cancellation_check_failed",
                         "The stop check after a local model's start failed; its tools and thinking checks were skipped.",
                         component="inference.model_worker", error=noted, code="stop_callback_raised",
                         correlation={"instance_id": getattr(getattr(self, "configuration", None),
                                                             "instance_id", None)})
            stopped = True
        if not stopped:
            deadline = self._startup_deadline
            self._learn_tools(budget_seconds=None if deadline is None else deadline - time.monotonic())
            self._start_thinking_check()
        return result

    def _start_held(self, *, cancellation_requested: Callable[[], bool] | None = None,
                    request_deadline_expired: Callable[[], bool] | None = None) -> Mapping[str, Any]:
        if cancellation_requested is not None and not callable(cancellation_requested):
            raise TypeError("cancellation_requested must be callable or null")
        if request_deadline_expired is not None and not callable(request_deadline_expired):
            raise TypeError("request_deadline_expired must be callable or null")
        with self._lifecycle_lock:
            startup_deadline = time.monotonic() + self.startup_timeout_seconds
            self._startup_deadline = startup_deadline
            self._check_startup_interruption(cancellation_requested, startup_deadline, request_deadline_expired)
            launch = self._prepare_runtime()
            self._check_launch_contract(launch)
            self._check_startup_interruption(cancellation_requested, startup_deadline, request_deadline_expired)
            current = self.worker_lifecycle.get(self.worker_id)
            if current is not None and current.state != "stopped":
                return self._adopt_held()
            now = max(time.time_ns(), 1)
            snapshot = self.worker_lifecycle.reserve(
                inference_model_worker_definition(self.configuration),
                holder_id="inference-model-manager",
                operation_id=self.configuration.operation_id,
                command_id=_command_id(
                    "reserve", self.worker_id, self.configuration.semantic_sha256, now
                ),
                observed_at_ns=now,
                lease_duration_ns=self.startup_listener_lease_duration_ns,
            )
            self._worker_snapshot = snapshot
            self._emit(
                level="INFO",
                event_type="inference.worker.start.requested",
                message="Reserved a private model-worker generation.",
                details={
                    **launch.audit_projection(),
                    "configuration_sha256": self.configuration.semantic_sha256,
                    "runtime_identity_sha256": self.runtime.runtime_identity_sha256,
                    "model_content_identity_sha256": (
                        self.model.content_identity_sha256
                    ),
                    "gpu_uuids": list(self.configuration.gpu_uuids),
                },
                outcome="started",
                durable=True,
            )
            try:
                self._admit_resources(snapshot, deadline=startup_deadline, cancellation_requested=cancellation_requested,
                                      request_deadline_expired=request_deadline_expired)
                # The lease is recorded before this check so cancellation after
                # a successful admission releases that exact lease in cleanup.
                self._check_startup_interruption(cancellation_requested, startup_deadline, request_deadline_expired)
                with self._resource_lock:
                    load_receipt = self._resource_receipt
                if load_receipt is None:
                    raise InferenceModelWorkerConflict("model load has no active resource lease")
                load_phase = self._acquire_model_load_phase(load_receipt, deadline=startup_deadline,
                    cancellation_requested=cancellation_requested, request_deadline_expired=request_deadline_expired)
                if not self._port_available():
                    raise InferenceModelWorkerConflict(
                        "private inference listener is occupied"
                    )
                child_environment = {
                    "PATH": os.environ.get("PATH", ""),
                    "AR_DISTRO_INSTANCE_ID": self.containment.distro_instance_id,
                    **dict(launch.environment),
                }
                if os.name == "nt":
                    # Winsock and process loading require these Windows roots.
                    # Keep the allowlist narrow; do not inherit credentials or
                    # Python/venv path mutation from the controlling shell.
                    for name in ("SystemRoot", "WINDIR", "COMSPEC", "PATHEXT"):
                        value = os.environ.get(name)
                        if value:
                            child_environment[name] = value
                self._child_log_stream = self._engine_log.open_for_child()
                argv = launch.argv
                from .python_environment_use import VLLM_MODULE, background_repair, launch_argv
                if launch.engine == "vllm":
                    # Baby step 8 (W5, F15): vLLM runs as -m through the wrapper when an environment is selected and its
                    # executable is the image's own console script (launch_argv judges that); an isolated runtime's
                    # vLLM runs as given. The child's env is built from scratch: the environment is an argument.
                    argv = tuple(launch_argv(argv, module=VLLM_MODULE, repair=background_repair))
                command, child_environment = bounded_native_cpu_launch(
                    argv, child_environment,
                    cpu_millicores=self.configuration.resource_request.cpu_millicores,
                    operation_id=self.configuration.operation_id,
                )
                guard_id = "inference-launch/" + uuid.uuid4().hex
                self.resource_broker.bind_activity(
                    load_receipt, activity_kind="native_process_launch",
                    activity_id=guard_id, now_ns=max(time.time_ns(), 1),
                )
                self._resource_launch_guard_id = guard_id
                self._check_startup_interruption(cancellation_requested, startup_deadline, request_deadline_expired)
                if self.runtime.native_component_root is not None and self.native_runtime_use is None:
                    raise InferenceModelWorkerConflict("installed native runtime must be claimed by the model fleet")
                with native_runtime_use_guard(self.native_runtime_use):
                    if self.configuration.preset_ref == "local.strata-qwen36":
                        from .strata_qwen36_runtime_support import publish_support
                        payload = self.runtime.strata_qwen36_support
                        if payload is None:
                            raise InferenceModelWorkerConflict("Strata Qwen3.6 launcher identity is missing")
                        if launch.support_script is None:
                            raise InferenceModelWorkerConflict("Strata Qwen3.6 compiled support path is missing")
                        publish_support(launch.support_script.parent, payload, hashlib.sha256(payload).hexdigest())
                    self._process = subprocess.Popen(
                        command,
                        cwd=launch.cwd,
                        env=child_environment,
                        stdin=subprocess.DEVNULL,
                        stdout=self._child_log_stream,
                        stderr=subprocess.STDOUT,
                        shell=False,
                        start_new_session=os.name == "posix",
                        creationflags=(
                            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                            if os.name == "nt"
                            else 0
                        ),
                    )
                    self._child_log_stream.close()
                    self._child_log_stream = None
                    self._engine_log.start()
                    registered_at = max(time.time_ns(), 1)
                    record = self.containment.register(
                        component_id=self.configuration.component_id,
                        operation_id=self.configuration.operation_id,
                        pid=self._process.pid,
                        process_owner=self._process,
                        process_group_id=(
                            os.getpgid(self._process.pid)
                            if os.name == "posix"
                            else self._process.pid
                        ),
                        observed_at_ns=registered_at,
                    )
                    self._contained_record = record
                    snapshot = self.worker_lifecycle.attach_process(
                        self.worker_id,
                        record,
                        expected_generation=snapshot.generation,
                        command_id=_command_id(
                            "attach", self.worker_id, snapshot.generation, record.pid
                        ),
                        observed_at_ns=registered_at,
                    )
                    self._worker_snapshot = snapshot
                    self._bound_launch_identity = (snapshot.generation, launch.contract_sha256)
                    self._bind_resource_process(record)
                    self._settle_launch_guard()
                # After spawn the owned worker keeps its own startup budget.
                # HTTP expiry no longer kills it; explicit cancellation still does.
                deadline = startup_deadline
                next_resource_renewal = time.monotonic()
                last_error: BaseException | None = None
                while time.monotonic() < deadline:
                    self._check_startup_interruption(cancellation_requested, deadline)
                    if self._process.poll() is not None:
                        raise InferenceModelWorkerUnavailable(
                            "private model worker exited during startup"
                        )
                    if time.monotonic() >= next_resource_renewal:
                        self._renew_resources()
                        next_resource_renewal = time.monotonic() + DEFAULT_PRIVATE_WORKER_HEARTBEAT_SECONDS
                    try:
                        health = self._client.models()
                        self._read_context(snapshot.generation)
                        self._check_startup_interruption(cancellation_requested, deadline)
                        snapshot = self.worker_lifecycle.mark_ready(
                            self.worker_id,
                            expected_generation=snapshot.generation,
                            command_id=_command_id(
                                "ready", self.worker_id, snapshot.generation
                            ),
                            observed_at_ns=max(time.time_ns(), 1),
                        )
                        self._worker_snapshot = snapshot
                        snapshot = self._transition("loaded")
                        self.resource_broker.release_model_load(load_receipt, load_phase)
                        self._model_load_phase_token = None
                        self._start_heartbeat(snapshot)
                        self._emit(
                            level="INFO",
                            event_type="inference.worker.start.completed",
                            message="Private model worker became ready and loaded.",
                            details={
                                "generation": snapshot.generation,
                                "pid": record.pid,
                                "advertised_model_count": len(health["model_ids"]),
                            },
                            outcome="succeeded",
                            durable=True,
                        )
                        return self.status()
                    except (
                        InferenceModelWorkerError,
                        OSError,
                        TimeoutError,
                    ) as error:
                        last_error = error
                        time.sleep(0.1)
                note_failure("inference.worker.start_health_failed",
                             "A local model's server never passed its health check in time; its start failed.",
                             component="inference.model_worker", error=last_error, code="never_became_healthy",
                             correlation={"instance_id": getattr(getattr(self, "configuration", None),
                                                                 "instance_id", None)})
                raise InferenceModelWorkerUnavailable(
                    "private model worker did not become healthy"
                ) from last_error
            except BaseException as error:
                self._emit(
                    level="ERROR",
                    event_type="inference.worker.start.failed",
                    message="Private model-worker start failed.",
                    details={
                        "error_type": type(error).__name__,
                        "error_message": str(error)[:512],
                    },
                    outcome="failed",
                    durable=True,
                )
                try:
                    self.stop(raise_on_survivors=False)
                except Exception as noted:
                    note_failure("inference.worker.start_cleanup_failed",
                                 "Cleanup after a failed local model start raised; it may be half done.",
                                 component="inference.model_worker", error=noted, code="stop_after_failed_start_raised",
                                 correlation={"instance_id": getattr(getattr(self, "configuration", None),
                                                                     "instance_id", None)})
                raise

    @staticmethod
    def _terminate_unregistered_process(
        process: subprocess.Popen[bytes] | None,
    ) -> bool:
        if process is None:
            return True
        if os.name == "posix":
            # Signal only the still-owned session leader. After it exits, an
            # unknown/surviving group retains capacity; never guess ownership.
            try:
                if process.poll() is None:
                    if os.getpgid(process.pid) != process.pid:
                        return False
                    os.killpg(process.pid, signal.SIGTERM)
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.wait(timeout=5)
            except ProcessLookupError:
                pass  # The leader can exit while descendants keep its group alive.
            except (OSError, subprocess.TimeoutExpired) as noted:
                note_failure("inference.worker.process_stop_failed",
                             "A local model's process could not be stopped cleanly; its shutdown counts as unclean.",
                             component="inference.model_worker", error=noted, code="process_group_stop_failed",
                             correlation={"process_id": str(getattr(process, "pid", None))})
                return False
            if process.poll() is None:
                return False
            return process_group_execution_absent(process.pid)
        if process.poll() is not None:
            return True
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired as noted_after_kill:
                note_failure("inference.worker.process_stop_failed",
                             "A local model's process did not exit after it was killed; its shutdown counts as unclean.",
                             component="inference.model_worker", error=noted_after_kill,
                             code="process_still_running_after_kill",
                             correlation={"process_id": str(getattr(process, "pid", None))})
                return False
        return process.poll() is not None

    def _settle_launch_guard(self) -> None:
        receipt, guard = self._resource_receipt, self._resource_launch_guard_id
        if receipt is None or guard is None:
            return
        self.resource_broker.confirm_activity_stopped(
            lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
            owner_instance_id=receipt.request.owner_instance_id,
            operation_id=receipt.request.operation_id, activity_kind="native_process_launch",
            activity_id=guard, now_ns=max(time.time_ns(), 1),
            reason="inference_child_bound_or_cleanup_confirmed",
        )
        self._resource_launch_guard_id = None

    def _release_resources_after_process_stop(self) -> None:
        with self._resource_lock:
            receipt = self._resource_receipt
            if receipt is None:
                return
            if self.containment.active(component_id=self.configuration.component_id):
                raise InferenceModelWorkerConflict(
                    "resource release preceded exact process cleanup"
                )
            if self._resource_process_bound:
                if self._resource_process_identity is None:
                    raise InferenceModelWorkerConflict(
                        "bound resource process identity is unavailable"
                    )
                pid, start_token = self._resource_process_identity
                self.resource_broker.confirm_process_stopped(
                    lease_id=receipt.lease_id,
                    fencing_token=receipt.fencing_token,
                    owner_instance_id=receipt.request.owner_instance_id,
                    operation_id=receipt.request.operation_id,
                    pid=pid,
                    process_start_token=start_token,
                    now_ns=max(time.time_ns(), 1),
                    reason="inference_model_worker_exact_stop",
                )
            self._settle_launch_guard()
            phase = self.resource_broker.model_load_phase(receipt)
            if phase is not None:
                if not self._resource_process_bound and self._model_load_phase_token != phase:
                    raise InferenceModelWorkerConflict("unbound model load needs exact launch cleanup evidence")
                # stop() verified containment and this object's unregistered
                # Popen handle before entering this release boundary.
                self.resource_broker.release_model_load(receipt, phase)
                self._model_load_phase_token = None
            self.resource_broker.release(
                lease_id=receipt.lease_id,
                fencing_token=receipt.fencing_token,
                owner_instance_id=receipt.request.owner_instance_id,
                operation_id=receipt.request.operation_id,
                now_ns=max(time.time_ns(), 1),
                reason="inference_model_worker_released",
            )
            self._resource_receipt = None
            self._resource_process_bound = False
            self._resource_process_identity = None
            self._resource_release_error = None

    def stop(self, *, raise_on_survivors: bool = True) -> Mapping[str, Any]:
        if not isinstance(raise_on_survivors, bool):
            raise TypeError("raise_on_survivors must be boolean")
        # Signal before waiting for start's lifecycle lock: a resource wait
        # must not make Stop wait for the entire startup timeout.
        with self._startup_attempt_lock:
            attempt = self._startup_stop_requested
            attempt.set()
        with self._lifecycle_lock, native_runtime_use_guard(self.native_runtime_use, require_present=False):
            if attempt is not self._startup_stop_requested:
                # The start failure handler may already have completed this
                # exact stop. Returning that clean terminal state is idempotent;
                # touching a later live generation is not.
                status = self.status()
                if status["state"] in {None, "stopped"} and self._resource_receipt is None and self._process is None:
                    return status
                raise InferenceModelWorkerConflict(
                    "model startup attempt changed before Stop; the newer attempt was not stopped"
                )
            heartbeat = self._heartbeat
            self._heartbeat = None
            if heartbeat is not None:
                heartbeat.stop()
            snapshot = self.worker_lifecycle.get(self.worker_id)
            if self._resource_receipt is None and snapshot is not None:
                self._resource_receipt = self._recover_resource_receipt(snapshot, for_cleanup=True)
                if self._resource_receipt is not None and snapshot.process is not None:
                    self._resource_process_bound = True
                    self._resource_process_identity = (
                        snapshot.process.pid,
                        snapshot.process.process_start_token,
                    )
            lifecycle_error: str | None = None
            if snapshot is not None and snapshot.state != "stopped":
                try:
                    self.worker_lifecycle.stop_worker(
                        self.worker_id, observed_at_ns=max(time.time_ns(), 1)
                    )
                except Exception as error:
                    lifecycle_error = f"{type(error).__name__}: {str(error)[:512]}"
            for record in self.containment.active(
                component_id=self.configuration.component_id
            ):
                self.containment.stop_exact(
                    record, observed_at_ns=max(time.time_ns(), 1)
                )
            process_clean = self._terminate_unregistered_process(self._process)
            survivors = self.containment.active(
                component_id=self.configuration.component_id
            )
            if not survivors and process_clean:
                latest = self.worker_lifecycle.get(self.worker_id)
                if latest is not None and not latest.cleanup_verified:
                    try:
                        self.worker_lifecycle.complete_stop(
                            self.worker_id,
                            expected_generation=latest.generation,
                            command_id=_command_id(
                                "clean-stop",
                                self.worker_id,
                                latest.generation,
                                time.time_ns(),
                            ),
                            observed_at_ns=max(time.time_ns(), 1),
                            cleanup_verified=True,
                        )
                        lifecycle_error = None
                    except Exception as error:
                        lifecycle_error = f"{type(error).__name__}: {str(error)[:512]}"
                try:
                    self._release_resources_after_process_stop()
                except Exception as error:
                    self._resource_release_error = (
                        f"{type(error).__name__}: {str(error)[:512]}"
                    )
                    if raise_on_survivors:
                        raise InferenceModelWorkerConflict(
                            "model resource ownership survived worker shutdown"
                        ) from error
                self._process = None
                self._contained_record = None
            if self._child_log_stream is not None:
                self._child_log_stream.close()
                self._child_log_stream = None
            self._engine_log.stop()
            clean = (
                not survivors
                and process_clean
                and lifecycle_error is None
                and self._resource_receipt is None
            )
            self._emit(
                level="INFO" if clean else "ERROR",
                event_type="inference.worker.stop.completed",
                message="Completed exact private model-worker shutdown.",
                details={
                    "clean": clean,
                    "survivor_count": len(survivors),
                    "lifecycle_error": lifecycle_error,
                    "resource_release_error": self._resource_release_error,
                },
                outcome="succeeded" if clean else "failed",
                durable=True,
            )
            if not clean and raise_on_survivors:
                raise InferenceModelWorkerConflict(
                    "private model-worker shutdown was not clean"
                )
            if clean:
                release_native_runtime_use_locked(self.native_runtime_use)
                # Only completed exact cleanup retires the attempt. A queued
                # Stop still carries its old token and cannot stop a restart.
                with self._startup_attempt_lock:
                    self._startup_stop_requested = threading.Event()
            return self.status()

    def inference_headroom(self, *, interrupted=None) -> str | None:
        """Check new inference without reserving resident weights a second time."""
        with self._resource_lock:
            receipt = self._resource_receipt
            if receipt is None or not self._resource_process_bound:
                raise InferenceModelWorkerConflict("inference resource ownership is unavailable")
        # A slow host observer must not block lease renewal or process cleanup.
        # The broker checks the exact lease both before and after observation.
        return self.resource_broker.effect_headroom(
            receipt, additional_allocation=False, interrupted=interrupted,
        )

    def resource_status(self) -> dict[str, Any]:
        """Read current ownership without network I/O or renewing an expired lease."""
        with self._resource_lock:
            receipt = self._resource_receipt
            lease_status: str | None = None
            status_error: str | None = None
            lease_error: BaseException | None = None  # noted after the lock is released
            expires_at_ns = None if receipt is None else receipt.expires_at_ns
            if receipt is not None:
                try:
                    view = self.resource_broker.lease_view(receipt.lease_id)
                    lease_status = view.status
                    expires_at_ns = view.receipt.expires_at_ns
                except Exception as error:
                    lease_error = error
                    status_error = type(error).__name__
            result = {
                "admitted": (
                    receipt is not None
                    and lease_status == "active"
                    and expires_at_ns > time.time_ns()
                    and self._resource_process_bound
                    and status_error is None
                ),
                "status": lease_status,
                "lease_id": None if receipt is None else receipt.lease_id,
                "expires_at_ns": expires_at_ns,
                "process_bound": self._resource_process_bound,
                "release_error": self._resource_release_error,
                "status_error_type": status_error,
            }
        if lease_error is not None:
            note_failure("inference.worker.resource_lease_read_failed",
                         "A local model's resource lease could not be read; the model counted as not admitted.",
                         component="inference.model_worker", error=lease_error, code="model.resource_lease_unavailable",
                         correlation={"instance_id": getattr(getattr(self, "configuration", None),
                                                             "instance_id", None)})
        return result

    def status(self) -> dict[str, Any]:
        snapshot = self.worker_lifecycle.get(self.worker_id)
        contained = self.containment.active(
            component_id=self.configuration.component_id
        )
        process_integrity_error = (
            None if len(contained) <= 1 else "multiple_exact_process_incarnations"
        )
        process_live = False
        if len(contained) == 1:
            observation = observe_process_identity(
                contained[0].pid, observed_at_ns=max(time.time_ns(), 1)
            )
            process_live = (
                observation.state == "running"
                and observation.process_start_token
                == contained[0].process_start_token
            )
        resource_status = self.resource_status()
        health_error: str | None = (
            None if resource_status["admitted"] else "resource_lease_unavailable"
        )
        healthy = False
        if process_live and resource_status["admitted"]:
            try:
                healthy = self._client.ready()
                if not healthy:
                    health_error = "not_ready"
                    # A model still loading is not ready yet: normal. Only a model that was loaded is a failure.
                    if getattr(snapshot, "state", None) == "loaded":
                        note_failure("inference.worker.health_check_failed",
                                     "A loaded local model's health check did not pass; the model counted as not healthy.",
                                     component="inference.model_worker", code="loaded_model_not_ready",
                                     correlation={"instance_id": getattr(getattr(self, "configuration", None),
                                                                         "instance_id", None)})
            except Exception as error:
                note_failure("inference.worker.status_health_failed",
                             "A local model's health check raised; the model counted as not healthy.",
                             component="inference.model_worker", error=error, code="health_check_raised",
                             correlation={"instance_id": getattr(getattr(self, "configuration", None),
                                                                 "instance_id", None)})
                health_error = type(error).__name__
        return {
            "schema_version": INFERENCE_MODEL_WORKER_SCHEMA_VERSION,
            "worker_id": self.worker_id,
            "instance_id": self.configuration.instance_id,
            "route_ref": self.configuration.route_ref,
            "engine": self.configuration.engine,
            "runtime_build": self.configuration.runtime_build,
            "served_model_id": self.configuration.served_model_id,
            "supported_roles": list(self.configuration.supported_roles),
            "capacity": self.configuration.capacity,
            "context_tokens": self.configuration.context_tokens,
            "context_readback": self.context_status(
                generation=None if snapshot is None else snapshot.generation
            ),
            "port": self.configuration.port,
            "loopback_only": True,
            "state": None if snapshot is None else snapshot.state,
            "generation": None if snapshot is None else snapshot.generation,
            "process": (
                None
                if len(contained) != 1
                else {
                    "pid": contained[0].pid,
                    "process_start_token": contained[0].process_start_token,
                    "contained": True,
                    "live": process_live,
                }
            ),
            "process_integrity_error": process_integrity_error,
            "healthy": healthy,
            "health_error_type": health_error,
            "gpu_uuids": list(self.configuration.gpu_uuids),
            "configuration_sha256": self.configuration.semantic_sha256,
            "runtime_identity_sha256": self.runtime.runtime_identity_sha256,
            "model_binding_sha256": self.configuration.model_binding.identity_sha256,
            "model_content_identity_sha256": self.model.content_identity_sha256,
            "resource_lease": resource_status,
            "engine_log": self._engine_log.status(),
        }


__all__ = [
    "INFERENCE_MODEL_WORKER_SCHEMA_VERSION",
    "InferenceModelWorkerConflict",
    "InferenceModelWorkerError",
    "InferenceModelWorkerProtocolError",
    "InferenceModelWorkerSupervisor",
    "InferenceModelWorkerUnavailable",
    "InferencePrivateClient",
    "inference_model_worker_definition",
]
