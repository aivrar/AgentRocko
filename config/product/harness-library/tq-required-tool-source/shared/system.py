"""System operations -- GPU queries, presets, exec, health, shutdown.
No update logic here (that's in each engine's updates.py)."""
import hashlib
import json
import os
import shlex
import shutil
import tempfile
import threading
import time

from bridge_common import (
    APP_CACHE_DIR, MODELS_DIR, app_cache_containment_enabled,
    app_cache_dirs, app_cache_env, app_cache_path, ensure_app_cache_dirs,
    log, wsl_exec, wsl_exec_args, detect_gpus, BRIDGE_BUSY_FILE, DISTRO, IN_WSL, LOG_DIR, PORT, UI_FILE, _script_dir,
)

_ctx = None
_start_time = time.time()
_PORTS_USED_CACHE = {"ts": 0.0, "ports": []}
_PORTS_USED_LOCK = threading.Lock()
_PRESETS_LOCK = threading.Lock()
_PRESETS_MAX_BYTES = 1024 * 1024


SECRET_FILE_MODE = 0o600


def atomic_write_json(path: str, data, *, indent: int = 2,
                      sort_keys: bool = False,
                      mode: int | None = None) -> None:
    """Atomically write ``data`` as JSON to ``path``.

    Steps: mkstemp in the target directory → optional fchmod → write →
    flush + fsync → os.replace. A reader concurrent with this call sees
    either the old file intact or the new file fully written — never a
    partial write, and never a zero-byte file after a power loss
    mid-write. If any step raises, the temp file is unlinked and the
    exception propagates.

    Callers must hold any higher-level lock that protects the file's
    logical contents (e.g. plugin-manager lock). This helper only
    guarantees filesystem-level atomicity.

    ``mode`` — when set (typically ``SECRET_FILE_MODE``/0o600 for files
    that carry credentials), the permission is applied to the temp file
    via ``fchmod`` BEFORE ``os.replace``. Doing it on the fd closes the
    TOCTOU window that exists if we chmod the target path after replace.
    On platforms without ``fchmod`` (Windows), the kwarg is a no-op —
    Windows doesn't enforce POSIX mode bits; ACLs are the real control
    plane there.
    """
    parent = os.path.dirname(path) or "."
    tmp_fd, tmp_path = tempfile.mkstemp(dir=parent, suffix=".tmp")
    try:
        # os.name == "posix" is the right guard — on Windows,
        # os.fchmod may exist as a shim but mode bits aren't enforced
        # (ACLs are the real control). Skip cleanly.
        if mode is not None and os.name == "posix":
            os.fchmod(tmp_fd, mode)
        with os.fdopen(tmp_fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=indent, sort_keys=sort_keys)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _read_presets_unlocked(presets_file: str) -> dict:
    try:
        if os.path.getsize(presets_file) > _PRESETS_MAX_BYTES:
            raise ValueError("Presets too large (>1MB)")
        with open(presets_file, encoding="utf-8") as f:
            loaded = json.load(f)
    except FileNotFoundError:
        return {}
    if not isinstance(loaded, dict):
        raise ValueError("Preset document must be an object")
    return loaded


def _write_presets_unlocked(presets_file: str, presets: dict) -> None:
    if len(json.dumps(presets).encode("utf-8")) > _PRESETS_MAX_BYTES:
        raise ValueError("Presets too large (>1MB)")
    atomic_write_json(presets_file, presets)


def _preset_digest(value) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def read_presets() -> dict:
    """Return a bounded snapshot of the shared UI preset document."""
    presets_file = os.path.join(_script_dir, "presets.json")
    with _PRESETS_LOCK:
        return _read_presets_unlocked(presets_file)


def merge_presets(updates: dict) -> dict:
    """Atomically merge top-level preset groups and return the new snapshot.

    This is the single write path shared by the HTTP handler and declarative
    fleet-team control. Callers provide complete top-level groups; existing
    unrelated groups are never replaced accidentally.
    """
    if not isinstance(updates, dict):
        raise ValueError("'presets' must be an object")
    presets_file = os.path.join(_script_dir, "presets.json")
    with _PRESETS_LOCK:
        try:
            presets = _read_presets_unlocked(presets_file)
        except (OSError, ValueError, TypeError) as exc:
            log.warning("PRESETS existing file unreadable; refusing merge: %s", exc)
            raise
        presets.update(updates)
        _write_presets_unlocked(presets_file, presets)
    return presets


def upsert_named_presets(group: str, entries: list[dict], *,
                         collision_suffix: str = "") -> list[dict]:
    """Atomically add named presets without overwriting different content."""
    group = str(group or "").strip()
    if not group or not isinstance(entries, list):
        raise ValueError("A preset group and entry list are required")
    presets_file = os.path.join(_script_dir, "presets.json")
    with _PRESETS_LOCK:
        presets = _read_presets_unlocked(presets_file)
        target = dict(presets.get(group) or {})
        records = []
        for raw in entries:
            if not isinstance(raw, dict) or not isinstance(raw.get("config"), dict):
                raise ValueError("Each named preset entry needs name and config")
            requested = str(raw.get("name") or "").strip()[:96]
            if not requested:
                raise ValueError("Preset name cannot be empty")
            config = dict(raw["config"])
            name = requested
            if name in target and target[name] != config:
                suffix = str(collision_suffix or "copy").strip()[:24]
                name = f"{requested} - {suffix}"[:96]
            if name in target and target[name] != config:
                raise ValueError(f"Preset name collision for {requested!r}")
            target[name] = config
            records.append({
                "group": group, "name": name,
                "fingerprint": _preset_digest(config),
            })
        presets[group] = target
        _write_presets_unlocked(presets_file, presets)
        return records


def delete_named_presets_if_unchanged(records: list[dict]) -> list[str]:
    """Atomically delete only generated presets whose content still matches."""
    if not isinstance(records, list):
        raise ValueError("Preset records must be a list")
    presets_file = os.path.join(_script_dir, "presets.json")
    with _PRESETS_LOCK:
        presets = _read_presets_unlocked(presets_file)
        deleted = []
        for record in records:
            if not isinstance(record, dict):
                continue
            group = str(record.get("group") or "").strip()
            name = str(record.get("name") or "").strip()
            target = presets.get(group)
            if not isinstance(target, dict) or name not in target:
                continue
            if _preset_digest(target[name]) != str(record.get("fingerprint") or ""):
                continue
            updated = dict(target)
            updated.pop(name, None)
            presets[group] = updated
            deleted.append(name)
        if deleted:
            _write_presets_unlocked(presets_file, presets)
        return deleted


def bump_degraded(category: str, n: int = 1) -> None:
    """Record a non-fatal degradation event on the active BridgeContext.
    No-op if the bridge isn't fully initialized yet (e.g. during early
    import-time work). Callers use this to surface silent-except failures
    via /api/health without affecting the ``ok`` flag."""
    if _ctx is None:
        return
    fn = getattr(_ctx, "bump_degraded", None)
    if fn is None:
        return
    try:
        fn(category, n)
    except Exception:
        pass  # degradation reporting must never mask the caller's path


# -- Route Handlers --

def handle_ui(handler, path, qs):
    handler._html(UI_FILE)


def handle_favicon(handler, path, qs):
    """GET /favicon.ico — return 204 to silence browser console 404.

    The bridge UI ships no favicon; browsers request /favicon.ico on
    every page load. Returning 204 (No Content) is semantically correct
    and stops the devtools console noise without committing to a
    permanent asset.
    """
    handler.send_response(204)
    try:
        handler._send_cors()
    except Exception:
        pass
    handler.end_headers()


def handle_gpus(handler, path, qs):
    handler._json(detect_gpus())


def handle_gpus_stream(handler, path, qs):
    """GET /api/gpus/stream — SSE feed of GPU status.

    Phase 10.1b: replaces the UI's 5s setInterval GPU poll. The handler
    polls ``detect_gpus`` every 5s (re-using the 2s TTL cache) and pushes
    a ``gpus`` event only when the output actually changes; heartbeats
    every 15s prevent proxy idle-kill. Max lifetime 30 min.

    B-19 (audit 2026-04-26): SSE connection cap added — refuses with
    HTTP 503 when this endpoint is at its per-endpoint limit so the
    shared HTTP worker pool isn't starved.
    """
    import json as _json
    import time as _time
    from bridge_common import SSESlot, sse_send_503, disable_handler_socket_timeout

    slot = SSESlot("gpus")
    with slot:
        if not slot.acquired:
            sse_send_503(handler, slot)
            return

        disable_handler_socket_timeout(handler)
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.send_header("Cache-Control", "no-cache")
        handler.send_header("X-Accel-Buffering", "no")
        try:
            handler._send_cors()
        except Exception:
            pass
        handler.end_headers()

        prev_payload = None
        last_send = 0.0
        started = _time.time()
        max_lifetime = 1800.0
        heartbeat = 15.0
        poll_interval = 5.0
        try:
            while True:
                if _time.time() - started > max_lifetime:
                    handler.wfile.write(b"event: timeout\ndata: max lifetime\n\n")
                    handler.wfile.flush()
                    break

                try:
                    gpus = detect_gpus()
                except Exception as e:
                    gpus = []
                    log.debug("GPU SSE detect_gpus failed: %s", e)
                encoded = _json.dumps(gpus)

                now = _time.time()
                if encoded != prev_payload:
                    handler.wfile.write(
                        f"event: gpus\ndata: {encoded}\n\n".encode())
                    handler.wfile.flush()
                    prev_payload = encoded
                    last_send = now
                elif now - last_send >= heartbeat:
                    handler.wfile.write(b"event: heartbeat\ndata: {}\n\n")
                    handler.wfile.flush()
                    last_send = now

                _time.sleep(poll_interval)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass


def handle_ports_used(handler, path, qs):
    """GET /api/ports/used -- list TCP ports currently listening in WSL."""
    if os.environ.get("TQ_DISABLE_PORT_PROBES", "").strip().lower() in {
        "1", "true", "yes", "on",
    }:
        handler._json([])
        return
    try:
        cache_max_age_s = float(os.environ.get("TQ_PORTS_USED_BUSY_CACHE_MAX_AGE_S", "120"))
    except (TypeError, ValueError):
        cache_max_age_s = 120.0
    busy = _bridge_busy_snapshot()
    if busy.get("active"):
        with _PORTS_USED_LOCK:
            cached_ports = list(_PORTS_USED_CACHE.get("ports") or [])
            cached_age_s = time.time() - float(_PORTS_USED_CACHE.get("ts") or 0.0)
        if cached_ports and cached_age_s <= cache_max_age_s:
            handler._json(sorted(set(int(p) for p in cached_ports)))
        else:
            handler._json([])
        return

    stdout, _, rc = wsl_exec("ss -tlnH 2>/dev/null", timeout=5, quiet_nonzero=True)
    ports = []
    if rc == 0 and stdout:
        for line in stdout.strip().split("\n"):
            parts = line.split()
            if len(parts) < 4 or parts[0].lower() != "listen":
                continue
            local_addr = parts[3]
            if ":" not in local_addr:
                continue
            port = local_addr.rsplit(":", 1)[-1].strip("[]")
            if port.isdigit():
                ports.append(int(port))
    ports = sorted(set(ports))
    if rc == 0:
        with _PORTS_USED_LOCK:
            _PORTS_USED_CACHE["ts"] = time.time()
            _PORTS_USED_CACHE["ports"] = list(ports)
    elif not ports:
        with _PORTS_USED_LOCK:
            cached_ports = list(_PORTS_USED_CACHE.get("ports") or [])
            cached_age_s = time.time() - float(_PORTS_USED_CACHE.get("ts") or 0.0)
        if cached_ports and cached_age_s <= cache_max_age_s:
            ports = sorted(set(int(p) for p in cached_ports))
    handler._json(ports)


def handle_live(handler, path, qs):
    """GET /api/live -- unauthenticated liveness probe.

    Returns only ``{"status":"live"}``. Phase 5.1 moved /api/health behind
    auth because it leaks ``failed_modules`` and per-subsystem ``degraded``
    counters; /api/live fills the public-readiness-probe role without
    exposing any internal state. Never read ``_ctx`` here.
    """
    handler._json({"status": "live"})


def handle_health(handler, path, qs):
    """GET /api/health -- bridge status for readiness checks.

    ``ok`` stays tied to hard failures (``failed_modules``) only. The
    ``degraded`` field surfaces non-fatal events (e.g. schema-drift
    migrations, embedding backend down) as counters — monitoring that
    alerts on ``ok=false`` does not fire for degradation."""
    resp = {
        "ok": True,
        "uptime": round(time.time() - _start_time, 1),
        "port": PORT,
        "distro": DISTRO,
    }
    failed = getattr(_ctx, "failed_modules", None) if _ctx else None
    if failed:
        resp["failed_modules"] = list(failed)
        resp["ok"] = False
    # Phase 7.9: surface tool-module load failures through /api/health
    # alongside the bridge-module ``failed_modules`` list. A missing
    # Playwright install, a broken agent_rag import, etc. used to be
    # visible only in the bridge log; operators now see them in the
    # readiness response. Tool-load failures degrade the bridge rather
    # than flipping ``ok`` to false (the bridge itself still runs),
    # which is why we use a separate key.
    try:
        import tools as _tools_pkg
        tool_failures = _tools_pkg.get_failed_modules()
        if tool_failures:
            resp["failed_tools"] = tool_failures
    except Exception:
        pass
    degraded = getattr(_ctx, "degraded", None) if _ctx else None
    if degraded:
        resp["degraded"] = dict(degraded)
    handler._json(resp)


def _doctor_check(name, status, summary, *, details=None, action=""):
    return {
        "name": name,
        "status": status,
        "summary": summary,
        "details": details or {},
        "action": action,
    }


def _doctor_report_from_checks(checks):
    summary = {
        "fail": sum(1 for c in checks if c["status"] == "fail"),
        "warn": sum(1 for c in checks if c["status"] == "warn"),
        "ok": sum(1 for c in checks if c["status"] == "ok"),
    }
    overall = "fail" if summary["fail"] else ("warn" if summary["warn"] else "ok")
    return {
        "ok": overall == "ok",
        "status": overall,
        "summary": summary,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "checks": checks,
    }


def _active_loading_fleet_snapshot():
    try:
        from agent.agent_router import fleet as fleet_reg
        endpoints = list(fleet_reg.list_active())
    except Exception:
        return []
    loading = []
    for ep in endpoints:
        if str(getattr(ep, "status", "") or "").lower() != "loading":
            continue
        ep_gpus = getattr(ep, "gpu_ids", None) or [getattr(ep, "gpu_id", None)]
        loading.append({
            "service": f"fleet-{getattr(ep, 'port', '')}",
            "port": getattr(ep, "port", None),
            "engine": getattr(ep, "engine", ""),
            "model": getattr(ep, "model_name", ""),
            "gpu": getattr(ep, "gpu_id", None),
            "gpu_ids": [g for g in ep_gpus if g is not None],
            "status": getattr(ep, "status", ""),
        })
    return loading


def _load_trip_guard_check():
    try:
        from shared.fleet_controller import load_trip_guard_snapshot
        trip = load_trip_guard_snapshot()
    except Exception as e:  # noqa: BLE001 - doctor must not crash
        trip = {"active": False, "error": str(e)}
    trip_active = bool(trip.get("active"))
    return _doctor_check(
        "load_trip_guard",
        "warn" if trip_active else "ok",
        (
            "Previous cold load did not complete before the bridge stopped"
            if trip_active else
            "No interrupted cold-load marker present"
        ),
        details=trip,
        action=(
            "The same or larger requested load is blocked by default. Use a "
            "smaller recovery configuration. Set "
            "TQ_LOAD_TRIP_GUARD_BLOCK=0 only as an explicit operator "
            "override after independently confirming machine stability."
            if trip_active else ""
        ),
    )


def _bridge_busy_snapshot():
    try:
        stale_s = float(os.environ.get("TQ_DOCTOR_BUSY_STALE_S", "180"))
    except (TypeError, ValueError):
        stale_s = 180.0
    try:
        st = os.stat(BRIDGE_BUSY_FILE)
        age_s = max(0.0, time.time() - st.st_mtime)
        text = open(BRIDGE_BUSY_FILE, "r", encoding="utf-8", errors="replace").read()
    except FileNotFoundError:
        return {"active": False, "path": BRIDGE_BUSY_FILE}
    except OSError as exc:
        return {"active": False, "path": BRIDGE_BUSY_FILE, "error": str(exc)}

    data = {"active": False, "path": BRIDGE_BUSY_FILE, "age_s": round(age_s, 1)}
    reasons = []
    for raw in text.splitlines():
        key, sep, value = raw.partition("=")
        if not sep:
            continue
        if key == "active":
            data["raw_active"] = value.strip()
        elif key == "pid":
            data["pid"] = value.strip()
        elif key == "timestamp":
            data["timestamp"] = value.strip()
        elif key == "reason":
            reasons.append(value.strip())
    data["reasons"] = reasons[-8:]
    data["stale_s"] = stale_s
    data["active"] = data.get("raw_active") == "1" and age_s <= stale_s
    return data


def _meminfo_mb():
    out = {}
    if not IN_WSL:
        text, _err, rc = wsl_exec(
            "cat /proc/meminfo",
            timeout=float(os.environ.get("TQ_DOCTOR_WSL_PROBE_TIMEOUT_S", "8")),
            quiet_nonzero=True,
        )
        if rc != 0:
            return {}
        lines = text.splitlines()
    else:
        try:
            with open("/proc/meminfo", "r", encoding="utf-8") as f:
                lines = f.readlines()
        except OSError:
            return {}
    try:
        for line in lines:
            key, _, rest = line.partition(":")
            if key in {"MemTotal", "MemAvailable", "SwapTotal", "SwapFree"}:
                val = rest.strip().split()[0]
                out[key] = int(val) // 1024
    except (OSError, ValueError, IndexError):
        return {}
    return out


def _wsl_owned_path(path):
    return (not IN_WSL) and str(path or "").startswith("/")


def _wsl_path_probe(path):
    code = f"""
import json, os, shutil
path = {json.dumps(str(path))}
info = {{"path": path, "exists": os.path.exists(path), "writable": False}}
try:
    os.makedirs(path, exist_ok=True)
    probe = os.path.join(path, ".tq-doctor-write-probe")
    with open(probe, "w", encoding="utf-8") as f:
        f.write("ok")
    os.unlink(probe)
    info["exists"] = True
    info["writable"] = True
except OSError as e:
    info["error"] = str(e)
try:
    usage_path = path if os.path.exists(path) else os.path.dirname(path) or "/"
    usage = shutil.disk_usage(usage_path)
    info["free_mb"] = usage.free // (1024 * 1024)
    info["total_mb"] = usage.total // (1024 * 1024)
except OSError as e:
    info["disk_error"] = str(e)
print(json.dumps(info))
""".strip()
    out, err, rc = wsl_exec(
        "/opt/tq-python/bin/python3 - <<'PY'\n" + code + "\nPY",
        timeout=float(os.environ.get("TQ_DOCTOR_WSL_PROBE_TIMEOUT_S", "8")),
        quiet_nonzero=True,
    )
    if rc != 0:
        return {
            "path": path,
            "exists": False,
            "writable": False,
            "error": err or f"wsl probe rc={rc}",
        }
    try:
        data = json.loads(out)
    except (TypeError, ValueError, json.JSONDecodeError) as e:
        return {
            "path": path,
            "exists": False,
            "writable": False,
            "error": f"invalid wsl probe output: {e}",
        }
    data["probed_via"] = "wsl"
    return data


def _path_probe(path):
    if _wsl_owned_path(path):
        return _wsl_path_probe(path)
    info = {"path": path, "exists": os.path.exists(path), "writable": False}
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".tq-doctor-write-probe")
        with open(probe, "w", encoding="utf-8") as f:
            f.write("ok")
        os.unlink(probe)
        info["exists"] = True
        info["writable"] = True
    except OSError as e:
        info["error"] = str(e)
    try:
        usage = shutil.disk_usage(path if os.path.exists(path) else os.path.dirname(path) or "/")
        info["free_mb"] = usage.free // (1024 * 1024)
        info["total_mb"] = usage.total // (1024 * 1024)
    except OSError as e:
        info["disk_error"] = str(e)
    return info


def _binary_probe(path):
    if _wsl_owned_path(path):
        quoted = shlex.quote(str(path))
        cmd = (
            f"if test -e {quoted}; then printf 'exists=1 '; "
            "else printf 'exists=0 '; fi; "
            f"if test -f {quoted} && test -x {quoted}; then "
            "printf 'executable=1'; else printf 'executable=0'; fi"
        )
        timeout_s = float(os.environ.get("TQ_DOCTOR_WSL_PROBE_TIMEOUT_S", "8"))
        out, err, rc = wsl_exec(
            cmd,
            timeout=timeout_s,
            quiet_nonzero=True,
        )
        retried = False
        if rc != 0 and str(err or "").strip().lower() == "timeout":
            retried = True
            retry_timeout = max(
                timeout_s + 8.0,
                float(os.environ.get("TQ_DOCTOR_WSL_PROBE_RETRY_TIMEOUT_S", "20")),
            )
            retry_out, retry_err, retry_rc = wsl_exec(
                cmd,
                timeout=retry_timeout,
                quiet_nonzero=True,
            )
            if retry_rc == 0:
                out, err, rc = retry_out, retry_err, retry_rc
            else:
                err, rc = retry_err or err, retry_rc
        return {
            "path": path,
            "exists": "exists=1" in out,
            "executable": "executable=1" in out,
            "probed_via": "wsl",
            **({"retried_after_timeout": True} if retried else {}),
            **({"error": err or f"wsl probe rc={rc}"} if rc != 0 else {}),
        }
    return {
        "path": path,
        "exists": os.path.exists(path),
        "executable": os.path.isfile(path) and os.access(path, os.X_OK),
    }


def _listdir_sample(path, limit=50):
    if _wsl_owned_path(path):
        out, _err, rc = wsl_exec(
            f"/opt/tq-python/bin/python3 - <<'PY'\n"
            f"import json, os\n"
            f"path = {json.dumps(str(path))}\n"
            f"print(json.dumps(sorted(os.listdir(path))[:{int(limit)}]))\n"
            f"PY",
            timeout=float(os.environ.get("TQ_DOCTOR_WSL_PROBE_TIMEOUT_S", "8")),
            quiet_nonzero=True,
        )
        if rc != 0:
            return []
        try:
            return json.loads(out)
        except (TypeError, ValueError, json.JSONDecodeError):
            return []
    try:
        return sorted(os.listdir(path))[:limit]
    except OSError:
        return []


def _pidfile_probe(path, marker):
    info = {"path": path, "exists": os.path.exists(path), "pid": None, "live": False}
    if not info["exists"]:
        return info
    try:
        raw = open(path, "r", encoding="utf-8").read().strip()
        pid = int(raw)
        info["pid"] = pid
        if not IN_WSL:
            if pid == os.getpid():
                info["cmdline"] = f"current process ({marker})"
                info["live"] = True
            else:
                try:
                    os.kill(pid, 0)
                    info["live"] = False
                    info["windows_pid_exists"] = True
                except OSError:
                    info["windows_pid_exists"] = False
            return info
        cmdline = f"/proc/{pid}/cmdline"
        if os.path.exists(cmdline):
            cmd = open(cmdline, "rb").read().replace(b"\x00", b" ").decode(
                "utf-8", "replace")
            info["cmdline"] = cmd[:300]
            info["live"] = marker in cmd
    except (OSError, ValueError) as e:
        info["error"] = str(e)
    return info


def _vllm_runtime_probe():
    """Fast metadata-only compatibility check for TQ's vLLM runtime.

    Running ``vllm --version`` imports CUDA and the full CLI and can take a
    minute on a cold system. The doctor only needs to catch package resolver
    drift, so inspect installed metadata and validate the tokenizers version
    against transformers' own requirement without importing either package.
    """
    script = """
import importlib.metadata as metadata
import hashlib
import json
from packaging.requirements import Requirement
from packaging.version import Version

try:
    versions = {
        name: metadata.version(name)
        for name in ("vllm", "transformers", "tokenizers")
    }
    tokenizers_req = next(
        Requirement(raw)
        for raw in (metadata.requires("transformers") or [])
        if Requirement(raw).name.lower() == "tokenizers"
    )
    compatible = Version(versions["tokenizers"]) in tokenizers_req.specifier
    print(json.dumps({
        "ok": compatible,
        "versions": versions,
        "tokenizers_requirement": str(tokenizers_req.specifier),
        "error": "" if compatible else "installed tokenizers violates transformers metadata",
    }))
except Exception as exc:
    print(json.dumps({"ok": False, "versions": {}, "error": str(exc)}))
""".strip()
    cmd = f"/opt/tq-python/bin/python3 -c {shlex.quote(script)}"
    timeout_s = float(os.environ.get("TQ_DOCTOR_VLLM_METADATA_TIMEOUT_S", "8"))
    try:
        out, err, rc = wsl_exec(cmd, timeout=timeout_s, quiet_nonzero=True)
    except Exception as exc:  # noqa: BLE001 - doctor never raises
        return {"ok": False, "error": str(exc)}
    if rc != 0:
        return {"ok": False, "error": err or f"metadata probe rc={rc}"}
    try:
        result = json.loads(str(out or "").strip().splitlines()[-1])
    except (IndexError, TypeError, ValueError, json.JSONDecodeError) as exc:
        return {"ok": False, "error": f"invalid metadata probe output: {exc}"}
    return result if isinstance(result, dict) else {
        "ok": False,
        "error": "invalid metadata probe result",
    }


def build_doctor_report():
    checks = []

    failed = getattr(_ctx, "failed_modules", None) if _ctx else None
    degraded = getattr(_ctx, "degraded", None) if _ctx else None
    checks.append(_doctor_check(
        "bridge",
        "fail" if failed else ("warn" if degraded else "ok"),
        "Bridge is running" if not failed else "Bridge has failed modules",
        details={
            "uptime_s": round(time.time() - _start_time, 1),
            "port": PORT,
            "distro": DISTRO,
            "in_wsl": IN_WSL,
            "failed_modules": list(failed or []),
            "degraded": dict(degraded or {}),
        },
        action="Inspect /api/health and bridge.log for failed modules." if failed else "",
    ))

    loading_endpoints = _active_loading_fleet_snapshot()
    if loading_endpoints:
        checks.append(_doctor_check(
            "cold_load_probe_throttle",
            "ok",
            "Full recovery probes skipped while a model load is active",
            details={
                "reason": (
                    "Avoid WSL/GPU/filesystem probe pressure during cold model load"
                ),
                "loading_endpoints": loading_endpoints,
            },
        ))
        checks.append(_doctor_check(
            "fleet",
            "warn",
            f"{len(loading_endpoints)} endpoint(s), "
            f"{len(loading_endpoints)} loading, 0 error",
            details={"endpoints": loading_endpoints},
            action="Wait for the active model load to finish or fail cleanly.",
        ))
        checks.append(_load_trip_guard_check())
        return _doctor_report_from_checks(checks)

    busy = _bridge_busy_snapshot()
    if busy.get("active"):
        checks.append(_doctor_check(
            "active_work_probe_throttle",
            "ok",
            "Full recovery probes skipped while bridge work is active",
            details={
                "reason": (
                    "Avoid WSL/GPU/filesystem probe pressure during active "
                    "agent chat, model browser scans, downloads, or lifecycle work"
                ),
                "busy": busy,
            },
        ))
        checks.append(_doctor_check(
            "fleet",
            "ok",
            "Fleet check skipped during active bridge work",
            details={"busy": busy},
            action="Wait for the active bridge work to settle before deep recovery checks.",
        ))
        checks.append(_load_trip_guard_check())
        return _doctor_report_from_checks(checks)

    try:
        probe_timeout = float(os.environ.get("TQ_DOCTOR_WSL_PROBE_TIMEOUT_S", "8"))
    except ValueError:
        probe_timeout = 8.0
    wsl_t0 = time.perf_counter()
    try:
        wsl_out, wsl_err, wsl_rc = wsl_exec(
            "printf tq-wsl-ok",
            timeout=probe_timeout,
            quiet_nonzero=True,
        )
    except Exception as e:  # noqa: BLE001 - doctor must not crash
        wsl_out, wsl_err, wsl_rc = "", str(e), -1
    wsl_elapsed_ms = int((time.perf_counter() - wsl_t0) * 1000)
    wsl_ok = wsl_rc == 0 and wsl_out == "tq-wsl-ok"
    wsl_status = "ok" if wsl_ok else "fail"
    checks.append(_doctor_check(
        "wsl_exec",
        wsl_status,
        (
            f"WSL command dispatch responded in {wsl_elapsed_ms}ms"
            if wsl_ok else
            f"WSL command dispatch failed or timed out in {wsl_elapsed_ms}ms"
        ),
        details={
            "in_wsl": IN_WSL,
            "distro": DISTRO,
            "timeout_s": probe_timeout,
            "code": wsl_rc,
            "stdout": wsl_out[-200:],
            "stderr": wsl_err[-500:],
            "elapsed_ms": wsl_elapsed_ms,
        },
        action=(
            "Run recovery; if this stays failed, the Windows WSL host may need reset."
            if not wsl_ok else ""
        ),
    ))

    cache_env = app_cache_env()
    cache_bad_paths = [
        f"{k}={v}" for k, v in cache_env.items()
        if "\\" in v or not str(v).startswith("/")
    ]
    cache_dirs_ok = ensure_app_cache_dirs(timeout=5)
    cache_info = _path_probe(app_cache_path()) if cache_dirs_ok else {
        "path": app_cache_path(), "exists": False, "writable": False,
    }
    cache_status = "ok"
    cache_summary = "App cache containment is enabled"
    cache_action = ""
    if not app_cache_containment_enabled():
        cache_status = "warn"
        cache_summary = "App cache containment is disabled"
        cache_action = "Leave TQ_APP_CACHE_CONTAINMENT=1 unless debugging external caches."
    elif cache_bad_paths or not cache_dirs_ok or not cache_info.get("writable"):
        cache_status = "fail"
        cache_summary = "App cache containment is misconfigured"
        cache_action = "Fix TQ_APP_CACHE_DIR permissions or path syntax before loading models."
    checks.append(_doctor_check(
        "app_cache",
        cache_status,
        cache_summary,
        details={
            "root": APP_CACHE_DIR,
            "effective_root": app_cache_path(),
            "env": cache_env,
            "bad_paths": cache_bad_paths,
            "dir_count": len(app_cache_dirs()),
            "root_probe": cache_info,
        },
        action=cache_action,
    ))

    models_info = _path_probe(MODELS_DIR)
    models_status = "ok" if models_info.get("writable") else "fail"
    if models_status == "ok" and models_info.get("free_mb", 0) < 20 * 1024:
        models_status = "warn"
    top_level = _listdir_sample(MODELS_DIR)
    checks.append(_doctor_check(
        "models_dir",
        models_status,
        f"Models directory is {'writable' if models_info.get('writable') else 'not writable'}",
        details={**models_info, "sample_entries": top_level},
        action="Free disk space or fix /opt/models permissions." if models_status != "ok" else "",
    ))

    mem = _meminfo_mb()
    if mem:
        budget = mem.get("MemAvailable", 0) + mem.get("SwapFree", 0) // 2
        if budget < 12 * 1024:
            mem_status = "fail"
        elif budget < 32 * 1024:
            mem_status = "warn"
        else:
            mem_status = "ok"
        checks.append(_doctor_check(
            "host_memory",
            mem_status,
            f"Available+half-swap budget is ~{budget} MiB",
            details={**mem, "preflight_budget_mb": budget,
                     "windows_pagefile_visible": False},
            action=(
                "Free host RAM or increase Windows pagefile before huge ctx/seq loads."
                if mem_status != "ok" else ""
            ),
        ))
    else:
        checks.append(_doctor_check(
            "host_memory",
            "warn",
            "Host memory budget is unavailable from this process",
            details={"windows_pagefile_visible": False},
            action="Run from WSL or rely on load-time host-memory preflight.",
        ))

    try:
        gpus = detect_gpus(fresh=True)
    except Exception as e:  # noqa: BLE001 - doctor must not crash
        gpus = []
        gpu_error = str(e)
    else:
        gpu_error = ""
    checks.append(_doctor_check(
        "gpu",
        "ok" if gpus else "fail",
        f"{len(gpus)} NVIDIA GPU(s) detected" if gpus else "No NVIDIA GPUs detected",
        details={"gpus": gpus, "error": gpu_error},
        action="Check NVIDIA driver / WSL CUDA passthrough." if not gpus else "",
    ))

    if os.environ.get("TQ_DOCTOR_DIRECT_CUDA_PROBE", "0").strip().lower() in {"1", "true", "yes", "on"}:
        cuda_out, cuda_err, cuda_rc = wsl_exec(
            "nvidia-smi -L",
            timeout=8,
            quiet_nonzero=True,
        )
        cuda_text = "\n".join(
            part.strip()
            for part in (cuda_out, cuda_err)
            if str(part or "").strip()
        )
        if len(cuda_text) > 1200:
            cuda_text = cuda_text[:1200] + "..."
    else:
        cuda_rc = 0 if gpus else -1
        cuda_text = "Derived from cached GPU detection; direct nvidia-smi -L probe disabled."
    cuda_ok = cuda_rc == 0 and (gpus or "NVIDIA" in cuda_text)
    checks.append(_doctor_check(
        "wsl_cuda",
        "ok" if cuda_ok else "fail",
        (
            "WSL CUDA passthrough is available"
            if cuda_ok
            else "WSL CUDA passthrough is not usable"
        ),
        details={"rc": cuda_rc, "output": cuda_text},
        action=(
            "Run wsl --shutdown and retry. If nvidia-smi reports a lost GPU, "
            "reboot Windows before loading models."
            if not cuda_ok
            else ""
        ),
    ))

    binaries = {
        "llama_stock": _binary_probe("/opt/llama-stock/build/bin/llama-server"),
        "llama_buun": _binary_probe("/opt/llama-buun/build/bin/llama-server"),
        "llama_rotor": _binary_probe("/opt/llama-rotor/build/bin/llama-server"),
        "llama_prism": _binary_probe("/opt/llama-prism/build/bin/llama-server"),
        "vllm": _binary_probe("/opt/tq-python/bin/vllm"),
    }
    any_engine = any(v.get("executable") for v in binaries.values())
    missing = [k for k, v in binaries.items() if not v.get("executable")]
    checks.append(_doctor_check(
        "engine_binaries",
        "ok" if not missing else ("warn" if any_engine else "fail"),
        "Engine binaries are present" if not missing else f"Missing/non-executable: {', '.join(missing)}",
        details=binaries,
        action="Run the app update/build flow for missing engines." if missing else "",
    ))
    vllm_runtime = (
        _vllm_runtime_probe()
        if binaries["vllm"].get("executable")
        else {"ok": False, "error": "vLLM launcher is unavailable"}
    )
    checks.append(_doctor_check(
        "vllm_runtime",
        "ok" if vllm_runtime.get("ok") else "warn",
        (
            "vLLM Python dependencies are compatible"
            if vllm_runtime.get("ok")
            else "vLLM Python runtime is not ready"
        ),
        details=vllm_runtime,
        action=(
            "Run the vLLM setup/update flow before loading a vLLM model."
            if not vllm_runtime.get("ok") else ""
        ),
    ))

    try:
        from shared.fleet_controller import list_fleet
        fleet = list_fleet()
    except Exception as e:  # noqa: BLE001
        fleet = {"error": str(e), "endpoints": []}
    endpoints = fleet.get("endpoints") or []
    loading = [e for e in endpoints if e.get("status") == "loading"]
    errored = [e for e in endpoints if e.get("status") == "error"]
    fleet_status = "ok"
    if errored:
        fleet_status = "fail"
    elif loading:
        fleet_status = "warn"
    checks.append(_doctor_check(
        "fleet",
        fleet_status,
        f"{len(endpoints)} endpoint(s), {len(loading)} loading, {len(errored)} error",
        details={"endpoints": endpoints},
        action="Review fleet last_log_line and unload/reload failed endpoints." if fleet_status != "ok" else "",
    ))

    checks.append(_load_trip_guard_check())

    try:
        from shared import hub
        acquired = hub._downloads_lock.acquire(timeout=1.0)
        if not acquired:
            dls = {"warning": "downloads lock busy; skipped live download snapshot"}
            active = []
            downloads_status = "warn"
            downloads_summary = "Download state lock is busy"
            downloads_action = "Wait for active download bookkeeping to settle before heavy model loads."
        else:
            try:
                dls = {
                    k: {
                        "status": v.get("status"),
                        "file": v.get("file"),
                        "dest": v.get("dest"),
                        "progress": v.get("progress"),
                    }
                    for k, v in hub.downloads.items()
                }
            finally:
                hub._downloads_lock.release()
            active = [k for k, v in dls.items()
                      if v.get("status") in ("queued", "downloading")]
            downloads_status = "warn" if active else "ok"
            downloads_summary = (
                f"{len(active)} active download(s)" if active else "No active downloads"
            )
            downloads_action = "Wait for downloads to finish before heavy model loads." if active else ""
    except Exception as e:  # noqa: BLE001
        dls = {"error": str(e)}
        active = []
        downloads_status = "warn"
        downloads_summary = "Download state is unavailable"
        downloads_action = "Check hub/download logs before heavy model loads."
    checks.append(_doctor_check(
        "downloads",
        downloads_status,
        downloads_summary,
        details={"downloads": dls},
        action=downloads_action,
    ))

    watchdog = {
        "watchdog": _pidfile_probe(os.path.join(LOG_DIR, "watchdog.pid"), "bridge_watchdog.py"),
        "bridge": _pidfile_probe(os.path.join(LOG_DIR, "bridge.pid"), "bridge.py"),
    }
    stale = [k for k, v in watchdog.items()
             if v.get("exists") and not v.get("live")]
    missing = [k for k, v in watchdog.items() if not v.get("exists")]
    if not IN_WSL and watchdog["bridge"].get("live"):
        missing = [name for name in missing if name != "watchdog"]
    watchdog_status = "warn" if stale or missing else "ok"
    watchdog_summary = "Watchdog pidfiles look current"
    if stale:
        watchdog_summary = f"Possibly stale pidfile(s): {', '.join(stale)}"
    elif missing:
        watchdog_summary = f"Missing pidfile(s): {', '.join(missing)}"
    checks.append(_doctor_check(
        "watchdog_pidfiles",
        watchdog_status,
        watchdog_summary,
        details={"log_dir": LOG_DIR, **watchdog},
        action="Restart through the normal launcher so watchdog/bridge pidfiles are refreshed." if watchdog_status != "ok" else "",
    ))

    summary = {
        "fail": sum(1 for c in checks if c["status"] == "fail"),
        "warn": sum(1 for c in checks if c["status"] == "warn"),
        "ok": sum(1 for c in checks if c["status"] == "ok"),
    }
    overall = "fail" if summary["fail"] else ("warn" if summary["warn"] else "ok")
    return {
        "ok": overall == "ok",
        "status": overall,
        "summary": summary,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "checks": checks,
    }


def handle_doctor(handler, path, qs):
    handler._json(build_doctor_report())


def handle_recovery_status(handler, path, qs):
    if os.environ.get("TQ_DISABLE_RECOVERY_PROBES", "").strip().lower() in {
        "1", "true", "yes", "on",
    }:
        from shared import recovery
        handler._json({
            "ok": True,
            "active": False,
            "layer": "healthy",
            "reason": "recovery probes disabled by env",
            "classification": {
                "layer": "healthy",
                "reason": "recovery probes disabled by env",
                "failing_checks": [],
                "warning_checks": [],
                "loading_endpoints": 0,
                "errored_endpoints": 0,
            },
            "heavy_preflight": {"ok": True, "status": "ok", "blocking": [], "warnings": []},
            "history": [],
            "last_recovery": {},
            "host_recovery_supported": not recovery.IN_WSL if hasattr(recovery, "IN_WSL") else False,
            "host_recovery_note": "recovery probes disabled by env",
            "distro": DISTRO,
            "log_dir": LOG_DIR,
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "skipped": "TQ_DISABLE_RECOVERY_PROBES=1",
        })
        return
    from shared import recovery
    report = build_doctor_report()
    handler._json(recovery.build_status(report))


def handle_recovery_preflight(handler, path, qs):
    if os.environ.get("TQ_DISABLE_RECOVERY_PROBES", "").strip().lower() in {
        "1", "true", "yes", "on",
    }:
        handler._json({
            "ok": True,
            "label": "heavy load",
            "score": 100,
            "status": "ok",
            "classification": {
                "layer": "healthy",
                "reason": "recovery probes disabled by env",
                "failing_checks": [],
                "warning_checks": [],
                "loading_endpoints": 0,
                "errored_endpoints": 0,
            },
            "blocking": [],
            "warnings": [],
            "skipped": "TQ_DISABLE_RECOVERY_PROBES=1",
        })
        return
    from shared import recovery
    label = "heavy load"
    try:
        raw_label = qs.get("label", [label])[0]
        if raw_label:
            label = str(raw_label)[:80]
    except Exception:
        pass
    report = build_doctor_report()
    handler._json(recovery.heavy_preflight(report, label=label))


def handle_recover(handler, path, qs, body=None):
    from shared import recovery
    body = body or {}
    reason = str(body.get("reason") or "manual")[:120]
    handler._json(recovery.recover(
        reason=reason,
        doctor_builder=build_doctor_report,
    ))


def handle_presets_get(handler, path, qs):
    try:
        handler._json(read_presets())
    except (OSError, ValueError, TypeError) as exc:
        log.error("PRESETS read failed: %s", exc)
        handler._json({"error": "Failed to read presets"}, 500)


def handle_presets_save(handler, path, qs, body=None):
    body = body or {}
    updates = body.get("presets", {})
    if not isinstance(updates, dict):
        handler._json({"error": "'presets' must be an object"}, 400)
        return
    try:
        merge_presets(updates)
    except ValueError as e:
        handler._json({"error": str(e)}, 400)
        return
    except Exception as e:
        log.error("PRESETS save failed: %s", e)
        handler._json({"error": "Failed to save presets"}, 500)
        return
    presets_file = os.path.join(_script_dir, "presets.json")
    log.info("PRESETS saved (%d bytes)", os.path.getsize(presets_file))
    handler._json({"ok": True})


# Tightened exec allowlist -- whitelist the executable name, not a prefix
import shlex as _shlex

_EXEC_ALLOWED_CMDS = frozenset({
    "nvidia-smi", "df", "du", "free", "uname", "uptime",
    "ps", "top", "ss", "ip", "pip", "pip3", "echo",
})
# BGA-01: bare ``$`` (variable expansion), globs and brace-expansion are now
# blocked too. Even though the handler runs argv WITHOUT a shell (so these
# wouldn't expand anyway), rejecting them keeps the contract explicit and
# defends against any future code path that re-introduces a shell.
_EXEC_BLOCKED_CHARS = ('`', '$', '>', '<', '|', '&', '\n', '\r', ';',
                       '*', '?', '{', '}', '~', '\t')

# Phase 8.1: exec handler timeout caps env-backed.
#   TQ_EXEC_DEFAULT_TIMEOUT — timeout when body omits ``timeout`` (default 30).
#   TQ_EXEC_MAX_TIMEOUT     — ceiling applied via min() (default 60).
_EXEC_DEFAULT_TIMEOUT = int(os.environ.get("TQ_EXEC_DEFAULT_TIMEOUT", "30"))
_EXEC_MAX_TIMEOUT = int(os.environ.get("TQ_EXEC_MAX_TIMEOUT", "60"))


def handle_exec(handler, path, qs, body=None):
    cmd = body.get("cmd", "")
    timeout = min(body.get("timeout", _EXEC_DEFAULT_TIMEOUT), _EXEC_MAX_TIMEOUT)

    if not cmd or not cmd.strip():
        handler._json({"error": "Empty command"}, 400)
        return

    cmd_stripped = cmd.strip()

    # Block shell metacharacters first
    if any(c in cmd_stripped for c in _EXEC_BLOCKED_CHARS):
        handler._json({"error": "Shell operators not allowed"}, 403)
        return

    # Parse to extract the actual executable, not just prefix match
    try:
        tokens = _shlex.split(cmd_stripped)
    except ValueError:
        handler._json({"error": "Malformed command"}, 400)
        return
    if not tokens:
        handler._json({"error": "Empty command"}, 400)
        return

    # Resolve real binary path to prevent symlink bypass
    import shutil
    raw_executable = tokens[0]
    resolved = shutil.which(raw_executable)
    if resolved:
        resolved = os.path.realpath(resolved)
        executable = os.path.basename(resolved)
    else:
        executable = raw_executable.split("/")[-1]
    if executable not in _EXEC_ALLOWED_CMDS:
        handler._json({"error": f"Command '{executable}' not allowed. Only read-only diagnostic commands are permitted."}, 403)
        return

    # Restrict pip/pip3 to read-only subcommands (prevent `pip install <malware>`)
    if executable in ("pip", "pip3"):
        _PIP_SAFE = {"show", "list", "freeze", "check", "--version"}
        subcmd = tokens[1] if len(tokens) > 1 else ""
        if subcmd not in _PIP_SAFE:
            handler._json({"error": f"Only read-only pip subcommands are allowed ({', '.join(sorted(_PIP_SAFE))})"}, 403)
            return

    # BGA-01: run the parsed argv directly with NO shell (``wsl -e``) so a
    # value like ``echo $TQ_AUTH_TOKEN`` is taken literally and cannot expand
    # the bridge's secret env into the response. (Previously ``wsl_exec`` ran
    # the raw string through ``bash -c`` with the inherited environment.)
    stdout, stderr, code = wsl_exec_args(tokens, timeout=timeout)
    handler._json({"stdout": stdout, "stderr": stderr, "exit_code": code})


def handle_shutdown(handler, path, qs, body=None):
    """POST /api/shutdown -- route through the unified shutdown path in bridge.py.
    The handler is wired onto _ctx.shutdown_handler during __main__ setup."""
    log.info("SHUTDOWN requested via HTTP")
    handler._json({"ok": True})
    try:
        handler.wfile.flush()
    except Exception:
        pass

    shutdown_fn = getattr(_ctx, "shutdown_handler", None) if _ctx else None
    if not shutdown_fn:
        log.error("SHUTDOWN handler not wired on BridgeContext; ignoring request")
        return
    # Non-daemon so the interpreter waits for cleanup (kill_all_services,
    # thread pool drain, memory store close) before exiting.
    threading.Thread(
        target=shutdown_fn, args=("HTTP",),
        daemon=False, name="http-shutdown",
    ).start()


# -- Static file serving for CSS/JS --
_STATIC_TYPES = {
    '.css': 'text/css',
    '.js': 'application/javascript',
    '.svg': 'image/svg+xml',
    '.png': 'image/png',
    '.ico': 'image/x-icon',
}

def handle_static(handler, path, qs):
    """Serve static files (CSS, JS) from the app directory."""
    import posixpath
    clean = posixpath.normpath(path.lstrip('/'))
    if '..' in clean or clean.startswith('/'):
        handler.send_error(403)
        return
    ext = os.path.splitext(clean)[1].lower()
    if ext not in _STATIC_TYPES:
        handler.send_error(403)
        return
    filepath = os.path.join(_script_dir, clean)
    # Resolve symlinks and verify path stays inside _script_dir
    real = os.path.realpath(filepath)
    real_base = os.path.realpath(_script_dir)
    if not real.startswith(real_base + os.sep) and real != real_base:
        handler.send_error(403)
        return
    if not os.path.isfile(real):
        handler.send_error(404)
        return
    handler.send_response(200)
    handler.send_header("Content-Type", _STATIC_TYPES[ext])
    handler._send_cors()
    handler.send_header("Cache-Control", "max-age=3600")
    handler.end_headers()
    with open(real, "rb") as f:
        handler.wfile.write(f.read())


# -- TurboQuant info endpoints (used by UI for cache type details) --

def handle_tq_methods(handler, path, qs):
    """GET /api/tq/methods -- list available cache methods with metadata."""
    try:
        from multi_turboquant.config import (
            CacheMethod, METHOD_BITS, METHOD_COMPRESSION,
            CALIBRATION_REQUIRED, METHOD_FAMILIES, SUPPORTED_HEAD_DIMS,
        )
        methods = []
        for m in CacheMethod:
            methods.append({
                "id": m.value,
                "family": METHOD_FAMILIES[m].value,
                "bits": METHOD_BITS.get(m, 16),
                "compression": round(METHOD_COMPRESSION.get(m, 1.0), 1),
                "calibration": m in CALIBRATION_REQUIRED,
                "head_dims": list(SUPPORTED_HEAD_DIMS.get(METHOD_FAMILIES[m], {128})),
            })
        handler._json({"available": True, "methods": methods})
    except ImportError:
        handler._json({"available": False, "methods": [],
                       "reason": "multi_turboquant package not installed"})


def handle_tq_plan(handler, path, qs, body=None):
    """POST /api/tq/plan -- capacity planning for multi-agent deployment."""
    try:
        from multi_turboquant import plan_agents

        gpus_input = body.get("gpus")
        if not gpus_input:
            detected = detect_gpus()
            gpus_input = [{"name": g["name"], "vram_gb": g["vram_total"] / 1024} for g in detected]

        result = plan_agents(
            gpus=gpus_input,
            model_params_b=body.get("model_params_b", 8),
            model_quant=body.get("model_quant", "Q4_K_M"),
            desired_agents=body.get("desired_agents", 4),
            desired_context=body.get("desired_context", 8192),
        )
        plan_payload = result.to_dict()
        plan_payload["available"] = True
        handler._json(plan_payload)
    except ImportError:
        handler._json({"available": False,
                       "reason": "multi_turboquant package not installed"})
    except Exception as e:
        log.error("TQ plan error: %s", e)
        handler._json({"error": str(e)}, 400)


def handle_tq_presets(handler, path, qs):
    """GET /api/tq/presets -- named presets with descriptions."""
    try:
        from multi_turboquant import list_presets, get_preset
        presets = []
        for name, desc in list_presets().items():
            config = get_preset(name)
            presets.append({
                "name": name,
                "description": desc,
                "k_method": config.k_method.value,
                "v_method": config.v_method.value,
                "is_symmetric": config.is_symmetric,
                "is_k_only": config.is_k_only,
            })
        handler._json({"available": True, "presets": presets})
    except ImportError:
        handler._json({"available": False, "presets": [],
                       "reason": "multi_turboquant package not installed"})


# -- Registration --

def handle_model_inspect(handler, path, qs):
    """GET /api/models/inspect?path=/opt/models/foo[.gguf|dir]

    Returns unified capability info (format, arch, params, quant, ctx,
    head dims, supported KV-cache types per engine, warnings, blocks).
    The UI uses the response to repopulate cache-type dropdowns and clamp
    the context slider to ``native_ctx``.
    """
    model_path = (qs.get("path") or [""])[0]
    if not model_path:
        handler._json({"error": "missing required query param: path"}, 400)
        return
    # Audit F-09 hardening 2026-04-26: route through the same realpath-
    # based validator used by the model browser so the inspector's
    # accepted-path surface matches the browser's. Without this, a
    # caller could inspect paths the browser would refuse to list.
    try:
        from shared.model_browser import validate_path as _validate_model_path
        validated = _validate_model_path(model_path)
    except Exception:
        validated = None
    if validated is None:
        handler._json({"error": "path not allowed",
                        "path": model_path}, 403)
        return
    model_path = validated
    # Import lazily so a parser bug can't stop bridge startup.
    try:
        from shared.model_inspector import inspect as _inspect
    except Exception as e:
        handler._json({"error": f"inspector unavailable: {e}"}, 500)
        return
    try:
        caps = _inspect(model_path)
    except FileNotFoundError:
        handler._json({"error": "path not found", "path": model_path}, 404)
        return
    except Exception as e:
        log.warning("MODEL INSPECT failed path=%s err=%s", model_path, e)
        handler._json({"error": f"inspect failed: {e}", "path": model_path}, 500)
        return
    handler._json(caps.to_dict())


def handle_docs_list(handler, path, qs):
    """GET /api/system/docs — Wave 4 (2026-04-30).

    Lists in-tree markdown documentation under ``docs/`` so the UI
    can render an in-app help reader. Returns ``[{name, size}]``.
    Read-only — no path traversal allowed; only filenames inside the
    docs/ folder are surfaced.
    """
    import os as _os
    here = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    docs_dir = _os.path.join(here, "docs")
    if not _os.path.isdir(docs_dir):
        handler._json({"docs": []})
        return
    out = []
    try:
        for name in sorted(_os.listdir(docs_dir)):
            if not name.lower().endswith(".md"):
                continue
            fpath = _os.path.join(docs_dir, name)
            # Audit fix M6 (2026-04-30): defense in depth — skip
            # symlinks even if they resolve to .md inside the tree.
            # The regex on /get already constrains the request shape;
            # this prevents an operator-planted symlink from leaking
            # /etc/passwd-style content via the directory listing.
            if _os.path.islink(fpath):
                continue
            if not _os.path.isfile(fpath):
                continue
            try:
                size = _os.path.getsize(fpath)
            except OSError:
                size = 0
            out.append({"name": name, "size": size})
    except OSError as e:
        handler._json({"error": f"docs listing failed: {e}"}, 500)
        return
    handler._json({"docs": out, "count": len(out)})


def handle_docs_get(handler, path, qs):
    """GET /api/system/docs/get?name=<filename> — Wave 4 (2026-04-30).

    Returns a single doc's text. The ``name`` is sanitized — no path
    traversal, only basenames. Caps response at 1 MB to keep the UI
    snappy on large docs.
    """
    import os as _os, re as _re
    name = (qs.get("name", [""])[0] or "").strip()
    if not name:
        handler._json({"error": "missing name"}, 400)
        return
    # Only allow plain filenames ending in .md, no separators.
    if not _re.match(r"^[A-Za-z0-9_\-]+\.md$", name):
        handler._json({"error": "invalid doc name"}, 400)
        return
    here = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
    fpath = _os.path.join(here, "docs", name)
    # Audit fix M6 (2026-04-30): refuse symlinks. Without this, an
    # operator-planted symlink in docs/ pointing to /etc/passwd or any
    # other on-disk file would be served. The regex on `name` already
    # constrains it to a flat filename, but symlinks break the
    # "stays within docs/" invariant.
    if _os.path.islink(fpath):
        handler._json({"error": "symlinks not allowed in docs/"}, 400)
        return
    if not _os.path.isfile(fpath):
        handler._json({"error": "not found", "name": name}, 404)
        return
    try:
        size = _os.path.getsize(fpath)
        if size > 1024 * 1024:
            handler._json({"error": "doc too large to render", "size": size}, 413)
            return
        with open(fpath, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
    except OSError as e:
        handler._json({"error": f"read failed: {e}"}, 500)
        return
    handler._json({"name": name, "size": size, "content": content})


def register(ctx):
    global _ctx
    _ctx = ctx
    return {
        "GET": {
            "/": handle_ui,
            "/ui": handle_ui,
            "/favicon.ico": handle_favicon,
            "/api/gpus": handle_gpus,
            "/api/gpus/stream": handle_gpus_stream,
            "/api/ports/used": handle_ports_used,
            "/api/live": handle_live,
            "/api/health": handle_health,
            "/api/system/doctor": handle_doctor,
            "/api/system/recovery": handle_recovery_status,
            "/api/system/preflight": handle_recovery_preflight,
            "/api/presets": handle_presets_get,
            "/api/tq/methods": handle_tq_methods,
            "/api/tq/presets": handle_tq_presets,
            "/api/models/inspect": handle_model_inspect,
            "/api/system/docs": handle_docs_list,
            "/api/system/docs/get": handle_docs_get,
            "/static/": handle_static,
        },
        "POST": {
            "/api/presets/save": handle_presets_save,
            "/api/system/recover": handle_recover,
            "/api/shutdown": handle_shutdown,
            "/api/exec": handle_exec,
            "/api/tq/plan": handle_tq_plan,
        },
    }
