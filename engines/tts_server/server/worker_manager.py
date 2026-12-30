"""Worker Manager - Spawns, monitors, and kills worker subprocesses."""

import asyncio
import ctypes
import json
import logging
import os
import re
import signal
import subprocess
import time
import threading
from pathlib import Path

import httpx
from agent_rocko.bounded_subprocess_output import BoundedSubprocessLogFile
from agent_rocko.process_identity import (
    observe_process_identity, observe_unreaped_child_exit, signal_owned_child_group, signal_observed_process,
)
from agent_rocko.speech_worker_resources import (
    SpeechWorkerLaunch, configured_broker, recover_stopped_speech_resources,
)
from agent_rocko.runtime_limits import (
    bounded_native_cpu_launch,
    restore_tts_cpu_pool_origin,
    place_process_in_workload_cgroup,
    release_empty_workload_cache,
)

from config import (
    BASE_DIR, PYTHON_PATH, WORKER_PORT_MIN, WORKER_PORT_MAX,
    WORKER_HEALTH_INTERVAL, WORKER_STARTUP_TIMEOUT,
    WORKER_MAX_HEALTH_FAILURES, WORKER_LOG_DIR, WORKER_DEFAULT_DEVICE,
    LINUX_STATE_ROOT, RUN_DIR, OVERRIDES_DIR, MODEL_OVERRIDE_MAP,
    MODEL_SETUP, app_environment,
)
from model_content import component_content_root, require_observed_runtime_content
from worker_registry import WorkerRegistry, WorkerInfo
from agent_rocko.gpu_inventory import parse_compute_capability
from agent_rocko.tts_engine_registry import TTS_ENGINES
from agent_rocko.tts_placement import normalize_part_placement, plan_speech_load, worker_cpu_millicores
from agent_rocko.tts_precision import normalize_precision

logger = logging.getLogger(__name__)


def _worker_auth_headers() -> dict[str, str]:
    """Return loopback worker authentication headers when configured."""
    token = (
        os.environ.get("AR_TTS_WORKER_TOKEN", "").strip()
        or os.environ.get("AR_WORKER_TOKEN", "").strip()
    )
    return {"X-AR-Worker-Token": token} if token else {}


def model_load_timeout_seconds(model: str) -> float:
    """Load deadline from weight size and a conservative cold-read speed.

    ``AR_MODEL_DISK_MB_S`` (default 60) models slow USB/HDD model volumes; the
    result never drops below the historical 900 s floor.
    """
    entry = TTS_ENGINES.get(model, {})
    weights_gb = float(entry.get("weights_gb") or entry.get("vram_gb") or 0) * 1.2
    try:
        disk_mb_s = max(5.0, float(os.environ.get("AR_MODEL_DISK_MB_S", "60")))
    except ValueError:
        disk_mb_s = 60.0
    return max(900.0, weights_gb * 1024 / disk_mb_s * 2 + 300)


class WorkerManager:
    """Manages the lifecycle of TTS worker subprocesses."""

    _STOP_VERIFY_SECONDS = 5.0
    _DEVICE_CACHE_TTL = 30  # seconds

    def __init__(self, registry: WorkerRegistry | None = None):
        self.registry = registry or WorkerRegistry(WORKER_PORT_MIN, WORKER_PORT_MAX)
        self._health_task: asyncio.Task | None = None
        self._device_cache: list[dict] | None = None
        self._device_cache_time: float = 0.0
        self._device_load_locks: dict[str, threading.Lock] = {}
        self._last_reclaim: dict[str, dict] = {}
        self._resource_recovery_pending = True
        WORKER_LOG_DIR.mkdir(parents=True, exist_ok=True)

    async def spawn_worker(self, model: str, device: str | None = None,
                           precision: str | None = None, *,
                           placement: dict[str, str] | None = None) -> WorkerInfo:
        """Capacity-check and serialize model loads on each GPU."""
        precision = normalize_precision(model, precision)
        placement = normalize_part_placement(model, placement, requested_device=device)
        placement_args = {"placement": placement} if placement is not None else {}
        if placement is not None:
            device = placement[next(iter(placement))]
        # Fail before allocating a port, probing a GPU, opening a log, or
        # spawning Python. Installed optional-component state authorizes the
        # runtime and exact owned-file checks catch deleted/partial content.
        await asyncio.to_thread(require_observed_runtime_content, model)
        if device is None:
            # No explicit device: placement picks the GPU with the most room,
            # or the CPU when no GPU is present or the engine allows fallback.
            plan = await asyncio.to_thread(self.assess_device_capacity, model, None, precision)
            if plan["status"] != "ready":
                raise RuntimeError(plan["reason"])
            device = plan["primary"] or str(WORKER_DEFAULT_DEVICE)
        device = self.normalize_device(str(device))
        for _attempt in range(3):
            plan = await asyncio.to_thread(self.assess_device_capacity, model, device, precision, **placement_args)
            involved = sorted({device, *(d for d in plan.get("placement", {}).values() if d != "cpu")})
            held = []
            try:
                # Sorted, nonblocking acquisition works across the request loop
                # and executor loops without lock-order inversions.
                for item in involved:
                    lock = self._device_load_locks.setdefault(item, threading.Lock())
                    while not lock.acquire(blocking=False):
                        await asyncio.sleep(0.05)
                    held.append(lock)
                admitted = await asyncio.to_thread(self._ensure_device_capacity, model, device, precision, **placement_args)
                if not set(admitted.values()) - {"cpu"} <= set(involved):
                    continue  # memory moved between plans; re-plan under the right locks
                return await self._spawn_worker_unlocked(
                    model, device, None if precision == "auto" else precision, placement=admitted,
                    placement_source="explicit" if placement is not None else "auto")
            finally:
                for lock in reversed(held):
                    lock.release()
        raise RuntimeError("Speech placement kept changing while devices were busy; retry the load.")

    @staticmethod
    def normalize_device(device: str) -> str:
        device = str(device).strip().lower()
        if device == "cuda":
            device = "cuda:0"
        if device != "cpu" and not re.fullmatch(r"cuda:\d+", device):
            raise ValueError("device must be cpu, cuda, or cuda:N")
        return device

    def _ensure_device_capacity(self, model: str, device: str, precision: str | None = None,
                                *, placement: dict[str, str] | None = None) -> dict:
        """Reject a load that cannot leave the safety reserve; return its placement."""
        assessment = self.assess_device_capacity(model, device, precision,
            **({"placement": placement} if placement is not None else {}))
        if assessment["status"] != "ready":
            raise RuntimeError(assessment["reason"])
        return assessment.get("placement") or {}

    def assess_device_capacity(self, model: str, device: str | None,
                               precision: str | None = None, *,
                               placement: dict[str, str] | None = None) -> dict:
        """Observe the common load plan; spawn rechecks under device locks."""
        precision = normalize_precision(model, precision)
        placement = normalize_part_placement(model, placement, requested_device=device)
        needs_cuda = device != "cpu" or any(value.startswith("cuda:") for value in (placement or {}).values())
        devices = self.detect_devices(force_refresh=True) if needs_cuda else []
        reserve_gb = float(os.environ.get("TTS_SERVER_GPU_RESERVE_GB", "1.5"))
        return plan_speech_load(model, device, devices, precision=precision,
                                placement=placement, reserve_gb=reserve_gb)

    async def _spawn_worker_unlocked(self, model: str, device: str | None = None,
                                     precision: str | None = None,
                                     placement: dict[str, str] | None = None,
                                     placement_source: str = "auto") -> WorkerInfo:
        """Spawn a new worker subprocess for the given model.

        Args:
            model: Model identifier (kokoro, xtts, higgs, etc.)
            device: CUDA device string (cuda:0, cuda:1, cpu). Defaults to config.
            precision: Weight precision — "fp32", "fp16", "bf16", or None (auto).
            placement: Optional part -> physical device map from placement.

        Returns:
            WorkerInfo for the spawned worker.

        Raises:
            RuntimeError: If worker fails to start or become ready.
        """
        precision = normalize_precision(model, precision)
        precision = None if precision == "auto" else precision
        device = self.normalize_device(device or WORKER_DEFAULT_DEVICE)
        port = self.registry.allocate_port()
        worker_id = self.registry.next_worker_id(model)

        worker_script = str(BASE_DIR / "tts_worker.py")
        python_exe = str(PYTHON_PATH)

        # Set up environment for the subprocess
        env = os.environ.copy()
        env.update(app_environment())
        component_root = component_content_root(model)
        env["TTS_SERVER_MODELS_DIR"] = str(component_root)
        env["TTS_SERVER_WORKER_SCRIPT"] = str((BASE_DIR / "tts_worker.py").resolve())
        env["PYTHONUNBUFFERED"] = "1"  # flush worker logs immediately

        # Ensure CUDA and nvidia-smi use the same GPU ordering (PCI bus ID).
        # Without this, WSL2 can enumerate GPUs in a different order than
        # nvidia-smi, causing the wrong GPU to be selected.
        env["CUDA_DEVICE_ORDER"] = "PCI_BUS_ID"
        # Reduce CUDA memory fragmentation — expandable segments let PyTorch
        # grow allocations instead of requiring contiguous blocks up front.
        env["PYTORCH_CUDA_ALLOC_CONF"] = "expandable_segments:True"

        # Restrict GPU visibility to the assigned devices, primary first.
        # CUDA_VISIBLE_DEVICES renumbers the visible GPUs from cuda:0, so the
        # --device arg and the part placement are remapped to local indices.
        placement = dict(placement or {})
        visible = [device] if device.startswith("cuda:") else []
        visible += sorted({d for d in placement.values() if d.startswith("cuda:")} - set(visible))
        local = {physical: f"cuda:{index}" for index, physical in enumerate(visible)}
        worker_device = local.get(device, device)
        env["CUDA_VISIBLE_DEVICES"] = ",".join(item.split(":")[1] for item in visible)
        env.pop("TTS_WORKER_PLACEMENT", None)
        if len(set(placement.values())) > 1:
            env["TTS_WORKER_PLACEMENT"] = json.dumps(
                {part: local.get(target, target) for part, target in placement.items()},
                sort_keys=True,
            )
        cpu_millicores = worker_cpu_millicores(placement or {"model": device},
                                               cpu_count=os.cpu_count(), model=model)

        cmd = [
            python_exe, worker_script,
            "--model", model,
            "--port", str(port),
            "--device", worker_device,
        ]
        if precision:
            cmd.extend(["--precision", precision])

        log_file = WORKER_LOG_DIR / f"worker_{worker_id}.log"
        logger.info("Spawning worker %s: model=%s port=%d device=%s "
                    "(CUDA_VISIBLE_DEVICES=%s, worker sees %s)",
                    worker_id, model, port, device,
                    env.get("CUDA_VISIBLE_DEVICES", "all"), worker_device)

        resources = None
        admission_cancelled = threading.Event()
        try:
            launch_options = {}
            extra_devices = tuple(value for value in visible if value != device)
            if extra_devices:
                launch_options["extra_devices"] = extra_devices
            if cpu_millicores != 1000:
                launch_options["cpu_millicores"] = cpu_millicores
            preparation = asyncio.create_task(asyncio.to_thread(
                SpeechWorkerLaunch.prepare, worker_id, device, cancelled=admission_cancelled,
                **launch_options))
            try:
                resources = await asyncio.shield(preparation)
            except asyncio.CancelledError:
                # Admission is bounded but runs in a thread. Do not abandon an
                # admitted ticket merely because the caller cancelled its wait.
                admission_cancelled.set()
                while not preparation.done():
                    try:
                        await asyncio.shield(preparation)
                    except asyncio.CancelledError:
                        continue  # another cancel cannot abandon the thread's ticket
                    except Exception:
                        break
                try:
                    resources = preparation.result()
                except Exception:
                    pass  # retain the original cancellation, before any Popen
                raise
            if resources is not None:
                env.update(resources.environment())
            # Fence the child before importing Torch or loading weights. The
            # gateway remains responsive and each worker keeps its own group.
            cmd, env = bounded_native_cpu_launch(
                cmd, restore_tts_cpu_pool_origin(env),
                cpu_millicores=cpu_millicores, operation_id=worker_id,
            )
            log_monitor = BoundedSubprocessLogFile(log_file)
            log_fh = log_monitor.open_for_child()
            process = subprocess.Popen(
                cmd,
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                env=env,
                cwd=str(BASE_DIR),
                start_new_session=True,  # own process group — killpg catches children
            )
        except BaseException as e:
            self.registry.release_port(port)
            if 'log_fh' in locals():
                log_fh.close()
            if resources is not None:
                resources.not_spawned()
            if isinstance(e, asyncio.CancelledError):
                raise
            raise RuntimeError(f"Failed to launch worker process: {e}") from e

        # Capture the process-group id now, while the main pid is guaranteed
        # alive. start_new_session=True makes the worker its own group leader
        # (pgid == pid). Saving it lets _force_kill reap the whole group even if
        # the main pid later exits before its GPU-holding children.
        try:
            pgid = os.getpgid(process.pid)
        except (OSError, ProcessLookupError):
            pgid = process.pid
        identity = observe_process_identity(
            process.pid, observed_at_ns=max(time.time_ns(), 1)
        )
        worker = WorkerInfo(
            worker_id=worker_id,
            model=model,
            port=port,
            device=device,
            precision=normalize_precision(model, precision),
            placement=placement,
            placement_source=placement_source,
            process=process,
            process_start_token=identity.process_start_token,
            pgid=pgid,
            log_fh=log_fh,
            log_monitor=log_monitor,
            status="starting",
            resource_launch=resources,
        )
        self.registry.register(worker)

        # Wait for worker FastAPI to be up, then load the model
        try:
            if identity.exact_identity is None:
                raise RuntimeError("Failed to establish the exact TTS worker process identity")
            cgroup_result = place_process_in_workload_cgroup(process.pid)
            logger.info("AR workload placement for %s: %s", worker_id, cgroup_result)
            log_monitor.start()
            await self._wait_for_healthy(worker)
            await self._load_model(worker)
        except BaseException as e:
            # asyncio.CancelledError inherits BaseException on current Python.
            # Treat cancellation as a normal teardown path so cancelling a
            # pending API load cannot orphan its process, registry entry, or
            # allocated port.
            if not isinstance(e, asyncio.CancelledError):
                try:
                    with log_file.open("rb") as log_reader:
                        log_reader.seek(0, os.SEEK_END)
                        log_reader.seek(max(0, log_reader.tell() - 8000))
                        log_tail = log_reader.read(8000).decode(
                            "utf-8", errors="replace"
                        )[-2000:]
                    logger.error("Worker %s failed. Log tail:\n%s", worker_id, log_tail)
                except Exception:
                    pass
            await self._force_kill(worker)
            removed = self.registry.unregister(worker_id)
            if removed is not None:
                self.registry.release_port(removed.port)
            if isinstance(e, asyncio.CancelledError):
                raise
            raise RuntimeError(f"Worker {worker_id} failed: {e}") from e

        return worker

    async def _wait_for_healthy(self, worker: WorkerInfo) -> None:
        """Poll worker /health until FastAPI responds (model may not be loaded yet)."""
        url = f"http://127.0.0.1:{worker.port}/health"
        deadline = time.time() + WORKER_STARTUP_TIMEOUT

        async with httpx.AsyncClient(timeout=5.0) as client:
            while time.time() < deadline:
                if worker.process and observe_unreaped_child_exit(worker.process) is not None:
                    raise RuntimeError(
                        f"Worker {worker.worker_id} process exited with code "
                        f"{observe_unreaped_child_exit(worker.process)} during startup"
                    )

                try:
                    headers = _worker_auth_headers()
                    resp = await client.get(url, **({"headers": headers} if headers else {}))
                    if resp.status_code == 200:
                        try:
                            data = resp.json()
                        except Exception:
                            data = {}
                        expected_pid = worker.process.pid if worker.process else 0
                        actual_pid = int(data.get("pid") or 0)
                        if data.get("model") == worker.model and actual_pid == expected_pid:
                            logger.info("Worker %s FastAPI is up (pid=%d)",
                                        worker.worker_id, expected_pid)
                            return
                        logger.warning(
                            "Ignoring non-matching service on worker port %d "
                            "(expected model=%s pid=%d, got model=%s pid=%s)",
                            worker.port, worker.model, expected_pid,
                            data.get("model"), data.get("pid"),
                        )
                    if resp.status_code >= 500:
                        raise RuntimeError(
                            f"Worker {worker.worker_id} returned {resp.status_code} during startup"
                        )
                except (httpx.ConnectError, httpx.ReadTimeout, httpx.ConnectTimeout):
                    pass

                await asyncio.sleep(1.0)

        raise RuntimeError(
            f"Worker {worker.worker_id} FastAPI did not start within "
            f"{WORKER_STARTUP_TIMEOUT}s"
        )

    async def _load_model(self, worker: WorkerInfo) -> None:
        """Call POST /load on the worker to load the model into memory."""
        load_url = f"http://127.0.0.1:{worker.port}/load"
        health_url = f"http://127.0.0.1:{worker.port}/health"

        self.registry.mark_loading(worker.worker_id)
        logger.info("Loading model on worker %s ...", worker.worker_id)

        # /load blocks until the model is fully loaded. Cold reads from slow
        # disks dominate large loads, so the timeout scales with weight size.
        load_timeout = model_load_timeout_seconds(worker.model)
        async with httpx.AsyncClient(timeout=load_timeout) as client:
            headers = _worker_auth_headers()
            try:
                resp = await client.post(load_url, **({"headers": headers} if headers else {}))
                if resp.status_code != 200:
                    detail = resp.text[:500]
                    logger.error("Worker %s /load failed (%d): %s",
                                 worker.worker_id, resp.status_code, detail)
                    raise RuntimeError(
                        f"Worker {worker.worker_id} /load returned "
                        f"{resp.status_code}: {detail}"
                    )
            except httpx.TimeoutException:
                raise RuntimeError(
                    f"Worker {worker.worker_id} model load timed out ({load_timeout:.0f}s)"
                )

            # Confirm health reports ready
            try:
                resp = await client.get(health_url, **({"headers": headers} if headers else {}))
                if resp.status_code == 200:
                    data = resp.json()
                    worker.vram_used_mb = data.get("vram_used_mb", 0)
                    worker.vram_total_mb = data.get("vram_total_mb", 0)
            except Exception:
                pass

        self.registry.mark_ready(worker.worker_id)
        self.registry.update_health(worker.worker_id,
                                     vram_used_mb=worker.vram_used_mb,
                                     vram_total_mb=worker.vram_total_mb)
        logger.info("Worker %s model loaded and ready", worker.worker_id)

    async def kill_worker(self, worker_id: str) -> bool:
        """Gracefully stop and remove a worker.

        Returns True if worker was found and killed.
        """
        worker = self.registry.get(worker_id)
        if not worker:
            return False

        logger.info("Killing worker %s (port=%d)", worker_id, worker.port)

        # Try graceful unload first
        try:
            headers = _worker_auth_headers()
            async with httpx.AsyncClient(timeout=5.0) as client:
                await client.post(
                    f"http://127.0.0.1:{worker.port}/unload",
                    **({"headers": headers} if headers else {}),
                )
        except Exception:
            pass

        mapped_app_files = self._mapped_app_files(
            worker.process.pid if worker.process else None
        )
        await self._force_kill(worker)
        # Release the port only if this call removed the worker, so a concurrent
        # cleanup path cannot double-release and re-add a port a new worker owns.
        removed = self.registry.unregister(worker_id)
        if removed is not None:
            self.registry.release_port(removed.port)
        self._last_reclaim[worker.model] = await asyncio.to_thread(
            self.reclaim_model_file_cache, worker.model, mapped_app_files
        )
        self._reclaim_memory()
        await asyncio.to_thread(release_empty_workload_cache)
        return True

    @staticmethod
    def _mapped_app_files(pid: int | None) -> set[Path]:
        """Return app-owned files mapped by a worker before it exits."""
        if not pid:
            return set()
        try:
            lines = Path(f"/proc/{pid}/maps").read_text(
                encoding="utf-8", errors="replace"
            ).splitlines()
        except OSError:
            return set()
        result: set[Path] = set()
        app_root = LINUX_STATE_ROOT.resolve(strict=False)
        for line in lines:
            fields = line.split(maxsplit=5)
            if len(fields) < 6:
                continue
            raw = fields[5].removesuffix(" (deleted)")
            if not raw.startswith("/"):
                continue
            path = Path(raw)
            try:
                path.resolve(strict=False).relative_to(app_root)
                if path.is_file():
                    result.add(path)
            except (OSError, ValueError):
                continue
        return result

    @staticmethod
    def _model_cache_roots(model: str) -> list[Path]:
        """Return only storage trees owned by one TTS model."""
        roots: list[Path] = []
        info = MODEL_SETUP.get(model, {})
        model_root = component_content_root(model)
        weights_dir = info.get("weights_dir")
        if weights_dir:
            roots.append(model_root / weights_dir)
        for extra_dir in info.get("extra_weights_dirs", ()):
            roots.append(model_root / str(extra_dir))
        weights_repo = info.get("weights_repo")
        if weights_repo:
            roots.append(
                model_root / "hub" /
                f"models--{str(weights_repo).replace('/', '--')}"
            )
        override = MODEL_OVERRIDE_MAP.get(model)
        if override:
            roots.append(OVERRIDES_DIR / override)
        if model == "whisper":
            roots.append(model_root / "whisper")
        return roots

    def reclaim_model_file_cache(
        self,
        model: str,
        mapped_files: set[Path] | None = None,
    ) -> dict:
        """Advise Linux to evict clean file cache owned by one model.

        This deliberately avoids /proc/sys/vm/drop_caches, which is VM-wide
        under WSL and can evict cache belonging to unrelated Linbox apps.
        Only app-owned files that were mapped by the worker, or files of at
        least 1 MiB under this model's own storage roots, are considered.
        """
        candidates: set[Path] = set(mapped_files or ())
        roots = self._model_cache_roots(model)
        max_files = 4096
        min_tree_file_bytes = 1024 * 1024
        for root in roots:
            if len(candidates) >= max_files:
                break
            try:
                if root.is_file():
                    candidates.add(root)
                    continue
                if not root.is_dir():
                    continue
                for base, _dirs, files in os.walk(root):
                    for name in files:
                        path = Path(base) / name
                        try:
                            if path.stat().st_size >= min_tree_file_bytes:
                                candidates.add(path)
                        except OSError:
                            continue
                        if len(candidates) >= max_files:
                            break
                    if len(candidates) >= max_files:
                        break
            except OSError:
                continue

        advised = 0
        advised_bytes = 0
        errors = 0
        synced = 0
        sync_errors = 0
        advise = getattr(os, "posix_fadvise", None)
        advice = getattr(os, "POSIX_FADV_DONTNEED", None)
        if advise is not None and advice is not None:
            for path in candidates:
                try:
                    size = path.stat().st_size
                    close_on_exec = getattr(os, "O_CLOEXEC", 0)
                    # Fresh model downloads can still have dirty pages after
                    # the writer closes. DONTNEED is only effective for clean
                    # pages, so flush this app-owned file first. Opening it
                    # read/write is required by fsync on Linux; fall back to a
                    # read-only descriptor when permissions do not allow that.
                    can_sync = True
                    try:
                        fd = os.open(path, os.O_RDWR | close_on_exec)
                    except OSError:
                        can_sync = False
                        fd = os.open(path, os.O_RDONLY | close_on_exec)
                    try:
                        if can_sync:
                            try:
                                os.fsync(fd)
                                synced += 1
                            except OSError:
                                sync_errors += 1
                        advise(fd, 0, 0, advice)
                    finally:
                        os.close(fd)
                    advised += 1
                    advised_bytes += size
                except OSError:
                    errors += 1

        result = {
            "strategy": "app_file_fadvise",
            "model": model,
            "files_advised": advised,
            "bytes_advised": advised_bytes,
            "errors": errors,
            "files_synced": synced,
            "sync_errors": sync_errors,
            "vm_wide_drop_caches": False,
        }
        logger.info("Targeted file-cache reclaim for %s: %s", model, result)
        return result

    def last_reclaim(self, model: str) -> dict | None:
        value = self._last_reclaim.get(model)
        return dict(value) if value else None

    async def _force_kill(self, worker: WorkerInfo) -> None:
        await asyncio.to_thread(self._force_kill_sync, worker)

    def _force_kill_sync(self, worker: WorkerInfo) -> None:
        if not worker.cleanup_lock.acquire(blocking=False):
            raise RuntimeError("Speech worker cleanup is already in progress; retry shortly")
        try:
            self._force_kill_owned(worker)
        finally:
            worker.cleanup_lock.release()

    def _force_kill_owned(self, worker: WorkerInfo) -> None:
        """Retire the exact worker; unknown cleanup retains its owner and port."""
        worker.status = "dead"
        process = worker.process
        saved_pgid = worker.pgid
        pid = process.pid if process is not None else saved_pgid
        if process is None and saved_pgid is None:
            self._finish_stopped_worker(worker)
            return
        if worker.process_start_token is None and worker.resource_launch is not None:
            # The child may have bound its ticket after the parent's first
            # observation failed. Trust only that exact ticket and Popen PID.
            bindings = worker.resource_launch.broker.process_bindings(
                lease_id=worker.resource_launch.receipt.lease_id)
            exact = [item for item in bindings if item.pid == pid and item.process_group_id == pid]
            if len(exact) == 1:
                worker.process_start_token = exact[0].process_start_token
        if pid is None or worker.process_start_token is None:
            # A child that died before binding has allocated no model. Popen's
            # exit plus an absent entire session is enough; never signal an
            # unverified or recycled identity to manufacture that proof.
            if process is not None and observe_unreaped_child_exit(process) is not None and saved_pgid == pid:
                process.wait(timeout=0)
                try:
                    os.killpg(saved_pgid, 0)
                except ProcessLookupError:
                    self._finish_stopped_worker(worker)
                    return
            raise RuntimeError("Speech worker cleanup lacks an exact process identity")
        if saved_pgid is not None and saved_pgid != pid:
            raise RuntimeError("Speech worker cleanup lacks its original process group")
        observed = observe_process_identity(pid, observed_at_ns=max(time.time_ns(), 1))
        if observed.state not in {"running", "absent"}:
            raise RuntimeError("Speech worker cleanup cannot observe its exact process")
        reused = observed.state == "running" and observed.process_start_token != worker.process_start_token
        # Never signal a recycled PID/group. If the original leader exited,
        # its saved session group still identifies children needing cleanup.
        if not reused:
            # A retained waitable child pins the original numeric group until
            # signalling ends. A birth read alone cannot prevent PID reuse.
            # An already absent/unowned leader is never numerically signalled.
            if observed.state == "running":
                if process is None or saved_pgid != pid:
                    raise RuntimeError("Speech worker stop lacks retained child ownership")
                try:
                    signal_owned_child_group(process, worker.process_start_token, signal.SIGKILL)
                except (OSError, RuntimeError) as error:
                    raise RuntimeError("Speech worker stop signal could not be safely sent; ownership retained") from error
            if process is not None:
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass  # final observations, not the signal/wait, decide cleanup
        deadline = time.monotonic() + self._STOP_VERIFY_SECONDS
        while True:
            observed = observe_process_identity(pid, observed_at_ns=max(time.time_ns(), 1))
            different_birth = observed.state == "running" and observed.process_start_token != worker.process_start_token
            # Linux keeps a session-leader number allocated while its old group
            # has members. Proven reuse means that original group is gone; a
            # replacement group must neither be signalled nor awaited.
            group_absent = saved_pgid is None or (saved_pgid == pid and different_birth)
            if not group_absent:
                try:
                    os.killpg(saved_pgid, 0)
                except ProcessLookupError:
                    group_absent = True
                except OSError as error:
                    raise RuntimeError("Speech worker group cleanup cannot be confirmed") from error
            process_absent = observed.state == "absent" or different_birth
            if group_absent and process_absent:
                break
            if time.monotonic() >= deadline:
                raise RuntimeError("Speech worker cleanup is incomplete; ownership retained")
            time.sleep(0.05)
        self._finish_stopped_worker(worker)

    def _finish_stopped_worker(self, worker: WorkerInfo) -> None:
        if worker.resource_launch is not None:
            worker.resource_launch.stopped()
        if worker.log_fh:
            worker.log_fh.close()
            worker.log_fh = None
        # A failed monitor stop also keeps the registry/identity/port available
        # for a later cleanup, even though the exact process is already gone.
        if worker.log_monitor is not None:
            worker.log_monitor.stop()
            worker.log_monitor = None
        worker.process = None

    async def kill_all_workers(self) -> int:
        """Kill all active workers in parallel. Returns count killed."""
        workers = self.registry.all_workers()
        if not workers:
            return 0
        results = await asyncio.gather(
            *(self.kill_worker(w.worker_id) for w in workers),
            return_exceptions=True,
        )
        killed = sum(1 for r in results if r is True)
        if killed:
            self._reclaim_memory()
        return killed

    @staticmethod
    def _reclaim_memory():
        """Release arenas owned by the long-lived gateway process."""
        import gc as _gc
        _gc.collect()
        try:
            # Return free arenas held by the long-lived gateway allocator.
            libc = ctypes.CDLL(None)
            trim = getattr(libc, "malloc_trim", None)
            if trim is not None:
                trim(0)
        except (OSError, AttributeError):
            pass

    @staticmethod
    def _pid_matches_this_app_worker(pid: int) -> bool:
        """Require this exact engine script and state namespace, not just a name."""
        try:
            with Path(f"/proc/{pid}/environ").open("rb") as stream:
                raw = stream.read(65_537)
            if len(raw) > 65_536:
                return False
            values = {}
            for item in raw.split(b"\0"):
                key, sep, value = item.partition(b"=")
                if key == b"AR_SPEECH_PARENT_IDENTITY" and sep:
                    # Managed workers retire their entire own session after
                    # gateway loss. Do not kill their lifetime watcher first.
                    return False
                if key in {b"TTS_SERVER_WORKER_SCRIPT", b"TTS_SERVER_RUN_DIR"} and sep:
                    if key in values:
                        return False
                    values[key] = Path(value.decode("utf-8")).resolve()
            return (values.get(b"TTS_SERVER_WORKER_SCRIPT") == (BASE_DIR / "tts_worker.py").resolve()
                    and values.get(b"TTS_SERVER_RUN_DIR") == RUN_DIR.resolve())
        except (OSError, ValueError, UnicodeError):
            return False

    @staticmethod
    def kill_orphan_workers():
        """Bounded cleanup of legacy init-owned workers in this state namespace.

        Each matching process is pinned with pidfd before its ownership metadata
        is rechecked. No numeric group signal, command-name fallback or live
        gateway's child is used. Missing proof leaves ownership for recovery.
        """
        if os.name != "posix":
            return
        def is_owned(pid):
            try:
                with Path(f"/proc/{pid}/status").open("rb") as stream:
                    status = stream.read(16_385)
                if len(status) > 16_384:
                    return False
                parent = next((line.split()[1] for line in status.splitlines() if line.startswith(b"PPid:")), None)
                return parent == b"1" and WorkerManager._pid_matches_this_app_worker(pid)
            except (OSError, ValueError, IndexError):
                return False
        deadline = time.monotonic() + 2
        try:
            for _pass in range(2):
                for index, entry in enumerate(Path("/proc").iterdir()):
                    if index >= 4096 or time.monotonic() >= deadline:
                        logger.warning("Speech orphan scan bounded; remaining owners await recovery")
                        break
                    if not entry.name.isdigit():
                        continue
                    pid = int(entry.name)
                    if not is_owned(pid):
                        continue
                    observed = observe_process_identity(pid, observed_at_ns=max(time.time_ns(), 1))
                    if observed.exact_identity is None:
                        continue
                    try:
                        if signal_observed_process(pid, observed.process_start_token, signal.SIGKILL, is_owned=is_owned):
                            logger.warning("Stopped exact legacy Speech orphan pid=%d", pid)
                    except (OSError, RuntimeError):
                        logger.warning("Speech orphan pid=%d needs verified cleanup", pid)
                if time.monotonic() >= deadline:
                    break
                time.sleep(.025)  # allow killed legacy parents to release their children
        except OSError:
            logger.warning("Speech orphan scan unavailable; ownership retained")

    async def scale_model(self, model: str, count: int,
                          device: str | None = None) -> list[WorkerInfo]:
        """Ensure `count` automatic workers on this device; retain custom workers.

        Args:
            model: Model identifier.
            count: Desired number of workers.
            device: GPU device. If None, uses default.

        Returns:
            List of all workers for this model on this device after scaling.
        """
        device = str(device or WORKER_DEFAULT_DEVICE)

        # Get current workers for this model on this device
        current = [w for w in self.registry.workers_for_model(model)
                   if w.device == device and w.status != "dead" and getattr(w, "placement_source", "auto") != "explicit"]
        current_count = len(current)

        if current_count < count:
            # Spawn more
            for _ in range(count - current_count):
                await self.spawn_worker(model, device)
        elif current_count > count:
            # Kill excess (kill most recent first)
            to_kill = current[count:]
            for w in to_kill:
                await self.kill_worker(w.worker_id)

        return [w for w in self.registry.workers_for_model(model)
                if w.device == device and w.status != "dead" and getattr(w, "placement_source", "auto") != "explicit"]

    async def _cleanup_dead_worker(self, worker: WorkerInfo) -> None:
        await asyncio.to_thread(self.cleanup_worker_sync, worker)

    def cleanup_worker_sync(self, worker: WorkerInfo) -> None:
        """One terminal path for health, timeout, shutdown and owned resources."""
        logger.info("Cleaning up dead worker %s (port=%d)", worker.worker_id, worker.port)
        self._force_kill_sync(worker)
        # Release the port ONLY if this call is the one that removed the worker,
        # so a concurrent cleanup path (e.g. _finalize_worker) cannot release the
        # same port twice and re-add a port a new worker may already own.
        removed = self.registry.unregister_exact(worker)
        if removed is not None:
            self.registry.release_port(removed.port)

    async def health_check_loop(self) -> None:
        """Periodic health check for all workers. Runs as an asyncio task."""
        logger.info("Worker health check loop started (interval=%ds)",
                    WORKER_HEALTH_INTERVAL)

        consecutive_failures = 0
        async with httpx.AsyncClient(timeout=5.0) as client:
            while True:
                try:
                    await asyncio.sleep(WORKER_HEALTH_INTERVAL)
                    workers = self.registry.all_workers()
                    if self._resource_recovery_pending:
                        broker = await asyncio.to_thread(configured_broker)
                        if broker is not None:
                            remaining = await asyncio.to_thread(
                                recover_stopped_speech_resources, broker,
                                exclude_worker_ids={w.worker_id for w in workers})
                            self._resource_recovery_pending = bool(remaining)
                        else:
                            self._resource_recovery_pending = False
                    to_cleanup = []

                    for w in workers:
                        if w.status == "dead":
                            to_cleanup.append(w)
                            continue
                        if w.status in ("starting", "loading"):
                            continue
                        if w.status == "busy":
                            # Still check if process crashed while busy
                            if w.process and observe_unreaped_child_exit(w.process) is not None:
                                logger.warning(
                                    "Worker %s process died while busy (exit code %d)",
                                    w.worker_id, observe_unreaped_child_exit(w.process))
                                to_cleanup.append(w)
                            continue

                        # Check if process is still alive
                        if w.process and observe_unreaped_child_exit(w.process) is not None:
                            logger.warning("Worker %s process died (exit code %d)",
                                          w.worker_id, observe_unreaped_child_exit(w.process))
                            to_cleanup.append(w)
                            continue

                        try:
                            headers = _worker_auth_headers()
                            resp = await client.get(
                                f"http://127.0.0.1:{w.port}/health",
                                **({"headers": headers} if headers else {}),
                            )
                            if resp.status_code == 200:
                                data = resp.json()
                                if data.get("resource_cleanup_required"):
                                    to_cleanup.append(w)
                                    continue
                                self.registry.update_health(
                                    w.worker_id,
                                    vram_used_mb=data.get("vram_used_mb", 0),
                                    vram_total_mb=data.get("vram_total_mb", 0),
                                    status=data.get("status"),
                                )
                            else:
                                failures = self.registry.record_health_failure(w.worker_id)
                                if failures >= WORKER_MAX_HEALTH_FAILURES:
                                    logger.warning(
                                        "Worker %s failed %d health checks, marking dead",
                                        w.worker_id, failures)
                                    to_cleanup.append(w)
                        except Exception:
                            failures = self.registry.record_health_failure(w.worker_id)
                            if failures >= WORKER_MAX_HEALTH_FAILURES:
                                logger.warning(
                                    "Worker %s unreachable %d times, marking dead",
                                    w.worker_id, failures)
                                to_cleanup.append(w)

                    for w in to_cleanup:
                        # Isolate each cleanup so one failing worker does not
                        # abort cleanup of the others in this cycle.
                        try:
                            await self._cleanup_dead_worker(w)
                        except Exception as e:
                            logger.error("Failed to clean up dead worker %s: %s",
                                         w.worker_id, e, exc_info=True)

                    consecutive_failures = 0  # clean iteration

                except asyncio.CancelledError:
                    logger.info("Health check loop cancelled")
                    break
                except Exception as e:
                    # Unexpected fault in registry/loop code. Log with a stack
                    # trace and apply short bounded backoff that escalates once
                    # the fault persists, so it stays visible instead of
                    # silently looping every interval.
                    consecutive_failures += 1
                    logger.error("Health check loop error (#%d): %s",
                                 consecutive_failures, e, exc_info=True)
                    if consecutive_failures >= 3:
                        logger.critical(
                            "Health check loop has failed %d consecutive times — "
                            "dead workers may not be reaped", consecutive_failures)
                    backoff = min(WORKER_HEALTH_INTERVAL, 2 ** min(consecutive_failures, 5))
                    await asyncio.sleep(backoff)

    def start_health_checks(self) -> None:
        """Start the health check background task."""
        if self._health_task is None or self._health_task.done():
            loop = asyncio.get_running_loop()
            self._health_task = loop.create_task(self.health_check_loop())

    def stop_health_checks(self) -> None:
        """Stop the health check background task."""
        if self._health_task and not self._health_task.done():
            self._health_task.cancel()

    async def detect_devices_async(self) -> list[dict]:
        """Async wrapper around detect_devices to avoid blocking the event loop."""
        return await asyncio.to_thread(self.detect_devices)

    def detect_devices(self, force_refresh: bool = False) -> list[dict]:
        """Detect available GPU devices using nvidia-smi (cached for 30s).

        Returns list of device dicts with id, name, vram_total_mb, vram_free_mb,
        and list of worker_ids currently on each device.
        """
        now = time.time()
        if (not force_refresh and self._device_cache is not None
                and (now - self._device_cache_time) < self._DEVICE_CACHE_TTL):
            # Refresh worker assignments from cache
            for dev in self._device_cache:
                dev["workers"] = [w.worker_id
                                  for w in self.registry.workers_on_device(dev["id"])]
            return self._device_cache

        devices = []

        try:
            query = "index,name,memory.total,memory.free,compute_cap"
            result = subprocess.run(
                ["nvidia-smi", f"--query-gpu={query}", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=10,
            )
            if result.returncode != 0:
                # Drivers older than R510 do not report compute capability.
                result = subprocess.run(
                    ["nvidia-smi", "--query-gpu=index,name,memory.total,memory.free",
                     "--format=csv,noheader,nounits"],
                    capture_output=True, text=True, timeout=10,
                )
            if result.returncode == 0:
                for line in result.stdout.strip().split("\n"):
                    parts = [p.strip() for p in line.split(",")]
                    if len(parts) >= 4:
                        idx = parts[0]
                        device_id = f"cuda:{idx}"
                        workers_on = [w.worker_id
                                      for w in self.registry.workers_on_device(device_id)]
                        devices.append({
                            "id": device_id,
                            "name": parts[1],
                            "vram_total_mb": int(float(parts[2])),
                            "vram_free_mb": int(float(parts[3])),
                            "compute_capability": parse_compute_capability(
                                parts[4] if len(parts) > 4 else ""),
                            "workers": workers_on,
                        })
        except (FileNotFoundError, subprocess.TimeoutExpired) as e:
            logger.warning("nvidia-smi not available: %s", e)

        # Always include CPU
        cpu_workers = [w.worker_id for w in self.registry.workers_on_device("cpu")]
        devices.append({
            "id": "cpu",
            "name": "CPU",
            "vram_total_mb": 0,
            "vram_free_mb": 0,
            "workers": cpu_workers,
        })

        self._device_cache = devices
        self._device_cache_time = now
        return devices
