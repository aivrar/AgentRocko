"""Durable LM Studio ownership using the existing global resource broker.

Management is serialized, status reads are not. A saved command is never replayed
into the SDK after an ambiguous failure. Only AR-created instances are releasable.
"""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import threading
import time
import uuid

from .global_resource_contracts import GlobalResourceLeaseReceipt, GlobalResourceRequest
from .lm_studio import LMStudioModelAdapter, LMStudioNoEffectError, LMStudioLoadRejectedError, compare_load_config, load_options, validate_load_config
from .log_failure_note import note_failure
from .resource_contracts import AdmissionClass, ResourceVector
from .route_call_line import RouteCallLine
from .lm_studio_load_options import context_matches, confirmed_capacity, has_engine_overrides, request_context_tokens


class LMStudioLifecycleBusy(RuntimeError):
    def __init__(self, message, *, code="capacity_exhausted"):
        super().__init__(message)
        self.code = code


class LMStudioSlotsBusy(LMStudioLifecycleBusy):
    """The loaded instance is serving all the requests it allows."""


def lmstudio_tools_probe(executor, cancellation=None):
    """ctxfit1 (d): the same one small tool request an AR-started engine gets, sent through the lifecycle's own
    executor for this load (made with a TOOLS_PROBE_SECONDS call limit): it takes one of the load's slots like any
    request, so it is counted and an unload waits for it, and it waits in the route's line as a batch call, behind
    protected calls. (kept, seen): kept is "probe_called_tool" or None (unknown). No tool runs: AR only reads the
    reply."""
    from .inference_model_worker import TOOLS_PROBE_MAX_TOKENS, _TOOLS_PROBE_BODY, _TOOLS_PROBE_NAME
    from .model_provider import ModelMessage, ModelRequest
    from collections.abc import Mapping
    from .model_tool_contracts import ModelToolDefinition
    function = _TOOLS_PROBE_BODY["tools"][0]["function"]
    instance_id = executor.adapter.instance_id
    executor.adapter.learns_facts = False
    request = ModelRequest(
        request_id="lmstudio-tools-check-" + hashlib.sha256(instance_id.encode("utf-8")).hexdigest()[:32],
        messages=(ModelMessage("user", _TOOLS_PROBE_BODY["messages"][0]["content"]),),
        max_output_tokens=TOOLS_PROBE_MAX_TOKENS, temperature=0, stream=False,
        tools=(ModelToolDefinition(function["name"], function["description"], function["parameters"]),))
    try:
        result = executor.execute(request, cancellation=cancellation)
    except TimeoutError:
        return None, "time_up"
    except LMStudioLifecycleBusy:
        return None, "load_changed"
    except Exception:
        return None, "no_answer"
    if any(call.name == _TOOLS_PROBE_NAME and isinstance(call.arguments, Mapping) for call in result.tool_calls):
        return "probe_called_tool", "called_tool"
    if result.tool_calls:
        return None, "bad_call"
    return None, "cut_off" if result.finish_reason == "length" else "plain_text"


def lmstudio_thinking_probe(life, instance_id, snapshot):
    """thinkfit1 (F3): the thinking probe on one LM Studio load (model_thinking.probe_thinking), every request through
    the lifecycle's own executor, pinned to this load: each takes a slot like any request and waits in the route's line
    as a batch call, so a real request waits at most one probe call. Each call is capped at the tools check's own
    time from its reply size (model_thinking.probe_seconds: the route's learned writing rate). A change of
    load ends it (LMStudioLifecycleBusy). (verdict, seen); verdict None when it did not finish."""
    from .model_provider import ModelMessage, ModelProviderError, ModelRequest
    from .model_thinking import (PROBE_PROMPT, PROBE_TOKENS, ProbeReply, declared_tags, probe_reply, probe_seconds,
                                 probe_thinking)
    seconds = probe_seconds(life.executor(instance_id).route)
    tags = declared_tags((snapshot.get("load_config") or {}).get("reasoningParsing"))

    def pinned(form):
        executor = life.executor(instance_id, timeout_seconds=seconds)
        if executor.adapter.instance_reference != snapshot.get("instanceReference"):
            raise LMStudioLifecycleBusy("The loaded LM Studio instance changed", code="route_unhealthy")
        executor.adapter.learns_facts = False
        executor.adapter.forced_thinking_form = form
        executor.adapter.text_thinking_tags = None  # Codex 3: the probe measures each reply as it came, never stripped.
        return executor

    def send(form):
        executor = pinned(form)
        request = ModelRequest(
            request_id="lmstudio-thinking-check-" + hashlib.sha256(
                f"{instance_id}:{form}".encode("utf-8")).hexdigest()[:32],
            messages=(ModelMessage("user", PROBE_PROMPT),), max_output_tokens=PROBE_TOKENS, temperature=0,
            stream=False)
        try:
            result = executor.execute(request, cancellation=life._stop)
        except LMStudioLifecycleBusy:
            raise
        except TimeoutError:
            return ProbeReply("time_up")
        except ModelProviderError as error:
            if error.code == "timeout":
                return ProbeReply("time_up")
            if getattr(error, "status_code", None) in (400, 422):
                return ProbeReply("refused")
            return ProbeReply("no_answer")
        except Exception:
            return ProbeReply("no_answer")
        if result.finish_reason not in ("stop", "tool_calls", "length"):
            return ProbeReply("cut")  # Codex 1: a filtered or otherwise ended reply shows nothing that counts.
        # probefit1: the reply's reasoning fields count as its shown thinking; a text block is measured by the probe.
        fields = None if "text_block" in result.reasoning_fields else result.reasoning_chars
        measured = probe_reply(result.content, result.tool_calls, result.reasoning_tokens, declared=tags,
                               field_chars=fields)
        # Codex 1: one cut by its length keeps what it showed; the probe decides what that can tell.
        from dataclasses import replace
        return replace(measured, status="cut") if result.finish_reason == "length" else measured

    def tools_send(form):
        kept, _seen = lmstudio_tools_probe(pinned(form), life._stop)
        return kept == "probe_called_tool"
    return probe_thinking(send, tags=tags, tools_send=tools_send)


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _failure(exc):
    return {"error": type(exc).__name__,
            "error_message": " ".join(str(exc).split())[:512] or type(exc).__name__}


def _uncertain(record, failure, *, operation):
    # Keep one bounded original cause across maintenance, unload attempts and
    # process restarts. Current status remains separate; this is not a retry log.
    if not record.get("initial_failure"):
        previous = record.get("error")
        record["initial_failure"] = (
            {"operation": "previous", "error": previous,
             "error_message": record.get("error_message") or previous}
            if previous else {"operation": operation, **failure}
        )
    record.update(state="uncertain", **failure)


class LMStudioLifecycle:
    """One product owner; no network calls or model effects in construction.

    Resource quantities are reviewed reservation estimates, not GPU enforcement.
    The SDK's strict-VRAM option remains separate. The caller must qualify device
    mappings/capacity and register shutdown before exposing management actions.
    """

    participant_id = "lm-studio-models"

    @classmethod
    def from_environment(cls, state_root, management, broker, owner_instance_id, *, environment):
        # The same explicit startup setting already governs fixed model routes.
        # Snapshot it once; editing settings does not mutate active requests.
        try:
            seconds = float(environment.get("AR_HARNESS_MODEL_TIMEOUT_SECONDS", "120"))
        except (TypeError, ValueError) as exc:
            raise ValueError("AR_HARNESS_MODEL_TIMEOUT_SECONDS must be numeric") from exc
        return cls(state_root, management, broker, owner_instance_id, request_timeout_seconds=seconds)

    def __init__(self, state_root, management, broker, owner_instance_id, *, request_timeout_seconds=120):
        if (type(request_timeout_seconds) not in (int, float) or not math.isfinite(request_timeout_seconds)
                or not 0.1 <= request_timeout_seconds <= 3600):
            raise ValueError("LM Studio request timeout must be between 0.1 and 3600 seconds")
        self.request_timeout_seconds = float(request_timeout_seconds)
        self.management = management
        self.broker = broker
        self.owner_instance_id = owner_instance_id
        self.root = Path(state_root) / "lm-studio"
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.database = self.root / "ownership.sqlite3"
        self.lock_file = self.root / "owner.lock"
        if self.root.is_symlink() or any(p.is_symlink() for p in (self.database, self.lock_file)):
            raise ValueError("LM Studio ownership paths must not be symbolic links")
        self._mutation = threading.Lock()
        # Admission/status and durable readiness transitions share one lock.
        # Reentrant because unload saves its transition while holding this lock.
        # Lock order is mutation -> state -> database; SDK calls stay outside state.
        self._state = threading.RLock()
        self._active = {}
        self.route_line = RouteCallLine()
        self._last_activity = {}
        self._external = {}
        self.external_refresh_error = None
        self._external_refresh_failures = 0
        self._closing = False
        self._stop = threading.Event()
        self._maintenance = None
        self.last_maintenance_error = None
        self._owner_fd = os.open(self.lock_file, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            if os.name == "nt":
                import msvcrt

                if os.fstat(self._owner_fd).st_size == 0:
                    os.write(self._owner_fd, b"\0")
                os.lseek(self._owner_fd, 0, os.SEEK_SET)
                msvcrt.locking(self._owner_fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._owner_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self._db() as db:
                db.execute("CREATE TABLE IF NOT EXISTS instances ("
                           "instance_id TEXT PRIMARY KEY, command_key TEXT UNIQUE NOT NULL, "
                           "request_hash TEXT NOT NULL, record TEXT NOT NULL, state TEXT NOT NULL)")
        except BaseException:
            os.close(self._owner_fd)
            self._owner_fd = None
            raise

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.database, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @contextmanager
    def _exclusive(self):
        if not self._mutation.acquire(blocking=False):
            raise LMStudioLifecycleBusy("An LM Studio management operation is already running")
        try:
            with self._state:
                if self._closing:
                    raise LMStudioLifecycleBusy("LM Studio management is stopping")
            yield
        finally:
            self._mutation.release()

    def _save(self, record):
        if record["state"] != "uncertain":
            record.pop("reconcile_recheck", None)
        record["updated_at_ns"] = time.time_ns()
        encoded = _json(record)
        if len(encoded.encode()) > 256 * 1024:
            raise ValueError("LM Studio ownership record exceeds its limit")
        with self._state:
            with self._db() as db:
                db.execute("UPDATE instances SET record=?,state=? WHERE instance_id=?",
                           (encoded, record["state"], record["instance_id"]))

    def _get(self, instance_id):
        with self._db() as db:
            row = db.execute("SELECT record FROM instances WHERE instance_id=?", (instance_id,)).fetchone()
        if row is None:
            raise LookupError("Instance is not owned by Agent Rocko")
        return json.loads(row["record"])

    def status(self, instance_id=None):
        if instance_id is not None and (not isinstance(instance_id, str) or not 1 <= len(instance_id) <= 96):
            raise ValueError("An exact instance ID is required")
        with self._state:
            with self._db() as db:
                if instance_id is None:
                    rows = db.execute("SELECT record FROM instances ORDER BY "
                                      "(state NOT IN ('released','rejected')) DESC,rowid DESC LIMIT 116").fetchall()
                else:
                    rows = db.execute("SELECT record FROM instances WHERE instance_id=?", (instance_id,)).fetchall()
            records = [json.loads(row["record"]) for row in rows]
            for record in records:
                record["active_requests"] = self._active.get(record["instance_id"], 0)
        # Durable H2 receipts and immutable inputs are internal recovery details.
        return [self._public(record) for record in records]

    def options(self, model_type="llm"):
        options = getattr(self.management, "options", load_options)(model_type)
        return {**options, "resource_budget": self.broker.budget.as_dict(),
                "context_fit_available": model_type == "llm" and getattr(self.management, "extended_sdk", None) is not None,
                "endpoint": self.management.endpoint,
                "max_instances": 16, "inference_capacity_per_instance": 1,
                "max_inference_capacity_per_instance": (64 if getattr(self.management, "extended_sdk", None) is not None else 1)}

    def compact_status(self, *, before_rowid=None):
        """Bounded planning view; retain full ownership/recovery records in place."""
        if before_rowid is not None and (type(before_rowid) is not int or not 1 <= before_rowid < 2**63):
            raise ValueError("before_rowid must be a positive instance-history cursor")
        with self._state:
            with self._db() as db:
                active = db.execute("SELECT rowid,instance_id,state,record FROM instances WHERE state NOT IN "
                                    "('released','rejected') ORDER BY rowid DESC").fetchall()
                counts = dict(db.execute("SELECT state,COUNT(*) FROM instances WHERE state IN "
                                         "('released','rejected') GROUP BY state").fetchall())
                history = db.execute("SELECT rowid,instance_id,state,record FROM instances WHERE state IN "
                                     "('released','rejected') AND rowid < ? ORDER BY rowid DESC LIMIT 17",
                                     (before_rowid if before_rowid is not None else 2**63-1,)).fetchall()
            if len(active) > 16:
                raise ValueError("LM Studio ownership exceeds the active-instance bound")
            live = [self._compact_row(row, include_error=True) for row in active]
            page = []
            last_rowid = None
            for row in history:
                item = self._compact_row(row, include_error=False)
                if len(page) == 16 or len(_json([*page, item]).encode("utf-8")) > 8192:
                    break
                page.append(item)
                last_rowid = row["rowid"]
            if history and not page:
                raise ValueError("One LM Studio history summary exceeds the compact read bound")
            has_more = len(page) < len(history)
            return {"view": "compact", "active": live,
                    "history_counts": {state: counts.get(state, 0) for state in ("released", "rejected")},
                    "history": page, "has_more": has_more,
                    "next_before_rowid": last_rowid if has_more else None}

    def _compact_row(self, row, *, include_error):
        record = None
        try:
            record = json.loads(row["record"])
            value = self._compact_instance(record)
        except (KeyError, TypeError, AttributeError, ValueError):
            # Legacy summary shape must not hide unrelated live instances.
            # The database columns retain the exact identity for a detail read.
            value = {"instance_id": row["instance_id"], "state": row["state"], "summary_unavailable": True}
        if include_error:
            message = record.get("error_message") if isinstance(record, dict) else None
            value["error_message"] = (message.encode("utf-8", "replace")[:512].decode("utf-8", "ignore")
                                      if isinstance(message, str) else None)
        return value

    def _compact_instance(self, record):
        request = record["request"]
        config = request.get("config", {})
        snapshot = record.get("snapshot")
        context = None
        if snapshot and request.get("model_type") == "llm":
            try:
                context = request_context_tokens(snapshot)
            except (TypeError, ValueError, KeyError):
                pass
        gpu = config.get("gpu") or {}
        return {"instance_id": record["instance_id"], "state": record["state"],
                "model_key": request["model_key"], "model_type": request.get("model_type", "llm"),
                "requested_context_length": config.get("contextLength"),
                "context_tokens": context,
                "context_source": "lmstudio_per_prediction" if context is not None else "unknown",
                "main_gpu": gpu.get("mainGpu"), "gpu_offload": gpu.get("ratio"),
                "active_requests": self._active.get(record["instance_id"], 0),
                "inference_capacity": record.get("inference_capacity", 1),
                "routing_qualified": record.get("routing_qualified"),
                "idle_unload_seconds": request.get("ttl_seconds"),
                "error_code": record.get("error")[:128] if isinstance(record.get("error"), str) else None,
                "updated_at_ns": record.get("updated_at_ns")}

    def fit(self, *, model_key, config, resources):
        """Plan explicit context inside remaining reservations; never load/admit."""
        if not isinstance(model_key, str) or not 1 <= len(model_key) <= 512:
            raise ValueError("Choose an exact downloaded model key")
        config = validate_load_config(config, full_sdk=True)
        if "contextLength" not in config or config.get("autoFit") is True:
            raise ValueError("Choose an explicit maximum context before fitting")
        if (has_engine_overrides(config) or config.get("speculativeDraftMtp") or config.get("speculativeDraftSimple")
                or config.get("speculativeDraftModel")):
            raise ValueError("Automatic context fitting is unavailable with raw engine overrides or speculative drafts; use manual settings")
        resources = resources if isinstance(resources, ResourceVector) else ResourceVector.from_dict(resources)
        if resources.ram_bytes < 1024**2 or resources.provider_slots_by_provider or len(resources.vram_bytes_by_device) > 1:
            raise ValueError("Context fitting needs a RAM budget and CPU-only or one GPU; multiple-GPU loads use manual context")
        if config.get("gpu", {}).get("ratio") is None:
            raise ValueError("Choose CPU only or an explicit GPU offload setting before fitting")
        snapshot = self.broker.snapshot()
        budget = snapshot["budget"]
        # Batch admission protects interactive/recovery reserves. Subtract every
        # active/cleanup-required commitment too, including idle model leases.
        committed = [row["receipt"]["request"]["requested"] for row in snapshot["active_leases"]]
        protected = [budget["interactive_reserve"], budget["recovery_reserve"], *committed]
        total = budget["total"]
        ram = max(0, total["ram_bytes"] - sum(row["ram_bytes"] for row in protected))
        vram = {device: min(amount, max(0, total["vram_bytes_by_device"].get(device, 0)
                    - sum(row["vram_bytes_by_device"].get(device, 0) for row in protected)))
                for device, amount in resources.vram_bytes_by_device.items()}
        mib = 1024**2
        available = {**resources.as_dict(), "ram_bytes": min(resources.ram_bytes, ram) // mib * mib,
                     "vram_bytes_by_device": {key: value // mib * mib for key, value in vram.items()}}
        if not available["ram_bytes"] or any(value == 0 for value in available["vram_bytes_by_device"].values()):
            raise ValueError("No memory remains inside these reservations; review other workloads first")
        with self._exclusive():
            result = self.management.fit(model_key, config, available, cancellation=self._stop)
        suggested = ResourceVector.from_dict(result["resources"])
        if (suggested.ram_bytes < mib or suggested.ram_bytes > available["ram_bytes"]
                or set(suggested.vram_bytes_by_device) != set(available["vram_bytes_by_device"])
                or any(value > available["vram_bytes_by_device"][key] for key,value in suggested.vram_bytes_by_device.items())
                or any(suggested.as_dict()[key] != available[key] for key in available if key not in {"ram_bytes", "vram_bytes_by_device"})):
            raise ValueError("Fitted resources exceed the available reservation budgets")
        return {**result, "available_resources": available, "broker_revision": snapshot["revision"],
                "reservation_created": False, "model_loaded": False}

    def configured_model_routes(self):
        from .endpoint_model_pool import POOL_ROLES

        return [{"route_ref": item["route_ref"], "provider_id": "lmstudio",
                 "model": item["route_ref"].split("/", 1)[1], "privacy": "local_only", "transport": "openai_compatible",
                 "supported_roles": list(POOL_ROLES), "capacity": item["capacity"],
                 "context_tokens": item["context_tokens"], **self._route_tools(item["route_ref"].split("/", 1)[1])}
                for item in self.route_statuses() if item["published"]]

    def _snapshot(self, instance_id):
        with self._state:
            record = self._external.get(instance_id)
            if record is None:
                try:
                    record = self._get(instance_id)
                except LookupError:
                    return None
            return record.get("snapshot") if record.get("state") == "ready" else None

    def _route_tools(self, instance_id):
        """ctxfit1 (d): agent_tools / agent_tools_reason for this load when a tools check answered (route_tools), else
        nothing (unknown). Never fails a listing."""
        try:
            from .model_request_context import _limits_root
            from .route_tools import lmstudio_tools_key, tools_verdict
            keys = lmstudio_tools_key(self._snapshot(instance_id), self.management.endpoint)
            kept = None if keys is None else tools_verdict(_limits_root(), keys[0])
        except Exception as noted:
            note_failure("lmstudio.route_tools_read_failed",
                         "An LM Studio route's tools answer could not be read; the route is listed without it.",
                         component="lmstudio.lifecycle", error=noted, code="route_tools_unreadable",
                         correlation={"instance_id": instance_id})
            return {}
        return {} if kept is None else {"agent_tools": kept["agent_tools"], "agent_tools_reason": kept["reason"]}

    def _observe_ready(self, instance_id, how):
        """ctxfit1: once per distinct load (instance reference, context, parallel, shared cache), on a background
        thread so no load, adopt or listing waits: one durable inference.worker.context_read row of the window LM
        Studio reported and the per-sequence window AR uses, then, unless an answer is kept for this load, the same
        one-call tools check as an AR-started engine (TOOLS_PROBE_SECONDS absolute, through this route's own
        endpoint). Only a proper tool call is kept ("yes"); anything else is unknown. Never fails a load."""
        try:
            snapshot = self._snapshot(instance_id) if isinstance(instance_id, str) else None
            if snapshot is None:
                return
            config = snapshot.get("load_config") or {}
            seen = (snapshot.get("instanceReference"), snapshot.get("context_length"),
                    config.get("maxParallelPredictions", 1), config.get("useUnifiedKvCache"))
            with self._state:
                observed = self.__dict__.setdefault("_observed_loads", {})
                if observed.get(instance_id) == seen:
                    return
                observed[instance_id] = seen
            threading.Thread(target=self._observe_load, args=(instance_id, snapshot, how),
                             name="lmstudio-observe", daemon=True).start()
        except Exception as noted:
            note_failure("lmstudio.observe_ready_failed",
                         "A loaded LM Studio model could not be observed; its context, tools and thinking checks were skipped.",
                         component="lmstudio.lifecycle", error=noted, code="observe_ready_raised",
                         correlation={"instance_id": instance_id})

    def _observe_load(self, instance_id, snapshot, how):
        from .model_call_watch import record_step
        from .route_tools import lmstudio_tools_key
        try:
            config = snapshot.get("load_config") or {}
            keys = lmstudio_tools_key(snapshot, self.management.endpoint)
            shared = config.get("useUnifiedKvCache") is not False
            record_step("inference.worker.context_read",
                        "This LM Studio model's context window was read from LM Studio.", "lmstudio",
                        {"engine": "lm_studio", "source": "lm_studio_sdk", "how": how,
                         "server_window": snapshot.get("context_length"),
                         "server_window_is": "shared_by_sequences" if shared else "per_sequence",
                         "sequences": config.get("maxParallelPredictions", 1),
                         "request_context_tokens": request_context_tokens(snapshot), "generation": None,
                         "configuration_sha256": None if keys is None else keys[1]},
                        "observed", component="lmstudio.lifecycle")
        except Exception as noted:
            note_failure("lmstudio.context_read_unrecorded",
                         "A loaded LM Studio model's context window could not be recorded; its tools and thinking checks still run.",
                         component="lmstudio.lifecycle", error=noted, code="context_read_unrecorded",
                         correlation={"instance_id": instance_id})
        try:
            self._learn_tools(instance_id, snapshot)
        except Exception as noted_tools:
            note_failure("lmstudio.tools_check_failed",
                         "An LM Studio model's tools check ended with an error; the load itself is unaffected.",
                         component="lmstudio.lifecycle", error=noted_tools, code="tools_check_raised",
                         correlation={"instance_id": instance_id})
        try:
            self._learn_thinking(instance_id, snapshot)
        except Exception as noted_thinking:
            note_failure("lmstudio.thinking_check_failed",
                         "An LM Studio model's thinking check ended with an error; the load itself is unaffected.",
                         component="lmstudio.lifecycle", error=noted_thinking, code="thinking_check_raised",
                         correlation={"instance_id": instance_id})

    def _learn_thinking(self, instance_id, snapshot):
        """thinkfit1 (F3): once per load (the tools check's key), whether this load honours a per-request thinking
        switch, from the thinking tokens LM Studio reports. Kept only when the probe finished and the load is still the
        one it observed; otherwise nothing is kept and the next load asks again. Never fails a load."""
        from .model_call_watch import record_step
        from .model_request_context import _limits_root
        from .model_thinking import FORM_WORDS, keep_known, needs_probe
        from .route_tools import lmstudio_tools_key, record_thinking, thinking_verdict
        keys, root = lmstudio_tools_key(snapshot, self.management.endpoint), _limits_root()
        kept = None if keys is None or root is None else thinking_verdict(root, keys[0])
        if keys is None or root is None or not needs_probe(kept):
            return
        started = time.monotonic()
        try:
            verdict, seen = lmstudio_thinking_probe(self, instance_id, snapshot)
        except LMStudioLifecycleBusy:
            verdict, seen = None, "load_changed"
        except Exception:
            verdict, seen = None, "no_answer"
        if verdict is not None:
            current = self._snapshot(instance_id)
            if (not isinstance(current, dict) or current.get("instanceReference") != snapshot.get("instanceReference")
                    or lmstudio_tools_key(current, self.management.endpoint) != keys):
                verdict, seen = None, "load_changed"
        verdict = keep_known(verdict, kept)  # Codex 3
        if verdict is not None:
            record_thinking(root, keys[0], verdict, keys[1])
        state = None if verdict is None else verdict["state"]
        off = None if verdict is None else verdict["off_form"]
        record_step("inference.worker.thinking_probed",
                    ("This LM Studio model's thinking switch was checked once after its load: "
                     + {"off": "thinking turns off with " + FORM_WORDS.get(off or "", "a form"),
                        "lower": "no form turned thinking off; one lowered it",
                        "none_honoured": "no form changed its thinking",
                        "no_thinking": "it did not think on a short check",
                        "unreported": "its server shows no thinking, neither a token count nor a reasoning "
                                      "field, so nothing could be decided"}[state]
                     + "." if verdict is not None else
                     "This LM Studio model's thinking check did not finish; it is checked again at its next load."),
                    "lmstudio", {"state": state, "off_form": off, "low_form": None if verdict is None
                                 else verdict["low_form"], "seen": seen if verdict is None else verdict["seen"],
                                 "baseline_tokens": None if verdict is None else verdict["baseline_tokens"],
                                 "measure": None if verdict is None else verdict["measure"],
                                 "prefill_way": off == "prefill_empty",
                                 "seconds": round(time.monotonic() - started, 2), "configuration_sha256": keys[1]},
                    "succeeded" if verdict is not None else "unknown", component="lmstudio.lifecycle")

    def _learn_tools(self, instance_id, snapshot):
        from .model_call_watch import record_step
        from .model_request_context import _limits_root
        from .route_tools import lmstudio_tools_key, record_tools, tools_verdict
        from .inference_model_worker import TOOLS_PROBE_SECONDS
        keys, root = lmstudio_tools_key(snapshot, self.management.endpoint), _limits_root()
        if keys is None or root is None or tools_verdict(root, keys[0]) is not None:
            return
        started = time.monotonic()
        try:
            # Codex finding 2: the lifecycle's own executor, pinned to the load this check observed. Its identity is
            # checked when it is made, again at its slot, and once more below before anything is kept.
            executor = self.executor(instance_id, timeout_seconds=TOOLS_PROBE_SECONDS)
            if executor.adapter.instance_reference != snapshot.get("instanceReference"):
                raise LMStudioLifecycleBusy("The loaded LM Studio instance changed", code="route_unhealthy")
            kept, seen = lmstudio_tools_probe(executor, self._stop)
        except LMStudioLifecycleBusy:
            kept, seen = None, "load_changed"
        except Exception:
            kept, seen = None, "no_answer"
        if kept is not None:
            current = self._snapshot(instance_id)
            if (not isinstance(current, dict) or current.get("instanceReference") != snapshot.get("instanceReference")
                    or lmstudio_tools_key(current, self.management.endpoint) != keys):
                kept, seen = None, "load_changed"  # unloaded or replaced meanwhile: the answer is not this load's
        if kept is not None:
            record_tools(root, keys[0], kept, keys[1])
        record_step("inference.worker.tools_probed",
                    ("This LM Studio model's tool calling was checked once after its load." if kept is not None else
                     "This LM Studio model's tools check gave no answer to keep; it is checked again at its next load."),
                    "lmstudio", {"verdict": "yes" if kept is not None else "unknown", "seen": seen,
                                 "seconds": round(time.monotonic() - started, 2), "generation": None,
                                 "configuration_sha256": keys[1]},
                    "succeeded" if kept is not None else "unknown", component="lmstudio.lifecycle")

    def model_route_display_metadata(self):
        # route_statuses already budgets shared KV across confirmed predictions;
        # this reads cached ownership/readback, never probes or loads a model.
        return {item["route_ref"]: {"context_tokens": item["context_tokens"],
                                    "display_name": item["display_name"],
                                    "context_budget_source": "lmstudio_per_prediction"}
                for item in self.route_statuses() if item["published"]}

    def refresh_external_routes(self, inventory=None):
        """Observe loaded user instances without adopting load/unload ownership."""
        supplied_inventory = inventory is not None
        try:
            if inventory is None:
                observe = getattr(self.management, "loaded", self.management.inventory)
                inventory = observe(cancellation=self._stop)
            loaded = inventory.get("loaded")
            if not isinstance(loaded, list) or len(loaded) > 128:
                raise ValueError("Loaded LM Studio inventory exceeds its bound")
            from .lm_studio_load_options import has_engine_overrides
            rows = {}
            with self._state:
                owned = {r["instance_id"] for r in self.status() if r["state"] not in {"released", "rejected"}}
            for item in loaded:
                if not isinstance(item, dict) or item.get("type", "llm") != "llm":
                    continue
                instance = item.get("identifier")
                if not isinstance(instance, str) or not 1 <= len(instance) <= 96 or instance in owned:
                    continue
                snapshot = item if "context_length" in item else self.management.inspect(instance, cancellation=self._stop)
                context = snapshot.get("context_length")
                if (type(context) is not int or context < 512 or not snapshot.get("instanceReference")
                        or not isinstance(snapshot.get("modelKey"), str)
                        or has_engine_overrides(snapshot.get("load_config", {}))):
                    continue
                try:
                    request_context_tokens(snapshot)
                except ValueError:
                    # An unsupported per-prediction window only disqualifies this instance.
                    continue
                capacity = confirmed_capacity(snapshot.get("load_config", {}), snapshot)
                rows[instance] = {"instance_id": instance, "state": "ready", "snapshot": snapshot,
                                  "inference_capacity": capacity, "external": True}
            with self._state:
                self._external = rows if not self._stop.is_set() else {}
                self.external_refresh_error = None
                self._external_refresh_failures = 0
            for instance in rows:
                self._observe_ready(instance, "reuse")
            return self.route_statuses()
        except Exception as exc:
            had_routes = len(getattr(self, "_external", None) or ()) > 0
            with self._state:
                # A transient observation error is not evidence of an unload.
                # Executors still inspect exact identity and load limits before
                # use. A successful empty observation withdraws these rows.
                self._external_refresh_failures += 1
                if self._stop.is_set() or self._external_refresh_failures >= 3:
                    self._external = {}
                self.external_refresh_error = type(exc).__name__
            # Only the miss that withdraws the user's routes is a failure; a stop, a first or second miss, or no routes
            # to lose (LM Studio simply not running) is normal.
            if had_routes and not self._stop.is_set() and self._external_refresh_failures >= 3:
                note_failure("lmstudio.external_refresh_failed",
                             "The user's loaded LM Studio models could not be observed three times in a row; their routes were withdrawn until they are seen again.",
                             component="lmstudio.lifecycle", error=exc, code="external_refresh_failed",
                             attempts=self._external_refresh_failures)
            if supplied_inventory:
                raise
            return self.route_statuses()

    def route_statuses(self):
        """Read the owned per-instance inference permit without SDK/network work.

        H2 provider admission is separate from this one-instance permit. Its
        configured presence allows publication, but free H2 slots are not inferred.
        Terminal command history is omitted; at most 16 resident/pending owners
        contribute rows, including nonaccepting uncertain/loading instances.
        """
        with self._state:
            can_publish = (not self._closing and not self._stop.is_set()
                           and self._owner_fd is not None
                           and self.broker.budget.total.provider_slots_by_provider.get("lmstudio", 0) > 0)
            rows = []
            for item in self.status():
                if item["state"] in {"released", "rejected"} or item["request"]["model_type"] != "llm":
                    continue
                active = item["active_requests"]
                capacity = item.get("inference_capacity", 1)
                published = can_publish and item["state"] == "ready" and item.get("routing_qualified", True)
                available = capacity - active if published else 0
                rows.append({
                    "route_ref": "model-route:lmstudio/" + item["instance_id"],
                    "display_name": ((item.get("snapshot") or {}).get("displayName") or item["request"]["model_key"]),
                    "context_tokens": (request_context_tokens(item["snapshot"])
                                       if item.get("snapshot") and published else None),
                    "status_kind": "lmstudio_owned", "state": item["state"],
                    "published": published, "active_health": None, "worker_generation": None,
                    "capacity": capacity, "active_invocation_count": active, "available_capacity": available,
                    "queued_invocation_count": self.route_line.waiting(item["instance_id"]), "queueing_enabled": True,
                    "capacity_state": ("not_accepting" if not published else
                                       "available" if available else "saturated"),
                })
            for item in self._external.values():
                instance = item["instance_id"]
                active = self._active.get(instance, 0)
                capacity = item["inference_capacity"]
                published = can_publish and not any(r["route_ref"] == "model-route:lmstudio/" + instance for r in rows)
                rows.append({"route_ref": "model-route:lmstudio/" + instance,
                    "display_name": item["snapshot"].get("displayName") or item["snapshot"]["modelKey"], "context_tokens": request_context_tokens(item["snapshot"]),
                    "status_kind": "lmstudio_external", "state": "ready", "published": published,
                    "active_health": None, "worker_generation": None, "capacity": capacity,
                    "active_invocation_count": active, "available_capacity": max(0, capacity - active) if published else 0,
                    "queued_invocation_count": self.route_line.waiting(instance), "queueing_enabled": True,
                    "capacity_state": "not_accepting" if not published else "saturated" if active >= capacity else "available",
                    "lifecycle_owned": False})
            return rows

    def load(self, *, command_key, model_key, config, resources, model_type="llm", ttl_seconds=600):
        result = self._load_held(command_key=command_key, model_key=model_key, config=config, resources=resources,
                                 model_type=model_type, ttl_seconds=ttl_seconds)
        self._observe_ready(result.get("instance_id") if isinstance(result, dict) else None, "load")
        return result

    def _load_held(self, *, command_key, model_key, config, resources, model_type="llm", ttl_seconds=600):
        if not isinstance(command_key, str) or not 1 <= len(command_key) <= 128:
            raise ValueError("A bounded command key is required")
        if not isinstance(model_key, str) or not 1 <= len(model_key) <= 512:
            raise ValueError("A bounded model key is required")
        if type(ttl_seconds) is not int or not 0 <= ttl_seconds <= 604800:
            raise ValueError("TTL must be 0 (no automatic unload) or between 1 and 604800 seconds")
        config = validate_load_config(config, model_type, full_sdk=getattr(self.management, "extended_sdk", None) is not None)
        if "contextLength" not in config and config.get("autoFit") is not True:
            raise ValueError("An explicit context length is required")
        resources = resources if isinstance(resources, ResourceVector) else ResourceVector.from_dict(resources)
        if resources.ram_bytes < 1024 * 1024 or resources.provider_slots_by_provider:
            raise ValueError("Model residency needs a RAM estimate and no inference provider slots")
        if config.get("gpu", {}).get("ratio") != "off" and not resources.vram_bytes_by_device:
            raise ValueError("GPU loading requires explicit per-device VRAM reservations")
        request = {"endpoint": self.management.endpoint, "model_key": model_key,
                   "model_type": model_type, "config": config, "ttl_seconds": ttl_seconds,
                   "resources": resources.as_dict()}
        request_hash = hashlib.sha256(_json(request).encode()).hexdigest()
        with self._exclusive():
            if self._stop.is_set():
                raise LMStudioLifecycleBusy("LM Studio management is stopping")
            with self._db() as db:
                row = db.execute("SELECT request_hash,record FROM instances WHERE command_key=?", (command_key,)).fetchone()
                if row:
                    if row["request_hash"] != request_hash:
                        raise ValueError("Command key already belongs to different immutable input")
                    return self._public(json.loads(row["record"]))
                count = db.execute("SELECT COUNT(*) FROM instances").fetchone()[0]
                if count >= 10000:
                    raise RuntimeError("LM Studio command history reached its capacity")
                active = db.execute("SELECT COUNT(*) FROM instances WHERE state NOT IN ('released','rejected')").fetchone()[0]
                if active >= 16:
                    raise LMStudioLifecycleBusy("At most 16 owned model instances may be pending or loaded")
                instance_id = "ar-lms-" + uuid.uuid4().hex
                now = time.time_ns()
                resource_request = GlobalResourceRequest(
                    1, instance_id, instance_id, instance_id, "system", self.owner_instance_id,
                    AdmissionClass("batch"), resources, now, 900 * 10**9, 500, False,
                )
                record = {"instance_id": instance_id, "command_key": command_key, "state": "planned", "request": request,
                          "resource_request": resource_request.as_dict(), "receipt": None,
                          "snapshot": None, "progress": 0, "error": None, "updated_at_ns": now}
                db.execute("INSERT INTO instances VALUES (?,?,?,?,?)",
                           (instance_id, command_key, request_hash, _json(record), "planned"))
            try:
                outcome = self.broker.admit(resource_request, now_ns=time.time_ns())
                if not outcome.admitted:
                    record.update(state="rejected", error=outcome.reason)
                    self._save(record)
                    return self._public(record)
                record.update(receipt=outcome.receipt.as_dict(), state="admitted")
                self._save(record)
                self.broker.bind_activity(outcome.receipt, activity_kind="remote_job",
                                          activity_id=instance_id, now_ns=time.time_ns())
                record["state"] = "loading"
                self._save(record)
                last_progress = [0.0]

                def progress(value):
                    if self._stop.is_set():
                        raise RuntimeError("LM Studio model load was interrupted by shutdown")
                    if time.monotonic() - last_progress[0] >= 0.5:
                        record["progress"] = max(0, min(1, float(value)))
                        self._save(record)
                        last_progress[0] = time.monotonic()

                snapshot = self.management.load(model_key, instance_id, config=config,
                                                model_type=model_type, ttl_seconds=ttl_seconds,
                                                on_progress=progress, cancellation=self._stop)
                # Preserve a returned reference even if configuration readback
                # fails qualification, so this exact owned instance can be freed.
                record["snapshot"] = snapshot
                record["configuration_readback"] = compare_load_config(config, snapshot.get("load_config", {}))
                self._save(record)
                if (snapshot.get("modelKey") != model_key or not snapshot.get("instanceReference")
                        or not context_matches(config, snapshot, model_type)):
                    raise RuntimeError("Loaded instance readback does not match the requested model/context")
                capacity = confirmed_capacity(config, snapshot)
                if model_type == "llm":
                    request_context_tokens(snapshot)
                record.update(snapshot=snapshot, progress=1, state="ready", inference_capacity=capacity,
                    routing_qualified=not (has_engine_overrides(config) or has_engine_overrides(snapshot.get("load_config", {}))))
                if not record["routing_qualified"]:
                    record["routing_note"] = "Raw engine overrides can supersede typed limits. This model is managed but is not published as an agent route."
                self._save(record)
                return self._public(record)
            except LMStudioLoadRejectedError as exc:
                # Preserve the original rejection and checked absence before
                # releasing only this command's resources. Never retry the load.
                failure = _failure(exc.__cause__ or exc)
                _uncertain(record, failure, operation="load")
                record["load_rejection_confirmed_absent"] = True
                self._save(record)
                self._release_resources(record)
                record.update(state="rejected", **failure)
                self._save(record)
                raise
            except LMStudioNoEffectError as exc:
                self._release_resources(record)
                record.update(state="rejected", **_failure(exc))
                self._save(record)
                raise
            except BaseException as exc:
                # A timeout does not prove the remote load stopped. Preserve its
                # reservation and command instead of retrying a possibly live effect.
                _uncertain(record, _failure(exc), operation="load")
                self._save(record)
                raise

    @staticmethod
    def _public(record):
        import copy
        value = copy.deepcopy({k: v for k, v in record.items()
                               if k not in {"receipt", "resource_request", "reconcile_recheck"}})
        # Routine lifecycle results need placement/context, not the model's
        # full Jinja instructions repeated once per historical load. Preserve
        # the durable original; explicit SDK inspect still returns its content.
        for config in (value.get("request", {}).get("config", {}),
                       (value.get("snapshot") or {}).get("load_config", {})):
            template = config.get("promptTemplate")
            if template is not None:
                raw = _json(template).encode("utf-8")
                config["promptTemplate"] = {
                    "type": template.get("type") if isinstance(template, dict) else None,
                    "omitted": True, "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw),
                    "content_read": "lmstudio.inspect",
                }
        return value

    def _receipt(self, record):
        if record["receipt"] is not None:
            return GlobalResourceLeaseReceipt.from_dict(record["receipt"])
        # Recover the narrow crash window after admission but before receipt save.
        for view in self.broker.active_leases():
            if view.receipt.request.request_id == record["instance_id"]:
                record["receipt"] = view.receipt.as_dict()
                self._save(record)
                return view.receipt
        return None

    def _release_resources(self, record, *, reason="lmstudio_instance_absent"):
        receipt = self._receipt(record)
        if receipt is not None:
            identity = dict(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
                            owner_instance_id=receipt.request.owner_instance_id,
                            operation_id=receipt.request.operation_id)
            bindings = self.broker.activity_bindings(active_only=True)
            if any(b.activity_id == record["instance_id"] and b.lease_id == receipt.lease_id for b in bindings):
                self.broker.confirm_activity_stopped(**identity, activity_kind="remote_job",
                    activity_id=record["instance_id"], now_ns=time.time_ns(), reason=reason)
            self.broker.release(**identity, now_ns=time.time_ns(), reason=reason)
        record.update(state="released", error=None, error_message=None)
        self._save(record)

    def _inspect_owned(self, record, *, cancellation=None):
        if record["request"]["endpoint"] != self.management.endpoint:
            raise RuntimeError("LM Studio endpoint changed; reconnect to the recorded server")
        snapshot = self.management.inspect(record["instance_id"], record["request"]["model_type"], cancellation=cancellation)
        previous = record["snapshot"]
        if previous is None:
            raise RuntimeError("Interrupted load has no confirmed instance reference; explicit recovery is required")
        if snapshot.get("instanceReference") != previous.get("instanceReference"):
            raise RuntimeError("Owned instance was replaced outside AR; it will not be unloaded")
        return snapshot

    def unload(self, instance_id, *, idle_seconds=0):
        with self._exclusive():
            return self._unload(instance_id, idle_seconds=idle_seconds)

    def release_interrupted(self, instance_id, *, expected_command_key,
                            confirmed_remote_stop, operator_id, reason):
        """Record an operator's remote-stop confirmation, then verify absence.

        This is manual reconciliation, not automatic evidence that an SDK timeout
        stopped remote work. It never cancels, loads, or unloads a remote model.
        The application boundary must restrict this assertion to local operators.
        """
        if confirmed_remote_stop is not True:
            raise ValueError("Confirm that the remote load stopped before releasing its reservation")
        for name, value, maximum in (("instance_id", instance_id, 96),
                                     ("operator_id", operator_id, 256),
                                     ("reason", reason, 512),
                                     ("expected_command_key", expected_command_key, 128)):
            if (not isinstance(value, str) or not value.strip() or len(value) > maximum
                    or any(ord(c) < 32 for c in value)):
                raise ValueError(f"{name} must be bounded nonempty text without control characters")
        with self._exclusive():
            record = self._get(instance_id)
            if record["command_key"] != expected_command_key:
                raise ValueError("Recovery command does not match this owned load")
            if record["state"] == "released" and record.get("cleanup_confirmation"):
                return self._public(record)
            if record["state"] != "uncertain" or record["snapshot"] is not None:
                raise ValueError("Only an interrupted load without a confirmed instance needs this recovery")
            if self._active.get(instance_id, 0):
                raise LMStudioLifecycleBusy("Model still has active inference requests")
            if record["request"]["endpoint"] != self.management.endpoint:
                raise ValueError("Reconnect to the recorded LM Studio server before recovery")
            try:
                self.management.inspect(instance_id, record["request"]["model_type"])
            except LookupError:
                pass
            else:
                raise ValueError("The instance exists; recover and unload that exact instance instead")
            # Persist the operator assertion before releasing either resource.
            # If release fails, retry is safe through the same fenced broker.
            if not record.get("cleanup_confirmation"):
                record["cleanup_confirmation"] = {
                    "operator_id": operator_id, "reason": reason,
                    "confirmed_remote_stop": True, "endpoint": self.management.endpoint,
                    "command_key": expected_command_key, "instance_id": instance_id,
                    "observed": "instance_absent", "at_ns": time.time_ns(),
                }
                self._save(record)
            self._release_resources(record, reason="lmstudio_operator_confirmed_remote_stop")
            return self._public(record)

    def recovery_snapshot(self, instance_id):
        record = self._get(instance_id)
        if record["request"]["endpoint"] != self.management.endpoint:
            raise RuntimeError("Reconnect to the recorded LM Studio server before recovery")
        snapshot = self.management.inspect(instance_id, record["request"]["model_type"])
        return {"instance_id": instance_id, "state": record["state"], "observed": snapshot}

    def recover(self, instance_id, *, expected_reference):
        result = self._recover_held(instance_id, expected_reference=expected_reference)
        self._observe_ready(instance_id, "recover")
        return result

    def _recover_held(self, instance_id, *, expected_reference):
        """Explicitly accept an observed instance after an uncertain load.

        This never reloads or adopts a different known reference. Absent remote
        work remains uncertain; it cannot be released by this recovery action.
        """
        if not isinstance(expected_reference, str) or not 1 <= len(expected_reference) <= 512:
            raise ValueError("Recovery requires the observed instance reference")
        with self._exclusive():
            if self._stop.is_set():
                raise LMStudioLifecycleBusy("LM Studio management is stopping")
            record = self._get(instance_id)
            if record["state"] != "uncertain":
                raise ValueError("Only an uncertain instance needs recovery")
            snapshot = self.recovery_snapshot(instance_id)["observed"]
            previous = record["snapshot"]
            if (snapshot.get("instanceReference") != expected_reference
                    or (previous is not None and previous.get("instanceReference") != expected_reference)
                    or snapshot.get("modelKey") != record["request"]["model_key"]
                    or not context_matches(record["request"]["config"], snapshot, record["request"]["model_type"])):
                raise ValueError("Recovery observation changed or does not match the owned load")
            capacity = confirmed_capacity(record["request"]["config"], snapshot)
            if record["request"]["model_type"] == "llm":
                request_context_tokens(snapshot)
            receipt = self._receipt(record)
            if receipt is None:
                raise RuntimeError("Recovery requires the existing resource reservation")
            renewed = self.broker.renew(lease_id=receipt.lease_id, fencing_token=receipt.fencing_token,
                owner_instance_id=receipt.request.owner_instance_id, now_ns=time.time_ns(), lease_duration_ns=900 * 10**9)
            record.update(snapshot=snapshot, receipt=renewed.as_dict(), state="ready", progress=1,
                          inference_capacity=capacity, routing_qualified=not (has_engine_overrides(record["request"]["config"]) or has_engine_overrides(snapshot.get("load_config", {}))),
                          error=None, error_message=None,
                          configuration_readback=compare_load_config(record["request"]["config"], snapshot.get("load_config", {})))
            self._save(record)
            return self._public(record)

    def _unload(self, instance_id, *, idle_seconds=0):
        if type(idle_seconds) is not int or not 0 <= idle_seconds <= 604800:
            raise ValueError("Idle unload needs a supported whole number of seconds")
        record = self._get(instance_id)
        if record["state"] in {"released", "rejected"}:
            return self._public(record)
        with self._state:
            if self._active.get(instance_id, 0):
                raise LMStudioLifecycleBusy("Model still has active inference requests")
            if idle_seconds and time.monotonic()-self._last_activity.get(instance_id, 0) < idle_seconds:
                raise LMStudioLifecycleBusy("Model was used recently; idle unload was skipped")
            record["state"] = "unloading"
            self._save(record)
        try:
            try:
                snapshot = self._inspect_owned(record)
            except LookupError:
                if record["snapshot"] is None:
                    raise RuntimeError("An absent interrupted load is not proof its remote work has stopped") from None
            else:
                self.management.unload(instance_id, record["request"]["model_type"],
                                       expected_reference=snapshot["instanceReference"])
            self._release_resources(record)
            return self._public(record)
        except BaseException as exc:
            _uncertain(record, _failure(exc), operation="unload")
            self._save(record)
            raise

    def reconcile(self):
        """Observe known instances and renew their leases; never infer or reload."""
        with self._exclusive():
            for item in self.status():
                if item["state"] in {"released", "rejected"}:
                    continue
                record = self._get(item["instance_id"])
                try:
                    receipt = self._receipt(record)
                    if receipt is not None:
                        renewed = self.broker.renew(lease_id=receipt.lease_id,
                            fencing_token=receipt.fencing_token, owner_instance_id=receipt.request.owner_instance_id,
                            now_ns=time.time_ns(), lease_duration_ns=900 * 10**9)
                        record["receipt"] = renewed.as_dict()
                    snapshot = self._inspect_owned(record, cancellation=self._stop)
                    if record.get("reconcile_recheck") and receipt is not None and not self._stop.is_set():
                        previous = record["snapshot"]
                        if any(snapshot.get(key) != previous.get(key)
                               for key in ("modelKey", "context_length", "load_config")):
                            raise RuntimeError("Owned instance load readback changed")
                        record["state"] = "ready"
                    if record["state"] == "ready":
                        record.update(error=None, error_message=None)
                except LookupError as noted:
                    if record["snapshot"] is not None:
                        self._release_resources(record)
                    else:
                        # A model the person unloaded (or its idle timeout did) is normal; only an interrupted load
                        # that turns uncertain is noted, once (an uncertain one is checked again every minute).
                        if record.get("state") != "uncertain":
                            note_failure("lmstudio.owned_load_unconfirmed",
                                         "An interrupted LM Studio load was not found; it is marked uncertain and its reservation is kept.",
                                         component="lmstudio.lifecycle", error=noted, code="unconfirmed_remote_load",
                                         correlation={"instance_id": item.get("instance_id")})
                        _uncertain(record, {
                            "error": "unconfirmed_remote_load",
                            "error_message": "No loaded instance was found. The interrupted load may still be running; "
                                             "its resource reservation is retained.",
                        }, operation="reconcile")
                except Exception as exc:
                    # AR's own stop ends the check by cancelling it: normal. An uncertain model is checked again every
                    # minute: noted once, when it turns uncertain.
                    if not self._stop.is_set() and record.get("state") != "uncertain":
                        note_failure("lmstudio.owned_instance_check_failed",
                                     "A check of an owned LM Studio model failed; the model is marked uncertain and its route is unpublished.",
                                     component="lmstudio.lifecycle", error=exc, code="owned_instance_check_failed",
                                     correlation={"instance_id": item.get("instance_id")})
                    if record["state"] == "ready":
                        record["reconcile_recheck"] = True
                    _uncertain(record, _failure(exc), operation="reconcile")
                self._save(record)
            return self.status()

    def executor(self, instance_id, *, privacy="local_only", **kwargs):
        with self._state:
            external = instance_id in self._external
            record = self._external[instance_id] if external else self._get(instance_id)
            if record["state"] != "ready" or (not external and record["request"]["model_type"] != "llm") or not record.get("routing_qualified", True):
                raise LMStudioLifecycleBusy("LM Studio route is not ready for chat", code="route_unhealthy")
        kwargs.setdefault("timeout_seconds", self.request_timeout_seconds)
        adapter = LMStudioModelAdapter(self.management, instance_id, privacy=privacy, **kwargs)
        snapshot = record["snapshot"]
        config = snapshot.get("load_config", {})
        if (adapter.instance_reference != snapshot["instanceReference"]
                or adapter.loaded_context_tokens != snapshot.get("context_length")
                or any(adapter.context_readback.get(key) != config.get(key)
                       for key in ("maxParallelPredictions", "useUnifiedKvCache"))):
            raise LMStudioLifecycleBusy("LM Studio route identity or load limits changed", code="route_unhealthy")
        try:  # thinkfit1: never fails a route.
            from .model_request_context import _limits_root
            from .model_thinking import declared_tags, forms_from_verdict, text_tags_from_verdict
            from .route_tools import lmstudio_tools_key, thinking_verdict
            adapter.ready_known = True
            adapter.thinking_tags = declared_tags(config.get("reasoningParsing"))
            keys = lmstudio_tools_key(snapshot, self.management.endpoint)
            verdict = None if keys is None else thinking_verdict(_limits_root(), keys[0])
            if verdict is not None:
                adapter.thinking_forms = forms_from_verdict(verdict)
                adapter.text_thinking_tags = text_tags_from_verdict(verdict)
        except Exception as noted:
            note_failure("lmstudio.thinking_forms_read_failed",
                         "An LM Studio model's learned thinking settings could not be applied; the call goes out without them.",
                         component="lmstudio.lifecycle", error=noted, code="thinking_forms_unreadable",
                         correlation={"instance_id": instance_id})
        return _OwnedExecutor(self, adapter, external=external)

    def recorded_route(self, instance_id, *, privacy="local_only"):
        """Source308a: the route a ready instance's executor would carry (same endpoint, instance and model key), read
        from this manager's own records with no SDK call; the executor's adapter inspects. None when unrecorded.
        The key is the one recorded at load (or the last poll); reconcile doesn't write a live key back, so a different
        model later loaded under the same instance id could be listed as another model while create, which inspects,
        still sees the author's. Accepted: rare, the listing is only a hint, and the sticky refusal (G2) stops a loop."""
        from .model_provider import ModelRoute
        with self._state:
            record = self._external.get(instance_id)
            if record is None:
                try:
                    record = self._get(instance_id)
                except LookupError:
                    return None
            if record.get("state") != "ready" or not record.get("routing_qualified", True):
                return None
            key = (record.get("snapshot") or {}).get("modelKey")
        if not isinstance(key, str) or not key:
            return None
        return ModelRoute("lmstudio", self.management.endpoint + "/v1", instance_id, privacy, model_key=key)

    def start(self):
        if self._maintenance is not None:
            return

        def maintain():
            last_reconcile = 0.0
            while not self._stop.is_set():
                self.refresh_external_routes()
                try:
                    if time.monotonic() - last_reconcile >= 60:
                        self.reconcile()
                        last_reconcile = time.monotonic()
                except LMStudioLifecycleBusy:
                    pass
                except Exception as exc:
                    # Durable records remain available; do not release on a
                    # maintenance failure or lose the only renewal worker.
                    if not self._stop.is_set():  # AR's own stop ends the check by cancelling it: normal
                        note_failure("lmstudio.maintenance_failed",
                                     "The LM Studio ownership check failed; it is tried again in 15 seconds and nothing is released.",
                                     component="lmstudio.lifecycle", error=exc, code="maintenance_reconcile_failed")
                    self.last_maintenance_error = type(exc).__name__
                else:
                    self.last_maintenance_error = None
                if self._stop.wait(15):
                    break

        self._maintenance = threading.Thread(target=maintain, name="ar-lmstudio-ownership", daemon=True)
        self._maintenance.start()

    def stop(self):
        if self._owner_fd is None:
            return {"released": True, "remaining_instances": 0}
        with self._state:
            self._stop.set()
        if self._maintenance is not None:
            self._maintenance.join(timeout=2)
            if self._maintenance.is_alive():
                raise LMStudioLifecycleBusy("LM Studio maintenance is still stopping")
        with self._exclusive():
            with self._state:
                self._closing = True
            failures = []
            for record in self.status():
                if record["state"] not in {"released", "rejected"}:
                    try:
                        self._unload(record["instance_id"])
                    except Exception as noted:
                        note_failure("lmstudio.shutdown_unload_failed",
                                     "An owned LM Studio model could not be unloaded at shutdown; shutdown asks for cleanup.",
                                     component="lmstudio.lifecycle", error=noted, code="owned_instance_unload_failed",
                                     correlation={"instance_id": record.get("instance_id")})
                        failures.append(record["instance_id"])
            if failures:
                with self._state:
                    self._closing = False
                raise RuntimeError("LM Studio shutdown requires cleanup: " + ", ".join(failures))
            sdk = getattr(self.management, "extended_sdk", None)
            if sdk is not None:
                sdk.stop()
            transport = getattr(self.management, "transport", None)
            if transport is not None:
                try:
                    transport.stop()
                except Exception:
                    with self._state:
                        self._closing = False
                    raise
            with self._state:
                os.close(self._owner_fd)
                self._owner_fd = None
            return {"released": True, "remaining_instances": 0}


class _OwnedExecutor:
    native_tool_owner = False

    @property
    def host_only_exchange(self):
        return getattr(self.adapter, "host_only_exchange", False) is True

    def __init__(self, owner, adapter, *, external=False):
        self.owner = owner
        self.adapter = adapter
        self.external = external
        self.route = adapter.route
        self.context_tokens = adapter.context_tokens

    @property
    def thinking_forms(self):
        """thinkfit1: the request thinking levels this load honours ({"none": form, "low": form}), or None."""
        forms = getattr(self.adapter, "thinking_forms", None)
        return dict(forms) if isinstance(forms, dict) else None

    @property
    def supports_prompt_token_count(self):
        return getattr(self.adapter, "supports_prompt_token_count", False)

    @property
    def prompt_counter_identity(self):
        return getattr(self.adapter, 'prompt_counter_identity', None)

    def measure_prompt_tokens(self, request, **kwargs):
        try:
            return self._with_instance(self.adapter.measure_prompt_tokens, request, **kwargs)
        except LMStudioLifecycleBusy as error:
            if error.code != "capacity_exhausted":
                raise
            # Counting is optional. Saturation keeps the conservative estimate;
            # execution still requires its own permit and exact SDK identity.
            return None

    def execute(self, request, **kwargs):
        return self.owner.route_line.attempt(
            self.adapter.instance_id, cancellation=kwargs.get("cancellation"), stop=self.owner._stop, busy=LMStudioSlotsBusy,
            call_timeout_seconds=self.owner.request_timeout_seconds,
            call=lambda entered: self._with_instance(self.adapter.execute, request, entered=entered, **kwargs))

    def _with_instance(self, call, request, *, entered=None, **kwargs):
        instance_id = self.adapter.instance_id
        with self.owner._state:
            record = self.owner._external.get(instance_id) if self.external else self.owner._get(instance_id)
            if self.owner._closing or self.owner._stop.is_set() or record is None or record["state"] != "ready":
                raise LMStudioLifecycleBusy("LM Studio route is not ready", code="route_unhealthy")
            if self.external and record["snapshot"]["instanceReference"] != self.adapter.instance_reference:
                raise LMStudioLifecycleBusy("The loaded LM Studio instance changed", code="route_unhealthy")
            active = self.owner._active.get(instance_id, 0)
            if active >= record.get("inference_capacity", 1):
                message = ("LM Studio instance is already serving a request" if record.get("inference_capacity", 1) == 1
                           else "LM Studio instance has no free prediction slots")
                raise LMStudioSlotsBusy(message)
            self.owner._active[instance_id] = active + 1
        if entered is not None:
            entered()
        try:
            return call(request, **kwargs)
        finally:
            with self.owner._state:
                self.owner._last_activity[instance_id] = time.monotonic()
                remaining = self.owner._active[instance_id] - 1
                if remaining:
                    self.owner._active[instance_id] = remaining
                else:
                    self.owner._active.pop(instance_id, None)
            self.owner.route_line.released()
