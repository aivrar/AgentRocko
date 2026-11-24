"""Unified fleet controller — the foundation for loading, stacking, and
routing model services across engines and GPUs.

Everything related to "start/stop a model with specific GPU + memory + engine
knobs" goes through here. The old direct POSTs to /api/llama/start and
/api/vllm/start still exist for compatibility, but new callers (UI, agent
tools, tests) use the fleet HTTP endpoints in shared/fleet_http.py and never
hand-build engine CLI strings.

Key design decisions:
  - GPU selection is always PCI-bus-ID based. Callers specify
    gpu=0 (3060 on this box, lowest PCI bus) or gpu=1 (3090), or
    gpu="0,1" for tensor-parallel across both. No FASTEST_FIRST surprises.
  - vLLM gets spawned with PYTHONPATH pointing at vllm_services/prelude so our
    memory-profiler monkey-patch applies before any CUDA work happens.
    This is what makes concurrent loading across GPUs work despite the
    WSL2 nvidia-smi [N/A] phantom-process bug.
  - The fleet registry is the source of truth for what's loaded where.
    It's shared with the agent router so /api/agent/chat can still route
    to what we started via HTTP.
  - Stacking (multiple models on one GPU) is allowed but memory-checked:
    the caller either explicitly passes stack=True after confirming VRAM
    will fit, or the controller refuses and returns an error with the
    numbers.
  - Port allocation is deterministic within a pool. Each service gets a
    stable service_id; the port is an implementation detail clients can
    ignore.
"""
import json
import importlib.metadata as importlib_metadata
import logging
import os
import re
import shlex
import subprocess
import threading
import time

from bridge_common import (
    LOG_DIR,
    MODELS_DIR,
    app_cache_env_shell,
    app_cache_path,
    clear_bridge_busy,
    detect_gpus,
    ensure_app_cache_dirs,
    engine_base_url,
    mark_bridge_busy,
)
from shared.capabilities import (
    MODEL_RESPONSIBILITIES,
    normalize_model_responsibility,
)

log = logging.getLogger("bridge.fleet_controller")

_APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_PRELUDE_DIR = "/opt/app/vllm_services/prelude"


def _vllm_dependency_version_refusal():
    """Return a fast refusal for known late-failing vLLM dependencies.

    FlashInfer checks its Python/cubin versions only while constructing a
    model. On a cold portable VHDX that can waste several minutes before the
    deterministic mismatch surfaces. Both distributions are optional, so a
    missing package is left to vLLM's own backend selection; only an installed
    but unequal pair is rejected here.
    """
    try:
        python_version = importlib_metadata.version("flashinfer-python")
        cubin_version = importlib_metadata.version("flashinfer-cubin")
    except importlib_metadata.PackageNotFoundError:
        return None
    if python_version == cubin_version:
        return None
    return (
        "vLLM runtime dependency mismatch: flashinfer-python=="
        f"{python_version} but flashinfer-cubin=={cubin_version}. Run the "
        "managed vLLM setup/update to install an exact matching cubin from "
        "https://flashinfer.ai/whl before loading a model."
    )

# Pickup 2026-05-02 PM (#18 robustness): cap concurrent ``load_model``
# calls. Each load forks a heavy engine subprocess (llama.cpp can take
# ~5-15 minutes during a TurboQuant first-load; vLLM ~3-6 minutes
# warmup). Without this cap, a malicious or buggy client could
# hammer ``/api/fleet/load`` 50× in parallel, fork-bombing the kernel
# (PID exhaustion, FD exhaustion, /dev/shm pressure, CUDA context
# thrash). The bounded semaphore is the simplest defense — excess
# requests get a clean ``FleetLoadError`` and the HTTP layer translates
# that to 429 Too Many Requests.
#
# Default of 4 covers any realistic operator workflow (4 cards × 1
# engine each = 4) while still rejecting fork-bomb attempts. Operators
# loading >4 simultaneous models can override via env.
#
# ``TQ_LOAD_QUEUE_TIMEOUT_S`` controls whether requests block waiting
# for a slot (positive value = wait up to N seconds) or reject
# immediately (0). Default 0 because long-running blocking inside an
# HTTP handler ties up a bridge worker thread; non-blocking is the
# safer default.
_LOAD_CONCURRENCY = max(1, int(os.environ.get("TQ_LOAD_CONCURRENCY", "4")))
_LOAD_QUEUE_TIMEOUT_S = float(os.environ.get("TQ_LOAD_QUEUE_TIMEOUT_S", "0"))
_LOAD_SEMAPHORE = threading.BoundedSemaphore(_LOAD_CONCURRENCY)
_load_metrics_lock = threading.Lock()
_load_metrics = {"in_flight": 0, "rejected": 0, "peak_in_flight": 0}

_POST_UNLOAD_CACHE_LOCK = threading.Lock()
_post_unload_cache_timer = None


class _LoadSlot:
    """Context manager for the load_model concurrency cap.

    Usage::

        with _LoadSlot():
            ... heavy load work ...

    Acquires from ``_LOAD_SEMAPHORE`` with the configured queue
    timeout. Raises ``FleetLoadError`` (so it surfaces as 400/429 to
    HTTP callers) when no slot is available. Releases on context exit
    even if the wrapped block raises.
    """

    def __enter__(self):
        timeout = _LOAD_QUEUE_TIMEOUT_S
        acquired = _LOAD_SEMAPHORE.acquire(
            blocking=timeout > 0,
            timeout=timeout if timeout > 0 else None,
        )
        if not acquired:
            with _load_metrics_lock:
                _load_metrics["rejected"] += 1
            raise FleetLoadError(
                f"too many concurrent loads (cap={_LOAD_CONCURRENCY}); "
                f"retry in a few seconds, or set TQ_LOAD_CONCURRENCY "
                f"higher if your hardware supports it"
            )
        with _load_metrics_lock:
            _load_metrics["in_flight"] += 1
            if _load_metrics["in_flight"] > _load_metrics["peak_in_flight"]:
                _load_metrics["peak_in_flight"] = _load_metrics["in_flight"]
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        with _load_metrics_lock:
            _load_metrics["in_flight"] = max(0, _load_metrics["in_flight"] - 1)
        try:
            _LOAD_SEMAPHORE.release()
        except ValueError:
            # BoundedSemaphore raises on over-release. Belt-and-suspenders
            # against double-release if a future refactor accidentally
            # nests _LoadSlot.
            pass


def load_concurrency_metrics():
    """Read-only snapshot of the load-concurrency cap state. Useful for
    /api/fleet/diagnostics or stress tests verifying the cap engaged."""
    with _load_metrics_lock:
        return {
            "cap": _LOAD_CONCURRENCY,
            "queue_timeout_s": _LOAD_QUEUE_TIMEOUT_S,
            **dict(_load_metrics),
        }


def _engine_bind_host() -> str:
    """B-03 (audit 2026-04-26): host the spawned model engine binds to.

    The pre-audit default was ``0.0.0.0`` for both llama.cpp and vLLM,
    making each engine an unauthenticated OpenAI-compatible API on
    every interface. The audit recommended loopback by default — but
    the deployment contract assumes operators reach engine ports
    directly via the WSL2 distro's internal IP (the bridge UI shows
    ``base_url="http://localhost:<port>/v1"`` examples and
    direct-curl-from-Windows workflows rely on the WSL IP being
    listened-on). Defaulting to loopback would silently break those.
    The improvement is operator-facing:
      1. ``TQ_ENGINE_BIND_HOST=<ip>`` wins (explicit operator choice).
      2. Otherwise default ``0.0.0.0`` to preserve current contract.
      3. Operators who want loopback set
         ``TQ_ENGINE_BIND_HOST=127.0.0.1`` (or use a network firewall).
    Track in audit followup B-03 — the right structural fix is to
    proxy engine traffic THROUGH the authenticated bridge so engines
    can safely bind loopback. That refactor is multi-day; this change
    surfaces the env knob without breaking existing flows.
    """
    explicit = os.environ.get("TQ_ENGINE_BIND_HOST", "").strip()
    if explicit:
        return explicit
    return "0.0.0.0"

# vLLM caches its per-config compile artifacts under this path. Each
# subdirectory is a hash keyed by model + config. Each contains small
# text files that vLLM re-reads on subsequent loads via
# `ast.literal_eval`. If one of those files is truncated or garbled
# (e.g. a prior load crashed mid-write), the next load crashes in
# `initialize_cache` with an unhelpful `SyntaxError` that kills the
# EngineCore subprocess before it can report a useful error. We scan
# and evict broken entries once per bridge lifetime.
_VLLM_COMPILE_CACHE = app_cache_path("vllm", "torch_compile_cache")
_VLLM_TRITON_CACHE = app_cache_path("vllm", "triton")
_vllm_compile_cache_scanned = False
_vllm_compile_cache_lock = threading.Lock()

_LLAMACPP_BIN_STOCK = "/opt/llama-stock/build/bin/llama-server"
_LLAMACPP_BIN_BUUN  = "/opt/llama-buun/build/bin/llama-server"
_LLAMACPP_BIN_ROTOR = "/opt/llama-rotor/build/bin/llama-server"
_LLAMACPP_BIN_PRISM = "/opt/llama-prism/build/bin/llama-server"
_VLLM_BIN = "/opt/tq-python/bin/vllm"

# Wave 0 F-M12: closed allowlist for --quantization. Pinned to the
# names vLLM actually recognizes and that the test matrix has
# exercised. NVFP4 ships as ``modelopt`` / ``modelopt_fp4`` (NVIDIA
# ModelOpt pipelines); Gemma 4 31B NVFP4 uses ``modelopt``. FP8 paths
# are the three vLLM names (``fp8`` auto, plus explicit W8A8/W8A16
# variants when the checkpoint exposes them). AWQ / GPTQ cover the
# popular community quant pipelines including the Marlin-accelerated
# variants. ``compressed-tensors`` covers red-hat-ai unified
# checkpoints. Keep this list narrow — a typo here dropping through to
# vLLM wastes a cold-load before failing.
_ALLOWED_VLLM_QUANTIZATIONS = frozenset({
    "modelopt",         # NVFP4 / ModelOpt generic — Gemma 4 31B NVFP4
    "modelopt_fp4",     # NVFP4 explicit
    "fp8",              # FP8 auto
    "fp8_e4m3",
    "fp8_e5m2",
    "awq",
    "awq_marlin",
    "gptq",
    "gptq_marlin",
    "gptq_marlin_24",
    "compressed-tensors",
    "bitsandbytes",
    "deepspeedfp",
    "experts_int8",
    "aqlm",
    "hqq",
})

# Cache types that are implemented in the RotorQuant (johndpope) build.
_ROTORQUANT_CACHE_TYPES = frozenset({
    "planar3", "planar4",
    "iso3", "iso4",
})

# Cache types that are implemented in the TurboQuant (buun) build. A
# `startswith("turbo")` fallback at the call site catches any future
# variant that hasn't been added to this set yet.
_TURBOQUANT_CACHE_TYPES = frozenset({
    "turbo2", "turbo3", "turbo4",
    "turbo2_tcq", "turbo3_tcq",
})


_LLAMACPP_RUNTIME_BINS = {
    "stock": _LLAMACPP_BIN_STOCK,
    "buun": _LLAMACPP_BIN_BUUN,
    "rotor": _LLAMACPP_BIN_ROTOR,
    "prism": _LLAMACPP_BIN_PRISM,
}


def _normalize_llamacpp_runtime(runtime_build):
    value = str(runtime_build or "auto").strip().lower()
    aliases = {
        "": "auto", "automatic": "auto", "upstream": "stock",
        "turboquant": "buun", "rotorquant": "rotor", "bonsai": "prism",
    }
    value = aliases.get(value, value)
    if value not in {"auto", *_LLAMACPP_RUNTIME_BINS}:
        raise ValueError(
            "runtime_build must be one of auto, stock, buun, rotor, prism; "
            f"got {runtime_build!r}"
        )
    return value


def _resolve_llamacpp_bin(kv_cache_dtype, runtime_build="auto"):
    """Pick the llama-server binary that supports the requested cache type.

    Routing:
      * iso* / planar*       → rotor fork
      * turbo* (any variant) → buun fork
      * explicit runtime     → that managed build
      * anything else        → stock (pure upstream ggml-org/llama.cpp)

    The stock set is intentionally NOT enumerated: any type not claimed
    by a fork routes to stock, so unknown names fail loud via the stock
    binary's own validator rather than silently being misrouted to a
    fork whose `--help` accepts the stock set as a superset.
    """
    runtime = _normalize_llamacpp_runtime(runtime_build)
    if runtime != "auto":
        return _LLAMACPP_RUNTIME_BINS[runtime]
    tokens = _cache_type_tokens(kv_cache_dtype)
    if tokens & _ROTORQUANT_CACHE_TYPES:
        return _LLAMACPP_BIN_ROTOR
    if tokens & _TURBOQUANT_CACHE_TYPES or any(t.startswith("turbo") for t in tokens):
        return _LLAMACPP_BIN_BUUN
    return _LLAMACPP_BIN_STOCK


def _validate_llamacpp_runtime_cache(runtime_build, kv_cache_dtype):
    """Reject an explicit fork paired with another fork's private KV type."""
    runtime = _normalize_llamacpp_runtime(runtime_build)
    if runtime == "auto":
        return
    tokens = _cache_type_tokens(kv_cache_dtype)
    rotor = bool(tokens & _ROTORQUANT_CACHE_TYPES)
    buun = bool(
        tokens & _TURBOQUANT_CACHE_TYPES
        or any(token.startswith("turbo") for token in tokens)
    )
    if rotor and runtime != "rotor":
        raise ValueError(
            f"runtime_build={runtime!r} does not provide RotorQuant cache "
            f"type(s) {sorted(tokens & _ROTORQUANT_CACHE_TYPES)}"
        )
    if buun and runtime != "buun":
        raise ValueError(
            f"runtime_build={runtime!r} does not provide TurboQuant cache types"
        )


# Cache types whose CUDA kernels in the buun TurboQuant and rotor
# PlanarQuant/IsoQuant forks do not implement tensor_split multi-GPU.
# Empirically verified: turbo3_tcq crashes in ggml_cuda_turbo_prefill_attend
# on device 1 during warmup; planar/iso kernels share the same single-device
# assumption. The UI disables these types when the user picks multi-GPU;
# the bridge mirrors the guard so API callers (curl, MCP, agent workflows)
# can't crash the engine by going around the UI.
_SINGLE_GPU_ONLY_CACHE_TYPES = frozenset({
    "turbo2", "turbo3", "turbo4", "turbo2_tcq", "turbo3_tcq",
    "planar3", "planar4", "iso3", "iso4",
})

_LOAD_GUARD_MARKER = os.environ.get(
    "TQ_LOAD_GUARD_MARKER",
    os.path.join(LOG_DIR, "fleet_cold_load_inflight.json"),
)


def _unload_port_free_timeout() -> float:
    """Bound UI/API unload waits when an engine is stuck in startup.

    The lower-level port helper keeps the historical 90s default because
    some scripted reload loops want the full TIME_WAIT guarantee. The HTTP
    unload path should not hold a UI click that long, especially when the
    target process is in uninterruptible I/O during model load. Operators can
    restore the old wait with TQ_UNLOAD_PORT_FREE_TIMEOUT_S=90.
    """
    try:
        return max(0.0, float(os.environ.get("TQ_UNLOAD_PORT_FREE_TIMEOUT_S", "8")))
    except (TypeError, ValueError):
        return 8.0


def _unload_port_free_interval() -> float:
    try:
        return max(0.05, float(os.environ.get("TQ_UNLOAD_PORT_FREE_INTERVAL_S", "0.25")))
    except (TypeError, ValueError):
        return 0.25

_LOAD_SAFETY_OFF_VALUES = {"0", "false", "no", "off"}


def _cache_type_tokens(kv_cache_dtype):
    """Normalize a kv_cache_dtype string (scalar or K:x,V:y) to a set of
    lowercased cache-type tokens so callers can membership-check against
    _SINGLE_GPU_ONLY_CACHE_TYPES without worrying about syntax variants."""
    if not kv_cache_dtype:
        return set()
    raw = str(kv_cache_dtype).strip()
    if ":" in raw and "," in raw:
        out = set()
        for part in raw.split(","):
            _, _, val = part.partition(":")
            out.add(val.strip().lower())
        return out
    return {raw.lower()}


def _parse_cache_kv_pair(kv_cache_dtype):
    """Extract the K and V types as a (k_type, v_type) tuple of lowercased
    strings. Scalar forms return the same type for both slots. Asymmetric
    `K:x,V:y` forms return (x, y). Unknown/missing returns (None, None).
    Used by the K/V mismatch guard which needs to reason about K and V
    independently, unlike `_cache_type_tokens` which flattens them."""
    if not kv_cache_dtype:
        return (None, None)
    raw = str(kv_cache_dtype).strip()
    if ":" in raw and "," in raw:
        k_type = v_type = None
        for part in raw.split(","):
            key, _, val = part.partition(":")
            key = key.strip().upper()
            val = val.strip().lower()
            if key == "K":
                k_type = val
            elif key == "V":
                v_type = val
        return (k_type, v_type)
    scalar = raw.lower()
    return (scalar, scalar)


def _safe_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _safe_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


from shared.ports import FLEET_PORT_MIN as _FLEET_PORT_MIN, FLEET_PORT_MAX as _FLEET_PORT_MAX

_HEALTH_POLL_INTERVAL = float(os.environ.get("TQ_FLEET_POLL_INTERVAL", "2.0"))
# Phase 6.5: make the sync-poll cap configurable. Default 60 attempts ×
# 2.0s = 120s, matching prior behavior. Operators running very large
# models (vLLM cold compile on a 70B) can extend via
# `TQ_FLEET_POLL_ATTEMPTS`; the ready-watcher still takes over beyond
# the sync cap for legacy and fleet-load alike.
_HEALTH_POLL_ATTEMPTS = int(os.environ.get("TQ_FLEET_POLL_ATTEMPTS", "60"))
_LOAD_GPU_MISSING_POLLS = int(os.environ.get("TQ_LOAD_GPU_MISSING_POLLS", "2"))
_LOAD_GPU_MISSING_POLL_INTERVAL = max(
    0.0,
    _safe_float(os.environ.get("TQ_LOAD_GPU_MISSING_POLL_INTERVAL_S", "15"), 15.0),
)
_ORPHAN_RECONCILE_EMPTY_TTL = float(
    os.environ.get("TQ_FLEET_ORPHAN_RECONCILE_TTL", "300")
)
_last_empty_orphan_reconcile = 0.0
_empty_orphan_reconcile_lock = threading.Lock()


def _fleet_orphan_reconcile_enabled():
    return os.environ.get(
        "TQ_FLEET_ORPHAN_RECONCILE_ENABLED", "0"
    ).strip().lower() in ("1", "true", "yes", "on")

# Phase 8.1 / P1 (2026-04-20): the live defaults moved to
# ``shared.port_kill`` alongside the functions that read them. Re-exported
# under the original names so ``tests/test_phase8_invariants.py::
# test_fleet_controller_port_free_defaults_preserved`` keeps working
# without chasing the import path. The env vars themselves
# (``TQ_FLEET_PORT_FREE_TIMEOUT`` / ``TQ_FLEET_PORT_FREE_INTERVAL``) are
# read inside ``port_kill`` now.
from shared.port_kill import (
    _PORT_FREE_TIMEOUT as _PORT_FREE_TIMEOUT,
    _PORT_FREE_INTERVAL as _PORT_FREE_INTERVAL,
)


# ── UUID cache (GPU index → UUID) ───────────────────────────────

_gpu_uuid_cache = None
_gpu_uuid_cache_lock = threading.Lock()


def _get_gpu_uuids():
    """Return {pci_bus_index: uuid} keyed by nvidia-smi's PCI-bus-ID ordering.

    nvidia-smi's --query-gpu=index is already PCI-bus-ID ordered, so its
    indices match what we expose to callers. We cache for the life of the
    process because UUIDs don't change and the nvidia-smi call is not free.
    """
    global _gpu_uuid_cache
    with _gpu_uuid_cache_lock:
        if _gpu_uuid_cache is not None:
            return dict(_gpu_uuid_cache)
    try:
        from bridge_common import wsl_exec
        # Timeout bumped from 5s → 15s because on a cold bridge (fresh
        # Windows process with no prior wsl.exe interop), the very first
        # wsl_exec call pays a warmup cost that can burn through a 5s
        # budget even when nvidia-smi itself completes in <1s.
        out, _, rc = wsl_exec(
            "nvidia-smi --query-gpu=index,uuid --format=csv,noheader",
            timeout=15,
        )
        if rc != 0:
            log.warning("nvidia-smi UUID query failed rc=%d", rc)
            return {}
        mapping = {}
        for line in out.strip().split("\n"):
            parts = [p.strip() for p in line.split(",", 1)]
            if len(parts) == 2 and parts[0].isdigit():
                mapping[int(parts[0])] = parts[1]
        with _gpu_uuid_cache_lock:
            _gpu_uuid_cache = mapping
        log.info("GPU UUID cache: %s", mapping)
        return dict(mapping)
    except (ImportError, OSError, subprocess.SubprocessError,
            subprocess.TimeoutExpired, ValueError, AttributeError) as e:
        log.warning("GPU UUID query exception: %s", e)
        return {}


# ── Memory bookkeeping ──────────────────────────────────────────

def _gpu_free_mb(gpu_index):
    """Return free VRAM in MiB on the given PCI-bus-ID GPU index, or 0 on failure.

    Always reads fresh from nvidia-smi — we must NOT hit the detect_gpus()
    cache here, because fleet/load is often called within milliseconds of a
    stop() that just released VRAM, and a stale cache entry will falsely
    reject the new load with "not enough free VRAM".
    """
    for gpu in detect_gpus(fresh=True):
        if gpu.get("id") == gpu_index:
            total = gpu.get("vram_total") or 0
            used = gpu.get("vram_used") or 0
            return max(total - used, 0)
    return 0


def _gpu_total_mb(gpu_index):
    for gpu in detect_gpus(fresh=True):
        if gpu.get("id") == gpu_index:
            return gpu.get("vram_total") or 0
    return 0


def _load_safety_enabled() -> bool:
    return (
        os.environ.get("TQ_LOAD_SAFETY_PREFLIGHT", "1").strip().lower()
        not in _LOAD_SAFETY_OFF_VALUES
    )


def _load_trip_guard_enabled() -> bool:
    return (
        os.environ.get("TQ_LOAD_TRIP_GUARD", "1").strip().lower()
        not in _LOAD_SAFETY_OFF_VALUES
    )


def _load_trip_guard_blocks() -> bool:
    return (
        os.environ.get("TQ_LOAD_TRIP_GUARD_BLOCK", "1").strip().lower()
        not in _LOAD_SAFETY_OFF_VALUES
    )


def _load_safety_blocks() -> bool:
    return (
        os.environ.get("TQ_LOAD_SAFETY_BLOCK", "1").strip().lower()
        not in _LOAD_SAFETY_OFF_VALUES
    )


def _load_gpu_disappear_guard_enabled() -> bool:
    return (
        os.environ.get("TQ_LOAD_GPU_DISAPPEAR_GUARD", "1").strip().lower()
        not in _LOAD_SAFETY_OFF_VALUES
    )


def _target_gpus_missing(gpu_indices):
    if not _load_gpu_disappear_guard_enabled() or not gpu_indices:
        return ([], [])
    try:
        current = detect_gpus(fresh=True)
    except Exception as e:
        log.warning("load GPU disappear guard could not query GPUs: %s", e)
        return ([], [])
    seen = sorted(
        int(gpu.get("id"))
        for gpu in (current or [])
        if isinstance(gpu, dict) and gpu.get("id") is not None
    )
    wanted = []
    for raw in gpu_indices:
        try:
            wanted.append(int(raw))
        except (TypeError, ValueError):
            continue
    missing = [gid for gid in wanted if gid not in set(seen)]
    return (missing, seen)


def _gpu_missing_probe_due(last_probe_at):
    return (
        _LOAD_GPU_MISSING_POLL_INTERVAL <= 0
        or time.monotonic() - last_probe_at >= _LOAD_GPU_MISSING_POLL_INTERVAL
    )


def _load_guard_read_marker():
    try:
        with open(_LOAD_GUARD_MARKER, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except FileNotFoundError:
        return None
    except (OSError, json.JSONDecodeError, TypeError) as e:
        log.debug("load guard marker unreadable: %s", e)
        return None


def _load_guard_write_marker(data):
    try:
        parent = os.path.dirname(_LOAD_GUARD_MARKER)
        os.makedirs(parent, exist_ok=True)
        tmp = f"{_LOAD_GUARD_MARKER}.{os.getpid()}.{threading.get_ident()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, sort_keys=True)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        os.replace(tmp, _LOAD_GUARD_MARKER)
    except OSError as e:
        log.warning("load guard marker write failed: %s", e)


def _clear_load_guard_marker(*, service_id=None, port=None):
    marker = _load_guard_read_marker()
    if marker is not None:
        if service_id and marker.get("service_id") != service_id:
            return
        if port is not None and int(marker.get("port") or -1) != int(port):
            return
    try:
        os.unlink(_LOAD_GUARD_MARKER)
    except FileNotFoundError:
        pass
    except OSError as e:
        log.debug("load guard marker clear failed: %s", e)


def load_trip_guard_snapshot():
    """Return the persisted cold-load marker, if any, for diagnostics."""
    marker = _load_guard_read_marker()
    if not marker:
        return {"active": False}
    age_s = max(0, int(time.time() - _safe_float(marker.get("started_at"), time.time())))
    return {"active": True, "age_s": age_s, "marker": marker}


def _load_fingerprint(model, engine, gpu_indices, ctx_size, max_num_seqs,
                      kv_cache_dtype, runtime_build="auto"):
    return {
        "model": model,
        "engine": engine,
        "gpu": [int(g) for g in gpu_indices],
        "ctx_size": max(1, _safe_int(ctx_size, 1)),
        "max_num_seqs": max(1, _safe_int(max_num_seqs or 1, 1)),
        "kv_cache_dtype": (str(kv_cache_dtype).strip().lower()
                           if kv_cache_dtype else ""),
        "runtime_build": (
            _normalize_llamacpp_runtime(runtime_build)
            if engine == "llamacpp" else ""
        ),
    }


def _same_or_larger_load(prev_fp, new_fp):
    if not isinstance(prev_fp, dict):
        return False
    fixed_keys = ("model", "engine", "gpu", "kv_cache_dtype", "runtime_build")
    for key in fixed_keys:
        if prev_fp.get(key) != new_fp.get(key):
            return False
    return (
        _safe_int(new_fp.get("ctx_size"), 0)
        >= _safe_int(prev_fp.get("ctx_size"), 0)
        and _safe_int(new_fp.get("max_num_seqs"), 1)
        >= _safe_int(prev_fp.get("max_num_seqs"), 1)
    )


def _load_trip_guard_refusal(fingerprint):
    if not _load_trip_guard_enabled():
        return None
    marker = _load_guard_read_marker()
    if not marker:
        return None
    grace_s = max(0, _safe_int(os.environ.get("TQ_LOAD_TRIP_GRACE_S", "45"), 45))
    started_at = _safe_float(marker.get("started_at"), 0.0)
    age_s = max(0, time.time() - started_at) if started_at else grace_s + 1
    if age_s < grace_s:
        return None
    prev_fp = marker.get("fingerprint") or {}
    if not _same_or_larger_load(prev_fp, fingerprint):
        return None
    prev_ctx = prev_fp.get("ctx_size")
    prev_seqs = prev_fp.get("max_num_seqs")
    return (
        "load trip guard detected an interrupted cold load: the previous "
        "attempt for this "
        f"model/config did not reach ready state before the bridge stopped "
        f"(age={int(age_s)}s, ctx_size={prev_ctx}, max_num_seqs={prev_seqs}, "
        f"kv_cache_dtype={prev_fp.get('kv_cache_dtype') or 'default'}). "
        "This is exactly the pattern that can reset WSL/Windows during a "
        "marginal cold load. Start with a smaller ctx_size/max_num_seqs or "
        "continue with the same load after confirming the machine is stable. "
        "The repeat is blocked by default; use a smaller recovery load. An "
        "operator may explicitly set TQ_LOAD_TRIP_GUARD_BLOCK=0 to bypass "
        "the guard after independently confirming the machine is stable."
    )


def _smaller_recovery_load(prev_fp, new_fp):
    if not isinstance(prev_fp, dict):
        return False
    fixed_keys = ("model", "engine", "gpu", "kv_cache_dtype", "runtime_build")
    for key in fixed_keys:
        if prev_fp.get(key) != new_fp.get(key):
            return False
    new_ctx = _safe_int(new_fp.get("ctx_size"), 0)
    old_ctx = _safe_int(prev_fp.get("ctx_size"), 0)
    new_seqs = _safe_int(new_fp.get("max_num_seqs"), 1)
    old_seqs = _safe_int(prev_fp.get("max_num_seqs"), 1)
    return new_ctx < old_ctx or new_seqs < old_seqs


def _maybe_clear_trip_guard_for_recovery_load(fingerprint):
    marker = _load_guard_read_marker()
    if not marker:
        return
    if _smaller_recovery_load(marker.get("fingerprint") or {}, fingerprint):
        log.info(
            "load trip guard clearing stale marker for smaller recovery load: "
            "old=%s new=%s", marker.get("fingerprint"), fingerprint,
        )
        _clear_load_guard_marker()


_KV_CACHE_BYTES_PER_ELEM = {
    "f16": 2.0,
    "fp16": 2.0,
    "bf16": 2.0,
    "bfloat16": 2.0,
    "q8_0": 1.0625,
    "fp8": 1.0,
    "fp8_e4m3": 1.0,
    "fp8_e5m2": 1.0,
    "q6_k": 0.82,
    "q5_k_m": 0.72,
    "q5_k_s": 0.70,
    "q4_0": 0.56,
    "q4_1": 0.63,
    "q4_k_m": 0.61,
    "iq4_nl": 0.56,
    "turbo4": 0.58,
    "turbo3": 0.45,
    "turbo3_tcq": 0.45,
    "turbo2": 0.34,
    "turbo2_tcq": 0.34,
    "planar4": 0.58,
    "planar3": 0.45,
    "iso4": 0.58,
    "iso3": 0.45,
    "turboquant25": 0.42,
    "turboquant35": 0.56,
    "turboquant_3bit_nc": 0.42,
    "turboquant_4bit_nc": 0.56,
    "turboquant_k3v4_nc": 0.49,
}


def _kv_elem_bytes(cache_type):
    if not cache_type:
        return 2.0
    return _KV_CACHE_BYTES_PER_ELEM.get(str(cache_type).strip().lower(), 2.0)


def _inspect_model_for_load(model):
    try:
        from shared.model_inspector import inspect as inspect_model
        return inspect_model(model)
    except Exception as e:  # noqa: BLE001 - load safety is best-effort
        log.debug("load safety model inspection skipped for %s: %s", model, e)
        return None


def _caps_has_kv_shape(caps) -> bool:
    if not caps:
        return False
    layers = max(0, _safe_int(getattr(caps, "num_layers", 0), 0))
    kv_heads = max(
        0,
        _safe_int(
            getattr(caps, "num_kv_heads", 0)
            or getattr(caps, "num_heads", 0),
            0,
        ),
    )
    head_dim = max(0, _safe_int(getattr(caps, "head_dim", 0), 0))
    return bool(layers and kv_heads and head_dim)


def _fallback_kv_cache_mb(engine, ctx_size, max_num_seqs, kv_cache_dtype,
                          model_size_mb):
    """Conservative KV estimate when metadata is unavailable.

    Windows-side legacy starts often receive WSL paths such as ``/opt/models``
    that the local GGUF inspector cannot open directly. Returning zero KV for
    those paths made very large context loads look safe and allowed them to
    reach CUDA with almost no reserve. This fallback estimates f16 KV
    bytes/token by model-size tier, then scales by the requested cache dtype.
    It does not rewrite the load; it only prevents a false-safe preflight.
    """
    ctx = max(1, _safe_int(ctx_size, 1))
    seqs = max(1, _safe_int(max_num_seqs or 1, 1))
    tokens = ctx * seqs if engine == "vllm" else ctx
    size_mb = max(1, _safe_int(model_size_mb, 1))
    if size_mb >= 50_000:
        f16_bytes_per_token = 768 * 1024
    elif size_mb >= 25_000:
        f16_bytes_per_token = 512 * 1024
    elif size_mb >= 10_000:
        f16_bytes_per_token = 256 * 1024
    elif size_mb >= 5_000:
        f16_bytes_per_token = 128 * 1024
    elif size_mb >= 2_000:
        f16_bytes_per_token = 64 * 1024
    else:
        f16_bytes_per_token = 32 * 1024

    if engine == "llamacpp":
        k_type, v_type = _parse_cache_kv_pair(kv_cache_dtype)
    else:
        kv = str(kv_cache_dtype or "fp16").strip().lower()
        k_type = v_type = kv
    compression_ratio = (
        _kv_elem_bytes(k_type) + _kv_elem_bytes(v_type)
    ) / 4.0
    custom = bool(
        _cache_type_tokens(kv_cache_dtype) & (
            _SINGLE_GPU_ONLY_CACHE_TYPES | _ROTORQUANT_CACHE_TYPES
        )
    ) or str(kv_cache_dtype or "").lower().startswith("turboquant")
    multiplier = 1.35 if custom else 1.18
    return int(
        tokens * f16_bytes_per_token * compression_ratio * multiplier
        / (1024 * 1024)
    )


def _estimate_kv_cache_mb(model, engine, ctx_size, max_num_seqs,
                          kv_cache_dtype, *, caps=None, model_size_mb=0):
    caps = caps or _inspect_model_for_load(model)
    if not _caps_has_kv_shape(caps):
        return _fallback_kv_cache_mb(
            engine, ctx_size, max_num_seqs, kv_cache_dtype, model_size_mb,
        )
    physical_layers = max(0, _safe_int(getattr(caps, "num_layers", 0), 0))
    layers = physical_layers
    if engine == "vllm":
        # Safetensors metadata distinguishes token-growing full-attention KV
        # from fixed recurrent state and expands looped-transformer passes.
        # Older/unknown capability objects retain the physical-layer fallback.
        layers = max(
            0,
            _safe_int(
                getattr(caps, "kv_cache_layer_count", 0) or physical_layers,
                physical_layers,
            ),
        )
    kv_heads = max(
        0,
        _safe_int(
            getattr(caps, "num_kv_heads", 0)
            or getattr(caps, "num_heads", 0),
            0,
        ),
    )
    head_dim = max(0, _safe_int(getattr(caps, "head_dim", 0), 0))

    ctx = max(1, _safe_int(ctx_size, 1))
    seqs = max(1, _safe_int(max_num_seqs or 1, 1))
    # llama.cpp's --ctx-size is the total KV arena; --parallel divides
    # slots inside it. vLLM profiles cache capacity against max model len
    # and max-num-seqs, so use the more conservative product there.
    tokens = ctx * seqs if engine == "vllm" else ctx

    if engine == "llamacpp":
        k_type, v_type = _parse_cache_kv_pair(kv_cache_dtype)
    else:
        kv = str(kv_cache_dtype or "fp16").strip().lower()
        k_type = v_type = kv
    raw_bytes = (
        layers
        * tokens
        * kv_heads
        * head_dim
        * (_kv_elem_bytes(k_type) + _kv_elem_bytes(v_type))
    )
    # Quantized/cache-compressed paths still carry scale tables and
    # kernel work buffers. A small multiplier prevents the estimator from
    # saying a config has 200MB free when it is functionally at the cliff.
    custom = bool(
        _cache_type_tokens(kv_cache_dtype) & (
            _SINGLE_GPU_ONLY_CACHE_TYPES | _ROTORQUANT_CACHE_TYPES
        )
    ) or str(kv_cache_dtype or "").lower().startswith("turboquant")
    multiplier = 1.18 if custom else 1.08
    recurrent_bytes = 0
    if engine == "vllm":
        recurrent_bytes = max(
            0,
            _safe_int(
                getattr(caps, "recurrent_state_bytes_per_sequence", 0),
                0,
            ),
        ) * seqs
    # Recurrent cache implementations carry alignment/allocator overhead too;
    # keep a 20% margin instead of pretending their compact state is free.
    recurrent_bytes = int(recurrent_bytes * 1.20)
    return int(((raw_bytes * multiplier) + recurrent_bytes) / (1024 * 1024))


def _load_safety_estimate(model, engine, gpu_indices, model_size_mb,
                          ctx_size, max_num_seqs, kv_cache_dtype, *,
                          mmproj_size_mb=0,
                          gpu_memory_utilization=0.90):
    caps = _inspect_model_for_load(model)
    kv_mb = _estimate_kv_cache_mb(
        model, engine, ctx_size, max_num_seqs, kv_cache_dtype, caps=caps,
        model_size_mb=model_size_mb,
    )
    model_mb = max(1, _safe_int(model_size_mb, 1))
    projector_mb = max(0, _safe_int(mmproj_size_mb, 0))
    custom_cache = bool(
        _cache_type_tokens(kv_cache_dtype) & (
            _SINGLE_GPU_ONLY_CACHE_TYPES | _ROTORQUANT_CACHE_TYPES
        )
    ) or str(kv_cache_dtype or "").lower().startswith("turboquant")
    engine_gpu_overhead_mb = 1536 if engine == "vllm" else 768
    workspace_mb = max(512, int(kv_mb * 0.10))
    if custom_cache:
        workspace_mb += 1024
    gpu_expected_mb = (
        model_mb + projector_mb + kv_mb
        + engine_gpu_overhead_mb + workspace_mb
    )
    totals = {int(g): _gpu_total_mb(int(g)) for g in gpu_indices}
    frees = {int(g): _gpu_free_mb(int(g)) for g in gpu_indices}
    vllm_reserved_mb = 0
    gpu_expected_by_gpu = {}
    if engine == "vllm" and totals:
        # vLLM reserves memory up to gpu_memory_utilization even when the
        # requested max_num_seqs needs less KV. CUDA context/allocator state
        # remains outside vLLM's own profiler target (about 0.6 GiB in the
        # live 3090/Qwen3.5 hybrid qualification), so account for it per GPU.
        # Without this floor a 94% request could pass a 1.5 GiB safety guard
        # while actually leaving under 0.5 GiB free.
        utilization = min(max(
            _safe_float(gpu_memory_utilization, 0.90), 0.05,
        ), 0.99)
        gpu_expected_by_gpu = {
            int(gid): int(total_mb * utilization) + 640
            for gid, total_mb in totals.items()
            if total_mb > 0
        }
        vllm_reserved_mb = sum(gpu_expected_by_gpu.values())
        gpu_expected_mb = max(gpu_expected_mb, vllm_reserved_mb)
    elif engine == "llamacpp" and len(gpu_indices) > 1:
        # _build_llamacpp_cmd uses the same free-VRAM proportions for
        # --tensor-split. Model layers and their KV are therefore not divided
        # evenly on unequal cards. Mirror the launch plan here so a safe
        # 3060/3090 split is not rejected as a fictional 50/50 allocation.
        # The per-card safety floor below still rejects a proportion that
        # would consume the smaller card too closely.
        total_free = sum(max(0, value) for value in frees.values())
        if total_free > 0:
            gpu_expected_by_gpu = {
                int(gid): (
                    gpu_expected_mb * max(0, frees.get(int(gid), 0))
                    + total_free - 1
                ) // total_free
                for gid in gpu_indices
            }

    # Cold load host pressure is larger than steady-state RSS: mmap/page
    # cache, temporary decode buffers, and CUDA staging can overlap. This
    # is intentionally conservative because the failure mode is a WSL/host
    # reset, not a recoverable Python exception.
    host_weight_multiplier = _safe_float(
        os.environ.get("TQ_COLD_LOAD_HOST_WEIGHT_MULTIPLIER"),
        1.85 if engine == "llamacpp" else 1.45,
    )
    seqs = max(1, _safe_int(max_num_seqs or 1, 1))
    ctx = max(1, _safe_int(ctx_size, 1))
    slot_mb = max(64, (ctx * seqs * 16) // (1024 * 1024))
    host_expected_mb = int(
        (model_mb + projector_mb) * host_weight_multiplier
        + kv_mb * 0.50
        + slot_mb
        + (1024 if engine == "vllm" else 512)
    )
    return {
        "model_size_mb": model_mb,
        "projector_size_mb": projector_mb,
        "kv_cache_mb": kv_mb,
        "gpu_expected_mb": gpu_expected_mb,
        "gpu_expected_by_gpu": gpu_expected_by_gpu,
        "vllm_reserved_mb": vllm_reserved_mb,
        "gpu_memory_utilization": (
            _safe_float(gpu_memory_utilization, 0.90)
            if engine == "vllm" else 0.0
        ),
        "host_expected_mb": host_expected_mb,
        "gpu_total_mb": totals,
        "gpu_free_mb": frees,
        "ctx_size": max(1, _safe_int(ctx_size, 1)),
        "max_num_seqs": seqs,
        "kv_cache_dtype": str(kv_cache_dtype or ""),
        "kv_cache_estimate_source": (
            "metadata_hybrid"
            if _caps_has_kv_shape(caps) and (
                _safe_int(getattr(caps, "kv_cache_layer_count", 0), 0)
                not in (0, _safe_int(getattr(caps, "num_layers", 0), 0))
                or _safe_int(
                    getattr(caps, "recurrent_state_bytes_per_sequence", 0), 0
                ) > 0
            )
            else ("metadata" if _caps_has_kv_shape(caps) else "fallback")
        ),
        "model_format": getattr(caps, "format", "") if caps else "",
        "model_architecture": (
            getattr(caps, "architecture", "") if caps else ""
        ),
        "model_type": getattr(caps, "model_type", "") if caps else "",
        "model_layers": getattr(caps, "num_layers", 0) if caps else 0,
        "model_kv_cache_layers": (
            getattr(caps, "kv_cache_layer_count", 0) if caps else 0
        ),
        "model_recurrent_state_bytes_per_sequence": (
            getattr(caps, "recurrent_state_bytes_per_sequence", 0)
            if caps else 0
        ),
        "model_num_loops": getattr(caps, "num_loops", 1) if caps else 1,
        "model_kv_heads": getattr(caps, "num_kv_heads", 0) if caps else 0,
        "model_head_dim": getattr(caps, "head_dim", 0) if caps else 0,
    }


def _load_safety_refusal(estimate, gpu_indices):
    if not _load_safety_enabled():
        return None
    floor_mb = max(
        256,
        _safe_int(os.environ.get("TQ_LOAD_GPU_FLOOR_MB", "1536"), 1536),
    )
    max_util = _safe_float(os.environ.get("TQ_LOAD_GPU_MAX_UTIL", "0.94"), 0.94)
    max_util = min(max(max_util, 0.50), 0.98)
    gpu_expected = _safe_int(estimate.get("gpu_expected_mb"), 0)
    free_by_gpu = estimate.get("gpu_free_mb") or {}
    total_by_gpu = estimate.get("gpu_total_mb") or {}
    if len(gpu_indices) == 1:
        gid = int(gpu_indices[0])
        free_mb = _safe_int(free_by_gpu.get(gid), 0)
        total_mb = _safe_int(total_by_gpu.get(gid), 0)
        util_limit_mb = int(total_mb * max_util) if total_mb else 0
        if free_mb and gpu_expected > max(0, free_mb - floor_mb):
            return (
                "load safety refusal for cold load: estimated GPU residency is "
                f"~{gpu_expected}MB (weights={estimate.get('model_size_mb')}MB, "
                f"projector={estimate.get('projector_size_mb', 0)}MB, "
                f"KV={estimate.get('kv_cache_mb')}MB) but GPU {gid} has only "
                f"~{free_mb}MB free with a {floor_mb}MB safety floor. Lower "
                "ctx_size/max_num_seqs or use a smaller KV cache before loading."
            )
        if util_limit_mb and gpu_expected > util_limit_mb:
            return (
                "load safety refusal for cold load: estimated GPU residency is "
                f"~{gpu_expected}MB, above the configured {max_util:.0%} cap "
                f"for GPU {gid} (~{util_limit_mb}MB). This avoids marginal "
                "loads that can reset WSL/CUDA during cold allocation."
            )
    else:
        # FL-05: a multi-GPU split must FIT ON EACH CARD, not merely in the
        # SUM of free VRAM across cards. Summing hides the imbalanced case —
        # e.g. a 20GB model split over two cards "fits" 12GB+8GB free by sum,
        # but the ~10GB share OOMs the 8GB card. Check each GPU against an
        # even per-card share first (the vLLM tensor-parallel split; a
        # conservative floor for llama.cpp auto/tensor_split too), then keep
        # the aggregate checks as a secondary guard.
        n = len(gpu_indices)
        per_gpu_expected = gpu_expected // n if n else gpu_expected
        expected_by_gpu = estimate.get("gpu_expected_by_gpu") or {}
        for g in gpu_indices:
            gid = int(g)
            gpu_share_mb = _safe_int(
                expected_by_gpu.get(gid), per_gpu_expected
            )
            free_mb = _safe_int(free_by_gpu.get(gid), 0)
            total_mb = _safe_int(total_by_gpu.get(gid), 0)
            util_limit_mb = int(total_mb * max_util) if total_mb else 0
            if free_mb and gpu_share_mb > max(0, free_mb - floor_mb):
                return (
                    "load safety refusal for cold multi-GPU load: estimated "
                    f"GPU {gid} residency is ~{gpu_share_mb}MB (of ~{gpu_expected}MB "
                    f"total split across {n} GPUs) but GPU {gid} has only "
                    f"~{free_mb}MB free with a {floor_mb}MB safety floor. A split "
                    "load must fit on EACH card; free VRAM on that GPU or lower "
                    "ctx_size/max_num_seqs."
                )
            if util_limit_mb and gpu_share_mb > util_limit_mb:
                return (
                    "load safety refusal for cold multi-GPU load: estimated "
                    f"GPU {gid} residency ~{gpu_share_mb}MB exceeds the "
                    f"{max_util:.0%} cap for GPU {gid} (~{util_limit_mb}MB)."
                )
        total_free = sum(_safe_int(free_by_gpu.get(int(g)), 0) for g in gpu_indices)
        total_vram = sum(_safe_int(total_by_gpu.get(int(g)), 0) for g in gpu_indices)
        if total_free and gpu_expected > max(0, total_free - floor_mb * len(gpu_indices)):
            return (
                "load safety refusal for cold multi-GPU load: estimated combined "
                f"GPU residency is ~{gpu_expected}MB but GPUs {gpu_indices} "
                f"have only ~{total_free}MB free after safety floors. Lower "
                "ctx_size/max_num_seqs or reduce cache pressure."
            )
        if total_vram and gpu_expected > int(total_vram * max_util):
            return (
                "load safety refusal for cold multi-GPU load: estimated combined "
                f"GPU residency is ~{gpu_expected}MB, above the configured "
                f"{max_util:.0%} cap for GPUs {gpu_indices}."
            )

    available_mb, swap_free_mb, total_mb = _host_memory_budget_mb()
    if total_mb > 0:
        try:
            host_floor_mb = int(os.environ.get("TQ_HOST_MEM_FLOOR_MB", "2048"))
        except (TypeError, ValueError):
            host_floor_mb = 2048
        usable_mb = max(0, available_mb + swap_free_mb // 2 - max(0, host_floor_mb))
        host_expected = _safe_int(estimate.get("host_expected_mb"), 0)
        if host_expected > usable_mb:
            return (
                "load safety refusal for cold load: estimated host pressure is "
                f"~{host_expected}MB (mmap/page cache/staging plus KV pressure) "
                f"but usable host budget is ~{usable_mb}MB "
                f"(MemAvailable={available_mb}MB, SwapFree={swap_free_mb}MB, "
                f"reserved floor={host_floor_mb}MB). Free host RAM, increase "
                "Windows pagefile/WSL memory, or lower ctx_size/max_num_seqs."
            )
    return None


# Compute-capability lookup (lazy, per-GPU). Capability is fixed hardware —
# once read, we never refresh. Returned as (major, minor); (0, 0) means
# detection failed and callers should NOT block on uncertainty.
_compute_cap_cache: "dict[int, tuple[int, int]]" = {}
_compute_cap_lock = threading.Lock()


def _gpu_compute_cap(gpu_index: int) -> tuple[int, int]:
    with _compute_cap_lock:
        cached = _compute_cap_cache.get(gpu_index)
    if cached is not None:
        return cached
    cap = (0, 0)
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=compute_cap",
             "--format=csv,noheader,nounits", f"-i={gpu_index}"],
            timeout=5,
        ).decode().strip()
        if "." in out:
            major_s, minor_s = out.split(".", 1)
            cap = (int(major_s), int(minor_s))
    except (subprocess.SubprocessError, ValueError, OSError) as e:
        log.debug("compute_cap query for gpu %d failed: %s", gpu_index, e)
    # Only cache successful detections. Caching (0, 0) would make a
    # one-time nvidia-smi hiccup permanently disable the pre-Hopper
    # FP8 KV-cache guard for the rest of the process lifetime.
    if cap != (0, 0):
        with _compute_cap_lock:
            _compute_cap_cache[gpu_index] = cap
    return cap


def _any_gpu_below_hopper(gpu_indices) -> bool:
    """True if any GPU in the list has compute capability below sm_90.
    Detection failures (cap = (0, 0)) are treated as "unknown" and do
    NOT trigger the block — we err on the side of letting the load
    attempt proceed rather than false-rejecting on a missing nvidia-smi.
    """
    for gid in gpu_indices:
        major, minor = _gpu_compute_cap(gid)
        if major == 0:  # unknown / detection failed
            continue
        if major < 9:
            return True
    return False


# ── Spec parsing ────────────────────────────────────────────────

def _parse_gpu_spec(gpu):
    """Normalize a gpu argument to a list of PCI-bus-ID integer indices.

    Requires an EXPLICIT GPU selection — no auto-pick. Caller must specify:
      int                 → [int]
      "0"                 → [0]
      "0,1" / [0, 1]      → [0, 1]

    None, "", and "auto" all raise ValueError. The bridge does not guess
    which GPU to use — the caller (orchestrator / UI / API) decides.
    """
    if gpu is None or gpu == "" or gpu == "auto":
        raise ValueError(
            "gpu must be specified explicitly (e.g. 0, '0', '0,1', [0,1]); "
            "None/empty/'auto' are not accepted — the bridge does not auto-pick")
    if isinstance(gpu, int):
        return [gpu]
    if isinstance(gpu, list):
        if not gpu:
            raise ValueError("gpu list must not be empty")
        return [int(x) for x in gpu]
    if isinstance(gpu, str):
        parts = [p.strip() for p in gpu.split(",") if p.strip()]
        if not parts:
            raise ValueError(f"gpu string has no valid indices: {gpu!r}")
        return [int(p) for p in parts]
    raise ValueError(f"invalid gpu spec: {gpu!r}")


def _wsl_cuda_preflight(gpu_indices):
    """Fail fast when the Windows GPU is visible but WSL CUDA is broken."""
    if os.environ.get("TQ_WSL_CUDA_PREFLIGHT", "1") == "0":
        return
    if not gpu_indices:
        return
    visible = ",".join(str(int(i)) for i in gpu_indices)
    cmd = (
        f"CUDA_VISIBLE_DEVICES={shlex.quote(visible)} "
        "nvidia-smi --query-gpu=index,name --format=csv,noheader,nounits"
    )
    try:
        from bridge_common import wsl_exec
        out, err, rc = wsl_exec(cmd, timeout=10, quiet_nonzero=True)
    except (ImportError, OSError, subprocess.SubprocessError,
            subprocess.TimeoutExpired, ValueError, AttributeError) as e:
        raise FleetLoadError(
            "WSL CUDA preflight failed before model load: "
            f"{e}. Windows may still see the GPU, but the WSL CUDA bridge "
            "is unavailable. Close the app and restart it; if nvidia-smi "
            "reports a lost GPU, reboot Windows."
        )
    if rc != 0 or not str(out or "").strip():
        detail = " ".join(
            part.strip()
            for part in (str(err or ""), str(out or ""))
            if part and part.strip()
        )
        if len(detail) > 600:
            detail = detail[:600] + "..."
        raise FleetLoadError(
            "WSL CUDA preflight failed before model load for GPU(s) "
            f"{gpu_indices}: nvidia-smi inside WSL returned rc={rc}. "
            f"{detail or 'No GPU output was returned.'} "
            "Windows may still see the GPU, but the WSL CUDA bridge is "
            "unavailable. Close the app and restart it; if nvidia-smi "
            "reports a lost GPU, reboot Windows."
        )


def _resolve_engine(engine, model_path):
    """Infer the engine from the model path if not explicitly set."""
    if engine and engine != "auto":
        return engine
    if model_path.endswith(".gguf"):
        return "llamacpp"
    return "vllm"


_GGUF_SHARD_RE = re.compile(r'^(.*?)-\d{5}-of-\d{5}\.gguf$')


def _model_size_mb(model_path):
    """Estimate a model's weight size in MiB.

    GGUF files: stat the file. Sharded GGUFs (`model-NNNNN-of-MMMMM.gguf`)
    are detected and all siblings are summed.
    HF dirs: sum the .safetensors / .bin / .pt files present.

    Phase 6.6: was previously best-effort (log + return 0) which let the
    downstream fit check's `if required_mb and required_mb > free_mb` silently
    skip on parse failure → VRAM overflow possible. Now raises
    `FleetLoadError` so the load fails closed. The only "successful zero"
    a real model weight directory can produce is an empty dir — also a
    load-refusal condition.

    When running inside the target app WSL distro, uses os.path/os.scandir
    directly instead of shelling out to stat/du. If the bridge is hosted by a
    different WSL distro, dispatch through bridge_common.wsl_exec so paths like
    /opt/models resolve in the child app distro, not the launcher distro.
    """
    from bridge_common import IN_TARGET_WSL

    if IN_TARGET_WSL:
        return _model_size_mb_native(model_path)

    from bridge_common import wsl_exec

    def _wsl_size_exec(cmd, timeout):
        out, err, rc = wsl_exec(cmd, timeout=timeout)
        if rc == 0 and str(out or "").strip():
            return out
        retry_timeout = _safe_int(
            os.environ.get("TQ_MODEL_SIZE_WSL_RETRY_TIMEOUT_S"),
            30,
        )
        if retry_timeout <= timeout:
            return out
        retry_out, _, retry_rc = wsl_exec(cmd, timeout=retry_timeout)
        if retry_rc == 0 and str(retry_out or "").strip():
            return retry_out
        return out

    q = shlex.quote(model_path)
    if model_path.endswith(".gguf"):
        m = _GGUF_SHARD_RE.match(os.path.basename(model_path))
        if m:
            parent = shlex.quote(os.path.dirname(model_path))
            prefix = shlex.quote(m.group(1))
            out = _wsl_size_exec(
                f"du -scm {parent}/{prefix}-*-of-*.gguf 2>/dev/null | tail -1",
                timeout=10,
            )
            try:
                size = int(out.split()[0])
            except (ValueError, IndexError):
                raise FleetLoadError(
                    f"cannot size sharded GGUF model {model_path!r} "
                    f"(du output unparseable: {(out or '')[:100]!r}) — refusing load"
                )
            if size <= 0:
                raise FleetLoadError(
                    f"sharded GGUF model {model_path!r} measured 0 bytes — refusing load"
                )
            return size
        out = _wsl_size_exec(f"stat -c %s {q} 2>/dev/null", timeout=5)
        try:
            size = int(out.strip()) // (1024 * 1024)
        except (ValueError, TypeError):
            raise FleetLoadError(
                f"cannot size GGUF model {model_path!r} "
                f"(stat output unparseable: {(out or '')[:100]!r}) — refusing load"
            )
        if size <= 0:
            raise FleetLoadError(
                f"GGUF model {model_path!r} measured 0 MiB — refusing load"
            )
        return size
    out = _wsl_size_exec(
        f"du -scm {q}/*.safetensors {q}/*.bin {q}/*.pt 2>/dev/null | tail -1",
        timeout=10,
    )
    try:
        size = int(out.split()[0])
    except (ValueError, IndexError):
        raise FleetLoadError(
            f"cannot size HF dir model {model_path!r} "
            f"(du output unparseable: {(out or '')[:100]!r}) — refusing load"
        )
    if size <= 0:
        raise FleetLoadError(
            f"HF dir {model_path!r} contains no weight files "
            "(.safetensors/.bin/.pt) — refusing load"
        )
    return size


def _model_size_mb_native(model_path):
    """Native (no subprocess) model size estimation for use inside WSL.

    Phase 6.6: raises FleetLoadError on any failure (not return 0)."""
    import glob as _glob
    try:
        if model_path.endswith(".gguf"):
            m = _GGUF_SHARD_RE.match(os.path.basename(model_path))
            if m:
                parent = os.path.dirname(model_path)
                prefix = m.group(1)
                pattern = os.path.join(parent, f"{prefix}-*-of-*.gguf")
                matches = _glob.glob(pattern)
                if not matches:
                    raise FleetLoadError(
                        f"sharded GGUF model {model_path!r} — no siblings "
                        f"matched {pattern!r} — refusing load"
                    )
                total = sum(os.path.getsize(p) for p in matches)
                if total <= 0:
                    raise FleetLoadError(
                        f"sharded GGUF model {model_path!r} measured 0 bytes — refusing load"
                    )
                return total // (1024 * 1024)
            size = os.path.getsize(model_path) // (1024 * 1024)
            if size <= 0:
                raise FleetLoadError(
                    f"GGUF model {model_path!r} is 0 bytes — refusing load"
                )
            return size
        # HF dir: sum weight files
        total = 0
        for ext in ("*.safetensors", "*.bin", "*.pt"):
            for p in _glob.glob(os.path.join(model_path, ext)):
                total += os.path.getsize(p)
        if total <= 0:
            raise FleetLoadError(
                f"HF dir {model_path!r} contains no weight files — refusing load"
            )
        return total // (1024 * 1024)
    except FleetLoadError:
        raise
    except Exception as e:  # noqa: BLE001 — model sizing wraps glob, getsize,
        # and gguf/safetensors parsers; the wrapper rebuilds a clean
        # FleetLoadError so any escape becomes a load refusal not a crash.
        raise FleetLoadError(
            f"cannot size model {model_path!r}: {e} — refusing load"
        )


# ── Port allocation ─────────────────────────────────────────────

_port_lock = threading.Lock()


def _pending_mb_for_gpu(gid, exclude_port=None):
    """FL-02: VRAM (MiB) already promised to other in-flight ('loading')
    loads on GPU ``gid``. The fleet itself is the source of truth — each
    loading endpoint carries its ``expected_vram_mb`` in load_config — so a
    load that finishes (→ready) or fails (→unregistered) is no longer
    'loading' and AUTOMATICALLY drops out of this sum. That means there is no
    separate reservation map to leak and no release path to miss: the value
    is always derived from live fleet state. ``exclude_port`` skips the
    endpoint currently being registered (it isn't 'loading' yet at fit time,
    but guard anyway). Used to subtract pending residency from the fit check
    so two concurrent loads can't both pass a stale free-VRAM read and OOM."""
    total = 0
    try:
        from agent.agent_router import fleet
        for ep in fleet.list_active():
            if getattr(ep, "status", None) != "loading":
                continue
            if exclude_port is not None and getattr(ep, "port", None) == exclude_port:
                continue
            gids = getattr(ep, "gpu_ids", None)
            if not gids:
                single = getattr(ep, "gpu_id", None)
                gids = [single] if single is not None else []
            if gid not in gids:
                continue
            lc = getattr(ep, "load_config", None) or {}
            try:
                total += int(lc.get("expected_vram_mb", 0) or 0)
            except (TypeError, ValueError):
                continue
    except Exception:  # noqa: BLE001 — fit check must never crash on a fleet read
        return 0
    return total



# Audit P1 (2026-04-20): both helpers moved to ``shared.port_kill`` so
# the fleet-unload, rotor-cleanup, and shutdown paths can share a
# single authoritative implementation. Re-exported under the original
# underscore-prefixed names so existing callers (including test
# fixtures that ``monkeypatch.setattr(fc, "_wait_port_free", …)``)
# keep working without source churn.
from shared.port_kill import (
    port_is_bindable as _port_is_bindable,
    wait_port_free as _wait_port_free,
    targeted_port_kill as _targeted_port_kill,
)


def _allocate_port_unlocked(preferred=None):
    """Pick a fleet port. Must be called with _port_lock held.

    Separated from the locking wrapper so load_model() can hold
    _port_lock across allocation + fleet.register() to close the
    TOCTOU window where two concurrent loads both see the same port
    as free.
    """
    from agent.agent_router import fleet
    in_use = {ep.port for ep in fleet.list_active()}
    if preferred is not None:
        p = int(preferred)
        if not (_FLEET_PORT_MIN <= p <= _FLEET_PORT_MAX):
            raise ValueError(
                f"port {preferred} out of range "
                f"({_FLEET_PORT_MIN}-{_FLEET_PORT_MAX})"
            )
        if p in in_use:
            raise ValueError(
                f"port {preferred} already held by fleet "
                f"(in_use={sorted(in_use)})"
            )
        if not _port_is_bindable(p):
            raise ValueError(
                f"port {preferred} already bound at OS level by a "
                f"process not tracked by the fleet — probably an "
                f"orphan llama-server/vllm from a previous bridge run. "
                f"Unload any visible model services from the UI or pick "
                f"a different port, then retry."
            )
        return p
    for p in range(_FLEET_PORT_MIN, _FLEET_PORT_MAX + 1):
        if p in in_use:
            continue
        if not _port_is_bindable(p):
            continue
        return p
    raise RuntimeError("no free fleet ports in pool")


def _allocate_port(preferred=None):
    """Pick a fleet port (convenience wrapper that acquires _port_lock)."""
    with _port_lock:
        return _allocate_port_unlocked(preferred)


# ── Command builders ────────────────────────────────────────────

def _build_cuda_env(gpu_indices, engine="llamacpp"):
    """Return an env-var prefix that pins the process to the given PCI-bus GPUs.

    For llama.cpp we pass GPU UUIDs because they are unambiguous regardless
    of CUDA's device-ordering policy. vLLM's platforms/interface.py calls
    `int(physical_device_id)` on each entry of CUDA_VISIBLE_DEVICES, which
    crashes on UUIDs — so for vLLM we pass numeric PCI-bus indices and rely
    on CUDA_DEVICE_ORDER=PCI_BUS_ID to keep enumeration consistent with
    nvidia-smi (which is what detect_gpus uses to assign indices).
    """
    if engine == "vllm":
        return (
            "CUDA_DEVICE_ORDER=PCI_BUS_ID "
            f"CUDA_VISIBLE_DEVICES={','.join(str(i) for i in gpu_indices)}"
        )
    uuids = _get_gpu_uuids()
    resolved = []
    for idx in gpu_indices:
        uuid = uuids.get(idx)
        if not uuid:
            raise ValueError(f"no UUID known for GPU index {idx}")
        resolved.append(uuid)
    return (
        "CUDA_DEVICE_ORDER=PCI_BUS_ID "
        f"CUDA_VISIBLE_DEVICES={','.join(resolved)}"
    )


def _build_llamacpp_cmd(model_path, port, gpu_indices, ctx_size,
                        mmproj=None, extra_args="", tensor_split=None,
                        tool_parser=None, kv_cache_dtype=None,
                        max_num_seqs=None, reasoning="auto",
                        reasoning_budget=None, runtime_build="auto"):
    """Build a llama-server cmdline.

    tool_parser: if truthy, adds `--jinja --reasoning <mode>` so the model's
                 bundled chat template handles tool calls. The value
                 itself is not passed to llama-server (llama.cpp uses the
                 embedded template, not a named parser). Pass None to
                 leave tool flags OFF entirely. The caller (orchestrator/
                 UI/API) decides — the bridge never guesses.
    kv_cache_dtype: optional KV cache type. Accepts llama.cpp cache types
                    (f16, q8_0, q4_0, iq4_nl, etc.) and the TurboQuant
                    asymmetric variants the buun-llama-cpp fork supports.
                    A bare scalar like "q8_0" maps to both --cache-type-k
                    AND --cache-type-v. "K:q8_0,V:q4_0" style asymmetric
                    strings split between K and V explicitly.
    """
    if not gpu_indices:
        raise ValueError("llamacpp requires at least one GPU")
    cache_env = app_cache_env_shell()
    cuda_env = _build_cuda_env(gpu_indices, engine="llamacpp")
    env = f"{cache_env} {cuda_env}".strip()
    # Memory mapping: llama.cpp's default is mmap=ON. Previously we forced
    # --no-mmap because loading a GGUF over the WSL2 9P filesystem (models
    # on /mnt/e) page-faults are interleaved with host→GPU copies and
    # runs ~3x slower than a single bulk read + upload. BUT --no-mmap
    # requires llama.cpp to materialize one giant host RAM buffer which
    # forces the CUDA backend to allocate one large contiguous buffer per
    # device. On WSL2 that hits the WDDM contiguous-allocation limit and
    # fails for models > ~15 GB. Leaving mmap ON is slower but allocates
    # incrementally layer-by-layer, which sidesteps the limit entirely.
    # This matches what LM Studio / Ollama do and is how they load big
    # models on the same hardware class. If the 3x slowdown on /mnt/e
    # becomes painful, the answer is to copy the model to /root/models
    # (native ext4) first, NOT to re-enable --no-mmap.
    flags = [
        f"--model {shlex.quote(model_path)}",
        f"--port {port}",
        # B-03: bind defaults to loopback; opt back into 0.0.0.0 with
        # TQ_ALLOW_REMOTE_ENGINE_BIND=1.
        f"--host {_engine_bind_host()}",
        # Current llama.cpp accepts the literal ``all``. A numeric 99 was
        # historically treated as "all" by the UI, but silently leaves CPU
        # layers on architectures with more than 99 offloadable layers.
        "--n-gpu-layers all",
        f"--ctx-size {ctx_size}",
    ]
    # Tool-calling: --jinja + --reasoning are added ONLY when the
    # caller explicitly asks for tool support by passing tool_parser.
    # No silent auto-detection from the model name.
    if tool_parser:
        reasoning_mode = str(reasoning or "auto").strip().lower()
        if reasoning_mode not in {"auto", "off", "on"}:
            raise ValueError(
                f"reasoning must be one of auto/off/on, got {reasoning!r}"
            )
        flags.extend(["--jinja", f"--reasoning {reasoning_mode}"])
        if reasoning_budget not in (None, ""):
            try:
                budget = int(reasoning_budget)
            except (TypeError, ValueError) as e:
                raise ValueError(
                    f"reasoning_budget must be an integer, got {reasoning_budget!r}"
                ) from e
            if budget < -1:
                raise ValueError(
                    f"reasoning_budget must be -1 or greater, got {budget}"
                )
            flags.append(f"--reasoning-budget {budget}")
    if len(gpu_indices) > 1:
        # Multi-GPU: distribute layers across the visible GPUs in proportion
        # to free VRAM at load time. CUDA_VISIBLE_DEVICES remaps physical
        # PCI indices into a contiguous 0..N-1 view, so llama.cpp's device 0
        # = first entry of gpu_indices, device 1 = second, etc. The ratio
        # order MUST match how _build_cuda_env walked the list.
        # Pin the upstream default explicitly so the safety estimate and
        # launch contract continue to mean layers + KV split per GPU.
        flags.append("--split-mode layer")
        if tensor_split is None:
            ratios = []
            for idx in gpu_indices:
                free_mb = _gpu_free_mb(idx)
                ratios.append(str(max(free_mb, 1)))
            tensor_split_str = ",".join(ratios)
        elif isinstance(tensor_split, (list, tuple)):
            tensor_split_str = ",".join(str(int(x)) for x in tensor_split)
        else:
            tensor_split_str = str(tensor_split)
        flags.append(f"--tensor-split {tensor_split_str}")
        log.info("LLAMA multi-GPU split=%s gpus=%s", tensor_split_str, gpu_indices)
    if kv_cache_dtype:
        k_type = v_type = None
        kv = str(kv_cache_dtype).strip()
        if ":" in kv and "," in kv:
            # Asymmetric "K:q8_0,V:q4_0" form.
            for part in kv.split(","):
                k, _, val = part.partition(":")
                k = k.strip().upper()
                val = val.strip()
                if k == "K":
                    k_type = val
                elif k == "V":
                    v_type = val
        else:
            k_type = v_type = kv
        if k_type:
            flags.append(f"--cache-type-k {shlex.quote(k_type)}")
        if v_type:
            flags.append(f"--cache-type-v {shlex.quote(v_type)}")
        # llama.cpp requires Flash Attention for most quantized KV cache
        # types — V-cache quantization below q8_0 (q4_0, iq4_nl, etc.) fails
        # with "quantized V cache was requested, but this requires Flash
        # Attention" when FA is auto-disabled. Force it ON whenever the
        # caller asks for any non-f16 cache type — no downside on modern
        # CUDA and it keeps the asymmetric/q4_0 paths usable.
        non_f16 = (k_type and k_type.lower() != "f16") or (v_type and v_type.lower() != "f16")
        if non_f16:
            flags.append("--flash-attn on")
    if max_num_seqs is not None:
        # (bug: L10 parity with vLLM builder — self-audit 2026-04-19.
        # vLLM's builder at :680-686 wraps int() in try/except so a
        # non-numeric value surfaces as "max_num_seqs must be int";
        # this path raised bare ValueError which the caller converts
        # into a generic "command build failed". Match the vLLM shape.)
        try:
            mns = max(1, int(max_num_seqs))
        except (TypeError, ValueError) as e:
            raise ValueError(f"max_num_seqs must be int, got {max_num_seqs!r}") from e
        flags.append(f"--parallel {mns}")
    if not _extra_args_has_option(
        extra_args,
        "--cache-idle-slots",
        "--no-cache-idle-slots",
    ):
        # Newer llama.cpp server builds default cache-idle-slots ON. In
        # multi-slot orchestrator runs that path saves ~200 MiB slot prompt
        # states when the LRU slot changes; on WSL/CUDA this has repeatedly
        # preceded a hard llama-server exit. Keep prompt caching available,
        # but disable idle-slot state saves unless the operator explicitly
        # opts back in through extra args.
        flags.append("--no-cache-idle-slots")
    if not _extra_args_has_option(
        extra_args,
        "--cache-ram",
        "--cache-prompt",
        "--no-cache-prompt",
    ):
        # The same llama.cpp builds keep a separate prompt cache enabled by
        # default. The server logs recommend --cache-ram 0 to disable it, and
        # the live 4-slot Qwen run still exited at prompt_save even with
        # --no-cache-idle-slots present. Keep launches stable unless the
        # operator explicitly configures prompt caching in Extra Flags.
        flags.append("--cache-ram 0")
    if not _extra_args_has_option(extra_args, "-fit", "--fit"):
        # Newer llama.cpp builds default --fit to on. That can silently
        # reshape unset launch params, and this build has hung during the
        # fit pass on multi-GPU cold loads. Keep launches literal unless
        # the operator explicitly asks for fitter behavior.
        flags.append("-fit off")
    if mmproj:
        flags.append(f"--mmproj {shlex.quote(mmproj)}")
    if extra_args:
        flags.append(_safe_extra_args(extra_args, engine="llamacpp"))
    return (
        f"{env} {_resolve_llamacpp_bin(kv_cache_dtype, runtime_build)} "
        + " ".join(flags)
    )


def _validate_vllm_compile_cache(cache_root=None):
    """Scan vLLM's torch_compile_cache for corruption and delete broken
    entries. Runs once per bridge lifetime.

    Two failure modes:

    1. **Truncated text file** (original). vLLM's
       ``compilation/backends.py::initialize_cache`` reads each file and
       runs ``ast.literal_eval`` on the contents. A file left truncated
       by SIGKILL / crash / reboot mid-write fails with ``SyntaxError``
       and crashes EngineCore.

    2. **Missing binary artifact referenced by an intact manifest**
       (post-gauntlet BUG #2). The manifest ``vllm_compile_cache.py``
       parses fine (passes ast.literal_eval) but references
       ``artifact_compile_range_*`` files by absolute path, and those
       binary artifacts may not have been flushed before the
       interrupting signal. vLLM then dies with
       ``FileNotFoundError: [Errno 2] No such file or directory:
       .../artifact_compile_range_1_2048_subgraph_0`` and the
       APIServer reports the same unhelpful ``RuntimeError: Engine
       core initialization failed. See root cause above.``

    When a missing artifact is detected we evict the ENTIRE hash
    subdir (not just the one broken file) because the manifest is
    also stale — vLLM will happily recompile from scratch.

    Idempotent and cheap: a clean cache directory means we read ~12 tiny
    files and return. The scan runs once per process (guarded by
    ``_vllm_compile_cache_scanned``).
    """
    import ast
    import glob as _glob
    import shutil as _shutil

    # Re-entrant for multiple cache roots: when called with no arg the
    # function scans both the torch_compile_cache (.py/.txt manifests)
    # and the Triton runtime cache (.json files); each root is guarded
    # individually by its absolute path.
    if cache_root is None:
        for r in (_VLLM_COMPILE_CACHE, _VLLM_TRITON_CACHE):
            _validate_vllm_compile_cache(r)
        return

    global _vllm_compile_cache_scanned
    with _vllm_compile_cache_lock:
        scanned_set = _vllm_compile_cache_scanned
        if not isinstance(scanned_set, set):
            # Migrate the legacy bool flag to a set of paths
            scanned_set = set()
            _vllm_compile_cache_scanned = scanned_set
        if cache_root in scanned_set:
            return
        scanned_set.add(cache_root)

    root = cache_root
    if not os.path.isdir(root):
        return

    evicted_files = 0
    evicted_dirs = 0
    scanned = 0
    # ── Pass 1: textual corruption (truncation / garble) ──
    # Walk every regular file under the cache root. Names vary across
    # vLLM versions (``artifact_shape_env.py`` in older builds,
    # ``*.txt`` in newer), so match on content (ast.literal_eval) not
    # extension.
    manifest_paths = []
    for path in _glob.iglob(os.path.join(root, "**"), recursive=True):
        if not os.path.isfile(path):
            continue
        scanned += 1
        # Only text-parse .py and .txt files; binary artifacts have
        # arbitrary byte content and ast.literal_eval would always fail
        # on them. The manifest files we care about are ``.py``.
        lower = path.lower()
        is_text_manifest = lower.endswith((".py", ".txt"))
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
        except OSError:
            continue
        is_json_manifest = lower.endswith(".json")
        if (is_text_manifest or is_json_manifest) and not content.strip():
            # Empty manifest — both ast.literal_eval and json.load would
            # raise. Evict so the next start regenerates cleanly. This
            # is the dominant failure mode after a hard WSL/host reset
            # mid-write: the file exists but is zero-length.
            try:
                os.unlink(path)
                evicted_files += 1
                log.warning("VLLM CACHE evicted empty file: %s", path)
            except OSError:
                pass
            continue
        if is_text_manifest:
            try:
                ast.literal_eval(content)
            except (SyntaxError, ValueError):
                try:
                    os.unlink(path)
                    evicted_files += 1
                    log.warning(
                        "VLLM CACHE evicted corrupted file "
                        "(ast.literal_eval failed): %s",
                        path,
                    )
                except OSError:
                    pass
                continue
            # Keep a reference for pass 2: only look at
            # ``vllm_compile_cache.py`` style manifests that reference
            # artifact files by absolute path.
            if os.path.basename(path) == "vllm_compile_cache.py":
                manifest_paths.append(path)
        elif is_json_manifest:
            # Triton's runtime cache stores per-kernel metadata as JSON.
            # When the host or WSL VM dies mid-write, the file lands as
            # truncated bytes or zero-length, and Triton's get_group()
            # crashes EngineCore with json.decoder.JSONDecodeError on
            # the next vLLM start. The torch_compile_cache validator
            # only handled .py/.txt, so the Triton cache rotted
            # silently across crashes (observed 2026-04-28). Probe the
            # JSON parse here so corruption is evicted up front.
            try:
                import json as _json
                _json.loads(content)
            except (ValueError, TypeError):
                try:
                    os.unlink(path)
                    evicted_files += 1
                    log.warning(
                        "VLLM CACHE evicted corrupted JSON: %s", path,
                    )
                except OSError:
                    pass
                continue

    # ── Pass 2: referential integrity (BUG #2, 2026-04-22) ──
    # For each surviving manifest, parse it and verify every absolute
    # path it references exists. If any referenced artifact is missing
    # (SIGKILL mid-flush case), evict the hash subdir wholesale — the
    # manifest is stale and vLLM will recompile cleanly from empty.
    for manifest in manifest_paths:
        try:
            with open(manifest, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
            parsed = ast.literal_eval(content)
        except (OSError, SyntaxError, ValueError):
            continue  # pass 1 will have caught broken manifests
        missing = _collect_missing_referenced_paths(parsed)
        if not missing:
            continue
        # Drop the hash subdir this manifest belongs to. The layout is
        # ``<root>/<hash>/rank_0_0/backbone/vllm_compile_cache.py`` —
        # walk up three levels to reach the hash subdir.
        hash_dir = os.path.dirname(
            os.path.dirname(os.path.dirname(manifest)))
        # Safety: never delete paths outside the cache root.
        # Normalise slashes so a posix cache_root (the prod shape) and a
        # mixed-slash tmp path (tests on Windows) both compare cleanly.
        _hd_norm = hash_dir.replace("\\", "/").rstrip("/")
        _root_norm = root.replace("\\", "/").rstrip("/")
        if not _hd_norm.startswith(_root_norm + "/") and _hd_norm != _root_norm:
            log.warning(
                "VLLM CACHE refusing to evict path outside cache root: %s",
                hash_dir,
            )
            continue
        try:
            _shutil.rmtree(hash_dir, ignore_errors=False)
            evicted_dirs += 1
            log.warning(
                "VLLM CACHE evicted incomplete subdir %s — "
                "manifest referenced %d missing artifact(s) (first: %s)",
                hash_dir, len(missing), missing[0],
            )
        except OSError as e:
            log.warning(
                "VLLM CACHE failed to evict %s: %s", hash_dir, e,
            )

    if evicted_files or evicted_dirs:
        log.info(
            "VLLM CACHE scan: %d file(s) scanned, %d corrupted file(s) + "
            "%d incomplete subdir(s) evicted from %s",
            scanned, evicted_files, evicted_dirs, root,
        )
    else:
        log.debug("VLLM CACHE scan: %d file(s) clean", scanned)


def _collect_missing_referenced_paths(parsed):
    """Walk a parsed manifest data structure looking for absolute file
    paths that reference the vLLM compile cache; return any that don't
    exist on disk. Used by ``_validate_vllm_compile_cache`` to detect
    incomplete cache dirs where the manifest outlived its artifacts.

    The manifest is a dict of tuples containing ``graph_handle``
    entries of the form ``(name_str, absolute_path_str)``. Rather than
    hardcode that schema (which varies across vLLM versions), we walk
    the whole structure and test any string that looks like a
    ``/root/.cache/vllm/torch_compile_cache/...`` path.
    """
    missing = []
    # OS-agnostic prefix match — the cache root is always the hash/slash
    # form on disk. On Windows we normalise both the root and each
    # candidate before startswith(). On posix this is a no-op.
    def _norm(p):
        return p.replace("\\", "/").rstrip("/")
    cache_root_norm = _norm(_VLLM_COMPILE_CACHE) + "/"
    stack = [parsed]
    seen_ids = set()
    while stack:
        node = stack.pop()
        if id(node) in seen_ids:
            continue
        seen_ids.add(id(node))
        if isinstance(node, str):
            node_norm = _norm(node)
            if node_norm.startswith(cache_root_norm) and not os.path.exists(node):
                missing.append(node)
        elif isinstance(node, dict):
            stack.extend(node.keys())
            stack.extend(node.values())
        elif isinstance(node, (list, tuple, set)):
            stack.extend(node)
    return missing


def _build_vllm_cmd(model_path, port, gpu_indices, ctx_size,
                    gpu_memory_utilization=0.90, max_num_seqs=None,
                    kv_cache_dtype=None, enforce_eager=False,
                    mm_processor_kwargs=None, limit_mm_per_prompt=None,
                    extra_args="", tool_parser=None, dtype=None,
                    trust_remote_code=False, quantization=None,
                    prefix_caching=False):
    """Build a vllm serve cmdline.

    tool_parser: exact value for vLLM's --tool-call-parser flag
                 (e.g. "hermes", "qwen3_coder", "llama3_json", "mistral").
                 If truthy, also adds --enable-auto-tool-choice. Pass None
                 to leave tool flags off. Caller decides — no detection.

    dtype (Phase 8.3): vLLM's ``--dtype`` value. Default resolves to
        ``TQ_VLLM_DTYPE`` env (fallback ``bfloat16``). Valid vLLM values
        include ``auto``, ``half``, ``float16``, ``bfloat16``, ``float``,
        ``float32``. Ampere+ defaults to bfloat16; older cards may need
        ``float16``.

    quantization (Wave 0 F-M1 / F-M12): vLLM's ``--quantization`` value
        for weight-quantized models. Common values: ``modelopt`` (NVIDIA
        ModelOpt pipelines including NVFP4 — used by Gemma 4 31B NVFP4),
        ``modelopt_fp4``, ``fp8``, ``awq``, ``awq_marlin``, ``gptq``,
        ``gptq_marlin``, ``compressed-tensors``. Pass ``None`` for an
        un-quantized checkpoint (vLLM picks dtype automatically) or for
        GGUF (which uses its own path via llama.cpp, not vLLM's
        ``--quantization``). Validated against a closed allowlist at
        build time so a typo fails before the engine spawns.
        ORTHOGONAL to ``kv_cache_dtype``: weight quant and KV cache
        dtype are independent knobs. An NVFP4 weight + turboquant KV
        combination (``quantization="modelopt"`` +
        ``kv_cache_dtype="turboquant25"``) is a valid unique-to-us
        config that the fleet should support.
    """
    _validate_vllm_compile_cache()
    cuda_env = _build_cuda_env(gpu_indices, engine="vllm")
    cache_env = app_cache_env_shell()
    # PYTHONPATH picks up vllm_services/prelude/sitecustomize.py which installs the
    # memory profiler monkey-patch before vLLM touches CUDA. VLLM_PATCH_...
    # is the opt-in flag our sitecustomize checks so dev shells aren't
    # surprised by a stray patch.
    #
    # PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True is the workaround for the
    # vLLM 0.19.0 + CUDA 13.1 + driver 591.86 allocator overflow bug
    # ("17179869184.00 GiB memory in use" = 2^34 bitmask overflow). With
    # expandable_segments the allocator uses virtual memory reservations
    # that don't trigger the bitmask pathology. Harmless on setups that
    # don't hit the bug. PYTORCH_ALLOC_CONF is also set for compatibility
    # with older local prelude code that used the pre-CUDA-specific name.
    # VLLM_ENGINE_READY_TIMEOUT_S: default 600s kills EngineCore right
    # before TurboQuant KV cache setup finishes (observed on Qwen2.5-7B:
    # load took 889s before ready, APIServer's wait_for_engine_startup
    # timed out at 600s, EngineCore was terminated with an unhelpful
    # "Failed core proc(s): {}" traceback). TurboQuant needs extra time
    # to materialize its K/V rotation matrices into the KV cache. Bump
    # the ready timeout when we're on a turboquant recipe; leave vanilla
    # loads at their default so the normal fast-path doesn't wait for a
    # truly-hung engine. Respects any operator override via
    # VLLM_ENGINE_READY_TIMEOUT_S already in the environment.
    ready_timeout_s = "600"
    if kv_cache_dtype and str(kv_cache_dtype).lower().startswith("turboquant"):
        ready_timeout_s = os.environ.get("TQ_VLLM_READY_TIMEOUT_S", "1800")
    # Cold-load accelerators (standard vLLM deployment practice):
    #
    # CUDA_MODULE_LOADING=LAZY — CUDA loads kernel modules on-demand
    # rather than all at process startup. Cuts cold-start by ~10-30 s.
    # Supported on every CUDA driver we care about (>= 11.7).
    #
    # TORCHINDUCTOR_CACHE_DIR / TRITON_CACHE_DIR — torch.compile and
    # Triton JIT caches. Defaults now live under the bridge app cache
    # root instead of ~/.cache or /tmp so cache growth is app-owned,
    # inspectable, and cleaned with the rest of TQ's runtime state.
    cache_home = app_cache_path("vllm")
    cuda_module_loading = os.environ.get("CUDA_MODULE_LOADING", "LAZY")
    torch_inductor_cache = os.environ.get(
        "TORCHINDUCTOR_CACHE_DIR",
        os.path.join(cache_home, "torchinductor"),
    )
    triton_cache = os.environ.get(
        "TRITON_CACHE_DIR",
        os.path.join(cache_home, "triton"),
    )
    flashinfer_sampler = os.environ.get(
        "VLLM_USE_FLASHINFER_SAMPLER",
        "0",
    ).strip() or "0"
    v2_model_runner = os.environ.get(
        "VLLM_USE_V2_MODEL_RUNNER",
        "0",
    ).strip() or "0"
    env = (
        f"{cache_env + ' ' if cache_env else ''}"
        f"PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True "
        f"PYTORCH_ALLOC_CONF=expandable_segments:True "
        f"VLLM_USE_FLASHINFER_SAMPLER={shlex.quote(flashinfer_sampler)} "
        f"VLLM_USE_V2_MODEL_RUNNER={shlex.quote(v2_model_runner)} "
        f"CUDA_MODULE_LOADING={shlex.quote(cuda_module_loading)} "
        f"TORCHINDUCTOR_CACHE_DIR={shlex.quote(torch_inductor_cache)} "
        f"TRITON_CACHE_DIR={shlex.quote(triton_cache)} "
        f"VLLMTAG=vllm.entrypoints TQ_VLLM_PATCH_MEMORY_PROFILER=1 "
        f"VLLM_ENGINE_READY_TIMEOUT_S={ready_timeout_s} "
        f"PYTHONSAFEPATH=1 PYTHONPATH={_PRELUDE_DIR} "
        f"{cuda_env}"
    )

    # Phase 8.3: dtype is now configurable. vLLM's supported values are
    # validated by vLLM itself (fail-loud on unknown) so we pass through.
    effective_dtype = dtype or os.environ.get("TQ_VLLM_DTYPE", "bfloat16")
    # Clamp gpu_memory_utilization to the safe (0, 0.95] range. Previously
    # any numeric was passed verbatim — `1.5` or `-0.1` would reach vLLM's
    # own validator but only after the command was built, logged, and
    # dispatched. Also `0.99` on a tight card reliably triggers the vLLM
    # warmup OOM the bridge otherwise guards against.
    try:
        gmu = float(gpu_memory_utilization)
    except (TypeError, ValueError) as e:
        raise ValueError(
            f"gpu_memory_utilization must be numeric, got {gpu_memory_utilization!r}"
        ) from e
    if not (0.0 < gmu <= 0.95):
        raise ValueError(
            f"gpu_memory_utilization out of range (need 0 < x <= 0.95), "
            f"got {gmu}"
        )

    flags = [
        f"{shlex.quote(model_path)}",
        # vLLM otherwise advertises the full local checkpoint path from
        # /v1/models.  The fleet intentionally exposes the portable basename
        # as model_name; pin the served id to that same value so strict vLLM
        # chat validation and fleet failover use one canonical identifier.
        f"--served-model-name {shlex.quote(os.path.basename(model_path.rstrip('/')) or model_path)}",
        f"--port {port}",
        # B-03: bind defaults to loopback; opt back into 0.0.0.0 with
        # TQ_ALLOW_REMOTE_ENGINE_BIND=1.
        f"--host {_engine_bind_host()}",
        f"--dtype {shlex.quote(effective_dtype)}",
        f"--gpu-memory-utilization {gmu}",
        f"--max-model-len {ctx_size}",
    ]
    # --trust-remote-code is opt-in (audit H1). Previously unconditional
    # every load — even for architectures that don't need remote code —
    # which made every load an RCE primitive for a malicious model repo
    # with a crafted config.json. Surface it behind an explicit caller
    # choice; HTTP layer/UI should only set True after the user confirms.
    #
    # B-09 (planned 2026-04-27): defense-in-depth. The HTTP gate runs
    # at handle_load, but in-process callers (orchestrator tools,
    # future agent flows) that call load_model() directly would bypass
    # it. Re-check the gate here so the cmd builder itself enforces the
    # allowlist + kill switch regardless of who called.
    if trust_remote_code:
        from shared.trust_remote_code_gate import (
            is_globally_disabled, is_allowed,
        )
        if is_globally_disabled():
            raise FleetLoadError(
                "trust_remote_code refused by kill switch "
                "(TQ_TRUST_REMOTE_CODE_ENABLED=0)")
        allowed, _why = is_allowed(model_path)
        if not allowed:
            raise FleetLoadError(
                f"trust_remote_code not allowed for model={model_path!r}; "
                "add to TQ_TRUST_REMOTE_CODE_REPOS, the JSON allowlist "
                "file, or load via a curated recipe")
        flags.append("--trust-remote-code")
    if len(gpu_indices) > 1:
        flags.append(f"--tensor-parallel-size {len(gpu_indices)}")
    if max_num_seqs is not None:
        # (bug: vLLM arg flag-injection — audit 2026-04-19.
        # Coerce to int so a caller cannot smuggle whitespace-delimited
        # flags via ``max_num_seqs="1 --trust-remote-code"``.)
        try:
            mns = max(1, int(max_num_seqs))
        except (TypeError, ValueError) as e:
            raise ValueError(f"max_num_seqs must be int, got {max_num_seqs!r}") from e
        flags.append(f"--max-num-seqs {mns}")
    if kv_cache_dtype:
        # (bug: vLLM arg flag-injection — audit 2026-04-19.
        # Restrict to identifier shape [A-Za-z0-9_]+ which covers every
        # vLLM dtype and every TurboQuant variant the setup script installs,
        # and apply shlex.quote as defense-in-depth.)
        kvd = str(kv_cache_dtype).strip()
        if not re.fullmatch(r"[A-Za-z0-9_]+", kvd):
            raise ValueError(f"kv_cache_dtype must match [A-Za-z0-9_]+, got {kv_cache_dtype!r}")
        from vllm_services.services import _ALLOWED_VLLM_KV_CACHE_DTYPES
        if kvd not in _ALLOWED_VLLM_KV_CACHE_DTYPES:
            supported = ", ".join(sorted(_ALLOWED_VLLM_KV_CACHE_DTYPES))
            raise ValueError(
                f"unsupported vLLM kv_cache_dtype {kvd!r}; "
                f"supported: {supported}"
            )
        # Tier 7 (T7-1): reject unsupported turboquant recipes at cmd
        # build time so an ``--kv-cache-dtype turboquant99`` typo fails
        # fast instead of crashing deep inside the KV cache setup.
        # The frozenset lives in vllm_services.services — lazy import
        # to avoid a circular dep with the module that consumes
        # ``_build_vllm_cmd`` 's result.
        if kvd.lower().startswith("turboquant"):
            from vllm_services.services import (
                _ALLOWED_TQ_RECIPES, _TQ_RECIPE_TO_VLLM_DTYPE,
            )
            if kvd not in _ALLOWED_TQ_RECIPES:
                supported = ", ".join(sorted(_ALLOWED_TQ_RECIPES))
                raise ValueError(
                    f"unsupported turboquant recipe {kvd!r}; "
                    f"supported: {supported}"
                )
            # vLLM 0.20.0 ships its own TurboQuant variants under names
            # different from the bridge's recipe namespace. The local
            # ``vllm_services/turboquant/triton_attn_modified.py`` patch
            # that defines ``turboquant25`` / ``turboquant35`` is not
            # currently wired into vLLM's backend registry, so the
            # recipe name has to be translated to whatever vLLM's
            # argparse actually accepts. The mapping picks the closest
            # bit budget on each side. If a recipe has no mapping (dev
            # extending the allowlist), we fall through to the raw name
            # so the upstream argparse error still points at the typo.
            kvd = _TQ_RECIPE_TO_VLLM_DTYPE.get(kvd, kvd)
        flags.append(f"--kv-cache-dtype {shlex.quote(kvd)}")
    if quantization:
        # Wave 0 F-M12: vLLM weight-quantization flag. Apply the same
        # flag-injection guard (identifier + underscores + hyphen for
        # ``compressed-tensors``) and validate against the closed
        # allowlist. Orthogonal to kv_cache_dtype — an NVFP4 weight
        # with turboquant KV is a unique composability path the fleet
        # supports, so we do NOT cross-exclude the two knobs. The
        # metadata gate (_ensure_tq_metadata) already keys on the
        # ``--kv-cache-dtype`` prefix ``turboquant`` only, so NVFP4
        # models won't trigger TurboQuant calibration.
        q = str(quantization).strip()
        if not re.fullmatch(r"[A-Za-z0-9_\-]+", q):
            raise ValueError(
                f"quantization must match [A-Za-z0-9_-]+, got {quantization!r}")
        if q not in _ALLOWED_VLLM_QUANTIZATIONS:
            supported = ", ".join(sorted(_ALLOWED_VLLM_QUANTIZATIONS))
            raise ValueError(
                f"unsupported vLLM quantization {q!r}; supported: {supported}")
        flags.append(f"--quantization {shlex.quote(q)}")
    if enforce_eager:
        flags.append("--enforce-eager")
    # Wave 8.H25: Prefix caching. Caches KV state for repeated prompt
    # prefixes (system prompt + memory blocks + few-shot demos + any
    # stable prefix). Dramatically reduces first-token latency and VRAM
    # usage for API serving workloads where many requests share a long
    # prefix. Already available as a UI toggle; H25 exposes it through
    # the HTTP /api/fleet/load API and the _build_vllm_cmd() signature
    # so programmatic callers (recipes, tests, scripts) can enable it.
    # Env kill-switch: TQ_VLLM_PREFIX_CACHING=0 suppresses the flag even
    # when the caller explicitly passes prefix_caching=True (ops
    # override for e.g. a misbehaving vLLM version).
    if prefix_caching and os.environ.get(
            "TQ_VLLM_PREFIX_CACHING", "1") != "0":
        flags.append("--enable-prefix-caching")
    # Tool-calling: vLLM 0.5+ supports --enable-auto-tool-choice with a
    # per-family --tool-call-parser. The caller passes tool_parser
    # explicitly if they want structured tool_calls; otherwise vLLM still
    # accepts tools in the request but returns tool_calls=null and the
    # model's calls land in content as text.
    if tool_parser:
        flags.append("--enable-auto-tool-choice")
        flags.append(f"--tool-call-parser {shlex.quote(tool_parser)}")
    if limit_mm_per_prompt:
        # Audit H5-fresh (2026-04-20): the command string is passed to
        # ``wsl ... -- bash -c <cmd>``, so JSON values containing an
        # apostrophe broke out of the previous literal ``'...'`` wrapper
        # and injected additional vLLM flags (e.g. ``--trust-remote-code``).
        # ``shlex.quote`` emits a single shell-safe token using the
        # standard ``'\\''`` escape sequence for embedded apostrophes —
        # bash parses it back to the exact JSON string vLLM expects.
        # (No double-wrap concern: shlex.quote is a no-op outer layer;
        # the payload JSON is never re-interpreted by the shell.)
        flags.append(
            f"--limit-mm-per-prompt {shlex.quote(json.dumps(limit_mm_per_prompt))}"
        )
    if mm_processor_kwargs:
        flags.append(
            f"--mm-processor-kwargs {shlex.quote(json.dumps(mm_processor_kwargs))}"
        )
    if extra_args:
        flags.append(_safe_extra_args(extra_args, engine="vllm"))

    # env -C /tmp neutralizes the bridge's CWD. Historically the repo-local
    # vllm/ dir shadowed the PyPI vllm package during subprocess imports;
    # we renamed it to vllm_services/ to eliminate that shadow. Keeping the
    # /tmp cage as defense in depth against unexpected CWDs.
    return f"{env} env -C /tmp {_VLLM_BIN} serve " + " ".join(flags)


# B-28 (audit 2026-04-26): typed-flag allowlist for extra_args.
#
# Old behavior: shell-quoted any extra_args, which prevented metachar
# breakout but left every engine flag the model server accepts as a
# valid `extra_args` entry — including ones that change bind address,
# logging, model loading, adapter cache locations, etc. Quoting solves
# shell injection but doesn't constrain ENGINE-SIDE behavior.
#
# New behavior: when the operator opts into the typed-flag allowlist
# (default ON via TQ_EXTRA_ARGS_TYPED_ALLOWLIST=1), each token is
# either:
#   - a flag name in the per-engine allowlist below (passes through), or
#   - a value attached to the previous allowed flag (passes through), or
#   - rejected with a WARNING log + the offending token redacted.
#
# Operators who genuinely need a flag outside the allowlist set
# ``TQ_ALLOW_UNSAFE_EXTRA_ARGS=1`` to fall through to the legacy
# shell-quote-only path. The exact applied args are logged either way.

# Curated allowlist of llama.cpp flags (covers the common operator
# tuning surface — context, batch, threads, KV cache, sampling, etc).
# Keep flag names with their leading dashes so the matcher is exact.
_LLAMA_FLAG_ALLOWLIST = frozenset({
    "--threads", "-t",
    "--ctx-size", "-c",
    "--batch-size", "-b",
    "--ubatch-size", "-ub",
    "--keep",
    "--n-predict", "-n",
    "--repeat-last-n", "--repeat-penalty",
    "--temp", "--top-k", "--top-p", "--min-p",
    "--mirostat", "--mirostat-lr", "--mirostat-ent",
    "--cache-type-k", "--cache-type-v",
    "--cache-idle-slots", "--no-cache-idle-slots",
    "--cache-prompt", "--no-cache-prompt",
    "--cache-ram",
    "--no-mmap", "--mlock",
    "--rope-freq-base", "--rope-freq-scale",
    "--yarn-orig-ctx", "--yarn-ext-factor",
    "--seed",
    "--parallel", "--cont-batching",
    "--flash-attn", "-fa",
    "--threads-batch", "-tb",
    "--alias",
    "--fit", "-fit",
    "--reasoning", "--reasoning-format", "--reasoning-budget",
    "--reasoning-budget-message", "--reasoning-preserve",
    "--lora", "--lora-scaled", "--lora-base",
    "--prompt-cache",
})

# Curated allowlist of vLLM flags. These mirror the surface a typical
# operator/recipe touches — generation, KV cache, parallelism, LoRA.
_VLLM_FLAG_ALLOWLIST = frozenset({
    "--max-model-len", "--max-num-seqs", "--max-num-batched-tokens",
    "--gpu-memory-utilization", "--swap-space",
    "--enforce-eager", "--enable-prefix-caching",
    "--disable-prefix-caching", "--enable-chunked-prefill",
    "--quantization", "-q",
    "--kv-cache-dtype", "--dtype",
    "--tensor-parallel-size", "-tp", "--pipeline-parallel-size", "-pp",
    "--seed",
    "--tokenizer", "--trust-remote-code",
    "--mm-processor-cache-gb",
    "--enable-lora", "--max-loras", "--lora-modules",
    "--enable-prompt-adapter",
    "--guided-decoding-backend",
    "--rope-scaling", "--rope-theta",
    "--max-lora-rank",
    "--reasoning-parser", "--reasoning",
})

_FLAG_ALLOWLIST_BY_ENGINE = {
    "llamacpp": _LLAMA_FLAG_ALLOWLIST,
    "vllm": _VLLM_FLAG_ALLOWLIST,
}


def _extra_args_has_option(raw, *names):
    if not raw:
        return False
    try:
        tokens = shlex.split(str(raw))
    except ValueError:
        return False
    wanted = set(names)
    for tok in tokens:
        head = tok.split("=", 1)[0]
        if head in wanted:
            return True
    return False


def _typed_extra_args_filter(tokens, engine):
    """Walk ``tokens`` and keep only those that belong to a flag in
    the engine's allowlist (plus that flag's value, if it takes one).
    Returns ``(kept_tokens, rejected_tokens)``."""
    allow = _FLAG_ALLOWLIST_BY_ENGINE.get(engine, frozenset())
    kept = []
    rejected = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok.startswith("-"):
            # ``--flag=value`` form — split for the allowlist check.
            head = tok.split("=", 1)[0]
            if head in allow:
                kept.append(tok)
                # If the form is bare ``--flag <value>``, sweep the next
                # token in too (unless it's itself another flag).
                if "=" not in tok and i + 1 < len(tokens):
                    nxt = tokens[i + 1]
                    if not nxt.startswith("-"):
                        kept.append(nxt)
                        i += 1
            else:
                rejected.append(tok)
                # Skip an attached value if the operator wrote
                # ``--bad-flag value`` so the value doesn't get treated
                # as a positional.
                if "=" not in tok and i + 1 < len(tokens):
                    nxt = tokens[i + 1]
                    if not nxt.startswith("-"):
                        rejected.append(nxt)
                        i += 1
        else:
            # Bare positional — reject; engine expects flagged args here.
            rejected.append(tok)
        i += 1
    return kept, rejected


def _safe_extra_args(raw, engine="llamacpp"):
    """Tokenize and re-quote caller-supplied extra args so that shell
    metacharacters can't break out of the engine command line.

    B-28 (audit 2026-04-26): in addition to shell-quoting, run each
    token through the per-engine flag allowlist
    (``_FLAG_ALLOWLIST_BY_ENGINE``) unless
    ``TQ_ALLOW_UNSAFE_EXTRA_ARGS=1`` is set. Rejected flags are logged
    and dropped — operators get a clear message instead of silent
    engine misconfiguration.
    """
    if not raw:
        return ""
    if isinstance(raw, list):
        tokens = [str(t) for t in raw]
    else:
        try:
            tokens = shlex.split(str(raw))
        except ValueError as e:
            log.warning("extra_args tokenize error: %s — passing empty", e)
            return ""
    # B-28: typed-flag filter unless explicitly bypassed.
    if os.environ.get("TQ_ALLOW_UNSAFE_EXTRA_ARGS", "0").strip() != "1":
        kept, rejected = _typed_extra_args_filter(tokens, engine)
        if rejected:
            log.warning(
                "B-28 extra_args allowlist rejected %d token(s) for "
                "engine=%s: %s — set TQ_ALLOW_UNSAFE_EXTRA_ARGS=1 to "
                "bypass (NOT recommended; engine flags can change "
                "bind/logging/cache/network behavior)",
                len(rejected), engine, rejected)
        tokens = kept
    return " ".join(shlex.quote(t) for t in tokens)


# ── Health polling ──────────────────────────────────────────────
# Phase 9.1: the local ``_check_url_ok`` helper was a literal duplicate
# of ``shared.service_base._check_health_url`` (they differed only in
# default timeout and which-call-style, both of which can be supplied at
# the call site). It is now imported directly.
from shared.service_base import _check_health_url


def _poll_health(port, attempts=_HEALTH_POLL_ATTEMPTS,
                 interval=_HEALTH_POLL_INTERVAL, service_id=None,
                 gpu_indices=None):
    """Poll /v1/models until ready, the service dies, or attempts are exhausted.

    Returns:
      True  — health check passed (/v1/models returned 200)
      False — timed out with no positive signal (caller should spawn watcher)
      "dead" — the engine process died during startup; caller should treat
               this as a hard failure, not a retry
      "gpu_missing" — a requested target GPU disappeared from nvidia-smi
                      during startup; caller should abort and clean up
    """
    from shared import service_facade as svc
    missing_gpu_polls = 0
    missing_threshold = max(1, _LOAD_GPU_MISSING_POLLS)
    last_gpu_missing_probe = 0.0
    for i in range(attempts):
        time.sleep(interval)
        if _check_health_url(engine_base_url(port, "/v1/models"), timeout=3):
            return True
        # Early-exit on process death so the caller gets a fast clean error
        # instead of waiting out the full timeout budget for nothing.
        if service_id:
            try:
                info = svc.get_all_services().get(service_id)
                if info and info.get("status") in ("stopped", "error", "crashed"):
                    log.warning("HEALTH POLL service=%s port=%d detected dead process (status=%s) at attempt %d",
                                service_id, port, info.get("status"), i + 1)
                    return "dead"
            except (AttributeError, KeyError, TypeError):
                pass
        if _gpu_missing_probe_due(last_gpu_missing_probe):
            last_gpu_missing_probe = time.monotonic()
            missing_gpus, seen_gpus = _target_gpus_missing(gpu_indices)
            if missing_gpus:
                missing_gpu_polls += 1
                log.warning(
                    "HEALTH POLL service=%s port=%d target GPU missing during "
                    "startup poll %d/%d: missing=%s seen=%s",
                    service_id, port, missing_gpu_polls, missing_threshold,
                    missing_gpus, seen_gpus,
                )
                if missing_gpu_polls >= missing_threshold:
                    return "gpu_missing"
            else:
                missing_gpu_polls = 0
    return False


def _probe_rotor_coherence(port):
    """Run a tiny completion against a freshly-loaded rotor service to
    detect garbage output from missing per-model calibration.

    The rotor fork's planar/iso kernels need per-model rotation matrices
    that a vanilla GGUF doesn't carry — without them the prefill kernel
    runs without erroring but produces `????????` tokens. The bridge
    can't tell from the load logs whether the rotation matrices were
    successfully initialized (the buun fork prints a marker line, rotor
    does not), so the only reliable detection is a real inference probe.

    Returns a (ok: bool, sample_text: str) tuple. ok=False when the
    sample is heavily dominated by a single character (typical garbage
    failure mode) or contains >50% '?' tokens.

    Limitations:
    - False negatives: a model that generates marginally coherent text
      (not dominated by '?') passes even if rotation matrices are wrong.
    - False positives: a model with an unusual chat template that
      legitimately produces short '?'-heavy output could be rejected.
    - Network failures are treated as ok=True (don't block loading),
      so a port conflict or crash during probe is invisible.

    Live testing 2026-04-29: increased max_tokens 12 -> 64 and switched
    to a longer prompt because the prior probe missed DeepSeek-R1-Qwen3-8B
    + planar3 — the model's thinking-mode preamble emits coherent
    "Okay..." tokens for the first ~12 tokens, then the garbage
    signature emerges as the prefill cache is consumed. With 64 tokens
    of generation, the corruption shows up reliably. The longer prompt
    also fills more prefill cache so the kernel path that produces the
    '?' tokens actually exercises.
    """
    import urllib.request
    try:
        body = json.dumps({
            "model": "default",
            "messages": [{"role": "user", "content":
                          "Briefly explain in 2-3 sentences how an "
                          "espresso machine forces hot water through "
                          "ground coffee under pressure."}],
            "max_tokens": 64,
            "temperature": 0.0,
        }).encode("utf-8")
        req = urllib.request.Request(
            engine_base_url(port, "/v1/chat/completions"),
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (OSError, json.JSONDecodeError, ValueError, AttributeError,
            UnicodeDecodeError) as e:
        log.debug("rotor coherence probe failed to reach port %d: %s", port, e)
        return (True, "")  # network issue — don't block the load

    try:
        msg = data.get("choices", [{}])[0].get("message", {})
        text = (msg.get("content") or "") + " " + (msg.get("reasoning_content") or "")
        text = text.strip()
    except (AttributeError, KeyError, TypeError, IndexError):
        return (True, "")

    if not text:
        # Empty response is weird but not the specific rotor-garbage signature;
        # let it pass — may just be a model with a quirky chat template.
        return (True, "")
    # Garbage signature #1: all or nearly-all '?' characters
    q_count = text.count("?")
    if q_count >= max(4, len(text) // 2):
        return (False, text[:80])
    # Garbage signature #2: single character repeated
    uniq = set(text)
    uniq.discard(" ")
    uniq.discard("\n")
    if len(uniq) == 1 and len(text) >= 6:
        return (False, text[:80])
    return (True, text[:80])


# Track active watcher threads to prevent accumulation.
# Keyed by service_id; value is (thread, cancel_event).
_watcher_threads = {}
_watcher_threads_lock = threading.Lock()
_WATCHER_MAX = int(os.environ.get("TQ_WATCHER_MAX", "20"))  # hard cap on concurrent watchers
_WATCHER_JOIN_TIMEOUT = float(os.environ.get("TQ_WATCHER_JOIN_TIMEOUT", "5.0"))
_WATCHER_REAPER_INTERVAL = float(os.environ.get("TQ_WATCHER_REAPER_INTERVAL", "30.0"))

# Phase 6.4: the purge of dead watcher threads used to run only inside
# `_spawn_ready_watcher`. Without a new load, dead threads accumulated in
# `_watcher_threads` until a subsequent spawn cycled them. A dedicated
# daemon reaper closes that gap — runs every _WATCHER_REAPER_INTERVAL
# seconds and drops anything that isn't alive.
_watcher_reaper_started = False
_watcher_reaper_stop = threading.Event()
_WATCHER_REAPER_STATE_ATTR = "_tq_fleet_watcher_reaper_state"


def _watcher_reaper():
    while not _watcher_reaper_stop.wait(_WATCHER_REAPER_INTERVAL):
        try:
            with _watcher_threads_lock:
                dead = [
                    sid for sid, (t, _) in _watcher_threads.items()
                    if not t.is_alive()
                ]
                for sid in dead:
                    del _watcher_threads[sid]
            if dead:
                log.debug("WATCHER REAPER cleared %d dead watchers: %s",
                          len(dead), dead)
        except (AttributeError, KeyError, RuntimeError) as e:
            log.debug("WATCHER REAPER error: %s", e)


def _start_watcher_reaper_once():
    """Module-init helper. Guarded so module reloads during tests don't
    spawn duplicate reaper threads."""
    global _watcher_reaper_started, _watcher_reaper_stop
    state = getattr(threading, _WATCHER_REAPER_STATE_ATTR, None)
    if _watcher_reaper_started:
        thread = (state or {}).get("thread") if isinstance(state, dict) else None
        if thread and thread.is_alive():
            return
    if isinstance(state, dict):
        old_thread = state.get("thread")
        old_stop = state.get("stop")
        if old_thread and old_thread.is_alive() and old_stop is not _watcher_reaper_stop:
            try:
                old_stop.set()
                old_thread.join(timeout=1.0)
            except (AttributeError, RuntimeError):
                pass
    _watcher_reaper_stop = threading.Event()
    _watcher_reaper_started = True
    thread = threading.Thread(
        target=_watcher_reaper, daemon=True, name="fleet-watcher-reaper",
    )
    setattr(threading, _WATCHER_REAPER_STATE_ATTR, {
        "thread": thread,
        "stop": _watcher_reaper_stop,
    })
    thread.start()


def shutdown_watcher_reaper(timeout=1.0):
    """Stop the fleet watcher reaper thread during bridge/test shutdown."""
    global _watcher_reaper_started
    state = getattr(threading, _WATCHER_REAPER_STATE_ATTR, None)
    stop_event = _watcher_reaper_stop
    thread = None
    if isinstance(state, dict):
        stop_event = state.get("stop") or stop_event
        thread = state.get("thread")
    try:
        stop_event.set()
    except AttributeError:
        pass
    try:
        if thread and thread.is_alive():
            thread.join(timeout=timeout)
    except RuntimeError:
        pass
    _watcher_reaper_started = False
    try:
        delattr(threading, _WATCHER_REAPER_STATE_ATTR)
    except AttributeError:
        pass


_READY_WATCHER_MAX_MINUTES = int(os.environ.get("TQ_FLEET_READY_MAX_MINUTES", "20"))


def _spawn_ready_watcher(port, service_id, max_minutes=None):
    if max_minutes is None:
        # Pickup 2026-05-01: was hardcoded 15. Big MoE+vision loads on
        # cold disk (Qwen3.5-35B-A3B + 32K ctx + mmproj) can genuinely
        # need 10+ min just to mmap weights and warm up tensors. Bumped
        # default to 20 and made it env-configurable via
        # TQ_FLEET_READY_MAX_MINUTES so heavier workloads can extend
        # without a code change. The READY_WATCHER timeout fleet_unloaded
        # event now also drives a UI toast (same pickup), so a user who
        # hits this still gets a clear "Load timed out" message.
        max_minutes = _READY_WATCHER_MAX_MINUTES
    """Background watcher that flips ep.status to "ready" once /v1/models
    starts responding. Run as a daemon so it dies with the bridge.

    Without this, models that take longer than _HEALTH_POLL_ATTEMPTS to
    load (large weights from 9P, vLLM compile passes, mmproj initialization)
    stay stuck at "loading" forever in the fleet registry, even when they
    are clearly serving requests on /v1/models.

    The watcher also polls the underlying service manager. If the engine
    process (llama-server / vllm) died during startup (bad model path,
    OOM, bad args, etc.), the watcher promptly unregisters the phantom
    fleet endpoint instead of waiting out the full max_minutes and then
    leaking the "loading" entry forever. The GPU is freed immediately so
    a subsequent load on the same card isn't blocked by the phantom.
    """
    from agent.agent_router import fleet
    from shared import service_facade as svc

    # Cancel existing watcher for the same service before spawning.
    # Phase 3.5: previously we set the cancel event but never joined the
    # thread — the old watcher kept running until its next poll cycle
    # noticed the event (up to _HEALTH_POLL_INTERVAL seconds) while a new
    # watcher was already live. That's a brief two-watchers-running window
    # which can double-count ready probes. Bound-wait so the old watcher
    # exits (or we give up) before launching the new one.
    with _watcher_threads_lock:
        old = _watcher_threads.pop(service_id, None)
        # Purge dead threads from the tracker (belt-and-suspenders next
        # to the periodic reaper added in Phase 6.4).
        dead = [sid for sid, (t, _) in _watcher_threads.items() if not t.is_alive()]
        for sid in dead:
            del _watcher_threads[sid]
        if len(_watcher_threads) >= _WATCHER_MAX:
            # Phase 6.4: raise instead of silently refusing. `load_model`
            # wraps this call in FleetLoadError handling, so the HTTP
            # caller now sees an explicit 500 rather than a service stuck
            # at "loading" forever.
            raise FleetLoadError(
                f"watcher capacity exceeded ({_WATCHER_MAX}); too many "
                "concurrent loads — try again after existing loads settle"
            )
    # Bounded join outside the registry lock so we don't block other
    # register/cancel operations while we wait on the old watcher.
    if old:
        old_thread, old_cancel = old
        old_cancel.set()
        old_thread.join(timeout=_WATCHER_JOIN_TIMEOUT)
        if old_thread.is_alive():
            log.warning(
                "READY_WATCHER old watcher for %s did not exit within %.1fs; "
                "proceeding anyway", service_id, _WATCHER_JOIN_TIMEOUT,
            )
        else:
            log.info("READY_WATCHER cancelled previous watcher for %s", service_id)

    cancel = threading.Event()

    def _service_is_dead():
        try:
            all_svcs = svc.get_all_services()
            info = all_svcs.get(service_id)
            if info is None:
                return False
            status = info.get("status", "")
            return status in ("stopped", "error", "crashed")
        except (AttributeError, KeyError, TypeError):
            return False

    def watcher():
        log.info("READY_WATCHER start service=%s port=%d", service_id, port)
        deadline = time.time() + max_minutes * 60
        missing_gpu_polls = 0
        missing_threshold = max(1, _LOAD_GPU_MISSING_POLLS)
        last_gpu_missing_probe = 0.0
        try:
            while time.time() < deadline and not cancel.is_set():
                cancel.wait(_HEALTH_POLL_INTERVAL)
                if cancel.is_set():
                    log.info("READY_WATCHER %s cancelled", service_id)
                    return
                ep = fleet.get(port)
                if ep is None:
                    log.info("READY_WATCHER endpoint %d gone — exiting", port)
                    return
                if ep.status == "stopped":
                    log.info("READY_WATCHER endpoint %d stopped — exiting", port)
                    return
                if ep.status == "ready":
                    # A fleet-list poll can promote a loading endpoint to
                    # ready before this watcher observes /v1/models itself.
                    # Keep the legacy ServiceManager state in sync so
                    # /api/{engine}/status and the Models tab do not stay
                    # stuck on "starting" while the fleet and chat target are
                    # already ready.
                    try:
                        svc.set_service_status(service_id, "running")
                    except (AttributeError, KeyError, RuntimeError, OSError) as _e:
                        log.debug(
                            "READY_WATCHER sync service status failed svc=%s: %s",
                            service_id,
                            _e,
                        )
                    clear_bridge_busy(f"ready_watcher_already_ready:{service_id}")
                    _clear_load_guard_marker(service_id=service_id, port=port)
                    return

                if _service_is_dead():
                    # Audit 2026-04-28: pair every "dead-detected" unregister
                    # with a svc.stop() call so the (post-fix) cleanup path
                    # reaps orphan children + waits for VRAM drain. Without
                    # this, async-watcher discovered crashes leaked the same
                    # way load_model's dead-branch did before its fix.
                    #
                    # Pickup 2026-05-01: capture last_log_line / _last_error /
                    # crash_tail BEFORE stop_service tears state down so the
                    # unregister event carries the actual cause-of-death into
                    # FleetUnloadedEvent → ui_events → UI toast. Without this
                    # the user sees a silent "Unloaded :port" on every load
                    # failure (the original recurring complaint).
                    #
                    # Pickup 2026-05-02 (#16): allow_fallback=True so a fast-
                    # fail load (engine exits before any log line lands in
                    # the deque) still produces a non-empty diagnostic
                    # line. Falls back to _last_error → _crash_tail → a
                    # generic placeholder. Without this the toast was a
                    # silent empty string.
                    last_log = ""
                    err_msg = ""
                    crash_tail_lines = []
                    try:
                        last_log = svc.get_last_log_line(service_id, allow_fallback=True) or ""
                    except (AttributeError, KeyError, OSError, TypeError) as _diag_e:
                        log.debug("READY_WATCHER last_log peek failed svc=%s: %s",
                                  service_id, _diag_e)
                    try:
                        _info = (svc.get_all_services() or {}).get(service_id) or {}
                        err_msg = (_info.get("_last_error") or "").strip()
                    except (AttributeError, KeyError, TypeError) as _diag_e:
                        log.debug("READY_WATCHER _last_error peek failed svc=%s: %s",
                                  service_id, _diag_e)
                    try:
                        crash_tail_lines = svc.get_crash_tail(service_id, max_lines=10) or []
                    except (AttributeError, KeyError, OSError) as _diag_e:
                        log.debug("READY_WATCHER crash_tail peek failed svc=%s: %s",
                                  service_id, _diag_e)
                    log.warning("READY_WATCHER service=%s port=%d process died during startup — cleaning up + unregistering phantom entry. err=%r last_log=%r",
                                service_id, port, err_msg, last_log)
                    try:
                        stop_result = svc.stop_service(service_id)
                        log.info("READY_WATCHER DEAD CLEANUP svc=%s stop_result=%s",
                                 service_id, stop_result)
                    except (AttributeError, KeyError, RuntimeError, OSError) as _e:
                        log.warning("READY_WATCHER DEAD CLEANUP failed svc=%s: %s",
                                    service_id, _e)
                    try:
                        fleet.update_status(port, "error")
                    except (AttributeError, KeyError, RuntimeError):
                        pass
                    fleet.unregister(
                        port,
                        reason="died_during_startup",
                        last_log_line=last_log,
                        error=err_msg or "engine process died during startup",
                        crash_tail=crash_tail_lines,
                    )
                    _clear_load_guard_marker(service_id=service_id, port=port)
                    return

                if _gpu_missing_probe_due(last_gpu_missing_probe):
                    last_gpu_missing_probe = time.monotonic()
                    ep_gpus = getattr(ep, "gpu_ids", None) or [getattr(ep, "gpu_id", None)]
                    missing_gpus, seen_gpus = _target_gpus_missing(ep_gpus)
                    if missing_gpus:
                        missing_gpu_polls += 1
                        log.warning(
                            "READY_WATCHER service=%s port=%d target GPU missing "
                            "during startup poll %d/%d: missing=%s seen=%s",
                            service_id, port, missing_gpu_polls, missing_threshold,
                            missing_gpus, seen_gpus,
                        )
                        if missing_gpu_polls >= missing_threshold:
                            err_msg = (
                                "target GPU disappeared during model startup: "
                                f"missing={missing_gpus}, seen={seen_gpus}. "
                                "This usually indicates a Windows/WSL CUDA or "
                                "driver reset; load was aborted and cleaned up."
                            )
                            last_log = ""
                            try:
                                last_log = svc.get_last_log_line(
                                    service_id, allow_fallback=True) or ""
                            except (AttributeError, KeyError, OSError, TypeError):
                                pass
                            try:
                                stop_result = svc.stop_service(service_id)
                                log.info(
                                    "READY_WATCHER GPU-MISSING CLEANUP svc=%s "
                                    "stop_result=%s", service_id, stop_result)
                            except (AttributeError, KeyError, RuntimeError, OSError) as _e:
                                log.warning(
                                    "READY_WATCHER GPU-MISSING CLEANUP failed "
                                    "svc=%s: %s", service_id, _e)
                            try:
                                fleet.update_status(port, "error")
                            except (AttributeError, KeyError, RuntimeError):
                                pass
                            fleet.unregister(
                                port,
                                reason="target_gpu_disappeared",
                                last_log_line=last_log,
                                error=err_msg,
                            )
                            _clear_load_guard_marker(service_id=service_id, port=port)
                            return
                    else:
                        missing_gpu_polls = 0

                if _check_health_url(engine_base_url(port, "/v1/models"), timeout=3):
                    try:
                        svc.set_service_status(service_id, "running")
                    except (AttributeError, KeyError, RuntimeError, OSError) as _e:
                        log.debug("READY_WATCHER set service status failed svc=%s: %s",
                                  service_id, _e)
                    fleet.update_status(port, "ready")
                    clear_bridge_busy(f"ready_watcher_ready:{service_id}")
                    _clear_load_guard_marker(service_id=service_id, port=port)
                    log.info("READY_WATCHER service=%s port=%d FLIPPED loading->ready",
                             service_id, port)
                    return
            if not cancel.is_set():
                # Audit 2026-04-28: timeout path also leaks unless we tear
                # down the still-loading process tree. svc.stop() handles
                # the slow-loading-then-stuck case (e.g., model is too big
                # but didn't error out — engine is still alloc'ing VRAM).
                #
                # Pickup 2026-05-01: capture last_log_line BEFORE teardown
                # so the UI toast can show the user the most recent engine
                # progress line (typically a "loading tensors" or VRAM-
                # alloc message) — that's usually the most informative
                # signal for diagnosing why the load couldn't finish in
                # time (cold disk, too-big ctx, mmproj, etc.).
                # Pickup 2026-05-02 (#16): allow_fallback=True for
                # fast-fail / no-output cases — see comment in dead-branch
                # above for full rationale.
                last_log = ""
                try:
                    last_log = svc.get_last_log_line(service_id, allow_fallback=True) or ""
                except (AttributeError, KeyError, OSError, TypeError) as _diag_e:
                    log.debug("READY_WATCHER timeout last_log peek failed svc=%s: %s",
                              service_id, _diag_e)
                log.warning("READY_WATCHER service=%s port=%d gave up after %dm — cleaning up + unregistering. last_log=%r",
                            service_id, port, max_minutes, last_log)
                try:
                    stop_result = svc.stop_service(service_id)
                    log.info("READY_WATCHER TIMEOUT CLEANUP svc=%s stop_result=%s",
                             service_id, stop_result)
                except (AttributeError, KeyError, RuntimeError, OSError) as _e:
                    log.warning("READY_WATCHER TIMEOUT CLEANUP failed svc=%s: %s",
                                service_id, _e)
                try:
                    fleet.update_status(port, "error")
                except (AttributeError, KeyError, RuntimeError):
                    pass
                fleet.unregister(
                    port,
                    reason="health_timeout",
                    last_log_line=last_log,
                    error=f"engine did not become healthy within {max_minutes} minute(s)",
                )
                _clear_load_guard_marker(service_id=service_id, port=port)
        finally:
            clear_bridge_busy(f"ready_watcher_exit:{service_id}")
            with _watcher_threads_lock:
                _watcher_threads.pop(service_id, None)

    t = threading.Thread(target=watcher, name=f"ready-{service_id}", daemon=True)
    with _watcher_threads_lock:
        _watcher_threads[service_id] = (t, cancel)
    t.start()


# ── Public API ──────────────────────────────────────────────────


class FleetLoadError(Exception):
    """Raised when a load cannot be safely attempted (not on runtime crash)."""


def load_model(
    model,
    engine="auto",
    gpu=None,
    port=None,
    capabilities=None,
    responsibility_class="auxiliary",
    ctx_size=8192,
    gpu_memory_utilization=0.90,
    max_num_seqs=None,
    kv_cache_dtype=None,
    enforce_eager=False,
    mmproj=None,
    mm_processor_kwargs=None,
    limit_mm_per_prompt=None,
    extra_args="",
    stack=False,
    wait_health=True,
    tool_parser=None,
    reasoning="auto",
    reasoning_budget=None,
    trust_remote_code=False,
    quantization=None,
    prefix_caching=False,
    host_memory_floor_mb=None,
    runtime_build="auto",
):
    """Load a model into the fleet.

    model          Absolute path inside the WSL distro (e.g. /opt/models/Foo).
                   Relative paths are resolved against MODELS_DIR.
    engine         "llamacpp" | "vllm" | "auto" (resolved from file ext).
    gpu            REQUIRED. PCI-bus-ID index (int), "0" (str), "0,1"
                   (comma-string), or [0,1] (list). No auto-pick — the
                   caller picks. None/""/"auto" raise FleetLoadError.
    port           Preferred fleet port, or None for auto-allocate from pool.
    capabilities   List of capability strings to register with the endpoint.
    stack          If False (default) and gpu is specified, we refuse to
                   load when an existing fleet endpoint already occupies
                   that GPU. Pass True to acknowledge stacking.
    wait_health    If True (default), poll /v1/models until ready or timeout.
                   On timeout we still return ok=True with status="loading"
                   so UI callers can continue polling.
    tool_parser    Optional. For vLLM this is the --tool-call-parser value
                   (e.g. "hermes"). For llama.cpp, any truthy value enables
                   --jinja plus --reasoning using the reasoning argument.
                   Default None: no tool flags added.
    reasoning      llama.cpp reasoning mode when tool_parser enables --jinja:
                   "auto" (default), "off", or "on".
    reasoning_budget
                   Optional llama.cpp thinking-token budget. ``-1`` keeps the
                   server default (unlimited), ``0`` ends thinking immediately,
                   and positive values bound thinking before the final answer.
    runtime_build  llama.cpp managed binary: auto, stock, buun, rotor, or
                   prism. Auto preserves cache-type routing; Prism enables
                   Bonsai ternary GGUFs that are not yet supported by stock
                   CUDA builds.

    Returns a dict: {ok, service, port, gpu, engine, status, ...}
    Raises FleetLoadError on pre-flight validation failures. Runtime
    crashes come back as ok=True with status="error" and the error log.

    Pickup 2026-05-02 PM: wrapped in ``_LoadSlot`` to cap concurrent
    load attempts at ``TQ_LOAD_CONCURRENCY`` (default 4). Excess
    requests get an immediate ``FleetLoadError`` instead of fork-
    bombing the kernel.
    """
    raw_responsibility = str(responsibility_class or "").strip().lower()
    if raw_responsibility not in MODEL_RESPONSIBILITIES:
        raise FleetLoadError(
            "responsibility_class must be 'auxiliary' or 'qualified'"
        )
    responsibility_class = normalize_model_responsibility(raw_responsibility)
    mark_bridge_busy(f"fleet_load:{engine}:{port or 'auto'}")
    try:
        with _LoadSlot():
            result = _load_model_inner(
                model=model, engine=engine, gpu=gpu, port=port,
                capabilities=capabilities, ctx_size=ctx_size,
                responsibility_class=responsibility_class,
                gpu_memory_utilization=gpu_memory_utilization,
                max_num_seqs=max_num_seqs, kv_cache_dtype=kv_cache_dtype,
                enforce_eager=enforce_eager, mmproj=mmproj,
                mm_processor_kwargs=mm_processor_kwargs,
                limit_mm_per_prompt=limit_mm_per_prompt,
                extra_args=extra_args, stack=stack, wait_health=wait_health,
                tool_parser=tool_parser, reasoning=reasoning,
                reasoning_budget=reasoning_budget,
                trust_remote_code=trust_remote_code,
                quantization=quantization, prefix_caching=prefix_caching,
                host_memory_floor_mb=host_memory_floor_mb,
                runtime_build=runtime_build,
            )
        if result.get("status") != "loading":
            clear_bridge_busy(f"fleet_load_done:{result.get('port', port)}")
        return result
    except Exception:
        clear_bridge_busy(f"fleet_load_error:{port or 'auto'}")
        raise


def _local_endpoint_capabilities(capabilities=None):
    """Normalize capabilities passed to a local serving endpoint.

    FleetRegistry repeats this invariant at the registration boundary. Keeping
    the load request normalized as well makes saved/replayed load metadata and
    lightweight test registries reflect the same end-to-end tool capability.
    """
    if isinstance(capabilities, str):
        values = [part.strip() for part in capabilities.split(",")]
    else:
        values = list(capabilities or [])
    normalized = []
    seen = set()
    for value in [*values, "chat", "tool_calling"]:
        value = str(value or "").strip()
        if value and value not in seen:
            seen.add(value)
            normalized.append(value)
    return normalized


def _load_model_inner(
    model,
    engine="auto",
    gpu=None,
    port=None,
    capabilities=None,
    responsibility_class="auxiliary",
    ctx_size=8192,
    gpu_memory_utilization=0.90,
    max_num_seqs=None,
    kv_cache_dtype=None,
    enforce_eager=False,
    mmproj=None,
    mm_processor_kwargs=None,
    limit_mm_per_prompt=None,
    extra_args="",
    stack=False,
    wait_health=True,
    tool_parser=None,
    reasoning="auto",
    reasoning_budget=None,
    trust_remote_code=False,
    quantization=None,
    prefix_caching=False,
    host_memory_floor_mb=None,
    runtime_build="auto",
):
    """Internal load implementation — see ``load_model`` for the
    public docstring. Split out so ``load_model`` can wrap the
    concurrency cap (_LoadSlot) without duplicating the body."""
    from agent.agent_router import fleet
    from shared import service_facade as svc

    if not model:
        raise FleetLoadError("missing model")
    if not os.path.isabs(model) and not model.startswith("/"):
        model = os.path.join(MODELS_DIR, model)

    engine = _resolve_engine(engine, model)
    if engine not in ("llamacpp", "vllm"):
        raise FleetLoadError(f"unknown engine: {engine}")
    if engine == "vllm":
        dependency_refusal = _vllm_dependency_version_refusal()
        if dependency_refusal:
            raise FleetLoadError(dependency_refusal)
    if engine == "llamacpp":
        from shared.model_artifacts import primary_model_error
        artifact_error = primary_model_error(model)
        if artifact_error:
            raise FleetLoadError(artifact_error)
    try:
        normalized_runtime_build = _normalize_llamacpp_runtime(runtime_build)
    except ValueError as e:
        raise FleetLoadError(str(e)) from e
    if engine != "llamacpp" and normalized_runtime_build != "auto":
        raise FleetLoadError("runtime_build is only valid for engine='llamacpp'")
    if engine == "llamacpp":
        try:
            _validate_llamacpp_runtime_cache(
                normalized_runtime_build, kv_cache_dtype
            )
        except ValueError as e:
            raise FleetLoadError(str(e)) from e

    # EXPLICIT GPU REQUIRED — no auto-pick. _parse_gpu_spec raises
    # ValueError on None/""/'auto'; we convert to FleetLoadError so the
    # HTTP layer returns a clean 400 instead of a generic 500.
    try:
        gpu_indices = _parse_gpu_spec(gpu)
    except ValueError as e:
        raise FleetLoadError(str(e))

    _wsl_cuda_preflight(gpu_indices)

    # Advisory: vLLM tensor-parallel on multi-GPU consumer hardware.
    # On RTX 30xx/40xx (no NVLink P2P), vLLM's warmup phase materializes a
    # logits all_gather on every worker that routinely OOMs the smaller
    # card's residual headroom — verified empirically in Round 4b/Round 5
    # with Qwen2.5-7B and Holo2-4B on a 3060+3090 combo. The load
    # *sometimes* succeeds on bigger/newer consumer cards, so this is a
    # WARNING, not a hard reject. llama.cpp tensor_split is the known
    # working multi-GPU path on the same hardware and is logged as the
    # recommended alternative.
    if engine == "vllm" and len(gpu_indices) > 1:
        log.warning(
            "fleet load: vLLM tensor-parallel across gpus=%s requested — on "
            "consumer GPUs without NVLink P2P (3060/3070/3090 etc.), the "
            "vLLM warmup all_gather is known to OOM the smaller card. If "
            "the load fails with 'CUDA out of memory' during warmup, use "
            "engine='llamacpp' with the same gpu list to get tensor_split "
            "via llama.cpp instead (verified working on this hardware).",
            gpu_indices,
        )

    # 2026-04-28: when an ``mmproj`` is provided the model is multimodal
    # by construction — every llama.cpp vision pathway needs the projector
    # alongside the main weights. Auto-add "vision" to the registered
    # capabilities so ``ModelRouter.route(required_capabilities=["vision"])``
    # finds the endpoint without the operator having to remember to pass
    # capabilities=["chat","vision"] in every load body. Idempotent — if
    # the caller already listed "vision" we leave the order alone.
    if mmproj:
        if capabilities is None:
            capabilities = ["chat", "vision"]
        else:
            # HTTP callers normally pass a JSON list, while CLI/internal
            # callers may use the same comma-separated string accepted by
            # ``_local_endpoint_capabilities``. Treating a string with
            # ``list()`` split it into characters and corrupted routing.
            if isinstance(capabilities, str):
                caps_list = [
                    value.strip() for value in capabilities.split(",")
                    if value.strip()
                ]
            else:
                caps_list = list(capabilities)
            if "vision" not in caps_list:
                caps_list.append("vision")
            capabilities = caps_list

    # Guard: TurboQuant/PlanarQuant/IsoQuant cache types run custom CUDA
    # kernels that crash on tensor_split multi-GPU (verified empirically:
    # turbo3_tcq hits illegal memory access in ggml_cuda_turbo_prefill_attend
    # on device 1 during warmup). Reject the combination up front with a
    # clean error pointing the caller at a safe cache type, instead of
    # letting llama-server segfault mid-load.
    if engine == "llamacpp" and len(gpu_indices) > 1 and kv_cache_dtype:
        bad = _cache_type_tokens(kv_cache_dtype) & _SINGLE_GPU_ONLY_CACHE_TYPES
        if bad:
            raise FleetLoadError(
                f"cache type(s) {sorted(bad)} do not support multi-GPU "
                f"tensor_split — the fork's custom CUDA kernels crash on "
                f"the second device during warmup. Either load on a single "
                f"GPU (gpu=[{gpu_indices[0]}]) or pick a standard cache "
                f"type (f16, q8_0, q4_0, iq4_nl) for multi-GPU loads."
            )

    # Guard: vLLM on pre-Hopper GPU with a model that declares FP8 KV
    # cache. ModelOpt NVFP4 and compressed-tensors exports can mandate
    # fp8_e4m3 KV in their config.json; vLLM honors that regardless of
    # the --kv-cache-dtype flag, and Triton's
    # triton_reshape_and_cache_flash kernel needs fp8e4nv (Hopper-only,
    # sm_90+). On an Ampere card that path fails ~8 minutes into the
    # load with "type fp8e4nv not supported in this architecture". Fail
    # fast here instead.
    if engine == "vllm":
        try:
            from shared.model_inspector import requires_hopper_fp8_kv
            model_wants_fp8_kv = requires_hopper_fp8_kv(model)
        except (ImportError, AttributeError, OSError, ValueError,
                TypeError) as e:
            log.debug("hopper-fp8 check skipped: %s", e)
            model_wants_fp8_kv = False
        if model_wants_fp8_kv and _any_gpu_below_hopper(gpu_indices):
            raise FleetLoadError(
                f"model '{os.path.basename(model)}' declares an FP8 KV "
                f"cache scheme (quantization_config.kv_cache_scheme = "
                f"num_bits:8, type:float), which vLLM applies via "
                f"Triton's fp8e4nv kernel. That kernel is Hopper-only "
                f"(sm_90+); GPU(s) {gpu_indices} are pre-Hopper. The "
                f"load would fail ~8 minutes in with 'type fp8e4nv not "
                f"supported in this architecture'. Use this model on "
                f"an H100/H200-class GPU, or pick a different model."
            )

        # Live testing 2026-04-29: ``turboquant_k8v4`` stores the KEY
        # cache in FP8 (`tl.float8e4b15`/`tl.float8e4nv`) with a
        # 4-bit value cache. The Triton compile fails the same way as
        # the FP8 KV path above on pre-Hopper hardware, only the
        # symptom comes ~8 minutes into the cold-load when the engine
        # tries to JIT the cache-update kernel. Reject up-front so
        # operators don't burn a 200-300s warmup on a guaranteed
        # crash. ``turboquant_k3v4_nc``, ``turboquant_3bit_nc``, and
        # ``turboquant_4bit_nc`` are all pure integer paths — no FP8
        # cast — and run cleanly on Ampere.
        kvd_lower = (kv_cache_dtype or "").strip().lower()
        if kvd_lower == "turboquant_k8v4" and _any_gpu_below_hopper(gpu_indices):
            raise FleetLoadError(
                f"kv_cache_dtype='turboquant_k8v4' stores K in FP8 "
                f"(float8e4b15/float8e4nv) which Triton's cache-update "
                f"kernel can only compile on Hopper+ (sm_90+); GPU(s) "
                f"{gpu_indices} are pre-Hopper. The load would fail ~8 "
                f"minutes into warmup with "
                f"'CompilationError ... .to(tl.float8e4b15)'. Pick "
                f"'turboquant_k3v4_nc' (K=3bit V=4bit) for the closest "
                f"asymmetric variant that runs on Ampere, or "
                f"'turboquant_3bit_nc' / 'turboquant_4bit_nc' for the "
                f"symmetric ones."
            )

        if kvd_lower.startswith("turboquant"):
            try:
                from vllm_services.services import _vllm_tq_hybrid_model_error
                hybrid_error = _vllm_tq_hybrid_model_error(model, kvd_lower)
            except (ImportError, AttributeError, OSError, RuntimeError,
                    ValueError, TypeError) as e:
                log.debug("vLLM TurboQuant hybrid/Mamba check skipped: %s", e)
                hybrid_error = None
            if hybrid_error:
                raise FleetLoadError(hybrid_error)

    # Guard: K/V mismatch with a fork-custom type in either slot.
    # The buun TurboQuant attention kernel requires K == V when either is
    # a turbo type — verified empirically: K:turbo3_tcq/V:f16 segfaults
    # during warmup (rc=-11), K:turbo3_tcq/V:q8_0 segfaults, and
    # K:turbo2_tcq/V:turbo3_tcq (two different turbos) also segfaults. The
    # rotor kernels share the same constraint. Reject cleanly up front so
    # the user gets a usable error instead of a mid-warmup SIGSEGV.
    if engine == "llamacpp" and kv_cache_dtype:
        k_type, v_type = _parse_cache_kv_pair(kv_cache_dtype)
        k_is_custom = (k_type or "") in _SINGLE_GPU_ONLY_CACHE_TYPES
        v_is_custom = (v_type or "") in _SINGLE_GPU_ONLY_CACHE_TYPES
        if (k_is_custom or v_is_custom) and k_type != v_type:
            raise FleetLoadError(
                f"cache type mismatch: K={k_type!r} V={v_type!r}. "
                f"TurboQuant/PlanarQuant/IsoQuant kernels crash during "
                f"warmup when K and V use different types (or when only "
                f"one side uses a fork-custom type). Use the same cache "
                f"type for both K and V, or use only standard types "
                f"(f16/q8_0/q4_0/iq4_nl) which combine freely."
            )

    # Both engines now support multi-GPU:
    # - vllm uses --tensor-parallel-size N (already in _build_vllm_cmd)
    # - llamacpp uses --tensor-split <ratios> (added 2026-04-13)
    # Stacking check: unless explicitly allowed, refuse to load on a GPU
    # that already holds another fleet endpoint. We key this on the
    # FleetRegistry, which is the source of truth for what we've started.
    if not stack:
        # Check ALL gpus an endpoint occupies (gpu_ids), not just the
        # primary gpu_id — multi-GPU loads have to fail-fast on either GPU.
        def _ep_gpus(ep):
            return getattr(ep, "gpu_ids", None) or [ep.gpu_id]

        # Retry stacking check up to 3 times with 2s intervals to handle
        # the race where a concurrent unload is still in-flight (endpoint
        # unregistered but port/VRAM cleanup not yet done).
        for _stack_attempt in range(3):
            existing = [
                ep for ep in fleet.list_active()
                if str(getattr(ep, "engine", "")).strip().lower() != "remote"
                and any(g in gpu_indices for g in _ep_gpus(ep))
            ]
            if not existing:
                break
            if _stack_attempt < 2:
                log.debug("stacking check: GPU %s occupied by %s, waiting "
                          "for in-flight unload (%d/3)",
                          gpu_indices, [ep.port for ep in existing],
                          _stack_attempt + 1)
                time.sleep(2)
        if existing:
            ports = [ep.port for ep in existing]
            raise FleetLoadError(
                f"GPU(s) {gpu_indices} already host {ports}; pass stack=True "
                f"to load alongside them"
            )

    # Phase 6.6: Memory fit check. `_model_size_mb` now raises
    # FleetLoadError on parse failure, so required_mb > 0 is guaranteed.
    # The previous `if required_mb and ...` guards were only papering
    # over the silent-fallback case.
    required_mb = _model_size_mb(model)
    projector_mb = _model_size_mb(mmproj) if mmproj else 0
    load_fingerprint = _load_fingerprint(
        model, engine, gpu_indices, ctx_size, max_num_seqs, kv_cache_dtype,
        normalized_runtime_build,
    )
    _maybe_clear_trip_guard_for_recovery_load(load_fingerprint)
    trip_refusal = _load_trip_guard_refusal(load_fingerprint)
    if trip_refusal:
        if _load_trip_guard_blocks():
            raise FleetLoadError(trip_refusal)
        log.warning("%s", trip_refusal)
    load_safety_estimate = _load_safety_estimate(
        model, engine, gpu_indices, required_mb,
        ctx_size, max_num_seqs, kv_cache_dtype,
        mmproj_size_mb=projector_mb,
        gpu_memory_utilization=gpu_memory_utilization,
    )
    safety_refusal = _load_safety_refusal(load_safety_estimate, gpu_indices)
    if safety_refusal:
        if _load_safety_blocks():
            raise FleetLoadError(safety_refusal)
        log.warning(
            "%s Strict blocking was explicitly disabled with "
            "TQ_LOAD_SAFETY_BLOCK=0.", safety_refusal,
        )
    if len(gpu_indices) > 1:
        # Multi-GPU: the layer split adapts to per-GPU free VRAM at load
        # time, so we check that total free across all GPUs is sufficient,
        # plus require that no single GPU is so empty (<512 MB) that it
        # can't hold even its share of activations + KV cache.
        total_free = sum(_gpu_free_mb(g) for g in gpu_indices)
        # FL-02: subtract VRAM already promised to in-flight loads so two
        # concurrent loads can't both pass a stale free read and then OOM.
        total_pending = sum(_pending_mb_for_gpu(g) for g in gpu_indices)
        total_available = total_free - total_pending
        if required_mb > total_available * 0.92:
            raise FleetLoadError(
                f"model needs ~{required_mb}MB but only {total_available}MB "
                f"available ({total_free}MB free − {total_pending}MB pending) "
                f"across GPUs {gpu_indices} (need ≤92% headroom)"
            )
        for gid in gpu_indices:
            if (_gpu_free_mb(gid) - _pending_mb_for_gpu(gid)) < 512:
                raise FleetLoadError(
                    f"GPU {gid} has <512MB available (after pending) — "
                    f"too tight even for split"
                )
    else:
        for gid in gpu_indices:
            free_mb = _gpu_free_mb(gid)
            # FL-02: account for VRAM promised to other in-flight loads.
            pending_mb = _pending_mb_for_gpu(gid)
            available_mb = free_mb - pending_mb
            if required_mb > available_mb * 0.95:
                raise FleetLoadError(
                    f"model needs ~{required_mb}MB but GPU {gid} has "
                    f"{available_mb}MB available ({free_mb}MB free − "
                    f"{pending_mb}MB pending)"
                )
            if engine == "vllm":
                try:
                    gmu = float(gpu_memory_utilization)
                except (TypeError, ValueError) as e:
                    raise FleetLoadError(
                        "gpu_memory_utilization must be numeric, got "
                        f"{gpu_memory_utilization!r}"
                    ) from e
                if not (0.0 < gmu <= 0.95):
                    raise FleetLoadError(
                        "gpu_memory_utilization out of range "
                        f"(need 0 < x <= 0.95), got {gmu}"
                    )
                total_mb = _gpu_total_mb(gid)
                budget_mb = int(total_mb * gmu) if total_mb else 0
                # vLLM needs more than raw weight bytes before it can
                # reserve any KV blocks: module/runtime overhead, graph/
                # scheduler state, and allocator fragmentation all land
                # inside the gpu_memory_utilization budget. If this floor
                # already exceeds the budget, vLLM dies late with
                # "No available memory for the cache blocks".
                runtime_floor_mb = int(required_mb * 1.05) + 1024
                if budget_mb and runtime_floor_mb > budget_mb:
                    raise FleetLoadError(
                        f"vLLM needs ~{runtime_floor_mb}MB before KV cache "
                        f"blocks (model weights plus runtime overhead), but "
                        f"gpu_memory_utilization={gmu:g} on GPU {gid} budgets "
                        f"only ~{budget_mb}MB. Increase gpu_memory_utilization "
                        f"or reduce model/context/sequences before loading."
                    )

    # Host RAM preflight. The GPU checks above only protect VRAM; loads can
    # still drown the host because the GGUF mmap pages into the page cache
    # during load and high ctx_size × max_num_seqs combos balloon transient
    # request buffers. When the host hits its pagefile/swap ceiling, Windows
    # resets the WSL VM and the bridge dies underneath us (codex/bridge_
    # orchestrator_testing_report_20260504_145948.md issue #8). Default ON;
    # opt out with TQ_HOST_MEM_PREFLIGHT=0 or host_memory_floor_mb=0.
    if os.environ.get("TQ_HOST_MEM_PREFLIGHT", "1").strip() != "0":
        host_refusal = _host_memory_preflight(
            required_mb + projector_mb, ctx_size, max_num_seqs, engine,
            floor_mb=host_memory_floor_mb,
        )
        if host_refusal:
            raise FleetLoadError(host_refusal)

    # Allocate port + register into fleet atomically under _port_lock to
    # close the TOCTOU window where two concurrent loads both see the same
    # port as free. If the spawn later fails, we unregister.
    #
    # (bug: concurrent non-stacked loads on the same GPU both passed the
    # stacking check and both registered — audit 2026-04-19. The check
    # at ~:1164 runs BEFORE _port_lock; two callers racing in
    # load_model could each see "GPU empty" and each reach this block.
    # Re-check under the lock so only one of them wins the register.)
    try:
        with _port_lock:
            if not stack:
                def _ep_gpus(ep):
                    return getattr(ep, "gpu_ids", None) or [ep.gpu_id]
                conflicting = [
                    ep for ep in fleet.list_active()
                    if str(getattr(ep, "engine", "")).strip().lower() != "remote"
                    and any(g in gpu_indices for g in _ep_gpus(ep))
                ]
                if conflicting:
                    ports = [ep.port for ep in conflicting]
                    raise FleetLoadError(
                        f"GPU(s) {gpu_indices} already host {ports}; "
                        f"pass stack=True to load alongside them "
                        f"(race: concurrent load won)"
                    )
            port = _allocate_port_unlocked(port)
            # Phase A: tool-calling capability flags on endpoint.
            # - llama.cpp: any truthy `tool_parser` triggers --jinja (see
            #   _build_llamacpp_cmd); we store uses_jinja=True accordingly.
            # - vLLM: tool_parser is the --tool-call-parser value; stored verbatim.
            # vLLM receives this value as a native parser flag. llama.cpp
            # receives --jinja, but the family-specific parser hint must still
            # survive in fleet metadata for agent formatting and diagnostics.
            ep_tool_parser = tool_parser or ""
            ep_uses_jinja = bool(tool_parser) and engine == "llamacpp"
            ep_capabilities = _local_endpoint_capabilities(capabilities)
            # Record the resolved binary so clients can see which fork
            # served the load (llama.cpp normally routes stock/buun/rotor by
            # KV cache, while an explicit Prism override serves Bonsai).
            # For vLLM this is always the single binary.
            if engine == "llamacpp":
                ep_engine_binary = _resolve_llamacpp_bin(
                    kv_cache_dtype, normalized_runtime_build
                )
            else:
                ep_engine_binary = _VLLM_BIN
            # Codex audit #5 (2026-05-01): preserve the normalized load
            # body on the endpoint so /api/fleet/list can hand it back
            # to UI's preset-save flow lossless. Skip runtime-only fields
            # (stack, wait_health) and never store confirm_trust_remote
            # _code — operators must re-confirm on each preset replay.
            ep_load_config = {
                "model": model,
                "engine": engine,
                "gpu": gpu_indices if len(gpu_indices) > 1 else gpu_indices[0],
                "port": port,
                "ctx_size": ctx_size,
                "capabilities": list(ep_capabilities),
                "responsibility_class": responsibility_class,
                "gpu_memory_utilization": gpu_memory_utilization,
                "max_num_seqs": max_num_seqs,
                "kv_cache_dtype": kv_cache_dtype,
                "runtime_build": normalized_runtime_build,
                "enforce_eager": enforce_eager,
                "mmproj": mmproj,
                "mm_processor_kwargs": mm_processor_kwargs,
                "limit_mm_per_prompt": limit_mm_per_prompt,
                "extra_args": extra_args,
                "tool_parser": tool_parser,
                "reasoning": reasoning,
                "reasoning_budget": reasoning_budget,
                "trust_remote_code": trust_remote_code,
                "quantization": quantization,
                "prefix_caching": prefix_caching,
            }
            ep_load_config = {k: v for k, v in ep_load_config.items()
                              if v not in (None, "", [])}
            # FL-02 admission and operator telemetry must account for the
            # complete worst-case residency, not weights alone. A large GGUF
            # can add several GiB of KV only after concurrent requests begin
            # filling their slots, so weight-only accounting is unsafe.
            ep_load_config["expected_vram_mb"] = int(
                load_safety_estimate.get("gpu_expected_mb") or required_mb
            )
            ep_load_config["estimated_model_mb"] = int(
                load_safety_estimate.get("model_size_mb") or required_mb
            )
            ep_load_config["estimated_projector_mb"] = int(
                load_safety_estimate.get("projector_size_mb") or 0
            )
            ep_load_config["estimated_kv_cache_mb"] = int(
                load_safety_estimate.get("kv_cache_mb") or 0
            )
            ep_load_config["estimated_host_pressure_mb"] = int(
                load_safety_estimate.get("host_expected_mb") or 0
            )
            ep_load_config["model_architecture"] = str(
                load_safety_estimate.get("model_architecture") or ""
            )
            ep_load_config["model_type"] = str(
                load_safety_estimate.get("model_type") or ""
            )
            ep_load_config["vllm_reserved_mb"] = int(
                load_safety_estimate.get("vllm_reserved_mb") or 0
            )
            ep_load_config["safety_preflight"] = "passed"
            fleet.register(
                port=port,
                engine=engine,
                model_name=os.path.basename(model),
                status="loading",
                gpu_ids=gpu_indices,
                context_length=ctx_size,
                capabilities=ep_capabilities,
                tool_parser=ep_tool_parser,
                uses_jinja=ep_uses_jinja,
                engine_binary=ep_engine_binary,
                kv_cache_dtype=(str(kv_cache_dtype) if kv_cache_dtype else ""),
                load_config=ep_load_config,
            )
    except ValueError as e:
        # User-recoverable port errors (range, conflict, orphan) should
        # surface as a clean 400 FleetLoadError, not a 500 internal.
        raise FleetLoadError(str(e))
    service_id = f"fleet-{port}"

    # Native structured-tool flags are caller-controlled, not auto-detected.
    # Without a parser/Jinja flag the endpoint remains tool-routable through
    # the TQ agent loop's grammar/XML fallback.
    log.info("fleet load tool_parser=%s", tool_parser or "(none)")

    # (bug: phantom fleet endpoint if command build fails between register
    # and spawn — audit 2026-04-19. _build_cuda_env can raise on GPU-UUID
    # lookup failure, and _build_vllm_cmd now raises ValueError on bad
    # max_num_seqs / kv_cache_dtype. Previously those exceptions bubbled out
    # of load_model leaving a ``"loading"`` endpoint registered forever,
    # breaking stacking checks and inventory. Unregister on ANY pre-spawn
    # exception, then re-raise as FleetLoadError so callers see a clean 400.)
    try:
        ensure_app_cache_dirs()
        if engine == "llamacpp":
            cmd = _build_llamacpp_cmd(
                model, port, gpu_indices, ctx_size,
                mmproj=mmproj, extra_args=extra_args,
                tool_parser=tool_parser,
                kv_cache_dtype=kv_cache_dtype,
                max_num_seqs=max_num_seqs,
                reasoning=reasoning,
                reasoning_budget=reasoning_budget,
                runtime_build=normalized_runtime_build,
            )
        else:
            # TurboQuant KV cache kernels allocate workspace tensors and do
            # other stream-capture-invalidating operations inside the
            # model's forward pass. vLLM's V1 piecewise CUDA-graph path
            # (enabled when enforce_eager=False) wraps that forward in
            # torch.cuda.graph(), which fails capture_end() with
            # `cudaErrorStreamCaptureInvalidated`. Forcing eager mode
            # bypasses CUDA graph capture entirely and lets the TurboQuant
            # kernels run the way they were written. Observed rc=1 crash
            # at gpu_model_runner.py:5475 _dummy_run in a clean-slate
            # vLLM 0.19.1 + Qwen2.5-7B + turboquant35 load on sm_86.
            tq_eager = (
                kv_cache_dtype
                and str(kv_cache_dtype).lower().startswith("turboquant")
            )
            effective_enforce_eager = True if tq_eager else enforce_eager
            if tq_eager and not enforce_eager:
                log.info(
                    "fleet load forcing enforce_eager=True for kv_cache_dtype=%s "
                    "(TurboQuant kernels invalidate CUDA graph stream capture)",
                    kv_cache_dtype,
                )
            # Upstream vLLM 0.19.x has a race in the multimodal
            # preprocessor cache (vllm/multimodal/cache.py:644 —
            # `AssertionError: Expected a cached item for mm_hash=...`).
            # Every `/v1/chat/completions` with image_url content returns
            # HTTP 500 on a default load. The zero-GB flag disables the
            # broken cache; the preprocessor re-runs per image (a few ms
            # on small PNGs), negligible next to the vision forward pass.
            #
            # Gated by env var so operators can flip it off once upstream
            # ships a fix: TQ_FLEET_VLLM_VISION_MM_CACHE_WORKAROUND=0.
            # Auto-trigger only when the load's capabilities mark the
            # model as vision- or ui_localization-capable, and never when
            # the operator's extra_args already specifies the flag.
            effective_extra_args = extra_args
            _vision_caps = {"vision", "ui_localization"}
            _caps_list = [str(c).lower() for c in (capabilities or [])]
            _has_vision_cap = any(c in _vision_caps for c in _caps_list)
            _workaround_on = os.environ.get(
                "TQ_FLEET_VLLM_VISION_MM_CACHE_WORKAROUND", "1") == "1"
            _operator_override = (
                "--mm-processor-cache-gb" in (extra_args or ""))
            if _workaround_on and _has_vision_cap and not _operator_override:
                log.info(
                    "fleet load injecting --mm-processor-cache-gb 0 "
                    "(capabilities=%s has vision/ui_localization; vLLM "
                    "0.19.x MM-cache race workaround — flip "
                    "TQ_FLEET_VLLM_VISION_MM_CACHE_WORKAROUND=0 when "
                    "upstream is fixed)", _caps_list)
                effective_extra_args = (
                    (extra_args + " ") if extra_args else "") + \
                    "--mm-processor-cache-gb 0"
            cmd = _build_vllm_cmd(
                model, port, gpu_indices, ctx_size,
                gpu_memory_utilization=gpu_memory_utilization,
                max_num_seqs=max_num_seqs,
                kv_cache_dtype=kv_cache_dtype,
                enforce_eager=effective_enforce_eager,
                mm_processor_kwargs=mm_processor_kwargs,
                limit_mm_per_prompt=limit_mm_per_prompt,
                extra_args=effective_extra_args,
                tool_parser=tool_parser,
                trust_remote_code=trust_remote_code,
                quantization=quantization,
                prefix_caching=prefix_caching,
            )
    except Exception as e:  # noqa: BLE001 — build-cmd outer wraps recipe
        # lookup + path validation + GPU mapping + engine-specific cmd
        # builders. Any escape rebuilds a clean FleetLoadError, so the
        # caller always sees a structured failure.
        log.error("fleet load build-cmd failed for port=%d engine=%s: %s",
                  port, engine, e)
        try:
            # Pickup 2026-05-01: stamp reason so UI toasts the build error.
            fleet.unregister(
                port,
                reason="build_failed",
                error=f"command build failed: {e}",
            )
        except (AttributeError, KeyError, RuntimeError) as unreg_err:
            log.error("fleet load unregister after build failure also failed "
                      "port=%d: %s", port, unreg_err)
        raise FleetLoadError(f"command build failed: {e}") from e

    log.info("fleet load service=%s engine=%s gpu=%s model=%s port=%d",
             service_id, engine, gpu_indices, os.path.basename(model), port)
    # Full spawn command — logged verbatim so the user can see exactly
    # what subprocess is about to be launched, including every flag and
    # the UUID-translated CUDA_VISIBLE_DEVICES value. No hidden transforms.
    log.info("fleet load service=%s SPAWN: %s", service_id, cmd)

    _load_guard_write_marker({
        "state": "loading",
        "started_at": time.time(),
        "service_id": service_id,
        "port": port,
        "fingerprint": load_fingerprint,
        "estimate": load_safety_estimate,
    })
    start_result = svc.start_service(service_id, cmd, engine=engine,
                                      external_health=True)
    if start_result.get("error"):
        log.error("fleet load service=%s SPAWN FAILED: %s",
                  service_id, start_result.get("error"))
        # Pickup 2026-05-01: surface the spawn error through the
        # FleetUnloadedEvent so a UI-driven load that gets rejected at
        # the ServiceManager layer (bad cmd, registry conflict, port
        # collision) still produces a visible toast — without this the
        # UI used to receive a silent "Unloaded :port" right after the
        # user clicked Load.
        fleet.unregister(
            port,
            reason="spawn_failed",
            error=str(start_result["error"]),
        )
        _clear_load_guard_marker(service_id=service_id, port=port)
        return {
            "ok": False,
            "error": start_result["error"],
            "log": start_result.get("log", []),
            "cmd": cmd,  # echo back so the caller can see what we tried
        }

    if wait_health:
        ready = _poll_health(
            port,
            service_id=service_id,
            gpu_indices=gpu_indices,
        )
        if ready is True:
            fleet.update_status(port, "ready")
            _clear_load_guard_marker(service_id=service_id, port=port)
            log.info("fleet load service=%s port=%d READY", service_id, port)
            status = "ready"
            # Rotor calibration check: planar/iso cache types load and serve
            # HTTP 200 even when their per-model rotation matrices are
            # missing, but every inference returns `????????`. Probe once
            # after ready and reject the load cleanly if the output matches
            # the known garbage signature. This converts a silent correctness
            # bug into an up-front FleetLoadError with actionable guidance.
            if engine == "llamacpp" and kv_cache_dtype and (
                _cache_type_tokens(kv_cache_dtype) & _ROTORQUANT_CACHE_TYPES
            ):
                ok, sample = _probe_rotor_coherence(port)
                if not ok:
                    log.error(
                        "fleet load service=%s port=%d ROTOR CALIBRATION MISSING — "
                        "kv_cache_dtype=%s produced garbage output: %r. "
                        "Rotor types require per-model rotation matrices that a "
                        "vanilla GGUF does not carry. Unloading.",
                        service_id, port, kv_cache_dtype, sample,
                    )
                    try:
                        svc.stop_service(service_id)
                    except (AttributeError, KeyError, RuntimeError, OSError):
                        pass
                    # Hard port kill + background port cleanup. The error
                    # message returns immediately so the user isn't stuck
                    # waiting 60s for TIME_WAIT to clear. The background
                    # daemon polls until the port is bindable — if the
                    # user retries before it's done, Fix 9's port preflight
                    # will give them a clear "port still bound" message.
                    def _bg_port_cleanup(p):
                        # Audit H4-fresh (2026-04-20): was a bare
                        # bare port kill that would SIGKILL any PID
                        # on the port, including unrelated user
                        # processes that happened to grab it between
                        # the failed load and the cleanup. Switched to
                        # ``targeted_port_kill`` so only project
                        # binaries (matching ``_PROJECT_BIN_PATTERNS``)
                        # can be killed. ``_wait_port_free`` still
                        # follows unconditionally — it carries the
                        # load-bearing TIME_WAIT guarantee that the
                        # bare kill used to imply.
                        try:
                            _targeted_port_kill(p)
                        except (OSError, subprocess.SubprocessError,
                                AttributeError, RuntimeError) as e:
                            log.debug(
                                "rotor-cleanup targeted_port_kill failed "
                                "port=%d: %s", p, e,
                            )
                        _wait_port_free(p)
                    threading.Thread(
                        target=_bg_port_cleanup, args=(port,),
                        daemon=True, name=f"rotor-port-cleanup-{port}",
                    ).start()
                    try:
                        fleet.update_status(port, "error")
                    except (AttributeError, KeyError, RuntimeError):
                        pass
                    rotor_msg = (
                        f"cache type {kv_cache_dtype!r} loaded but produced "
                        f"garbage output ({sample!r}) — the rotor fork requires "
                        f"per-model rotation calibration that this GGUF lacks. "
                        f"Use a TurboQuant type (turbo2_tcq/turbo3_tcq/...) or "
                        f"a standard type (q8_0/q4_0/f16) instead."
                    )
                    # Pickup 2026-05-01: route rotor-cal failures through
                    # the same toast pipeline as runtime crashes.
                    fleet.unregister(
                        port,
                        reason="rotor_miscalibrated",
                        error=rotor_msg,
                        last_log_line=str(sample)[:300],
                    )
                    _clear_load_guard_marker(service_id=service_id, port=port)
                    raise FleetLoadError(rotor_msg)
        elif ready == "gpu_missing":
            missing_gpus, seen_gpus = _target_gpus_missing(gpu_indices)
            last_log = ""
            try:
                last_log = svc.get_last_log_line(service_id, allow_fallback=True) or ""
            except (AttributeError, KeyError, OSError, TypeError) as _diag_e:
                log.debug("fleet load gpu-missing last_log peek failed svc=%s: %s",
                          service_id, _diag_e)
            gpu_detail = (
                f": missing={missing_gpus}, seen={seen_gpus}"
                if missing_gpus else ""
            )
            err_msg = (
                "target GPU disappeared during model startup"
                f"{gpu_detail}. This usually indicates a Windows/WSL CUDA "
                "or driver reset; load was aborted and cleaned up."
            )
            log.error("fleet load service=%s port=%d GPU disappeared during startup — cleaning up: %s",
                      service_id, port, err_msg)
            try:
                stop_result = svc.stop_service(service_id)
                log.info("fleet load GPU-MISSING CLEANUP svc=%s stop_result=%s",
                         service_id, stop_result)
            except (AttributeError, KeyError, RuntimeError, OSError) as _stop_err:
                log.warning("fleet load GPU-MISSING CLEANUP failed svc=%s: %s",
                            service_id, _stop_err)
            try:
                fleet.update_status(port, "error")
            except (AttributeError, KeyError, RuntimeError):
                pass
            fleet.unregister(
                port,
                reason="target_gpu_disappeared",
                last_log_line=last_log,
                error=err_msg,
            )
            _clear_load_guard_marker(service_id=service_id, port=port)
            raise FleetLoadError(err_msg)
        elif ready == "dead":
            # Engine process died during startup (bad model path, OOM, bad
            # args). Clean up the phantom fleet entry IMMEDIATELY so the
            # GPU is freed and a subsequent load on the same card isn't
            # blocked by a stale "loading" entry for 15 minutes.
            #
            # Audit 2026-04-28: previously this branch only called
            # ``fleet.unregister(port)`` which just dropped the routing
            # entry. The dead vLLM wrapper's orphan EngineCore + worker
            # subprocesses kept their /dev/shm segments and CUDA contexts
            # alive — the phantom Process 879 with 17_179_869_184 GiB
            # symptom. Each failed load piled more orphans onto vmmem
            # until WSL2 OOMed the host. We now call ``svc.stop_service(service_id)``
            # FIRST so the (post-2026-04-28) stop() always-cleanup path
            # runs: killpg on the captured pgid (catches orphan children),
            # port-targeted kill (catches any process bound to the engine
            # port), and a VRAM drain wait that doesn't return until the
            # CUDA driver actually releases the GPU memory.
            log.error("fleet load service=%s port=%d DIED during startup — cleaning up + unregistering phantom entry",
                      service_id, port)
            # Pickup 2026-05-01: capture last_log_line BEFORE stop_service
            # so the UI toast (driven by the FleetUnloadedEvent below) can
            # show the engine's last progress line. The async-watcher path
            # in `_spawn_ready_watcher` does the same; this synchronous
            # path was missing it.
            # Pickup 2026-05-02 (#16): allow_fallback=True so the toast
            # always carries SOMETHING for fast-fail loads where the
            # engine dies before any log line is emitted. Falls back to
            # _last_error → _crash_tail → placeholder.
            last_log = ""
            try:
                last_log = svc.get_last_log_line(service_id, allow_fallback=True) or ""
            except (AttributeError, KeyError, OSError, TypeError) as _diag_e:
                log.debug("fleet load last_log peek failed svc=%s: %s",
                          service_id, _diag_e)
            try:
                stop_result = svc.stop_service(service_id)
                log.info("fleet load DEAD CLEANUP svc=%s stop_result=%s",
                         service_id, stop_result)
            except (AttributeError, KeyError, RuntimeError, OSError) as _stop_err:
                log.warning("fleet load DEAD CLEANUP failed svc=%s: %s — "
                            "continuing to unregister", service_id, _stop_err)
            # Extract the crash-tail snippet that service_base stashed
            # on the entry. Inline the most diagnostic few lines into
            # the error message so callers (curl / UI / agent) see the
            # real cause without having to grep bridge.log. Pick lines
            # that look like Python exception messages rather than
            # traceback scaffolding, falling back to plain tail.
            tail_lines = []
            try:
                tail_lines = svc.get_crash_tail(service_id, max_lines=30)
            except (AttributeError, KeyError, OSError):
                tail_lines = []
            highlight_lines = []
            for line in tail_lines:
                lstripped = line.strip()
                if not lstripped:
                    continue
                # Interesting lines: Python exception types, CUDA errors,
                # RuntimeError / SyntaxError / ValueError / OSError lines.
                if any(marker in line for marker in (
                    "Error:", "RuntimeError", "ValueError", "SyntaxError",
                    "OSError", "AssertionError", "CUDA error",
                    "cudaError", "fp8e4nv", "out of memory",
                    "TypeError",
                )):
                    highlight_lines.append(lstripped[:250])
            try:
                fleet.update_status(port, "error")
            except (AttributeError, KeyError, RuntimeError):
                pass
            log_prefix = "llama" if engine == "llamacpp" else "vllm"
            base_msg = (
                f"engine process for {service_id} died during startup "
                f"(likely bad model path, OOM, or bad args — check "
                f"/api/{log_prefix}/log/{service_id})"
            )
            if highlight_lines:
                # Cap to the 3 most salient lines so the error body stays
                # compact but actionable.
                detail = " | ".join(highlight_lines[-3:])
                base_msg = f"{base_msg} — root cause: {detail}"
            # Pickup 2026-05-01: pass the rich diagnostic into the F3
            # FleetUnloadedEvent so the UI's failure toast shows the same
            # root-cause line that curl callers see in the HTTP 400 body.
            # Without this the SSE event carried only {service, port} and
            # the UI fell back to "Unloaded :8082" — silent failure, the
            # original recurring complaint.
            fleet.unregister(
                port,
                reason="died_during_startup",
                last_log_line=last_log,
                error=base_msg,
                crash_tail=highlight_lines or tail_lines[-10:],
            )
            _clear_load_guard_marker(service_id=service_id, port=port)
            raise FleetLoadError(base_msg)
        else:
            log.warning("fleet load service=%s port=%d TIMEOUT on health "
                        "after sync wait — starting background watcher",
                        service_id, port)
            _spawn_ready_watcher(port, service_id)
            status = "loading"
    else:
        # When wait_health is False, still start a background watcher so
        # the status flag eventually flips to "ready" instead of being
        # stuck at "loading" until manual intervention.
        _spawn_ready_watcher(port, service_id)
        status = "loading"

    # Read back the capabilities the registry actually stored (it normalizes
    # None/empty to ["chat"]), so the response matches what routing will see.
    registered = fleet.get(port)
    resolved_caps = list(registered.capabilities) if registered else (
        list(capabilities) if capabilities else ["chat"])
    return {
        "ok": True,
        "service": service_id,
        "port": port,
        "engine": engine,
        "gpu": gpu_indices,
        "status": status,
        "model": model,
        "capabilities": resolved_caps,
        "load_safety": {
            "status": "passed",
            "model_size_mb": int(
                load_safety_estimate.get("model_size_mb") or 0
            ),
            "projector_size_mb": int(
                load_safety_estimate.get("projector_size_mb") or 0
            ),
            "kv_cache_mb": int(
                load_safety_estimate.get("kv_cache_mb") or 0
            ),
            "gpu_expected_mb": int(
                load_safety_estimate.get("gpu_expected_mb") or 0
            ),
            "host_expected_mb": int(
                load_safety_estimate.get("host_expected_mb") or 0
            ),
            "estimate_source": str(
                load_safety_estimate.get("kv_cache_estimate_source") or ""
            ),
        },
    }


# ── Page cache clear ─────────────────────────────────────────
#
# Linux holds disk-read pages in buff/cache for fast warm-restart, which
# is the right default for a single-model server. But the TQ_Server
# operates a SWAPPABLE fleet — the user often wants to swap a 14GB
# model file out of RAM after unloading it. Default Linux behavior keeps
# the page cache around (vmmem high water mark), reclaimable only on
# memory pressure or an explicit app/host restart.
#
# This function exposes an explicit drop-caches knob. Default is OFF
# (don't drop on unload — preserve warm cache). UI / agent tool / curl
# callers fire it explicitly when they want a clean slate.
#
# Levels (matches /proc/sys/vm/drop_caches semantics):
#   1 — pagecache only (frees model files, minimal collateral)
#   2 — dentries + inodes (rarely useful on its own)
#   3 — both (most aggressive — what UI checkbox + agent tool default to)


def _read_meminfo_kb():
    """Return dict with MemTotal, MemFree, MemAvailable, Cached, Buffers,
    SwapTotal, SwapFree in KB. Empty dict on parse failure."""
    out = {}
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                k, _, rest = line.partition(":")
                rest = rest.strip()
                if rest.endswith("kB"):
                    try:
                        out[k] = int(rest[:-2].strip())
                    except ValueError:
                        pass
    except OSError:
        pass
    return out


def _host_memory_budget_mb():
    """Return (available_mb, swap_free_mb, total_mb) from /proc/meminfo.

    Zero values mean "could not read"; callers must NOT treat zero as
    "out of memory" — the safe default when /proc/meminfo is unavailable
    (Windows-side bridge, container without /proc) is to skip the check.
    """
    info = _read_meminfo_kb()
    if not info:
        return (0, 0, 0)
    return (
        info.get("MemAvailable", 0) // 1024,
        info.get("SwapFree", 0) // 1024,
        info.get("MemTotal", 0) // 1024,
    )


def _estimate_host_load_overhead_mb(model_size_mb, ctx_size, max_num_seqs, engine):
    """Estimate the host-RAM working set a model load will pull in.

    Weights live in GPU VRAM after a successful load, but during load the
    GGUF mmap pages into host RAM (and llama.cpp keeps the file mmapped for
    the lifetime of the server, so subsequent reads hit page cache rather
    than disk). High ctx_size × max_num_seqs combos also balloon transient
    request buffers (tokenizer scratch, JSON/SSE fan-out, slot context).

    The formula is intentionally pessimistic — we want to fail fast at
    preflight rather than let Windows pagefile pressure kill the WSL VM
    mid-load (see ``codex/bridge_orchestrator_testing_report_20260504_
    145948.md`` issue #8 for the failure chain we are guarding against).
    """
    weight_mb = max(int(model_size_mb or 0), 1)
    try:
        ctx = max(int(ctx_size or 0), 0)
    except (TypeError, ValueError):
        ctx = 0
    try:
        seqs = max(int(max_num_seqs or 1), 1)
    except (TypeError, ValueError):
        seqs = 1
    transient_bytes = ctx * seqs * 4
    transient_mb = transient_bytes // (1024 * 1024)
    base_engine_mb = 768 if engine == "vllm" else 384
    return weight_mb + transient_mb + base_engine_mb


def _host_memory_preflight(
    model_size_mb,
    ctx_size,
    max_num_seqs,
    engine,
    *,
    floor_mb=None,
):
    """Return None if the load is safe, or a string reason to refuse.

    floor_mb: host RAM (MiB) reserved for the bridge + OS. Defaults to the
    ``TQ_HOST_MEM_FLOOR_MB`` env var, then to 2048 MiB. Pass 0 to disable
    the reservation (still respects the budget itself).
    """
    available_mb, swap_free_mb, total_mb = _host_memory_budget_mb()
    if total_mb <= 0:
        return None
    if floor_mb is None:
        try:
            floor_mb = int(os.environ.get("TQ_HOST_MEM_FLOOR_MB", "2048"))
        except (TypeError, ValueError):
            floor_mb = 2048
    floor_mb = max(0, int(floor_mb))
    swap_share_mb = max(0, swap_free_mb // 2)
    budget_mb = available_mb + swap_share_mb
    usable_budget_mb = max(0, budget_mb - floor_mb)
    expected_mb = _estimate_host_load_overhead_mb(
        model_size_mb, ctx_size, max_num_seqs, engine,
    )
    if expected_mb <= usable_budget_mb:
        return None
    return (
        f"host RAM preflight refusing load: model needs ~{expected_mb}MB of "
        f"host RAM (weights mmap + per-slot buffers) but only ~{usable_budget_mb}"
        f"MB available (MemAvailable={available_mb}MB, SwapFree={swap_free_mb}MB, "
        f"reserved floor={floor_mb}MB). Increase Windows pagefile / free host "
        f"RAM, lower ctx_size ({ctx_size}) or max_num_seqs ({max_num_seqs}), "
        f"or pass host_memory_floor_mb=0 / set TQ_HOST_MEM_PREFLIGHT=0 to "
        f"bypass (Windows pagefile pressure can still kill WSL mid-load)."
    )


def clear_page_cache(level: int = 3) -> dict:
    """Drop Linux page cache (and optionally dentries/inodes).

    Returns:
        {
          "ok": bool,
          "level": int,                  # echoed
          "before": {meminfo dict KB},   # subset
          "after": {meminfo dict KB},
          "freed_mb": int,               # MemAvailable delta in MiB (positive = freed)
          "took_ms": int,
          "error": str (on failure),
        }

    Implementation: writes ``level`` (1, 2, or 3) to
    ``/proc/sys/vm/drop_caches`` after a ``sync()`` to flush dirty pages.
    Bridge runs as root in WSL so the direct write succeeds without
    sudo. On permission failure (non-root deployments), fails closed
    with ``ok=False`` rather than silently swallowing.

    Audit note (2026-04-28): a previous bridge.py shim wrote to
    /proc/sys/vm/drop_caches WITHOUT a preceding sync(), without root,
    and without measuring the result — it always failed silently. That
    was removed (see bridge.py:840 comment). This function replaces it
    with a measured, root-required, per-request drop that the operator
    triggers via the UI checkbox or an agent tool. Default behavior is
    UNCHANGED — Linux still keeps page cache after unload unless the
    operator explicitly fires this.
    """
    if level not in (1, 2, 3):
        return {"ok": False, "error": f"level must be 1/2/3, got {level!r}"}
    try:
        from bridge_common import IN_WSL, wsl_exec
    except Exception:
        IN_WSL = True
        wsl_exec = None
    if not IN_WSL:
        script = f"""
import json, os, time
level = {int(level)}
def read_meminfo():
    out = {{}}
    try:
        with open('/proc/meminfo', 'r', encoding='utf-8') as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    out[parts[0].rstrip(':')] = int(parts[1])
    except OSError:
        pass
    return out
t0 = time.time()
before = read_meminfo()
try:
    os.sync()
    with open('/proc/sys/vm/drop_caches', 'w', encoding='utf-8') as f:
        f.write(str(level) + '\\n')
except (OSError, PermissionError) as e:
    print(json.dumps({{'ok': False, 'level': level, 'error': 'drop_caches write failed: ' + str(e), 'before': before}}))
    raise SystemExit(0)
after = read_meminfo()
freed_kb = after.get('MemAvailable', 0) - before.get('MemAvailable', 0)
cache_dropped_kb = before.get('Cached', 0) - after.get('Cached', 0)
print(json.dumps({{
    'ok': True,
    'level': level,
    'before': {{k: before.get(k, 0) for k in ('MemTotal', 'MemAvailable', 'MemFree', 'Cached', 'Buffers')}},
    'after': {{k: after.get(k, 0) for k in ('MemTotal', 'MemAvailable', 'MemFree', 'Cached', 'Buffers')}},
    'freed_mb': freed_kb // 1024,
    'cache_dropped_mb': cache_dropped_kb // 1024,
    'took_ms': int((time.time() - t0) * 1000),
}}))
""".strip()
        if wsl_exec is None:
            return {"ok": False, "level": level, "error": "wsl_exec unavailable from Windows bridge"}
        out, err, rc = wsl_exec(
            "/opt/tq-python/bin/python3 - <<'PY'\n" + script + "\nPY",
            timeout=30,
        )
        if rc != 0:
            return {
                "ok": False,
                "level": level,
                "error": f"drop_caches WSL helper failed rc={rc}: {err or out}",
            }
        try:
            result = json.loads(out.strip().splitlines()[-1])
        except Exception as e:
            return {
                "ok": False,
                "level": level,
                "error": f"drop_caches WSL helper returned invalid JSON: {e}",
                "stdout": out,
                "stderr": err,
            }
        if result.get("ok"):
            log.info(
                "DROP_CACHES level=%d freed=%dMB cache_dropped=%dMB took=%dms",
                level,
                int(result.get("freed_mb", 0)),
                int(result.get("cache_dropped_mb", 0)),
                int(result.get("took_ms", 0)),
            )
        return result
    t0 = time.time()
    before = _read_meminfo_kb()
    try:
        # sync() flushes dirty pages so drop_caches actually frees them
        # rather than skipping pages with pending writeback.
        os.sync()
        with open("/proc/sys/vm/drop_caches", "w") as f:
            f.write(f"{level}\n")
    except (OSError, PermissionError) as e:
        return {
            "ok": False,
            "level": level,
            "error": f"drop_caches write failed: {e}",
            "before": before,
        }
    after = _read_meminfo_kb()
    took_ms = int((time.time() - t0) * 1000)
    # MemAvailable is the right metric for "RAM the kernel can hand out
    # without swapping". Buff/cache delta is also informative.
    freed_kb = (after.get("MemAvailable", 0)
                - before.get("MemAvailable", 0))
    cache_dropped_kb = (before.get("Cached", 0)
                        - after.get("Cached", 0))
    log.info(
        "DROP_CACHES level=%d freed=%dMB cache_dropped=%dMB took=%dms",
        level, freed_kb // 1024, cache_dropped_kb // 1024, took_ms,
    )
    return {
        "ok": True,
        "level": level,
        "before": {k: before.get(k, 0) for k in (
            "MemTotal", "MemAvailable", "MemFree", "Cached", "Buffers")},
        "after": {k: after.get(k, 0) for k in (
            "MemTotal", "MemAvailable", "MemFree", "Cached", "Buffers")},
        "freed_mb": freed_kb // 1024,
        "cache_dropped_mb": cache_dropped_kb // 1024,
        "took_ms": took_ms,
    }


def _env_bool(name: str, default: str = "0") -> bool:
    return os.environ.get(name, default).strip().lower() not in {
        "0", "false", "no", "off", ""
    }


def _post_unload_cache_level() -> int:
    raw = os.environ.get("TQ_FLEET_DROP_CACHE_LEVEL", "3")
    try:
        level = int(raw)
    except (TypeError, ValueError):
        return 3
    return level if level in (1, 2, 3) else 3


def _post_unload_cache_delay_s() -> float:
    raw = os.environ.get("TQ_FLEET_DROP_CACHE_DELAY_S", "20")
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return 20.0


def _run_post_unload_cache_drop(*, port: int | None, reason: str) -> None:
    level = _post_unload_cache_level()
    try:
        result = clear_page_cache(level=level)
        log.info(
            "POST_UNLOAD_DROP_CACHE reason=%s port=%s level=%d ok=%s freed=%sMB cache_dropped=%sMB",
            reason,
            port,
            level,
            bool(result.get("ok")),
            result.get("freed_mb"),
            result.get("cache_dropped_mb"),
        )
    except Exception as exc:  # noqa: BLE001 - background cleanup must not escape
        log.warning(
            "POST_UNLOAD_DROP_CACHE failed reason=%s port=%s level=%d: %s",
            reason,
            port,
            level,
            exc,
        )


def _schedule_post_unload_cache_drop(*, port: int | None, reason: str) -> dict:
    if not _env_bool("TQ_FLEET_DROP_CACHE_ON_UNLOAD", "1"):
        return {"scheduled": False, "skipped": "disabled"}
    delay_s = _post_unload_cache_delay_s()
    level = _post_unload_cache_level()
    global _post_unload_cache_timer
    with _POST_UNLOAD_CACHE_LOCK:
        prev = _post_unload_cache_timer
        if prev is not None:
            try:
                prev.cancel()
            except Exception:  # noqa: BLE001 - best-effort coalescing
                pass
        timer = threading.Timer(
            delay_s,
            _run_post_unload_cache_drop,
            kwargs={"port": port, "reason": reason},
        )
        timer.daemon = True
        _post_unload_cache_timer = timer
        timer.start()
    log.info(
        "POST_UNLOAD_DROP_CACHE scheduled reason=%s port=%s level=%d delay=%.1fs",
        reason,
        port,
        level,
        delay_s,
    )
    return {"scheduled": True, "level": level, "delay_s": delay_s}


def shutdown_post_unload_cache_timer() -> None:
    global _post_unload_cache_timer
    with _POST_UNLOAD_CACHE_LOCK:
        timer = _post_unload_cache_timer
        _post_unload_cache_timer = None
    if timer is not None:
        try:
            timer.cancel()
        except Exception:  # noqa: BLE001
            pass


def unload_model(service=None, port=None, *, clear_cache=False):
    """Stop one fleet endpoint and optionally release Linux page cache.

    Keeping page cache is the normal hot-swap path: model files can be loaded
    again without paying the full disk-read cost. Callers must explicitly
    request ``clear_cache`` when reclaiming host RAM matters more than a fast
    reload. ``TQ_FLEET_DROP_CACHE_ON_UNLOAD`` remains the operator-level gate
    for that explicit request; it no longer overrides the UI's cache choice.
    """
    from agent.agent_router import fleet
    from shared import service_facade as svc

    if service is None and port is None:
        raise FleetLoadError("must pass service or port")
    if service and not port:
        m = re.match(r"fleet-(\d+)$", service)
        if not m:
            raise FleetLoadError(f"invalid service id: {service}")
        port = int(m.group(1))
    service_id = service or f"fleet-{port}"
    try:
        endpoint_before_unload = fleet.get(port)
    except (AttributeError, KeyError, RuntimeError, TypeError):
        endpoint_before_unload = None
    was_loading = (
        str(getattr(endpoint_before_unload, "status", "") or "").lower()
        == "loading"
    )
    shutdown_reason = os.environ.get("TQ_BRIDGE_SHUTDOWN_REASON", "").strip()

    svc_result = svc.stop_service(service_id)
    stop_ok = bool(svc_result and svc_result.get("ok"))
    resolved_service_id = service_id
    if not stop_ok and port is not None:
        # Legacy Models-tab starts still use ServiceManager ids like
        # ``inst-1`` while the fleet registry exposes the same engine as
        # ``fleet-<port>``. Try to map the port back to the real
        # ServiceManager key before falling back to targeted_port_kill;
        # that marks the process as an explicit stop and avoids noisy
        # crash-tail logging for normal UI unloads.
        stop_by_port = getattr(svc, "stop_service_by_port", None)
        if callable(stop_by_port):
            try:
                by_port_result = stop_by_port(port)
            except (AttributeError, KeyError, RuntimeError, OSError,
                    TypeError, ValueError) as e:
                by_port_result = {"error": str(e)}
            if by_port_result and by_port_result.get("ok"):
                svc_result = by_port_result
                stop_ok = True
                resolved_service_id = by_port_result.get("service", service_id)
    # Pickup 2026-05-01: stamp reason="user" so the UI's fleet_unloaded
    # handler shows the info-level "Unloaded :port" toast instead of the
    # error-level toast (which is reserved for died_during_startup /
    # health_timeout / spawn_failed / build_failed / rotor_miscalibrated).
    fleet.unregister(port, reason="shutdown" if shutdown_reason else "user")
    if shutdown_reason and was_loading:
        log.warning(
            "preserving cold-load marker during bridge shutdown while "
            "port=%s was still loading (reason=%s)",
            port, shutdown_reason,
        )
    else:
        _clear_load_guard_marker(service_id=service_id, port=port)

    # Audit H4-fresh (2026-04-20): previously a bare
    # a bare port kill that SIGKILLed ANY PID on
    # the port — including user processes that grabbed the port
    # between ``svc.stop_service`` above and this cleanup. The helper
    # ``targeted_port_kill`` only kills PIDs whose cmdline matches
    # ``PROJECT_BIN_PATTERNS``, refusing unknown owners with a loud
    # log line.
    #
    # ``_wait_port_free`` runs unconditionally afterward. It carries
    # the load-bearing TIME_WAIT guarantee: ``llama-server`` doesn't
    # set ``SO_REUSEADDR`` and the TCP stack keeps TIME_WAIT entries
    # from the previous run's health-check connections around for up
    # to 2*MSL (~60s). Without this wait, a fast reload on the same
    # port fails with "couldn't bind HTTP server socket" — historically
    # the single biggest cause of spurious "engine died during startup"
    # errors when scripts cycled load/unload quickly.
    #
    # Caveat (see §7 H4-fresh in claude_audit.md): the full TIME_WAIT
    # promise only holds once Tier 6b-1 (process-tree termination
    # with the ``TQ_TASK_ID`` marker) lands — a grandchild spawned
    # via ``wsl_popen``'s ``wsl.exe`` wrapper that dies without ever
    # binding a port is invisible to a port-keyed helper.
    try:
        _targeted_port_kill(port)
    except (OSError, subprocess.SubprocessError, AttributeError,
            RuntimeError) as e:
        log.debug(
            "unload_model targeted_port_kill failed port=%d: %s",
            port, e,
        )
    port_wait_timeout = _unload_port_free_timeout()
    port_wait_ok = _wait_port_free(
        port,
        timeout=port_wait_timeout,
        interval=_unload_port_free_interval(),
    )
    if not port_wait_ok:
        log.warning(
            "unload_model port=%d still busy after %.1fs; returning bounded "
            "response instead of blocking UI/API unload",
            port,
            port_wait_timeout,
        )

    # Phase 6.5: propagate svc.stop_service() outcome into the HTTP
    # response. Fleet registry unregister already ran (registry
    # consistency wins even on partial stop), but the caller deserves to
    # know whether the kill actually worked — silent {"ok": True} hid
    # operational failures per engine-modules S11 audit.
    #
    # Audit 2026-05-01: ``svc.stop_service`` lookups by name fail for
    # adopted-orphan engines — adopt_orphan_services registers them in
    # the fleet but NOT in the per-engine ServiceManager dict, so
    # /api/fleet/unload {port: 8080} computes service_id="fleet-8080"
    # and the named lookup misses (real svc was "adopted-<pid>"). The
    # ``_targeted_port_kill(port) + _wait_port_free(port)`` fallback
    # above DOES kill the engine, but ``stop_ok`` was False from the
    # named-lookup failure → response said ok:false even though the
    # engine was dead and the port was free. UI consumers (the Unload
    # button on the model card) trusted ok:false and bailed without
    # clearing the cache, leaving operators stuck.
    #
    # Fix: success criterion is "the port is actually free". If
    # ``_wait_port_free`` returned and nothing is bound on the port,
    # the unload succeeded — record the named-lookup miss as
    # informational ``stop_warning`` instead of an operational error.
    port_free = False
    try:
        # Cheap re-check (a few ms) — _wait_port_free already polled,
        # but we want the final boolean for the response. Reuses the
        # bridge's IN_WSL helper rather than reaching for /usr/bin/lsof.
        from bridge_common import wsl_exec
        out, _err, rc = wsl_exec(
            f"fuser {int(port)}/tcp 2>/dev/null", timeout=3,
            quiet_nonzero=True,
        )
        # fuser returns rc=1 with empty stdout when nothing owns the port.
        # When something owns it, rc=0 with the PID(s) on stdout.
        port_free = (rc != 0) or not (out or "").strip()
    except Exception as e:
        log.debug("unload_model port_free probe failed port=%d: %s", port, e)
        port_free = False
    effective_ok = port_free
    resp = {
        "ok": effective_ok,
        "service": service_id,
        "stop_result": svc_result,
        "unregistered": True,
        "port_free": port_free,
        "port_wait_timeout_s": port_wait_timeout,
    }
    if resolved_service_id != service_id:
        resp["resolved_service"] = resolved_service_id
    if not stop_ok and port_free:
        # Engine is gone (port_kill fallback worked) but the named-svc
        # lookup missed. Demote from ``stop_error`` to ``stop_warning``
        # so callers don't treat this as a failure.
        resp["stop_warning"] = (svc_result or {}).get(
            "error", "named-service lookup missed; port-kill fallback succeeded")
    elif not effective_ok:
        resp["stop_error"] = (svc_result or {}).get("error", "unknown stop failure")
    if effective_ok and not shutdown_reason and bool(clear_cache):
        resp["cache_drop"] = _schedule_post_unload_cache_drop(
            port=port,
            reason="fleet_unload",
        )
    return resp


def _active_fleet_endpoints_with_orphan_reconcile(fleet_reg):
    """Return active endpoints, adopting orphan engines when needed.

    A bridge-side cancellation or restart can leave a live llama/vLLM process
    while the in-memory fleet registry does not list it. Status/list callers
    must surface those processes so the UI can unload or route to them instead
    of hiding engines that still own VRAM. Reconcile is throttled below, so it
    also catches "one endpoint is registered, another is orphaned" without
    turning every status request into an OS process scan.
    """
    global _last_empty_orphan_reconcile
    active = list(fleet_reg.list_active())
    if not _fleet_orphan_reconcile_enabled():
        return active
    now = time.monotonic()
    with _empty_orphan_reconcile_lock:
        if (
            _last_empty_orphan_reconcile
            and now - _last_empty_orphan_reconcile < _ORPHAN_RECONCILE_EMPTY_TTL
        ):
            return active
        _last_empty_orphan_reconcile = now
    try:
        from shared.service_handlers import adopt_orphan_services
        adopt_orphan_services()
    except Exception as e:
        log.debug("fleet status orphan reconcile failed: %s", e)
    return list(fleet_reg.list_active())


def _ready_endpoint_refusal_reason(ep) -> str:
    """Return a reason when a ready endpoint is definitely not listening.

    ``list_fleet`` is a UI/status path, so this probe is intentionally tiny and
    only treats explicit connection refusal as terminal. Timeouts can happen on
    a busy local engine and should not flip a healthy endpoint to error.
    """
    engine = str(getattr(ep, "engine", "") or "").lower()
    if engine == "llamacpp":
        path = "/props"
    elif engine == "vllm":
        path = "/v1/models"
    else:
        return ""
    try:
        import urllib.error as _ue
        import urllib.request as _ur

        timeout = float(os.environ.get("TQ_FLEET_READY_PROBE_TIMEOUT_S", "0.5"))
        with _ur.urlopen(engine_base_url(int(ep.port), path), timeout=timeout):
            return ""
    except _ue.HTTPError:
        return ""
    except TimeoutError:
        return _ready_endpoint_timeout_dead_reason(ep)
    except (_ue.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        text = str(reason or exc)
        lower = text.lower()
        if isinstance(reason, TimeoutError) or "timed out" in lower:
            return _ready_endpoint_timeout_dead_reason(ep)
        if (
            isinstance(reason, ConnectionRefusedError)
            or "connection refused" in lower
            or "actively refused" in lower
            or "winerror 10061" in lower
            or "errno 111" in lower
        ):
            return text
    except Exception:
        return ""
    return ""


def _promote_loading_endpoint_if_ready(fleet_reg, ep, last_log="") -> bool:
    """Repair stale loading status when the engine is already serving.

    The ready watcher is the normal path, but long model loads can outlive a UI
    target or bridge-side poller. If status reads see a loading endpoint that is
    now reachable at /v1/models, surface it as ready instead of leaving the UI in
    an indefinite loading state.
    """
    if getattr(ep, "status", None) != "loading":
        return False
    if os.environ.get("TQ_FLEET_STATUS_PROMOTE_LOADING_READY", "1").strip().lower() not in {
        "1", "true", "yes", "on",
    }:
        return False
    timeout = 0.75
    if re.search(r"(?i)\b(all slots are idle|loaded multimodal model|update_slots)\b", str(last_log or "")):
        timeout = 1.5
    if not _check_health_url(engine_base_url(int(ep.port), "/v1/models"), timeout=timeout):
        return False
    try:
        fleet_reg.update_status(ep.port, "ready")
    except (AttributeError, KeyError, RuntimeError):
        ep.status = "ready"
    else:
        ep.status = "ready"
    log.info(
        "list_fleet: promoted stale loading endpoint port=%d to ready after live health probe",
        ep.port,
    )
    return True


def _ready_endpoint_timeout_dead_reason(ep) -> str:
    """Treat a ready-probe timeout as terminal only with local dead-model proof."""
    try:
        threshold = int(os.environ.get("TQ_FLEET_READY_TIMEOUT_DEAD_VRAM_MB", "512"))
    except (TypeError, ValueError):
        threshold = 512
    try:
        gpu_ids = getattr(ep, "gpu_ids", None) or [getattr(ep, "gpu_id", None)]
        target_ids = {int(gid) for gid in gpu_ids if gid is not None}
    except (TypeError, ValueError):
        target_ids = set()
    if not target_ids:
        return ""
    try:
        gpus = detect_gpus()
    except Exception:
        return ""
    used_by_gpu = {}
    for gpu in gpus or []:
        try:
            gid = int(gpu.get("id"))
            used_by_gpu[gid] = int(gpu.get("vram_used") or 0)
        except (AttributeError, TypeError, ValueError):
            continue
    observed = [used_by_gpu[gid] for gid in target_ids if gid in used_by_gpu]
    if not observed or max(observed) > threshold:
        return ""
    service_status = "unknown"
    try:
        from shared import service_facade as _svc
        svc_info = _svc.find_service_by_port(getattr(ep, "port", 0))
        if svc_info:
            service_status = str(svc_info.get("status") or "unknown")
        else:
            service_status = "missing"
    except Exception:
        pass
    return (
        "endpoint timed out while target GPU VRAM was below "
        f"{threshold} MiB (observed={observed}, service_status={service_status})"
    )


def list_fleet(*, probe_ready=None):
    """Return a JSON-safe snapshot of the fleet registry + per-GPU inventory.

    Adds three progress/introspection fields per endpoint:
      * ``engine_binary`` — absolute path of the binary that actually
        served the load (lets clients see which llama.cpp fork served
        without re-implementing the cache-type → binary resolver).
      * ``kv_cache_dtype`` — the dtype the endpoint was loaded with,
        empty for default.
      * ``last_log_line`` — most recent stdout/stderr line from the
        engine process. Critical UX during long TurboQuant first-loads
        (5-15 min): without this, callers polling /api/fleet/list see
        ``status=loading`` the whole time with no progress signal.
        Capped at 300 chars to keep the response compact.
    """
    from agent.agent_router import fleet as fleet_reg
    from shared.endpoint_context import endpoint_context_contract
    from shared import service_facade as _svc

    if probe_ready is None:
        probe_ready = os.environ.get(
            "TQ_FLEET_STATUS_PROBE_READY", "0"
        ).strip().lower() in ("1", "true", "yes", "on")

    endpoints = []
    for ep in _active_fleet_endpoints_with_orphan_reconcile(fleet_reg):
        ep_gpus = getattr(ep, "gpu_ids", None) or [ep.gpu_id]
        last_log = ""
        per_slot_context_length = 0
        try:
            last_log = _svc.get_last_log_line(f"fleet-{ep.port}")
            if not last_log:
                svc_info = _svc.find_service_by_port(ep.port)
                svc_name = (svc_info or {}).get("service")
                if svc_name and svc_name != f"fleet-{ep.port}":
                    last_log = _svc.get_last_log_line(svc_name)
        except (AttributeError, KeyError, OSError) as e:
            log.debug("list_fleet: last_log peek failed for port=%d: %s", ep.port, e)
        load_config = getattr(ep, "load_config", None) or {}
        configured_ctx = 0
        configured_seqs = 0
        if isinstance(load_config, dict):
            configured_ctx = _safe_int(
                load_config.get("ctx_size")
                or load_config.get("context_length")
                or load_config.get("max_model_len"),
                0,
            )
            configured_seqs = _safe_int(
                (
                    load_config.get("max_concurrent")
                    if str(ep.engine).lower() == "remote"
                    else load_config.get("max_num_seqs")
                    or load_config.get("parallel")
                ),
                0,
            )
            explicit_per_request = _safe_int(
                load_config.get("per_slot_context_length")
                or load_config.get("per_slot_ctx")
                or load_config.get("per_request_context"),
                0,
            )
            if explicit_per_request:
                per_slot_context_length = explicit_per_request
            elif configured_ctx:
                # llama.cpp shares one total -c budget across -np slots.
                # vLLM's --max-model-len is already the limit for EACH
                # sequence; --max-num-seqs caps concurrent occupancy and must
                # not divide the reported per-sequence context. Remote APIs
                # likewise provide an independent provider-managed window to
                # every concurrent request.
                per_slot_context_length = (
                    configured_ctx
                    if str(ep.engine).lower() in {"vllm", "remote"}
                    else max(1, configured_ctx // max(1, configured_seqs))
                )
            if configured_ctx and configured_ctx != _safe_int(ep.context_length, 0):
                log.debug(
                    "list_fleet: refreshed port=%d ctx %s -> %s from load_config",
                    ep.port, ep.context_length, configured_ctx,
                )
                ep.context_length = configured_ctx

        _promote_loading_endpoint_if_ready(fleet_reg, ep, last_log)

        if probe_ready and ep.status == "ready":
            refusal_reason = _ready_endpoint_refusal_reason(ep)
            if refusal_reason:
                log.warning(
                    "list_fleet: ready endpoint port=%d refused connection; marking error: %s",
                    ep.port,
                    refusal_reason,
                )
                ep.status = "error"
                if not last_log:
                    last_log = f"endpoint unreachable: {refusal_reason}"[:300]

        # Keep endpoint context_length as the total launch context. llama.cpp
        # /props.default_generation_settings.n_ctx is the per-slot window when
        # -np > 1, so surfacing it separately avoids downgrading a 131k total
        # load to a 32k endpoint in the router/UI.
        if (
            ep.status == "ready"
            and ep.engine == "llamacpp"
            and (probe_ready or configured_ctx)
        ):
            try:
                import urllib.request as _ur
                with _ur.urlopen(
                    engine_base_url(ep.port, "/props"), timeout=0.5
                ) as _r:
                    _props = json.loads(_r.read())
                _gen = _props.get("default_generation_settings") or {}
                per_slot_context_length = _safe_int(_gen.get("n_ctx"), 0)
                live_total_ctx = _safe_int(_props.get("n_ctx"), 0)
                if not live_total_ctx:
                    slots = _safe_int(_props.get("total_slots"), 0)
                    if per_slot_context_length and slots > 1:
                        live_total_ctx = per_slot_context_length * slots
                if not live_total_ctx and isinstance(load_config, dict):
                    seqs = _safe_int(load_config.get("max_num_seqs"), 0)
                    if per_slot_context_length and seqs > 1:
                        live_total_ctx = per_slot_context_length * seqs
                if live_total_ctx and live_total_ctx > _safe_int(ep.context_length, 0):
                    log.debug(
                        "list_fleet: refreshed port=%d ctx %s -> %s",
                        ep.port, ep.context_length, live_total_ctx,
                    )
                    ep.context_length = live_total_ctx
            except (OSError, ValueError, json.JSONDecodeError, AttributeError):
                pass  # engine unreachable; use cached
        if (
            ep.status == "ready"
            and ep.engine == "vllm"
            and probe_ready
        ):
            try:
                import urllib.request as _ur
                with _ur.urlopen(
                    engine_base_url(ep.port, "/v1/models"), timeout=0.5
                ) as _r:
                    _models = json.loads(_r.read())
                live_context = 0
                for _model in (_models.get("data") or []):
                    live_context = _safe_int(
                        _model.get("max_model_len")
                        or _model.get("context_length"),
                        0,
                    )
                    if live_context:
                        break
                if live_context:
                    ep.context_length = live_context
                    per_slot_context_length = live_context
                    ep.context_contract_valid = bool(
                        not configured_ctx or live_context == configured_ctx
                    )
                else:
                    ep.context_contract_valid = False
            except (OSError, ValueError, json.JSONDecodeError, AttributeError):
                # A transient status probe does not demote an otherwise ready
                # model. Preserve the last contract state; helper preflight
                # can still use the configured request ceiling.
                if not hasattr(ep, "context_contract_valid"):
                    ep.context_contract_valid = None
        context_contract = endpoint_context_contract({
            "engine": ep.engine,
            "context_length": ep.context_length,
            "max_num_seqs": max(1, configured_seqs or 1),
            "per_slot_context_length": per_slot_context_length,
            "load_config": load_config,
        })
        per_slot_context_length = int(
            context_contract.get("per_request_context") or 0
        )
        endpoints.append({
            "service": f"fleet-{ep.port}",
            "port": ep.port,
            "engine": ep.engine,
            "engine_binary": getattr(ep, "engine_binary", "") or "",
            "kv_cache_dtype": getattr(ep, "kv_cache_dtype", "") or "",
            "model": ep.model_name,
            "gpu": ep.gpu_id,          # primary GPU (back-compat)
            "gpu_ids": list(ep_gpus),  # full list for multi-GPU endpoints
            "status": ep.status,
            "context_length": ep.context_length,
            "configured_context_length": configured_ctx or ep.context_length,
            "per_slot_context_length": per_slot_context_length,
            "per_request_context": per_slot_context_length,
            "advertised_per_request_context": int(
                context_contract.get("advertised_per_request_context")
                or per_slot_context_length
            ),
            "transport_context_limit": int(
                context_contract.get("transport_context_limit") or 0
            ),
            "aggregate_context_capacity": int(
                context_contract.get("aggregate_context_capacity") or 0
            ),
            "max_num_seqs": max(1, configured_seqs or 1),
            "context_semantics": context_contract.get(
                "semantics", "unknown"),
            "context_source": context_contract.get("source", "unknown"),
            "context_contract_valid": getattr(
                ep, "context_contract_valid", None),
            "capabilities": list(ep.capabilities),
            # Plan 3 Phase A: surface tool-calling capability flags so
            # clients can see at a glance whether the engine parses tool
            # calls server-side (→ auto-resolver Tier 1 hit).
            "tool_parser": getattr(ep, "tool_parser", "") or "",
            "uses_jinja": bool(getattr(ep, "uses_jinja", False)),
            "last_log_line": last_log,
            # Codex audit #5 (2026-05-01): the original normalized load
            # body. UI's "Save preset" hands this back to /api/fleet/
            # presets so advanced fields (gpu_memory_utilization,
            # max_num_seqs, enforce_eager, mmproj, mm_processor_kwargs,
            # limit_mm_per_prompt, extra_args, trust_remote_code,
            # quantization, prefix_caching) round-trip without loss.
            # Empty {} for endpoints registered before this change.
            "load_config": dict(getattr(ep, "load_config", {}) or {}),
        })
    return {
        "endpoints": endpoints,
        "gpus": detect_gpus(),
    }


def inventory():
    """Return a GPU-oriented view: which services sit on which card."""
    from agent.agent_router import fleet as fleet_reg

    gpus = detect_gpus()
    by_gpu = {g["id"]: {
        "id": g["id"],
        "name": g.get("name", ""),
        "vram_total_mb": g.get("vram_total", 0),
        "vram_used_mb": g.get("vram_used", 0),
        "temp_c": g.get("temp", 0),
        "services": [],
    } for g in gpus}

    for ep in _active_fleet_endpoints_with_orphan_reconcile(fleet_reg):
        ep_gpus = getattr(ep, "gpu_ids", None) or [ep.gpu_id]
        for gid in ep_gpus:
            entry = by_gpu.get(gid)
            if entry is None:
                entry = {
                    "id": gid,
                    "name": f"(unknown gpu {gid})",
                    "vram_total_mb": 0,
                    "vram_used_mb": 0,
                    "temp_c": 0,
                    "services": [],
                }
                by_gpu[gid] = entry
            entry["services"].append({
                "service": f"fleet-{ep.port}",
                "port": ep.port,
                "engine": ep.engine,
                "model": ep.model_name,
                "status": ep.status,
                "gpu_ids": list(ep_gpus),
            })

    return {"gpus": list(by_gpu.values())}


# Phase 6.4: start the watcher-dead-thread reaper at module import.
_start_watcher_reaper_once()
