"""A plain restart of AR, done by the Windows guardian in place (P2, baby step 7, build GB).

AR asks and the guardian restarts. AR leaves one small file, `restart.request`, in the folder the guardian
already gives it (AGENT_ROCKO_SOURCE_UPDATE_ROOT), and only when AR is idle. The idle test is the one the
checked application update uses before its restart (`ApplicationSourceUpdates._safe`, in a G1 file, so
repeated here, not shared): no chat turn running, no workflow active, pending or cleaning up, and no
resource held. Then `begin_application_maintenance()` closes admission and the resources are checked once more;
a busy answer releases it again.

restartsay1: a wish names what it waits for, as one fixed token (HOLDERS), in the answer to the ask, in
`status()` and in a "waiting" row each time the holder changes; the expired row carries the last one. A resource
holder adds its broker workload kind, nothing else: no names of user things, no paths. An idle ComfyUI instance
(ready, nothing queued or running in it) holds nothing: once admission is closed the restart stops it through the
supervisor's own stop (its own `comfy.worker.stopped` row, and a "comfy-stopped" row here). One with work in it
still holds: its own lease is then counted as any other, so it is named "resource_held" with kind "omni".

The file says "restart <launch>" or "restart-check <launch>" (one more source check). The guardian takes it by
renaming it and restarts AR with its disks attached, so Windows asks nothing. A request still there after
HONOUR_SECONDS was not taken (an older guardian, or none): AR withdraws it by the same kind of rename, ends
maintenance and goes on; if even that rename fails, AR ends maintenance after TAKEN_SECONDS. A request taken
but with AR still running after TAKEN_SECONDS also ends maintenance.
Every step leaves one `application.restart.request` row; nothing here raises into its caller.
"""
from __future__ import annotations

import os
import re
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from .log_failure_note import note_failure

FILE_NAME = "restart.request"
WORDS = frozenset({"restart", "restart-check"})
# How long the guardian has to take a request before AR withdraws it.
HONOUR_SECONDS = 60
# How long a taken request may leave AR running before AR stops waiting for the restart.
TAKEN_SECONDS = 600
# How long a wish waits for AR to become idle, as a queued application update waits.
WANT_SECONDS = 3600
# The guardian's launch IDs, as stop.sh and the distro runtime accept them.
_INSTANCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_RESOURCES = ("active_count", "active_process_count", "active_activity_count", "cleanup_required_count")
# restartsay1: what a wish waits for. Fixed tokens only; the order is the order they are checked in.
HOLDERS = ("update_in_progress", "chat_running", "workflow_active", "workflow_pending", "workflow_cleanup",
           "service_call", "resource_cleanup", "resource_held", "activity_held", "process_held",
           # Fix round 1: the asking chat's own turn (its end is awaited), and an idle ComfyUI whose stop failed.
           "this_turn", "comfy_stop_failed", "workflow_delivery")
_KINDS = frozenset({"chat", "model", "review", "verification", "build", "tts", "omni", "vme", "tool", "system"})


class ApplicationRestart:
    """One wish at a time. `request()` records it; the delivery loop's `scan_page()` carries it out."""

    def __init__(self, workflow: Any, *, environ: Mapping[str, str] | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.workflow = workflow
        self.fabric = workflow.controller.fabric
        self._environ = os.environ if environ is None else environ
        self._clock = clock
        self._lock = threading.Lock()
        self._wanted: tuple[str, float] | None = None
        self._written: float | None = None
        self._taken = False
        self._withdraw_failed = False
        self._holder: tuple[str, str | None] | None = None  # restartsay1: (token, workload kind) last found.
        self._asked_by: str | None = None  # Fix round 1: the capsule whose turn asked (None: the page or the guardian).
        self.last: str | None = None

    def request(self, check: bool = False, asked_by: str | None = None) -> dict[str, Any]:
        """Records a wish to restart (with one more source check when `check`). Never raises. `asked_by`: the capsule
        whose chat turn asked (a model's tool call), so the answer can tell that turn from another running one."""
        word = "restart-check" if check else "restart"
        with self._lock:
            recorded = self._written is None
            if recorded and self._wanted is not None:
                # One wish: a check asked with or after a plain restart wins; the wait counts from the first.
                earlier, since = self._wanted
                word = "restart-check" if "restart-check" in (word, earlier) else "restart"
                self._wanted = (word, since)
            elif recorded:
                self._wanted = (word, self._clock())
            if recorded and self._asked_by is None:
                self._asked_by = asked_by if isinstance(asked_by, str) and asked_by else None
        if recorded:
            self._row("wanted", word)
            try:  # restartsay1: the answer says what the wish waits for. Fix round 1: the cheap holders only, no HTTP.
                self._note(self._cheap_holder(), word)
            except Exception:
                pass
        return self.status()

    def status(self) -> dict[str, Any]:
        with self._lock:
            state = ("taken" if self._taken else "requested") if self._written is not None else (
                "waiting-for-idle" if self._wanted is not None else "idle")
            holder = self._holder if state == "waiting-for-idle" else None
            return {"state": state, "last": self.last,
                    "waiting_for": None if holder is None else holder[0],
                    "workload_kind": None if holder is None else holder[1]}

    def scan_page(self) -> bool:
        """One step. True when it wrote a request this time."""
        with self._lock:
            wanted, written = self._wanted, self._written
        if written is not None:
            self._watch(written)
            return False
        if wanted is None:
            return False
        word, since = wanted
        if self._clock() - since > WANT_SECONDS:
            self._drop("expired", word)
            return False
        folder, instance = self._target()
        if folder is None:
            self._drop("unavailable", word)
            return False
        registry = getattr(self.fabric, "_application_services", None)
        # A checked update holds the same boundary: never take or end it here.
        if (registry is None or getattr(registry, "_application_maintenance", False)
                or (folder / "pending.guard").exists() or (folder / "active.guard").exists()):
            self._note(("update_in_progress", None), word)
            return False
        holder, _idle = self._find_holder(comfy=True)
        if holder is not None:
            self._note(holder, word)
            return False
        if not registry.begin_application_maintenance():
            self._note(("service_call", None), word)  # A service call in flight: the boundary cannot close.
            return False
        temporary = folder / f".{FILE_NAME}.{os.getpid()}.tmp"
        written = False
        try:
            # No new service invocation can cross this boundary. Recheck after closing admission; an idle
            # ComfyUI found again now is stopped by the restart itself, through its supervisor.
            holder, idle = self._find_holder(comfy=True)
            if holder is not None:
                self._note(holder, word)
                return False
            if idle and not self._stop_idle_comfy(idle, word):
                return False
            holder, _idle = self._find_holder(comfy=False)
            if holder is not None:
                self._note(holder, word)
                return False
            delivery = getattr(self.workflow, "delivery", None)
            if delivery is not None:
                holder = delivery.maintenance_holder()
                if holder is not None:
                    self._note(holder, word)
                    return False
            with self._lock:  # A check asked since the copy above wins (request() merged it).
                wanted = self._wanted or wanted
            word = wanted[0]
            with open(temporary, "wb") as stream:
                stream.write(f"{word} {instance}\n".encode("ascii"))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, folder / FILE_NAME)
            written = True
        except Exception as error:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
            self._drop("failed", word, type(error).__name__)
            return False
        finally:
            if not written:  # Every way out before the request exists reopens admission.
                registry.end_application_maintenance()
        with self._lock:
            if self._wanted == wanted:  # Clear only the wish written; one asked meanwhile stays.
                self._wanted, self._asked_by = None, None
            self._written, self._taken, self._holder = self._clock(), False, None
        self._row("written", word)
        return True

    def _watch(self, since: float) -> None:
        folder, _ = self._target()
        path = None if folder is None else folder / FILE_NAME
        if path is not None and not path.exists():
            self._on_taken(since)
            return
        if self._clock() - since < HONOUR_SECONDS:
            return
        if path is not None:
            withdrawn = path.with_name(f".{FILE_NAME}.withdrawn")
            try:
                os.replace(path, withdrawn)
            except FileNotFoundError:
                self._on_taken(since)  # Taken by the guardian at this moment.
                return
            except OSError as error:
                with self._lock:
                    first, self._withdraw_failed = not self._withdraw_failed, True
                if first:
                    self._row("withdraw-failed", None, type(error).__name__)
                if self._clock() - since >= TAKEN_SECONDS:  # Bounded: stop waiting, reopen admission.
                    self._release("withdraw-abandoned")
                return
            try:
                withdrawn.unlink(missing_ok=True)
            except OSError:
                pass
        self._release("withdrawn")

    def _on_taken(self, since: float) -> None:
        with self._lock:
            first, self._taken = not self._taken, True
        if first:
            self._row("taken", None)
        if self._clock() - since >= TAKEN_SECONDS:
            self._release("not-stopped")

    def _release(self, outcome: str) -> None:
        registry = getattr(self.fabric, "_application_services", None)
        if registry is not None:
            registry.end_application_maintenance()
        delivery = getattr(self.workflow, "delivery", None)
        if delivery is not None:
            delivery.wake()
        with self._lock:
            self._written, self._taken, self._withdraw_failed = None, False, False
        self._row(outcome, None)

    def _drop(self, outcome: str, word: str, error_type: str | None = None) -> None:
        with self._lock:
            self._wanted, self._asked_by = None, None
            holder, self._holder = self._holder, None
        # restartsay1 (C): the row that ends a wish carries the last holder found.
        self._row(outcome, word, error_type, holder=holder)

    def _target(self) -> tuple[Path | None, str]:
        root = self._environ.get("AGENT_ROCKO_SOURCE_UPDATE_ROOT", "")
        instance = self._environ.get("AR_DISTRO_INSTANCE_ID", "").strip()
        if not root or not _INSTANCE.fullmatch(instance) or not Path(root).is_dir():
            return None, instance
        return Path(root), instance

    def _cheap_holder(self) -> tuple[str, str | None] | None:
        """Fix round 1: the holders read from memory (no broker, no HTTP). A running turn of a capsule other than the
        asking one is chat_running; a workflow is named next; only then is the asking capsule's own turn this_turn
        (a capsule runs one turn at a time, so its running turn is the one that asked or its next one)."""
        with self.fabric._active_chat_lock:  # Every running chat turn has an entry here, not only a Stop.
            running = [key for key in self.fabric._active_chat_cancellations]
        with self._lock:
            asked_by = self._asked_by
        if any(not isinstance(key, tuple) or key[0] != asked_by for key in running):
            return "chat_running", None
        workflow = self.workflow.snapshot()
        for token, key in (("workflow_active", "active_count"), ("workflow_pending", "pending_count"),
                           ("workflow_cleanup", "cleanup_workflows")):
            if workflow[key]:
                return token, None
        return ("this_turn", None) if running else None

    def _find_holder(self, *, comfy: bool) -> tuple[tuple[str, str | None] | None, dict[str, str]]:
        """restartsay1: the first thing that holds the restart, as (token, workload kind or None), or None when idle;
        with the idle ComfyUI instances found ({broker lease: worker}: those hold nothing). Fix round 1: the cheap
        holders first; ComfyUI is asked (HTTP) only with `comfy` and only when one of its leases is what is left."""
        holder = self._cheap_holder()
        if holder is not None:
            return holder, {}
        broker = self.fabric.resource_broker
        resources = broker.snapshot()
        if resources["cleanup_required_count"] and hasattr(broker, "recover_missing_local_processes"):
            # A cleanup hold whose exact processes are proven gone is confirmed stopped, then read again. On any
            # failure the snapshot already read stays, so its resource_cleanup hold is kept (fail-closed).
            try:
                broker.recover_missing_local_processes(now_ns=max(time.time_ns(), 1))
                resources = broker.snapshot()
            except Exception as exc:
                note_failure("application.restart.resource_cleanup.recovery_failed",
                             "Restart cleanup process recovery failed.", component="application_restart",
                             error=exc, code="resource_cleanup_recovery_failed",
                             log=getattr(self.fabric, "operation_log", None))
        leases = [lease for lease in resources.get("active_leases", ()) if isinstance(lease, Mapping)]
        if resources["cleanup_required_count"]:
            return ("resource_cleanup",
                    self._kind(lease for lease in leases if lease.get("status") == "cleanup_required")), {}
        if not (resources["active_count"] or resources["active_activity_count"] or resources["active_process_count"]):
            return None, {}
        idle_comfy = self._idle_comfy() if comfy and any(self._kind((lease,)) == "omni" for lease in leases) else {}
        return self._held(resources, leases, idle_comfy), idle_comfy

    def _held(self, resources, leases, idle_comfy) -> tuple[str, str | None] | None:
        others = [lease for lease in leases if self._lease_id(lease) not in idle_comfy]
        if resources["active_count"] - (len(leases) - len(others)) > 0:
            return "resource_held", self._kind(others)
        if resources["active_activity_count"]:
            return "activity_held", None
        if resources["active_process_count"]:
            # Only an idle ComfyUI's own process may remain, and only while its lease is one counted above.
            bindings = (self.fabric.resource_broker.process_bindings(active_only=True)
                        if idle_comfy and len(leases) > len(others) else None)
            if bindings is None or any(getattr(item, "lease_id", None) not in idle_comfy for item in bindings):
                return "process_held", None
        return None

    def _idle_comfy(self) -> dict[str, str]:
        """restartsay1: {broker lease id: worker id} of each ComfyUI instance with nothing queued or running."""
        comfy = self._comfy()
        if comfy is None:
            return {}
        try:
            found = comfy.idle_for_restart()
        except Exception:
            return {}  # In doubt, ComfyUI holds as any resource does.
        return dict(found) if isinstance(found, Mapping) else {}

    def _stop_idle_comfy(self, idle: Mapping[str, str], word: str) -> bool:
        """restartsay1 (B): stop each idle instance through the supervisor's own stop, after admission closed."""
        stopped = 0
        try:
            comfy = self._comfy()
            for worker_id in sorted(set(idle.values())):
                comfy.stop(worker_id)
                stopped += 1
        except Exception as error:
            # Fix round 1: a holder of its own, written once (one row per change), tried again on later scans.
            self._note(("comfy_stop_failed", None), word, type(error).__name__)
            return False
        self._row("comfy-stopped", word, stopped=stopped)
        return True

    def _comfy(self) -> Any:
        """restartsay1: the ComfyUI supervisor directory, when AR has one (cli.py gives the fabric it)."""
        return getattr(self.fabric, "comfy_supervisors", None)

    @staticmethod
    def _lease_id(lease: Mapping[str, Any]) -> Any:
        receipt = lease.get("receipt")
        return receipt.get("lease_id") if isinstance(receipt, Mapping) else None

    @staticmethod
    def _kind(leases) -> str | None:
        for lease in leases:
            receipt = lease.get("receipt")
            request = receipt.get("request") if isinstance(receipt, Mapping) else None
            kind = request.get("workload_kind") if isinstance(request, Mapping) else None
            return kind if kind in _KINDS else None  # The first lease's kind; a fixed broker word or nothing.
        return None

    def _note(self, holder: tuple[str, str | None] | None, word: str, error_type: str | None = None) -> None:
        """restartsay1 (A): keep the holder for status(); one "waiting" row each time it changes."""
        if holder is not None and holder[0] not in HOLDERS:
            holder = None
        with self._lock:
            if self._wanted is None or self._written is not None or holder == self._holder:
                return
            self._holder = holder
        if holder is not None:
            self._row("waiting", word, error_type, holder=holder)

    def _row(self, outcome: str, word: str | None, error_type: str | None = None, *,
             holder: tuple[str, str | None] | None = None, stopped: int | None = None) -> None:
        self.last = outcome
        # The guardian's launch ID, as 348a's rows carry it: one restart is followed by ID on both sides.
        instance = self._environ.get("AR_DISTRO_INSTANCE_ID", "").strip()
        details: dict[str, Any] = {"word": word, "error_type": error_type}
        if holder is not None:
            details.update(waiting_for=holder[0], workload_kind=holder[1])
        if stopped is not None:
            details["comfy_stopped"] = stopped
        try:
            self.fabric.operation_log.emit(
                level="WARNING" if outcome in {"expired", "unavailable", "failed", "withdrawn", "withdraw-failed",
                                               "withdraw-abandoned", "not-stopped"}
                or (holder is not None and holder[0] == "comfy_stop_failed") else "INFO",
                event_type="application.restart.request",
                component="application.restart",
                message="A plain restart of Agent Rocko by the Windows guardian.",
                details=details,
                outcome=outcome,
                correlation={"distro_instance_id": instance} if instance else None,
                durable=True,
            )
        except Exception:  # A row is advisory: it never stops the restart or the work.
            pass
