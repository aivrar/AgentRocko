"""LM Studio management through the public SDK; inference stays on HTTP.

No SDK globals, private channels, model-file mutations or implicit model loads.
Options unavailable in the pinned SDK are explicitly reported, never discarded.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
from importlib.metadata import version
import math
import time
from typing import Any
from urllib.parse import urlsplit

from .log_failure_note import note_failure
from .model_provider import MAX_MODEL_REQUEST_BYTES, ModelExecutionCancelled, ModelProviderError, ModelRoute, OpenAICompatibleModelAdapter
from .model_request_context import encode_http_model_request


# Python handles public prompt formatting/tokenization; management uses the
# separately locked public JavaScript SDK when composed by the product.
SDK_VERSION = "1.5.0"
_CACHE_TYPES = ["f32", "f16", "q8_0", "q4_0", "q4_1", "iq4_nl", "q5_0", "q5_1"]
_COMMON_FIELDS = {
    "contextLength": {"type": "integer", "minimum": 512, "maximum": 2097152},
    "ropeFrequencyBase": {"type": "number", "exclusiveMinimum": 0},
    "ropeFrequencyScale": {"type": "number", "exclusiveMinimum": 0},
    "keepModelInMemory": {"type": "boolean"},
    "tryMmap": {"type": "boolean"},
    "gpu": {"type": "object", "additionalProperties": False, "properties": {
        "ratio": {"anyOf": [{"type": "number", "minimum": 0, "maximum": 1},
                              {"enum": ["max", "off"]}]},
        "mainGpu": {"type": "integer", "minimum": 0, "maximum": 255},
        "splitStrategy": {"enum": ["evenly", "favorMainGpu"]},
        "disabledGpus": {"type": "array", "maxItems": 256, "uniqueItems": True,
                         "items": {"type": "integer", "minimum": 0, "maximum": 255}},
    }},
}
_LLM_FIELDS = {
    "gpuStrictVramCap": {"type": "boolean"},
    "offloadKVCacheToGpu": {"type": "boolean"},
    "evalBatchSize": {"type": "integer", "minimum": 1, "maximum": 65536},
    "flashAttention": {"type": "boolean"},
    "seed": {"type": "integer", "minimum": -2147483648, "maximum": 2147483647},
    "useFp16ForKVCache": {"type": "boolean"},
    "numExperts": {"type": "integer", "minimum": 1, "maximum": 4096},
    "llamaKCacheQuantizationType": {"enum": [False, *_CACHE_TYPES]},
    "llamaVCacheQuantizationType": {"enum": [False, *_CACHE_TYPES]},
}
UNSUPPORTED_OPTIONS = {
    "numParallelSessions": "The published SDK 1.5.0 has no public load parameter.",
    "useUnifiedKvCache": "The published SDK 1.5.0 has no public load parameter.",
    "physicalBatchSize": "The published SDK 1.5.0 has no public load parameter.",
}


class LMStudioNoEffectError(RuntimeError):
    """Management failed before the SDK load was dispatched; replay is unnecessary."""


class LMStudioLoadRejectedError(RuntimeError):
    """SDK load returned a server rejection and the exact instance is absent."""


def load_options(model_type: str = "llm", *, full_sdk=False) -> dict[str, Any]:
    if model_type not in {"llm", "embedding"}:
        raise ValueError("model_type must be llm or embedding")
    import copy

    properties = {**_COMMON_FIELDS, **(_LLM_FIELDS if model_type == "llm" else {})}
    if full_sdk:
        from .lm_studio_load_options import EXTENDED_LLM_FIELDS, MANAGEMENT_SDK_VERSION, false_or
        import copy
        properties = copy.deepcopy(properties)
        for name in ("ropeFrequencyBase", "ropeFrequencyScale"):
            properties[name] = false_or(properties[name])
        properties["gpu"]["properties"]["numCpuExpertLayersRatio"] = copy.deepcopy(properties["gpu"]["properties"]["ratio"])
        if model_type == "llm":
            properties.update(EXTENDED_LLM_FIELDS)
            properties["seed"] = false_or(properties["seed"])
    return {"sdk_version": MANAGEMENT_SDK_VERSION if full_sdk else SDK_VERSION, "model_type": model_type,
            "config_schema": {"type": "object", "additionalProperties": False,
                              "properties": copy.deepcopy(properties)},
            "ttl_seconds": {"type": "integer", "minimum": 0, "maximum": 604800,
                            "description": "0 disables idle unload; 1..604800 sets idle seconds. AR still unloads owned models on shutdown."},
            "unsupported_options": dict(UNSUPPORTED_OPTIONS) if model_type == "llm" and not full_sdk else {},
            "inference_transport": "openai_compatible_http"}


def _validate(value: Any, schema: dict, path: str) -> None:
    if "anyOf" in schema:
        for choice in schema["anyOf"]:
            try:
                _validate(value, choice, path)
                return
            except ValueError:
                pass
        raise ValueError(f"{path} does not match a supported value")
    if "enum" in schema:
        if not any(type(value) is type(item) and value == item for item in schema["enum"]):
            raise ValueError(f"{path} is not a supported value")
        return
    kind = schema["type"]
    valid = {"boolean": type(value) is bool, "integer": type(value) is int,
             "number": type(value) in {int, float}, "object": type(value) is dict,
             "array": type(value) is list, "string": type(value) is str}[kind]
    if not valid:
        raise ValueError(f"{path} must be {kind}")
    if kind in {"number", "integer"}:
        if type(value) is float and not math.isfinite(value):
            raise ValueError(f"{path} must be finite")
        if "minimum" in schema and value < schema["minimum"]:
            raise ValueError(f"{path} is below its minimum")
        if "maximum" in schema and value > schema["maximum"]:
            raise ValueError(f"{path} exceeds its maximum")
        if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
            raise ValueError(f"{path} must be positive")
    if kind == "string" and (len(value) > schema.get("maxLength", 65536) or "\0" in value):
        raise ValueError(f"{path} is too long or contains a null character")
    if kind == "object":
        if set(schema.get("required", ())) - set(value):
            raise ValueError(f"{path} is missing required fields")
        unknown = set(value) - set(schema["properties"])
        if unknown:
            raise ValueError(f"{path} contains unsupported options: {', '.join(sorted(unknown))}")
        for key, item in value.items():
            _validate(item, schema["properties"][key], f"{path}.{key}")
    if kind == "array":
        if len(value) > schema["maxItems"]:
            raise ValueError(f"{path} contains too many items")
        for item in value:
            _validate(item, schema["items"], path)
        if schema.get("uniqueItems") and len(value) != len(set(value)):
            raise ValueError(f"{path} contains duplicates")


def validate_load_config(config: dict, model_type: str = "llm", *, full_sdk=False) -> dict:
    schema = load_options(model_type, full_sdk=full_sdk)["config_schema"]
    _validate(config, schema, "config")
    gpu = config.get("gpu", {})
    if gpu.get("mainGpu") is not None and gpu["mainGpu"] in gpu.get("disabledGpus", []):
        raise ValueError("mainGpu cannot also be disabled")
    if config.get("llamaVCacheQuantizationType") not in (None, False, "f32", "f16"):
        if config.get("flashAttention") is not True:
            raise ValueError("Quantized V cache requires flashAttention=true")
    if full_sdk:
        if config.get("autoFit") is True and ("contextLength" in config or "gpuStrictVramCap" in config
                or any(key in gpu for key in ("ratio", "mainGpu", "splitStrategy", "numCpuExpertLayersRatio"))):
            raise ValueError("autoFit cannot be enabled with manual context, placement, or memory settings")
        low, high = config.get("speculativeDraftMinTokens"), config.get("speculativeDraftMaxTokens")
        if low is not None and high is not None and low > high:
            raise ValueError("Minimum speculative draft tokens exceed the maximum")
        if config.get("physicalBatchSize", 1) > config.get("evalBatchSize", 65536):
            raise ValueError("Physical batch cannot exceed evaluation batch size")
    import copy

    return copy.deepcopy(config)


def compare_load_config(requested: dict, applied: dict) -> dict:
    """Distinguish omitted SDK readback from confirmed or different settings."""
    report = {"confirmed": [], "not_reported": [], "different": []}

    def compare(wanted, observed, prefix=""):
        for key, value in wanted.items():
            path = f"{prefix}.{key}" if prefix else key
            if key not in observed:
                report["not_reported"].append(path)
            elif isinstance(value, dict) and isinstance(observed[key], dict):
                compare(value, observed[key], path)
            elif type(value) is type(observed[key]) and value == observed[key]:
                report["confirmed"].append(path)
            else:
                report["different"].append({"option": path, "requested": value, "applied": observed[key]})

    compare(requested, applied)
    return report


class LMStudioManagement:
    """Scoped SDK connections and exact-instance lifecycle operations.

    The caller owns admission, durable command identity and instance ownership.
    This adapter never unloads all models or starts inference through the SDK.
    """

    def __init__(self, endpoint: str, *, client_factory=None, load_timeout_seconds: float = 600, transport=None, extended_sdk=None):
        parsed = urlsplit(endpoint)
        if (parsed.scheme != "http" or not parsed.hostname or parsed.username
                or parsed.password or parsed.query or parsed.fragment
                or parsed.path.rstrip("/") not in {"", "/v1", "/api/v1"}):
            raise ValueError("LM Studio requires an explicit http server root without credentials")
        self.endpoint = f"http://{parsed.netloc}"
        self.sdk_host = parsed.netloc
        # Accessing port validates malformed/out-of-range values immediately.
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            raise ValueError("Invalid LM Studio port")
        self.client_factory = client_factory
        self.transport = transport
        self.extended_sdk = extended_sdk
        if type(load_timeout_seconds) not in {int, float} or not 0 < load_timeout_seconds <= 600:
            raise ValueError("Load timeout must be positive and at most 600 seconds")
        self.load_timeout_seconds = float(load_timeout_seconds)

    @property
    def api_endpoint(self):
        return self.endpoint if self.transport is None else self.transport.endpoint()

    def _run(self, operation, *, timeout=15, cancellation=None):
        deadline = time.monotonic() + timeout

        def check_active():
            if cancellation is not None and cancellation.is_set():
                raise RuntimeError("LM Studio management was cancelled")
            if time.monotonic() >= deadline:
                raise TimeoutError("LM Studio management exceeded its deadline")

        check_active()
        endpoint_with_control = getattr(self.transport, 'endpoint_with_control', None)
        endpoint = (endpoint_with_control(check_active=check_active, deadline=deadline)
                    if callable(endpoint_with_control) else self.api_endpoint)
        check_active()
        sdk_host = urlsplit(endpoint).netloc
        factory = self.client_factory
        if factory is None:
            if version("lmstudio") != SDK_VERSION:
                raise RuntimeError(f"LM Studio SDK {SDK_VERSION} is required")
            import lmstudio

            factory = lmstudio.AsyncClient

        async def bounded():
            # Public async SDK cancellation closes its channels. A timeout still
            # has an uncertain remote outcome; the lifecycle owner retains H2.
            check_active()
            async with asyncio.timeout(max(0.001, deadline - time.monotonic())):
                async with factory(sdk_host) as client:
                    task = asyncio.create_task(operation(client))

                    async def watch_cancel():
                        while not cancellation.is_set():
                            await asyncio.sleep(0.1)
                        task.cancel()

                    watcher = asyncio.create_task(watch_cancel()) if cancellation is not None else None
                    try:
                        return await task
                    except asyncio.CancelledError:
                        if cancellation is not None and cancellation.is_set():
                            raise RuntimeError("LM Studio management was cancelled") from None
                        raise
                    finally:
                        task.cancel()
                        if watcher is not None:
                            watcher.cancel()
                        await asyncio.gather(task, *([watcher] if watcher is not None else []), return_exceptions=True)

        return asyncio.run(bounded())

    @staticmethod
    def _namespace(client, model_type):
        if model_type not in {"llm", "embedding"}:
            raise ValueError("model_type must be llm or embedding")
        return client.llm if model_type == "llm" else client.embedding

    def options(self, model_type="llm"):
        return load_options(model_type, full_sdk=self.extended_sdk is not None)

    def _sdk_call(self, operation, arguments=None, *, timeout=15, cancellation=None, on_progress=None):
        deadline = time.monotonic() + timeout
        def check():
            if cancellation is not None and cancellation.is_set():
                raise RuntimeError("LM Studio management was cancelled")
            if time.monotonic() >= deadline:
                raise TimeoutError("LM Studio management exceeded its deadline")
        try:
            check()
            resolve = getattr(self.transport, "endpoint_with_control", None)
            endpoint = (resolve(check_active=check, deadline=deadline) if callable(resolve) else self.api_endpoint)
            check()
        except Exception as error:
            if operation == "load":
                raise LMStudioNoEffectError("Load was not dispatched: SDK transport is unavailable") from error
            raise
        return self.extended_sdk.call(operation, endpoint, arguments,
            timeout=max(0.001, deadline - time.monotonic()), cancellation=cancellation, on_progress=on_progress)

    def inventory(self, *, cancellation=None):
        if self.extended_sdk is not None:
            return self._sdk_call("inventory", cancellation=cancellation)
        async def inventory(client):
            downloaded = await client.system.list_downloaded_models()
            loaded = await client.list_loaded_models()
            if len(downloaded) > 4096 or len(loaded) > 128:
                raise RuntimeError("LM Studio inventory exceeds its supported size")
            return {"downloaded": [item.info.to_dict() for item in downloaded],
                    "loaded": [(await item.get_info()).to_dict() for item in loaded]}
        return self._run(inventory, cancellation=cancellation)

    def fit(self, model_key, config, resources, *, cancellation=None):
        if self.extended_sdk is None:
            raise ValueError("Context fitting requires the public JavaScript SDK")
        return self._sdk_call("fit", {"model_key": model_key, "model_type": "llm",
            "config": config, "resources": resources}, timeout=30, cancellation=cancellation)

    def loaded(self, *, cancellation=None):
        """Cheap lifecycle observation; no downloaded catalog or hardware survey."""
        if self.extended_sdk is not None:
            return self._sdk_call("loaded", cancellation=cancellation)
        async def loaded(client):
            models = await client.list_loaded_models()
            if len(models) > 128:
                raise RuntimeError("Loaded LM Studio inventory exceeds its supported size")
            rows = []
            for model in models:
                info = (await model.get_info()).to_dict()
                if info.get("type", "llm") == "llm":
                    info["load_config"] = (await model.get_load_config()).to_dict()
                    info["context_length"] = await model.get_context_length()
                rows.append(info)
            return {"loaded": rows}
        return self._run(loaded, cancellation=cancellation)

    async def _inspect(self, client, instance_id, model_type):
        namespace = self._namespace(client, model_type)
        found = next((m for m in await namespace.list_loaded() if m.identifier == instance_id), None)
        if found is None:
            raise LookupError("The exact LM Studio instance is not loaded")
        info = (await found.get_info()).to_dict()
        info["load_config"] = (await found.get_load_config()).to_dict()
        if model_type == "llm":
            info["context_length"] = await found.get_context_length()
        return info

    def inspect(self, instance_id: str, model_type: str = "llm", *, cancellation=None):
        if self.extended_sdk is not None:
            result = self._sdk_call("inspect", {"instance_id": instance_id, "model_type": model_type}, cancellation=cancellation)
            if result.get("absent") is True:
                raise LookupError("The exact LM Studio instance is not loaded")
            return result
        return self._run(lambda client: self._inspect(client, instance_id, model_type), cancellation=cancellation)

    def count_prompt_tokens(self, instance_id, history, tools, *, expected_reference,
                            expected_model_key, expected_context, cancellation=None, timeout_seconds=5):
        """Public SDK formatting/tokenization of the same text and tools sent over HTTP."""
        async def count(client):
            found = next((m for m in await client.llm.list_loaded() if m.identifier == instance_id), None)
            if found is None:
                raise ModelProviderError("model_unloaded", "The selected LM Studio instance was unloaded")

            async def check_identity():
                info = (await found.get_info()).to_dict()
                if (info.get("instanceReference") != expected_reference
                        or info.get("modelKey") != expected_model_key
                        or await found.get_context_length() != expected_context):
                    raise ModelProviderError("model_configuration_changed", "LM Studio instance changed; refresh its route")

            await check_identity()
            # The public dict-history convenience parser in SDK1.5 cannot
            # reconstruct toolCallRequest parts and can merge adjacent messages.
            # Its public typed history preserves the exact message boundaries.
            from lmstudio import Chat, ChatHistoryData
            chat = Chat.from_history(ChatHistoryData.from_dict(history))
            formatted = await found.apply_prompt_template(chat, {"toolDefinitions": tools})
            if not isinstance(formatted, str) or len(formatted.encode("utf-8")) > 4 * MAX_MODEL_REQUEST_BYTES:
                raise ModelProviderError("invalid_token_count", "Rendered prompt exceeds its supported bound")
            tokens = await found.count_tokens(formatted)
            await check_identity()
            if type(tokens) is not int or not 0 <= tokens <= 2_097_152:
                raise ModelProviderError("invalid_token_count", "LM Studio prompt count is invalid")
            return tokens
        return self._run(count, timeout=min(5, timeout_seconds), cancellation=cancellation)

    def load(self, model_key: str, instance_id: str, *, config: dict,
             model_type: str = "llm", ttl_seconds: int = 600, on_progress=None, cancellation=None):
        import re

        if not isinstance(model_key, str) or not 1 <= len(model_key) <= 512:
            raise ValueError("model_key must be bounded nonempty text")
        if not isinstance(instance_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}", instance_id):
            raise ValueError("instance_id must be an explicit bounded identifier")
        _validate(ttl_seconds, load_options(model_type)["ttl_seconds"], "ttl_seconds")
        config = validate_load_config(config, model_type, full_sdk=self.extended_sdk is not None)
        if "contextLength" not in config and config.get("autoFit") is not True:
            raise ValueError("An explicit contextLength is required for a managed load")
        if self.extended_sdk is not None:
            from .lm_studio_js_sdk import PublicSDKError
            try:
                return self._sdk_call("load", {"instance_id": instance_id, "model_key": model_key,
                    "model_type": model_type, "config": config, "ttl_seconds": ttl_seconds},
                    timeout=self.load_timeout_seconds, cancellation=cancellation, on_progress=on_progress)
            except PublicSDKError as error:
                if not error.dispatched:
                    raise LMStudioNoEffectError(str(error)) from error
                # Unlike Python1.5, the public JS API has no typed proof that a
                # server rejection was definite. Keep ownership on ambiguous errors.
                raise
        dispatched = False

        async def load(client):
            from lmstudio import LMStudioServerError

            nonlocal dispatched
            namespace = self._namespace(client, model_type)
            if cancellation is not None and cancellation.is_set():
                raise RuntimeError("LM Studio management was cancelled before load")
            if any(m.identifier == instance_id for m in await namespace.list_loaded()):
                raise ValueError("Instance already exists; attach or inspect it instead of reloading")
            dispatched = True
            try:
                # SDK 1.5.0's omitted argument defaults to one hour; explicit None
                # omits the positive-only ttlMs wire field and disables idle expiry.
                handle = await namespace.load_new_instance(model_key, instance_id, config=config,
                                                           ttl=None if ttl_seconds == 0 else ttl_seconds,
                                                           on_load_progress=on_progress)
            except LMStudioServerError as exc:
                # Channel EOF also subclasses ServerError, but has no server
                # rejection payload. Neither EOF nor a timeout proves completion.
                if exc.server_error is None:
                    raise
                try:
                    async with asyncio.timeout(15):
                        remaining = await namespace.list_loaded()
                except Exception:
                    raise exc
                if any(model.identifier == instance_id for model in remaining):
                    raise
                raise LMStudioLoadRejectedError(
                    f"LM Studio rejected this load and confirmed the instance absent: {exc}"
                ) from exc
            if handle.identifier != instance_id:
                raise RuntimeError("SDK returned a different model instance; reconciliation required")
            return await self._inspect(client, instance_id, model_type)
        try:
            return self._run(load, timeout=self.load_timeout_seconds, cancellation=cancellation)
        except Exception as exc:
            if not dispatched:
                raise LMStudioNoEffectError(f"Load was not dispatched ({type(exc).__name__})") from exc
            if isinstance(exc, TimeoutError):
                raise TimeoutError(
                    f"LM Studio model load timed out (limit {self.load_timeout_seconds:g} seconds). "
                    "The remote load may still be running; its resource reservation is retained."
                ) from exc
            raise

    def unload(self, instance_id: str, model_type: str = "llm", *, expected_reference: str | None = None) -> dict:
        if not isinstance(instance_id, str) or not instance_id:
            raise ValueError("An exact instance_id is required")
        if self.extended_sdk is not None:
            return self._sdk_call("unload", {"instance_id": instance_id, "model_type": model_type,
                "expected_reference": expected_reference}, timeout=60)
        async def unload(client):
            namespace = self._namespace(client, model_type)
            found = next((m for m in await namespace.list_loaded() if m.identifier == instance_id), None)
            if found is None:
                return {"instance_id": instance_id, "state": "absent"}
            if expected_reference is not None and (await found.get_info()).to_dict().get("instanceReference") != expected_reference:
                raise RuntimeError("LM Studio instance was replaced; refusing to unload it")
            await namespace.unload(instance_id)
            if any(m.identifier == instance_id for m in await namespace.list_loaded()):
                raise RuntimeError("LM Studio has not confirmed instance unload")
            return {"instance_id": instance_id, "state": "unloaded"}
        return self._run(unload, timeout=60)


class LMStudioModelAdapter(OpenAICompatibleModelAdapter):
    """HTTP inference pinned to an already-loaded instance and its real context."""

    def __init__(self, management: LMStudioManagement, instance_id: str, **kwargs):
        self.management = management
        self.instance_id = instance_id
        snapshot = management.inspect(instance_id)
        from .lm_studio_load_options import has_engine_overrides
        if has_engine_overrides(snapshot.get("load_config", {})):
            raise ModelProviderError("model_configuration_changed", "Engine overrides prevent a managed agent route")
        from .lm_studio_load_options import request_context_tokens
        self.loaded_context_tokens = snapshot["context_length"]
        self.context_readback = snapshot.get("load_config", {})
        self.model_key = snapshot["modelKey"]
        self.instance_reference = snapshot.get("instanceReference")
        self.transport_endpoint = management.api_endpoint
        super().__init__(ModelRoute("lmstudio", management.endpoint + "/v1", instance_id,
                                   kwargs.pop("privacy", "local_only"), model_key=self.model_key),
                         context_tokens=request_context_tokens(snapshot),
                         local_transport=getattr(management, "transport", None), **kwargs)

    supports_prompt_token_count = True

    @property
    def prompt_counter_identity(self):
        return (self.route, self.instance_reference, self.model_key,
                self.loaded_context_tokens, self.transport_endpoint)

    def measure_prompt_tokens(self, request, *, cancellation=None, timeout_seconds=5):
        # Count only the qualified text/tool format. Images and output grammars
        # retain their existing estimates rather than omitting hidden overhead.
        if (any(m.image_artifact_ids for m in request.messages) or not self.instance_reference
                or self.route.privacy != "local_only"):
            return None
        try:
            if not ipaddress.ip_address(urlsplit(self.route.endpoint).hostname).is_loopback:
                return None
        except ValueError:
            return None
        encoded = encode_http_model_request(self.route, request)
        if len(encoded) > MAX_MODEL_REQUEST_BYTES:
            return None
        body = json.loads(encoded)
        if "response_format" in body:
            return None
        tools = body.get("tools", [])
        # SDK1.5 accepts these root schema keys; do not silently drop others.
        for tool in tools:
            function = tool["function"]
            # AR sends strict:false to disable schema enforcement. It adds no
            # prompt content and the SDK template schema has no strict field.
            # True/unknown modes remain unqualified; inference bytes stay intact.
            if "strict" in function:
                if function["strict"] is not False:
                    return None
                function.pop("strict")
            if (set(function) - {"name", "description", "parameters"}
                    or set(function["parameters"]) - {"type", "properties", "required", "additionalProperties", "$defs"}):
                return None
        messages = []
        for message in body["messages"]:
            if message["role"] == "tool":
                parts = [{"type": "toolCallResult", "content": message["content"],
                          "toolCallId": message["tool_call_id"]}]
            else:
                parts = ([{"type": "text", "text": message["content"]}] if message["content"] else [])
                parts.extend({"type": "toolCallRequest", "toolCallRequest": {
                    "type": "function", "id": call["id"], "name": call["function"]["name"],
                    "arguments": json.loads(call["function"]["arguments"])}}
                    for call in message.get("tool_calls", []))
            messages.append({"role": message["role"], "content": parts})
        if cancellation is not None and cancellation.is_set():
            raise ModelExecutionCancelled()
        try:
            count = self.management.count_prompt_tokens(self.instance_id, {"messages": messages}, tools,
                expected_reference=self.instance_reference, expected_model_key=self.model_key,
                expected_context=self.loaded_context_tokens, cancellation=cancellation, timeout_seconds=timeout_seconds)
        except ModelProviderError:
            raise
        except Exception as noted:
            if cancellation is not None and cancellation.is_set():
                raise ModelExecutionCancelled() from None
            # The count is optional: an SDK, template or tokenizer that cannot count is normal and silent. An error
            # of the code's own kind (a wrong type, key, attribute or index) is a failure.
            if isinstance(noted, (TypeError, KeyError, AttributeError, IndexError)):
                note_failure("lmstudio.prompt_count_failed",
                             "An LM Studio prompt token count raised an internal error; the call keeps the conservative estimate.",
                             component="lm_studio", error=noted, code="prompt_count_internal_error",
                             correlation={"instance_id": getattr(self, "instance_id", None)})
            # Optional read-only optimization: unavailable SDK/template/tokenizer
            # leaves the conservative limit in force, never an invented count.
            return None
        if cancellation is not None and cancellation.is_set():
            raise ModelExecutionCancelled()
        return count

    def execute(self, request, **kwargs):
        try:
            snapshot = self.management.inspect(self.instance_id, cancellation=kwargs.get("cancellation"))
        except LookupError as exc:
            raise ModelProviderError("model_unloaded", "The selected LM Studio instance was unloaded") from exc
        if (snapshot.get("modelKey") != self.model_key
                or snapshot.get("instanceReference") != self.instance_reference
                or snapshot["context_length"] != self.loaded_context_tokens
                or any(snapshot.get("load_config", {}).get(key) != self.context_readback.get(key)
                       for key in ("maxParallelPredictions", "useUnifiedKvCache"))
                or self.management.api_endpoint != self.transport_endpoint):
            raise ModelProviderError("model_configuration_changed", "LM Studio instance changed; refresh its route")
        return super().execute(request, **kwargs)
