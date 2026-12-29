"""Road line 4 (step 4a): AR's creative tools inside a CLI job, AR's side.

A CLI job keeps its own tools and can also ask AR for an image, the way Rocko does. The job reaches this server only
through one Unix socket bound into its sandbox (/run/ar-job/tools.sock); inside the job, job_tool_bridge.py carries
the CLI's MCP lines to it. Two tools, over existing actions of AR's services and nothing else of them:
- image_nodes: a read of the live node schemas (comfy.manage node_search on the ready instance).
- image_generate(plan, file): compile, submit with a fresh operation id, wait, status refresh, then the bytes of
  that submit's own output through artifacts.content, written into the job's copy.
Voice and video come later through this same server.

The rules, all on this side of the socket:
- The caller is always capsule/<the job's capsule>, set when the server is made; nothing the job sends changes it.
- Only the submit is approved, by the chat's Full auto grant (`authorize`, the existing table, unchanged). Without it
  the tool answers "Needs Full auto" and the job goes on without the image. A job never shows a card. A plan that
  does not compile comes back with the compiler's own words, at no effect.
- ComfyUI not running and a refused GPU are said plainly, so the CLI finishes without the image. imgfix2 (A): when
  the job is offered a start (start_comfy, from cli_job_fabric), a call that finds no instance has AR start one, or
  wait for another job's start, before it goes on; the start is checked by Full auto as the submit is.
- Only the artifact ids of this call's own submit are read, never an id the CLI names.
- The image is written into the job's own copy, under a relative path ending .png, .jpg or .webp, never through a
  link and never outside the copy; the bytes must be that kind of image and at most JOB_IMAGE_MAX_BYTES.
- The server's own image is cancelled when the job stops, runs out of time, cancels the call, or goes away.
- One image at a time per job. Rows carry outcomes, sizes and seconds: no paths, no names, no prompts.

`service(principal, capability_id, payload, timeout_seconds)` is AR's application-service call (step 4b wires it;
the tests use a stand-in). It raises an error with `code` and `message` when the service refuses.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import select
import socket
import stat
import struct
import threading
import time
import uuid
from collections import deque
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Mapping

from .log_failure_note import note_failure
from .task_execution_authorization import _CREATIVE_RECIPE_INDEX_V33

NODES_TOOL = "image_nodes"  # Letters, digits and _ only: a dot is not a valid function name for every CLI.
IMAGE_TOOL = "image_generate"
IMAGE_TYPES = {".png": "PNG", ".jpg": "JPEG", ".webp": "WebP"}
JOB_IMAGE_MAX_BYTES = 8 * 1024 * 1024  # The stated size of one image a job may take in (step 4b's capture: the same).
MAX_LINE = 1 << 20  # One MCP message.
MAX_PLAN_BYTES = 64 * 1024
MAX_QUERY_CHARS = 100
MAX_NODES_ANSWER_CHARS = 24_000
NODES_LIMIT = 8
MAX_WORDS_CHARS = 1000
MAX_PATH_CHARS = 512
MAX_PATH_DEPTH = 16
MAX_CONNECTIONS = 4
CALL_LIMIT_SECONDS = 600.0  # One image at most, within the job's own deadline.
SERVICE_CALL_SECONDS = 30.0  # One read or submit of AR's services.
WAIT_SECONDS = 1  # One bounded Comfy wait; between waits the server looks at the job's stop, time and connection.
CONTENT_RANGE_BYTES = 1024 * 1024  # artifacts.content's own range bound.
PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
ACTIVE_STATES = frozenset({"queued", "active", "cancel_requested"})
# comfy.conflict carries this when the GPU's resource admission refuses the run (comfy_workflow_runtime.py).
ADMISSION_REFUSED = "Comfy workflow resource admission failed"
# stopfix1 (2): which comfy.conflict it was, for the row: a fixed token taken from the fixed start of the runtime's own
# message (comfy_workflow_runtime.py), never its text. Anything else is "other".
CONFLICTS = (
    (ADMISSION_REFUSED, "admission_refused"),
    ("Comfy is waiting for system resources", "model_load_busy"),
    ("unresolved worker-generation reference limit reached", "generation_limit"),
    ("ComfyUI instance is not ready", "instance_not_ready"),
    ("instance_id is required unless exactly one ComfyUI instance is ready", "instance_not_ready"),
    ("Placement blocked", "placement_blocked"),
    ("Comfy placement authority is unavailable", "placement_blocked"),
    ("Comfy workflow has live capability blockers", "placement_blocked"),
)
PLAN_ERRORS = frozenset({"comfy.plan_invalid", "comfy.workflow_invalid"})  # imgfix6 (B): the compiler's codes only.
# imgfix6 (B): comfy.invalid_request is AR refusing the tool's own request, not a fault in the model's plan.
# Fix round (auditor 1): the code is also the catch-all for a plain ValueError a plan can cause, so the words claim
# no more than AR knows: it was not a compile error; one more try with a simpler plan, then finish without it.
AR_REFUSED = ("AR refused this image request itself; it was not a compile error. You may try once more with a "
              "simpler plan; if it is refused again, finish the work without the image.")

NEEDS_FULL_AUTO = ("Needs Full auto: AR makes images inside a job only when this chat runs in Full auto. "
                   "Finish the work without the image.")
NOT_RUNNING = "ComfyUI is not running, and AR does not start it from a job here. Finish the work without the image."
# imgfix2 (A): AR starts ComfyUI itself when none is running (start_comfy); these are what that start can answer.
START_SECONDS = 300.0  # The longest a job waits for a ComfyUI start (its own or another job's) to be ready.
NO_GPU_FREE = "No GPU has room for ComfyUI now. Finish the work without the image."
NOT_STARTED = "ComfyUI could not be started ({}). Finish the work without the image."
GPU_BUSY = "GPU busy: a local model is loaded. Finish the work without the image."
TIME_UP = "The job's time is up; nothing was made."
STOPPED = "The job was stopped; the image was cancelled."
ONE_AT_A_TIME = "Another image is being made in this job; ask again when it has finished."
FAILED = "The image could not be made. Finish the work without it."
TOOL_FAILED = "AR's image tool failed; finish without the image."  # imgfix3 (F2): any error the tool did not expect.
# imgfix3 (B): what a start's last refused admission means, by the broker's reason kind (cli_job_fabric.ADMISSION_WAITS).
ADMISSION_WORDS = {
    "host_pressure_unknown": "AR could not check free memory in time",
    "host_pressure_sampling": "AR could not check free memory in time",
    "host_pressure_stale": "AR could not check free memory in time",
    "host_pressure_interrupted": "AR could not check free memory in time",
    "host_pressure_ram": "not enough free memory",
    "host_pressure_commit": "not enough free memory",
    "host_pressure_vram": "no GPU memory free",
    "host_pressure_cpu": "the CPU is busy",
    "host_pressure_loading": "a model is loading",
    "interactive_first": "a chat is waiting for the same resources",
    "insufficient_resources": "AR's resources are in use",
    "exclusive_workspace_conflict": "the workspace is in use",
}

ROW = "job_tools.image"
NODES_ROW = "job_tools.nodes"


class _Refused(Exception):
    """Plain words for the CLI. `settled` means AR's run already ended, so there is nothing to cancel."""

    def __init__(self, words: str, outcome: str, code: str | None = None, *, settled: bool = False,
                 error: BaseException | None = None):
        super().__init__(words)
        self.words, self.outcome, self.settled = words, outcome, settled
        # imgfix3 fix round (3): an unexpected error behind this refusal, for the row: its type's name only.
        self.error = None if error is None else type(error).__name__[:64]
        # imgfix3 (F3): the service's own error code for the row: a fixed token, never words.
        self.code = code if isinstance(code, str) and re.fullmatch(r"[a-z][a-z0-9_.]{0,63}", code) else None
        self.request = None  # imgfix6 (C): the refused service request's id (job-tool/<hex>), to join its capability row.
        self.conflict = None  # stopfix1 (2): which comfy.conflict (CONFLICTS), a fixed token.


class ComfyJobImages:
    """The image backend over existing actions only: comfy.manage instances and node_search; comfy.workflows
    compile, submit, wait, status and cancel; artifacts.content. Every call is made as the job's own capsule."""

    def __init__(self, service: Callable[[str, str, dict, float], Mapping], principal: str) -> None:
        self.service, self.principal = service, principal

    def _call(self, capability: str, payload: dict, timeout: float) -> Mapping:
        reply = self.service(self.principal, capability, payload, max(1.0, min(timeout, SERVICE_CALL_SECONDS)))
        if not isinstance(reply, Mapping):
            raise _Refused(FAILED, "failed")
        return reply

    def instance(self, timeout: float) -> str:
        try:
            listed = self._call("comfy.manage", {"action": "instances"}, timeout).get("instances")
        except _Refused:
            raise
        except Exception as error:
            raise _service_refusal(error) from None
        ids = sorted(item["instance_id"] for item in listed or () if isinstance(item, Mapping)
                     and isinstance(item.get("instance_id"), str) and item["instance_id"])
        if not ids:
            raise _Refused(NOT_RUNNING, "not_running")
        return ids[0]

    def nodes(self, instance_id: str, query: str, exact: bool, timeout: float) -> Mapping:
        try:
            return self._call("comfy.manage", {"action": "node_search", "instance_id": instance_id, "query": query,
                                               "exact": exact, "include_schema": True, "limit": NODES_LIMIT},
                              timeout)
        except Exception as error:
            raise _service_refusal(error) from None

    def compile(self, plan: dict, instance_id: str, timeout: float) -> None:
        try:
            self._call("comfy.workflows", {"action": "compile", "plan": plan, "instance_id": instance_id}, timeout)
        except Exception as error:
            raise _service_refusal(error) from None

    def submit(self, payload: dict, timeout: float) -> None:
        """Line 4 (fix 4): exactly the payload the Full auto check was given (submit_payload), built once."""
        try:
            self._call("comfy.workflows", payload, timeout)
        except Exception as error:
            raise _service_refusal(error) from None

    def result(self, operation_id: str, timeout: float, *, left: Callable[[], float] | None = None,
               stopping: Callable[[], bool] | None = None) -> bytes | None:
        """The finished image's bytes, or None while it is still being made (after one bounded wait).
        imgtool1 fix round (4): with left (seconds to the call's end) and stopping, each service call of this look
        (wait, status, every content range) gets the time left then, and a stop or the end between them refuses
        unsettled (the caller cancels the image)."""
        def now_left() -> float:
            if stopping is not None and stopping():
                raise _Refused(STOPPED, "stopped")
            remaining = timeout if left is None else left()
            if remaining <= 0:
                raise _Refused(TIME_UP, "time_up")
            return remaining
        try:
            waited = self._call("comfy.workflows", {"action": "wait", "operation_id": operation_id,
                                                    "timeout_seconds": WAIT_SECONDS,
                                                    "poll_interval_seconds": 0.5}, now_left())
            if _own(waited, operation_id)["state"] in ACTIVE_STATES and not waited.get("refresh_required"):
                return None
            operation = _own(self._call("comfy.workflows", {"action": "status", "operation_id": operation_id,
                                                            "refresh": True}, now_left()), operation_id)
        except _Refused:
            raise
        except Exception as error:
            # Fix round 1 (1): after the submit the operation exists, whatever the code says (a plain ValueError in
            # the output collection is comfy.invalid_request too): a service refusal here is never settled, so the
            # caller cancels the run instead of only dropping its pending mark.
            refused = _service_refusal(error)
            refused.settled = False
            raise refused from None
        if operation["state"] in ACTIVE_STATES:
            return None
        if operation["state"] != "completed":
            raise _Refused(FAILED, "failed", settled=True)
        receipt = operation.get("final_receipt")
        identities = receipt.get("artifact_ids") if isinstance(receipt, Mapping) else None
        if not identities or not isinstance(identities, list) or not isinstance(identities[0], str):
            raise _Refused("The run finished without a saved image. Finish the work without it.", "no_output",
                           settled=True)
        return self._read(identities[0], now_left)  # Only this submit's own output (decision: never a CLI's id).

    def _read(self, artifact_id: str, now_left: Callable[[], float]) -> bytes:
        data, start, size, digest = bytearray(), 0, None, None
        try:
            while size is None or start < size:
                timeout = now_left()  # imgtool1 fix round (4): a stop or the end refuses unsettled (cancelled).
                ask = {"artifact_id": artifact_id, "start": start}  # The first range: the service's own bound.
                if size is not None:
                    ask["end_exclusive"] = min(size, start + CONTENT_RANGE_BYTES)
                reply = self._call("artifacts.content", ask, timeout)
                if size is None:
                    size, digest = reply.get("size_bytes"), reply.get("sha256")
                    if isinstance(size, bool) or not isinstance(size, int) or size < 1:
                        raise _Refused(FAILED, "failed", settled=True)
                    if size > JOB_IMAGE_MAX_BYTES:
                        raise _Refused(f"The image was larger than {JOB_IMAGE_MAX_BYTES // (1024 * 1024)} MB; "
                                       "it was not saved.", "too_large", settled=True)
                if (reply.get("artifact_id") != artifact_id or reply.get("start") != start
                        or reply.get("content_encoding") != "base64"):
                    raise _Refused(FAILED, "failed", settled=True)
                chunk = base64.b64decode(reply.get("content", ""), validate=True)
                if not chunk or reply.get("end_exclusive") != start + len(chunk):
                    raise _Refused(FAILED, "failed", settled=True)
                data += chunk
                start += len(chunk)
        except _Refused:
            raise  # A stop or the end from now_left is unsettled: the caller cancels the image.
        except Exception as noted:
            note_failure("job_tools.image_read_failed",
                         "The finished image could not be read back from AR's saved output; the image was refused.",
                         component="job_tool_server", error=noted, code="image_read_failed",
                         correlation={"artifact_id": artifact_id})
            raise _Refused(FAILED, "failed", settled=True) from None
        if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
            raise _Refused(FAILED, "failed", settled=True)
        return bytes(data)

    def cancel(self, operation_id: str) -> None:
        self._call("comfy.workflows", {"action": "cancel", "operation_id": operation_id}, SERVICE_CALL_SECONDS)


def submit_payload(operation_id: str, plan: dict, instance_id: str) -> dict:
    """The one submit of an image: checked by Full auto as it is, then sent as it is (line 4, fix 4)."""
    return {"action": "submit", "plan": plan, "operation_id": operation_id, "idempotency_key": operation_id,
            "instance_id": instance_id}


def submit_fits(payload: dict) -> bool:
    """Whether the submit fits a mediated tool call's argument bound as Rocko's own submit carries it (payload_json),
    so the Full auto check can be given it whole."""
    from .mediated_tool_contracts import MAX_MEDIATED_TOOL_ARGUMENT_BYTES
    text = json.dumps({"payload_json": json.dumps(payload, separators=(",", ":"))}, separators=(",", ":"))
    return len(text.encode("utf-8")) <= MAX_MEDIATED_TOOL_ARGUMENT_BYTES


def make_image(images: "ComfyJobImages", plan: dict, instance: str, ends: float, *, clock: Callable[[], float],
               authorize: Callable, still_on: Callable[[], None], mark: Callable[[str], None],
               unmark: Callable[[], None], cancel: Callable[[str], None], settle: Callable[[str], bytes]) -> bytes:
    """The steps of one image after its instance is ready, shared by the job tool and the workspace tool: compile,
    authorize, mark, submit, wait. still_on() raises when the run has stopped or its time is up; it is called before
    the compile, before the Full auto check and before the mark. Anything that fails after the submit cancels it."""
    still_on()  # stopfix1 (1): a start that came back after the run ended goes no further.
    images.compile(plan, instance, ends - clock())  # A read: its words come back, at no effect.
    operation = f"job-image-{uuid.uuid4().hex}"
    payload = submit_payload(operation, plan, instance)
    if not submit_fits(payload):
        raise _Refused(f"plan must be a named-socket plan object with nodes, small enough for one AR tool call "
                       f"(at most {MAX_PLAN_BYTES // 1024} KB, less with long texts).", "invalid")
    still_on()  # stopfix1 (1): never a grant used, a mark or a submit for an ended run.
    try:  # Only the submit counts against the grant. Step 4b: by its own operation id, one reservation each.
        allowed = authorize("comfy.workflows", "submit", operation, payload) is True
    except Exception as noted:
        if not isinstance(noted, PermissionError):  # A refusal (not Full auto) is a decision, not a failed check.
            note_failure("job_tools.image_check_failed",
                         "The Full auto check could not be completed; the image was refused as needing Full auto.",
                         component="job_tool_server", error=noted, code="authorize_check_failed",
                         correlation={"operation_id": operation})
        allowed = False  # A check that fails is a refusal, in the same plain words, never a card.
    if not allowed:
        raise _Refused(NEEDS_FULL_AUTO, "needs_full_auto")
    still_on()  # stopfix1 (1): the check may have taken time; again just before the mark.
    try:
        mark(operation)  # Fix 2: before the submit, so a restart's recovery can cancel it.
    except OSError as noted_mark:
        note_failure("job_tools.image_mark_failed",
                     "The pending-image mark could not be written; the image was refused and nothing was submitted.",
                     component="job_tool_server", error=noted_mark, code="pending_mark_unwritable",
                     correlation={"operation_id": operation})
        raise _Refused(FAILED, "failed") from None  # Never a submit AR could not write down first.
    try:
        still_on()  # imgtool1 fix round (2): the mark wrote and synced a file; a stop or the end meanwhile submits nothing.
    except _Refused:
        unmark()
        raise
    try:
        images.submit(payload, ends - clock())
    except _Refused as refused:
        if refused.outcome == "gpu_busy" or refused.settled:
            unmark()  # A definite refusal before ComfyUI took it: nothing to cancel.
        else:
            cancel(operation)  # Fix 1: it may have been taken; a cancel of an unknown id is harmless.
        raise
    try:
        return settle(operation)
    except _Refused:
        raise  # Each of these settled or cancelled the image itself.
    except Exception as error:
        # imgfix3 fix round (2): anything else after the submit (the connection's poll, the clock) cancels the
        # image first, so it never runs on after the call ends, then ends as F2's "failed" with its type's name.
        cancel(operation)
        raise _Refused(TOOL_FAILED, "failed", error=error) from None


def settle_image(images: "ComfyJobImages", operation: str, ends: float, *, clock: Callable[[], float],
                 stopping: Callable[[], bool], heard: Callable[[], str | None], unmark: Callable[[], None],
                 cancel: Callable[[], None]) -> bytes:
    """Wait for the submitted image: cancel it when the run stops, its time is up, or the caller goes away."""
    while True:
        if stopping():
            cancel()
            raise _Refused(STOPPED, "stopped")
        if clock() >= ends:
            cancel()
            raise _Refused(TIME_UP, "time_up")
        outcome = heard()
        if outcome is not None:  # The CLI cancelled this call, or went away (a job cut short).
            cancel()
            raise _Refused(STOPPED, outcome)
        try:
            data = images.result(operation, ends - clock(), left=lambda: ends - clock(), stopping=stopping)
        except _Refused as refused:
            if refused.settled:
                unmark()
            else:
                cancel()
            raise
        except Exception as error:
            cancel()
            raise _Refused(FAILED, "failed", error=error) from None  # Fix round (3): its type, for the row.
        if data is not None:
            unmark()
            return data


ImageRefused = _Refused  # imgtool1: the job tool's refusal (plain words in .words), for the workspace image tool.


def image_request(plan, path) -> tuple[dict, str, str]:
    """imgtool1: (plan, path, kind) of a workspace image call, checked exactly as image_generate's plan and file are
    (_image_arguments). Raises ImageRefused with the job tool's words."""
    plan, parts, kind = _image_arguments({"plan": plan, "file": path})
    return plan, "/".join(parts), kind


def ready_instance(images: "ComfyJobImages", timeout: float, row: dict, *, start_comfy, claim_comfy, stopping,
                   deadline: float, clock: Callable[[], float], took: Callable[[float], None] | None = None) -> str:
    """imgfix2 (A): the ready instance; when none is running and a start is offered, AR starts one (or waits for
    another job's start) on its own bound, START_SECONDS, inside the deadline. The row says which.
    imgstart1: moved out of JobToolServer unchanged, so the job tool and the workspace image tool share one start
    (cli_job_fabric.comfy_starter: its admission, its words, its comfy_start rows, stop_workflow_comfy at the
    workflow's end). `stopping` has an Event's is_set() and wait(seconds). `took` (when given) hears the start's own
    time, measured around start_comfy alone (it includes the wait for another's start), unrounded."""
    try:
        running = images.instance(timeout)
    except _Refused as refused:
        if refused.outcome != "not_running" or start_comfy is None:
            raise
    else:
        if claim_comfy is not None and claim_comfy(running) is False:
            raise _Refused(STOPPED, "stopped")  # This job's workflow has ended.
        return running
    bound = min(START_SECONDS, deadline - clock())
    if bound < 1.0:
        raise _Refused(TIME_UP, "time_up")
    began = clock()

    def find() -> str | None:
        try:
            return images.instance(SERVICE_CALL_SECONDS)
        except _Refused as refused:
            if refused.outcome == "not_running":
                return None
            raise

    try:
        instance, how = start_comfy(bound, find, stopping)
    except _Refused:
        raise
    except Exception as noted:
        note_failure("job_tools.comfy_start_failed",
                     "ComfyUI could not be started for the image; the image was refused as not started.",
                     component="job_tool_server", error=noted, code="comfy_start_failed")
        instance, how = None, "failed"
    finally:
        if took is not None:
            took(clock() - began)
    row.update(comfy_start=how if instance is not None else "not_started",
               start_seconds=round(clock() - began, 1))
    if instance is not None:
        return instance
    words = {"setting_off": (NOT_RUNNING, "not_running"), "needs_full_auto": (NEEDS_FULL_AUTO, "needs_full_auto"),
             "no_gpu_free": (NO_GPU_FREE, "gpu_busy"), "time_up": (TIME_UP, "time_up"),
             "stopped": (STOPPED, "stopped")}.get(how)
    if words is None and str(how).startswith("admission_refused:"):
        # imgfix3 (B): the start's tries ran out on AR's resource check; the worker is told why, plainly.
        kind = str(how).split(":")[1]
        words = (NOT_STARTED.format(ADMISSION_WORDS.get(kind, "AR's resource check refused it")),
                 "not_started", "admission_refused")
    raise _Refused(*(words or (NOT_STARTED.format(_plain(how)[:80]), "not_started")))


def call_end(deadline: float, limit: float, row: dict) -> float:
    """imgstart1 (Codex): a workspace image call's end: its own end plus only the time a start took (the row's
    start_added_seconds), never past the step's end. The image and its save both use it."""
    return min(limit, deadline + row.get("start_added_seconds", 0.0))


class CancelledEvent:
    """imgstart1: an Event's is_set() and wait(seconds) over a cancelled() callable (a service call's own stop), for
    the shared start."""

    def __init__(self, cancelled: Callable[[], bool]) -> None:
        self._cancelled = cancelled

    def is_set(self) -> bool:
        return bool(self._cancelled())

    def wait(self, timeout: float | None = None) -> bool:
        ends = time.monotonic() + max(0.0, timeout or 0.0)
        while not self.is_set():
            left = ends - time.monotonic()
            if left <= 0:
                return False
            time.sleep(min(0.25, left))
        return True


def workspace_image(images: "ComfyJobImages", plan: dict, kind: str, deadline: float, *, clock: Callable[[], float],
                    cancelled: Callable[[], bool], authorize: Callable, mark: Callable[[str], None],
                    unmark: Callable[[], None], start_comfy=None, claim_comfy=None, row: dict | None = None,
                    limit: float | None = None) -> bytes:
    """imgtool1: one picture for application.workspaces.image_generate, by the job tool's own steps (make_image,
    settle_image), so every refusal is the job tool's words. `deadline` is the call's own end (monotonic). The image
    gets its full CALL_LIMIT_SECONDS from when the instance is ready, inside that end (imgfix2 (A)'s rule). imgstart1:
    with start_comfy/claim_comfy (cli_job_fabric.comfy_starter), a ComfyUI that is not running is started by the
    job tool's own shared start (ready_instance); without them it is NOT_RUNNING, as before. `limit` is the step's
    own end (default `deadline`): the start is bounded by it, and the call's end grows only by the time a start (or
    the wait for another's) took, never past it (call_end). mark/unmark: the pending image, before the submit, so a
    restart's recovery can cancel it (fix 2's rule). Raises ImageRefused."""
    def still_on(ends: float) -> None:
        if cancelled():
            raise _Refused(STOPPED, "stopped", settled=True)
        if clock() >= ends:
            raise _Refused(TIME_UP, "time_up", settled=True)

    still_on(deadline)
    row = {} if row is None else row
    limit = deadline if limit is None else limit
    # Only a start's own time (or the wait for another's) is added: ready_instance measures it around the start.
    instance = ready_instance(images, max(1.0, min(deadline - clock(), SERVICE_CALL_SECONDS)), row,
                              start_comfy=start_comfy, claim_comfy=claim_comfy, stopping=CancelledEvent(cancelled),
                              deadline=limit, clock=clock, took=lambda seconds: row.update(start_added_seconds=seconds))
    deadline = call_end(deadline, limit, row)
    ends = min(deadline, clock() + CALL_LIMIT_SECONDS)

    def cancel(operation: str) -> None:
        try:
            images.cancel(operation)
        except Exception as noted:
            note_failure("job_tools.image_cancel_failed",
                         "The image cancel did not go through; the image may keep running and its mark stays for recovery.",
                         component="job_tool_server", error=noted, code="image_cancel_failed",
                         correlation={"operation_id": operation})
            return  # The mark stays: the step's recovery (cli_job_fabric) tries again.
        unmark()

    data = make_image(images, plan, instance, ends, clock=clock, authorize=authorize,
                      still_on=lambda: still_on(ends), mark=mark, unmark=unmark, cancel=cancel,
                      settle=lambda operation: settle_image(
                          images, operation, ends, clock=clock, stopping=cancelled, heard=lambda: None,
                          unmark=unmark, cancel=lambda: cancel(operation)))
    actual = _kind_of(data)
    if actual is None:
        raise _Refused("AR's output was not a PNG, JPEG or WebP image; nothing was saved.", "wrong_kind")
    if actual != kind:
        raise _Refused(f"AR made a {IMAGE_TYPES[actual]} image, which was not saved under a {kind} name; ask again "
                       f"with a file ending {actual}.", "wrong_kind")
    return data


IMAGE_PENDING = "image-operation.json"  # In the job's records: the image AR submitted and has not settled (fix 2).


def read_pending(records: Path) -> dict | None:
    """The image a job's server submitted and did not see settled, from its records (fix 2), or None."""
    try:
        path = Path(records) / IMAGE_PENDING
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode) or info.st_size > 1024:
            return None
        value = json.loads(path.read_text(encoding="utf-8"))
        operation, capsule = value["operation_id"], value["capsule_id"]
    except (OSError, ValueError, KeyError, TypeError) as noted:
        if not isinstance(noted, FileNotFoundError):  # No record is the normal case, not a failure.
            note_failure("job_tools.pending_read_failed",
                         "The pending-image record could not be read or understood; it was treated as none, so recovery will not cancel a left-over image.",
                         component="job_tool_server", error=noted, code="pending_record_unreadable")
        return None
    if (not isinstance(operation, str) or re.fullmatch(r"job-image-[0-9a-f]{32}", operation) is None
            or not isinstance(capsule, str) or not capsule or "/" in capsule or len(capsule) > 256):
        return None
    return {"operation_id": operation, "capsule_id": capsule}


def _own(reply: Mapping, operation_id: str) -> Mapping:
    operation = reply.get("operation")
    if (not isinstance(operation, Mapping) or operation.get("operation_id") != operation_id
            or not isinstance(operation.get("state"), str)):
        raise _Refused(FAILED, "failed")  # Never another run's record, never its outputs.
    return operation


def _service_refusal(error: Exception) -> _Refused:
    refused = _refusal_words(error)
    request = getattr(error, "request_id", None)
    if isinstance(request, str) and re.fullmatch(r"job-tool/[0-9a-f]{32}", request):
        refused.request = request  # imgfix6 (C)
    return refused


def _conflict_kind(message) -> str:
    """stopfix1 (2): the fixed token of a comfy.conflict's kind (CONFLICTS), "other" when none matches."""
    if isinstance(message, str):
        for start, kind in CONFLICTS:
            if message.startswith(start):
                return kind
    return "other"


def _refusal_words(error: Exception) -> _Refused:
    refused = _refusal_words_of(error)
    if refused.code == "comfy.conflict":
        refused.conflict = _conflict_kind(getattr(error, "message", None) or str(error))
    return refused


def _refusal_words_of(error: Exception) -> _Refused:
    code, message = getattr(error, "code", None), getattr(error, "message", None) or str(error)
    if not isinstance(code, str):
        return _Refused(FAILED, "failed", error=error)  # Fix round (3): no service code: a crash; its type, for the row.
    if code == "comfy.conflict" and isinstance(message, str) and message.startswith(ADMISSION_REFUSED):
        return _Refused(GPU_BUSY, "gpu_busy", code)
    # settled=True below holds only where these come from: compile (no operation yet) and a refused submit;
    # ComfyJobImages.result clears it for any refusal after the submit (fix round 1 (1)).
    if code in PLAN_ERRORS:
        return _Refused(f"The plan did not compile: {_plain(message)} Correct the plan and call image_generate "
                        "again.", "plan_invalid", code, settled=True)
    if code == "comfy.invalid_request":
        return _Refused(AR_REFUSED, "refused", code, settled=True)
    return _Refused(f"The image could not be made ({_plain(code)}). Finish the work without it.", "failed", code)


class JobToolServer:
    """One job's tool server. start() before the job is launched; stop() when it ends, whatever the outcome."""

    def __init__(self, socket_path: Path, *, capsule_id: str, copy: Path, deadline: float,
                 service: Callable[[str, str, dict, float], Mapping],
                 authorize: Callable[[str, str, str, dict], bool],
                 record: Callable[[str, dict], None] | None = None,
                 clock: Callable[[], float] = time.monotonic, pending: Path | None = None,
                 start_comfy: Callable[[float, Callable[[], str | None], threading.Event],
                                       tuple[str | None, str]] | None = None,
                 claim_comfy: Callable[[str], bool] | None = None) -> None:
        if (not isinstance(capsule_id, str) or not capsule_id or capsule_id == "user" or "/" in capsule_id
                or not capsule_id.isprintable() or len(capsule_id) > 256):
            raise ValueError("a job tool server needs the job's own capsule id")
        copy = Path(copy)
        if not copy.is_absolute() or not copy.is_dir() or copy.is_symlink():
            raise ValueError("the job's copy must be a real folder")
        self.socket_path = Path(socket_path)
        self.principal = f"capsule/{capsule_id}"  # Never a default caller (decision 3).
        self.copy = copy
        self.deadline = float(deadline)
        self.images = ComfyJobImages(service, self.principal)
        self.authorize, self._record, self.clock = authorize, record, clock
        self.ended = EndedCalls()  # STEP1-D (D1)
        self._stopping = threading.Event()
        self._busy = threading.Lock()
        self._listener: socket.socket | None = None
        self._threads: list[threading.Thread] = []
        self._connections: set[socket.socket] = set()
        self._lock = threading.Lock()
        self._writing = threading.Lock()  # Fix 3: the stop check and the image's write, against stop().
        self.pending = None if pending is None else Path(pending)  # Fix 2: where the unsettled image is written.
        self._uncancelled: str | None = None  # Fix 2b: an image whose cancel failed; stop() tries once more.
        # imgfix2 (A): start_comfy(bound, find, stopping) -> (instance id or None, how): "started", "waited" (another
        # job's start), "found", or why not ("setting_off", "needs_full_auto", "no_gpu_free", "time_up", "stopped",
        # or the service's code). None: no start is offered, and the tools answer NOT_RUNNING as before.
        self.start_comfy = start_comfy
        # imgfix2 fix round (3): claim_comfy(instance id) -> False when this job's workflow has ended. Every instance
        # a call uses (found running, or waited for) is named as in use by the job's workflow, so another workflow's
        # end leaves it running while this one still uses it.
        self.claim_comfy = claim_comfy

    # Lifecycle ---------------------------------------------------------------------------------------------------
    def start(self) -> None:
        if self._listener is not None:
            raise RuntimeError("the job tool server is already started")
        try:
            if stat.S_ISSOCK(os.lstat(self.socket_path).st_mode):
                os.unlink(self.socket_path)  # A stale socket of this job's own run folder.
        except FileNotFoundError:
            pass
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(str(self.socket_path))
        os.chmod(self.socket_path, 0o600)
        listener.listen(MAX_CONNECTIONS)
        listener.settimeout(0.2)
        self._listener = listener
        thread = threading.Thread(target=self._accept, name="ar-job-tools", daemon=True)
        with self._lock:
            self._threads.append(thread)
        thread.start()

    def stop(self, timeout: float = 15.0) -> None:
        """End the server: an image being made is cancelled and its call answered; then every connection closes."""
        self._stopping.set()
        with self._writing:  # Fix 3: a write under way ends first; none starts after this (it sees the flag).
            pass
        if self._listener is not None:
            try:
                self._listener.close()
            except OSError:
                pass
        with self._lock:
            threads = list(self._threads)
        ends = time.monotonic() + timeout
        for thread in threads:
            thread.join(max(0.0, ends - time.monotonic()))
        if self._uncancelled is not None:  # Fix 2b: once more; if it fails again the record stays for a later look.
            self._cancel(self._uncancelled, {})
        with self._lock:
            for connection in list(self._connections):
                try:
                    connection.close()
                except OSError:
                    pass
            self._connections.clear()
        try:
            if stat.S_ISSOCK(os.lstat(self.socket_path).st_mode):
                os.unlink(self.socket_path)
        except FileNotFoundError:
            pass

    def __enter__(self) -> "JobToolServer":
        self.start()
        return self

    def __exit__(self, *_exc) -> None:
        self.stop()

    # Connections -------------------------------------------------------------------------------------------------
    def _accept(self) -> None:
        while not self._stopping.is_set():
            try:
                connection, _ = self._listener.accept()
            except socket.timeout:
                continue
            except OSError as noted:
                if not self._stopping.is_set():  # At stop() the listener is closed on purpose: that is not a failure.
                    note_failure("job_tools.accept_failed",
                                 "The job's tool socket stopped accepting connections; the job gets no new tool calls.",
                                 component="job_tool_server", error=noted, code="accept_failed")
                return
            try:
                pid, uid, gid = struct.unpack("3i", connection.getsockopt(
                    socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
            except OSError:
                try:
                    connection.close()
                except OSError:
                    pass
                continue
            with self._lock:
                self._threads = [t for t in self._threads if t.is_alive()]
                full = len(self._connections) >= MAX_CONNECTIONS
                if uid == os.getuid() and not full:
                    self._connections.add(connection)
            if uid != os.getuid() or full:
                connection.close()  # Only the job (AR's own user, mapped into its sandbox) may connect.
                continue
            thread = threading.Thread(target=self._serve, args=(_Connection(connection),),
                                      name="ar-job-tools-call", daemon=True)
            with self._lock:
                self._threads.append(thread)
            thread.start()

    def _serve(self, connection: "_Connection") -> None:
        try:
            while not self._stopping.is_set():
                line = connection.next_line(0.2)
                if line is _CLOSED:
                    return
                if line is None:
                    continue
                reply = self._handle(line, connection)
                if reply is not None and not connection.send(reply):
                    return
        finally:
            with self._lock:
                self._connections.discard(connection.socket)
            connection.close()

    # MCP ---------------------------------------------------------------------------------------------------------
    def _handle(self, line: bytes, connection: "_Connection") -> dict | None:
        try:
            message = json.loads(line)
        except (ValueError, UnicodeDecodeError):
            return _error(None, -32700, "Parse error")
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
            return _error(message.get("id") if isinstance(message, dict) else None, -32600, "Invalid request")
        if "id" not in message:
            return None  # A notification: nothing to answer (a cancel outside a call has nothing to stop).
        identity, method = message["id"], message["method"]
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        if method == "initialize":
            asked = params.get("protocolVersion")
            return _result(identity, {
                "protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "agent-rocko-job-tools", "version": "1"},
                "instructions": "AR's creative tools for this job: read node schemas with image_nodes, write a plan, "
                                "and image_generate runs it and saves the image into this project. Make a picture "
                                "the goal names with these tools, not by hand and not with code. AR starts ComfyUI "
                                "when it is not running. An image may take minutes, one at a time."})
        if method == "ping":
            return _result(identity, {})
        if method == "tools/list":
            return _result(identity, {"tools": [_NODES, _IMAGE]})
        if method == "tools/call":
            arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
            key = call_key(params.get("name"), arguments)  # STEP1-D (F2)
            if params.get("name") == NODES_TOOL:
                return _result(identity, self._image_nodes(arguments, key))
            if params.get("name") == IMAGE_TOOL:
                return _result(identity, self._image_generate(arguments, connection, identity, key))
            self.ended.add(key, NO_ROW)  # STEP1-D (F9): no row of its own; the CLI's row counts.
            return _error(identity, -32602, "Unknown tool")
        return _error(identity, -32601, "Method not found")

    def _remaining(self, ends: float) -> float:
        return ends - self.clock()

    def _ready_instance(self, timeout: float, row: dict) -> str:
        """imgfix2 (A): the ready instance (imgstart1: the shared ready_instance, moved out unchanged)."""
        return ready_instance(self.images, timeout, row, start_comfy=self.start_comfy, claim_comfy=self.claim_comfy,
                              stopping=self._stopping, deadline=self.deadline, clock=self.clock)

    # The tools ---------------------------------------------------------------------------------------------------
    def _image_nodes(self, arguments: dict, key: str | None = None) -> dict:
        started = self.clock()
        row: dict[str, Any] = {"outcome": "refused", "seconds": 0.0, "nodes": None}
        try:
            found = read_nodes(self.images, arguments, row, ready=lambda timeout: self._ready_instance(timeout, row),
                               clock=self.clock, deadline=self.deadline, stopped=self._stopping.is_set)
            answer = json.dumps(found, separators=(",", ":"))
            if found["more_matched"]:
                answer += "\n" + MORE_NODES
            return _text(answer, error=False)
        except _Refused as refused:
            row["outcome"] = refused.outcome
            if refused.code is not None:
                row["code"] = refused.code
            if refused.request is not None:
                row["service_request"] = refused.request  # imgfix6 (C)
            if refused.error is not None:
                row["error"] = refused.error  # Fix round (3): a type's name only.
            return _text(refused.words)
        except Exception as error:  # imgfix3 (F2): never "refused" for a crash; its type's name only, no message.
            row.update(outcome="failed", error=type(error).__name__[:64])
            return _text(TOOL_FAILED)
        finally:
            row["seconds"] = round(self.clock() - started, 1)
            self._emit(NODES_ROW, row, key)

    def _image_generate(self, arguments: dict, connection: "_Connection", identity: Any,
                        key: str | None = None) -> dict:
        started = self.clock()
        row: dict[str, Any] = {"outcome": "refused", "seconds": 0.0, "bytes": None, "cancel_sent": None}
        try:
            plan, parts, kind = _image_arguments(arguments)
            if started >= self.deadline:
                raise _Refused(TIME_UP, "time_up")
            if not self._busy.acquire(blocking=False):
                raise _Refused(ONE_AT_A_TIME, "busy")
            try:
                data = self._make(plan, connection, identity, started, row)
                actual = _kind_of(data)
                if actual is None:
                    raise _Refused("AR's output was not a PNG, JPEG or WebP image; nothing was saved.", "wrong_kind")
                if actual != kind:
                    raise _Refused(f"AR made a {IMAGE_TYPES[actual]} image, which was not saved under a {kind} "
                                   f"name; ask again with a file ending {actual}.", "wrong_kind")
                with self._writing:
                    if self._stopping.is_set():  # Fix 3: never once stop() has begun; the job's end is the end.
                        raise _Refused(STOPPED, "stopped")
                    _write(self.copy, parts, data)
            finally:
                self._busy.release()
            row.update(outcome="made", bytes=len(data))
            return _text(f"Saved a {IMAGE_TYPES[kind]} image ({max(1, len(data) // 1024)} KB) at "
                         f"{'/'.join(parts)}.", error=False)
        except _Refused as refused:
            row["outcome"] = refused.outcome
            if refused.code is not None:
                row["code"] = refused.code
            if refused.request is not None:
                row["service_request"] = refused.request  # imgfix6 (C)
            if refused.conflict is not None:
                row["conflict"] = refused.conflict  # stopfix1 (2)
            if refused.error is not None:
                row["error"] = refused.error  # Fix round (3): a type's name only.
            return _text(refused.words)
        except Exception as error:  # imgfix3 (F2): never "refused" for a crash; its type's name only, no message.
            row.update(outcome="failed", error=type(error).__name__[:64])
            return _text(TOOL_FAILED)
        finally:
            row["seconds"] = round(self.clock() - started, 1)
            self._emit(ROW, row, key)

    def _make(self, plan: dict, connection: "_Connection", identity: Any, started: float, row: dict) -> bytes:
        instance = self._ready_instance(self._remaining(min(self.deadline, started + SERVICE_CALL_SECONDS)), row)
        # imgfix2 (A): the image keeps its full CALL_LIMIT_SECONDS after a start, inside the job's own deadline.
        ends = min(self.deadline, (self.clock() if "comfy_start" in row else started) + CALL_LIMIT_SECONDS)
        return make_image(self.images, plan, instance, ends, clock=self.clock, authorize=self.authorize,
                          still_on=lambda: self._still_on(ends), mark=self._mark, unmark=self._unmark,
                          cancel=lambda operation: self._cancel(operation, row),
                          settle=lambda operation: self._settle(operation, connection, identity, ends, row))

    def _still_on(self, ends: float) -> None:
        """stopfix1 (1): before anything with an effect, the run must still be on: stopped or past its time, the call
        ends here with nothing submitted or marked. An instance it started stays up for the workflow's next run."""
        if self._stopping.is_set():
            raise _Refused(STOPPED, "stopped", settled=True)
        if self.clock() >= ends:
            raise _Refused(TIME_UP, "time_up", settled=True)

    def _settle(self, operation: str, connection: "_Connection", identity: Any, ends: float, row: dict) -> bytes:
        return settle_image(self.images, operation, ends, clock=self.clock, stopping=self._stopping.is_set,
                            heard=lambda: connection.poll(identity), unmark=self._unmark,
                            cancel=lambda: self._cancel(operation, row))

    def _cancel(self, operation: str, row: dict) -> None:
        try:
            self.images.cancel(operation)
            row["cancel_sent"] = True
            self._uncancelled = None
            self._unmark()
        except Exception as noted:
            note_failure("job_tools.image_cancel_failed",
                         "The image cancel or the clearing of its pending mark did not go through; the mark stays and one more try is made when the job ends.",
                         component="job_tool_server", error=noted, code="image_cancel_failed",
                         correlation={"operation_id": operation})
            row["cancel_sent"] = False  # The mark stays: stop() tries once more, then the job's end or a recovery.
            self._uncancelled = operation

    def _mark(self, operation: str) -> None:
        """Fix 2: the image about to be submitted, in the job's records (written whole, owner only)."""
        if self.pending is None:
            return
        part = self.pending.with_name(self.pending.name + ".part")
        descriptor = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump({"operation_id": operation, "capsule_id": self.principal.removeprefix("capsule/")}, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(part, self.pending)

    def _unmark(self) -> None:
        if self.pending is None:
            return
        try:
            os.unlink(self.pending)
        except FileNotFoundError:
            pass

    def _emit(self, kind: str, row: dict, key: str | None = None) -> None:
        written = False
        if self._record is not None:
            try:
                self._record(kind, dict(row))
                written = True
            except Exception:
                pass  # A row that can't be written never changes the answer.
        if key is not None:  # STEP1-D (F2, F9): every ended call's entry; with no row written, NO_ROW.
            self.ended.add(key, ended_entry(kind, row) if written else NO_ROW)


def _recipe_words(card: str) -> str:
    """Rocko's own recipe words, cut to the steps these tools leave to the CLI (the card itself is not edited)."""
    picked = []
    for sentence in card.split(". "):
        sentence = sentence.strip()
        if sentence.startswith("Use exact installed node/model schemas"):
            picked.append(sentence.split(";")[0])
        elif sentence.startswith(("Use short subject-first prompts", "submit the same named-socket plan")):
            picked.append(sentence)
    return ". ".join(picked) + "." if picked else ""


RECIPE_WORDS = _recipe_words(_CREATIVE_RECIPE_INDEX_V33)

_NODES = {
    "name": NODES_TOOL,
    "description": "Read the live ComfyUI node schemas you need for an image plan (inputs, outputs, allowed values), "
                   "from AR's ready ComfyUI. " + RECIPE_WORDS,
    "inputSchema": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "minLength": 1, "maxLength": MAX_QUERY_CHARS,
                      "description": "Words of the node class, such as KSampler, or CheckpointLoader."},
            "exact": {"type": "boolean", "description": "true: query is one exact class name."},
        },
        "required": ["query"],
        "additionalProperties": False,
    },
    # codextools1 (B): it only reads schemas from ComfyUI. image_generate starts ComfyUI and writes a file: no hint.
    "annotations": {"readOnlyHint": True},
}
# imgnodes1: the mediated workspace tool shows these, not a second copy.
NODES_WORDS, NODES_PROPERTIES = _NODES["description"], _NODES["inputSchema"]["properties"]

_IMAGE = {
    "name": IMAGE_TOOL,
    "description": "Run a ComfyUI plan with AR's local image generator and save its first image into this project. "
                   + RECIPE_WORDS + " image_generate is that submit: AR compiles the plan (a plan that does not "
                   "compile comes back with the compiler's words), runs it, waits and saves the image. ComfyUI's "
                   "SaveImage writes PNG. When ComfyUI is not running AR starts it first, which can add a few minutes; "
                   "one image at a time. Make a picture the goal names with this tool, not by hand and not with code. "
                   "If AR answers that it can't (Needs Full auto, ComfyUI could not be started, GPU busy), finish "
                   "without it.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "plan": {"type": "object", "description": "A named-socket plan: {\"nodes\": [{\"key\", \"class\", "
                                                      "\"params\"}], \"connections\": [{\"from\": \"key.OUTPUT\", "
                                                      "\"to\": \"key.input\"}]}."},
            "file": {"type": "string", "description": "Where to save it in this project: a relative path ending "
                                                      ".png, .jpg or .webp, such as images/hero.png."},
        },
        "required": ["plan", "file"],
        "additionalProperties": False,
    },
}


MORE_NODES = "More nodes matched: ask with a narrower query, or the exact class with exact=true."
# imgnodes1 fix round (3): what a node's own text may carry of the host. ComfyUI's input_schema check (comfy_api
# _bounded_node_schema) refuses a value that starts with a private path; names, descriptions, aliases, keys and paths
# inside text pass it. The read replaces each with a mark, so neither tool shows them to a model.
_REST = r"(?:[^\s\"'<>|]*[^\s\"'<>|.,;:!?)\]])?"  # The rest of a path or URL, never the sentence's closing mark.
_HOST_PATH = re.compile(
    r"(?i)\bfile:" + _REST  # file: URIs
    + r"|(?<![\w])[A-Za-z]:[\\/]" + _REST  # C:\... or C:/...
    + r"|(?:\\\\|//)[^\s\"'<>/\\]+[\\/]" + _REST  # \\server\share, //server/share
    + r"|(?<![\w.~-])/(?:Users|Volumes|app|config|data|etc|home|media|mnt|models|opt|private|root|run|srv|tmp|usr"
    r"|var|workspace)(?=/|\b)" + _REST)
_ADDRESS = re.compile(
    r"(?i)\b[a-z][a-z0-9+.-]*://" + _REST  # any URL (http://127.0.0.1:8188/..., ws://...)
    + r"|\blocalhost(?::\d{1,5})?\b"
    r"|(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?::\d{1,5})?(?![\w.])"  # IPv4, with a port
    r"|\[[0-9a-f:]*:[0-9a-f:]*\](?::\d{1,5})?")  # [IPv6]


def clean_host_text(value: Any) -> Any:
    """Each string and mapping key with host paths as [path] and addresses as [address]; other values as they are."""
    if isinstance(value, str):
        return _HOST_PATH.sub("[path]", _ADDRESS.sub("[address]", value))
    if isinstance(value, Mapping):
        return {clean_host_text(key) if isinstance(key, str) else key: clean_host_text(item)
                for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean_host_text(item) for item in value]
    return value


def read_nodes(images: "ComfyJobImages", arguments: dict, row: dict, *, ready: Callable[[float], str],
               clock: Callable[[], float], deadline: float, stopped: Callable[[], bool] = lambda: False) -> dict:
    """{"nodes", "more_matched"}: the live node schemas of a ready ComfyUI, at most MAX_NODES_ANSWER_CHARS as JSON.
    imgnodes1: moved out of JobToolServer._image_nodes, so the job tool and the workspace tool share one read.
    ready(timeout) gives the ready instance (ready_instance: it may start ComfyUI); the read then has
    SERVICE_CALL_SECONDS, never past deadline (imgfix2). Fix round (2): a stop (`stopped`: the job's, or the step's,
    which its end sets) is checked before each service call, as imgtool1's result look does. Fix round (3): host paths
    and addresses are cleaned from what is returned (clean_host_text). Raises _Refused."""
    query, exact = _node_arguments(arguments)
    started = clock()
    if stopped():
        raise _Refused(STOPPED, "stopped")
    if started >= deadline:
        raise _Refused(TIME_UP, "time_up")
    instance = ready(min(deadline, started + SERVICE_CALL_SECONDS) - clock())
    ends = min(deadline, clock() + SERVICE_CALL_SECONDS)  # imgfix2: the read's time after a start.
    if stopped():
        raise _Refused(STOPPED, "stopped")
    if clock() >= ends:
        raise _Refused(TIME_UP, "time_up")
    found = images.nodes(instance, query, exact, ends - clock())
    nodes = [clean_host_text(node) for node in found.get("nodes") or () if isinstance(node, Mapping)]
    shown, more = list(nodes), bool(found.get("has_more"))
    answer = json.dumps({"nodes": shown, "more_matched": more}, separators=(",", ":"))
    while len(answer) > MAX_NODES_ANSWER_CHARS and shown:
        shown.pop()
        more = True
        answer = json.dumps({"nodes": shown, "more_matched": more}, separators=(",", ":"))
    row.update(outcome="read", nodes=len(shown))
    return {"nodes": shown, "more_matched": more}


def _node_arguments(arguments: dict) -> tuple[str, bool]:
    if set(arguments) - {"query", "exact"}:
        raise _Refused("image_nodes takes query and exact only.", "invalid")
    query, exact = arguments.get("query"), arguments.get("exact", False)
    if (not isinstance(query, str) or not query.strip() or len(query) > MAX_QUERY_CHARS
            or not query.isprintable() or not isinstance(exact, bool)):
        raise _Refused(f"query must be printable text of 1 to {MAX_QUERY_CHARS} characters; exact true or false.",
                       "invalid")
    return query.strip(), exact


def _image_arguments(arguments: dict) -> tuple[dict, tuple[str, ...], str]:
    if set(arguments) - {"plan", "file"}:
        raise _Refused("image_generate takes plan and file only.", "invalid")  # Never an artifact id of the CLI's.
    plan = arguments.get("plan")
    words = f"plan must be a named-socket plan object with nodes, of at most {MAX_PLAN_BYTES // 1024} KB."
    if not isinstance(plan, dict) or not isinstance(plan.get("nodes"), list) or not plan["nodes"]:
        raise _Refused(words, "invalid")
    try:
        if len(json.dumps(plan, separators=(",", ":"), allow_nan=False).encode("utf-8")) > MAX_PLAN_BYTES:
            raise _Refused(words, "invalid")
    except (TypeError, ValueError):
        raise _Refused(words, "invalid") from None
    parts, kind = _target(arguments.get("file"))
    return plan, parts, kind


def _target(file: Any) -> tuple[tuple[str, ...], str]:
    words = "file must be a relative path inside this project ending .png, .jpg or .webp, such as images/hero.png."
    if (not isinstance(file, str) or not file or len(file) > MAX_PATH_CHARS or "\\" in file or "\x00" in file
            or not file.isprintable()):
        raise _Refused(words, "invalid")
    path = PurePosixPath(file)
    parts = path.parts
    if (path.is_absolute() or not parts or len(parts) > MAX_PATH_DEPTH or str(path) != file
            or any(part in ("", ".", "..", ".git") or len(part.encode("utf-8")) > 255 for part in parts)
            or path.suffix not in IMAGE_TYPES or path.name == path.suffix):
        raise _Refused(words, "invalid")
    return parts, path.suffix


def _kind_of(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


def _write(copy: Path, parts: tuple[str, ...], data: bytes) -> None:
    """Write data at parts under copy: every folder opened without following a link, made when missing; the file
    written beside its place and moved in, so a reader never sees half an image."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    folder = os.open(copy, flags)
    try:
        for part in parts[:-1]:
            try:
                os.mkdir(part, 0o755, dir_fd=folder)
            except FileExistsError:
                pass
            try:
                inner = os.open(part, flags, dir_fd=folder)
            except OSError:
                raise _Refused("The folder for that file is not a plain folder in this project; nothing was saved.",
                               "not_a_folder") from None
            os.close(folder)
            folder = inner
        name = parts[-1]
        try:
            if not stat.S_ISREG(os.stat(name, dir_fd=folder, follow_symlinks=False).st_mode):
                raise _Refused("That file's place holds something that is not a plain file; nothing was saved.",
                               "not_a_file")
        except FileNotFoundError:
            pass
        temporary = f".ar-{uuid.uuid4().hex}.tmp"
        handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644,
                         dir_fd=folder)
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(handle, view):]
            os.fsync(handle)
        except BaseException:
            os.close(handle)
            os.unlink(temporary, dir_fd=folder)
            raise
        os.close(handle)
        try:
            os.replace(temporary, name, src_dir_fd=folder, dst_dir_fd=folder)
        except BaseException:
            os.unlink(temporary, dir_fd=folder)
            raise
    finally:
        os.close(folder)


def _plain(words: Any) -> str:
    words = " ".join(str(words).split())
    return words[:MAX_WORDS_CHARS] if words and words.isprintable() else "no details"


def call_key(name, arguments) -> str | None:
    """STEP1-D (F2): one call's pairing key: the CLI worker's own step digest of the tool's name as the CLI calls it
    (AR's one MCP server: "mcp__ar__" + the server's name) and its input (claude_sdk_worker._digest, the same function
    the worker puts on its tool_done line as "step"). The server and the runner make it from the same two values, so
    a use pairs only with its own call; two uses of one tool with the same input pair in order. None if it can't be
    made."""
    try:
        from .claude_sdk_worker import _digest
        return _digest("mcp__ar__" + name, arguments) if isinstance(name, str) else None
    except Exception:
        return None


NO_ROW = {"word": "no_row", "counted": False, "quiet": False}
# STEP1-D (K1): the only server words that end a call with no failure anywhere, so the CLI's row of the same use takes
# the word and does not count. Every other word not counted and not good makes the CLI's row count (in doubt, count).
QUIET_WORDS = {
    "stopped": "a Stop or the job's end ended the call before it ran or finished (chat and job servers)",
    "left_pending": "a Stop came while the call's card waited; the card is left for the next start to decline",
    "declined": "the person declined the call's card (approval_declined)",
    "not_answered": "nobody answered the call's card in time (approval_not_answered)",
    "superseded": "a newer card replaced the call's card (approval_superseded)",
    "needs_card": "the call waits for the person's card; it did not run",
}


def ended_entry(event_type: str, row) -> dict:
    """STEP1-D (F9, F10): what a server's written row for one ended call says, for the CLI's row of the same use:
    counted (the row counts, or passes on a counted row) with that failure's code and kind; quiet (K1: only a word of
    QUIET_WORDS) with its word; else neither, and the CLI's failed row counts.
    Judged by the standard itself (log_failure.failure_of on the row as the log keeps it). Never raises."""
    try:
        from .log_failure import PASSED_ON_KEY, failure_of
        word = str(row.get("outcome") or "unknown")[:48]
        if row.get(PASSED_ON_KEY) is True:
            return {"word": word, "counted": True, "quiet": False, "code": row.get("passed_on_code"),
                    "kind": row.get("passed_on_kind")}
        failure = failure_of({"event_type": event_type, "outcome": row.get("outcome"), "level": "INFO",
                              "details": dict(row)})
        if failure is not None:
            return {"word": word, "counted": True, "quiet": False, "code": failure["code"], "kind": failure["kind"]}
        # K1: quiet only for QUIET_WORDS; a good end; any other word (one added later too) is no good end and no named
        # quiet one: the CLI's row counts.
        return {"word": word, "counted": False, "quiet": word in QUIET_WORDS}
    except Exception:
        return dict(NO_ROW)


class EndedCalls:
    """STEP1-D (D1, F2): one tool server's entries for EVERY call it ended (good or not), by call_key, oldest first
    per key: the entry of ended_entry, or NO_ROW when no row of its own was written. The CLI job's runner takes the
    entry of each ended use of an AR tool by the use's own step digest (failed or not), so a use takes only its own
    call's entry and nothing shifts. A server lives for one job (a new job, a new server), so entries never cross
    jobs; an entry no use takes (the CLI never reported it, or the use ended before the row) stays until the server
    goes. Bounded: past LIMIT the oldest go, and a use whose entry went counts. Never raises."""

    LIMIT = 256

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: list[tuple[str, dict]] = []

    def add(self, key, entry) -> None:
        try:
            if isinstance(key, str) and isinstance(entry, dict):
                with self._lock:
                    self._entries.append((key, dict(entry)))
                    del self._entries[:-self.LIMIT]
        except Exception:
            pass

    def take(self, key) -> dict | None:
        try:
            with self._lock:
                for index, (named, entry) in enumerate(self._entries):
                    if named == key:
                        del self._entries[index]
                        return entry
        except Exception:
            pass
        return None


def _text(words: str, *, error: bool = True) -> dict:
    return {"content": [{"type": "text", "text": words}], "isError": error}


def _result(identity: Any, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": identity, "result": result}


def _error(identity: Any, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": identity, "error": {"code": code, "message": message}}


_CLOSED = object()


class _Connection:
    """One CLI's connection: lines in, replies out. While a call is running, poll() reads what the CLI sends
    meanwhile: a cancel of that call is reported, other messages wait their turn, and a closed socket is reported."""

    MAX_QUEUED_LINES = 64
    MAX_QUEUED_BYTES = 2 * 1024 * 1024
    _UNPARSED = object()

    def __init__(self, sock: socket.socket) -> None:
        self.socket = sock
        self.buffer = bytearray()
        self.lines: deque[bytes] = deque()
        self._parsed_lines: deque[Any] = deque()
        self._queued_bytes = 0
        self.closed = False

    def _read(self, timeout: float) -> None:
        if self.closed:
            return
        try:
            wait = max(0.0, timeout)
            if hasattr(select, "poll") and (
                isinstance(self.socket, int) or callable(getattr(self.socket, "fileno", None))
            ):
                poller = select.poll()
                poller.register(self.socket, select.POLLIN)
                ready = bool(poller.poll(max(1, int(wait * 1000)) if wait > 0 else 0))
            else:
                rlist, _, _ = select.select([self.socket], [], [], wait)
                ready = bool(rlist)
            if not ready:
                return
            data = self.socket.recv(65536)
        except OSError:
            data = b""
        if not data:
            self.closed = True
            return
        self.buffer += data
        while b"\n" in self.buffer:
            line, _, rest = bytes(self.buffer).partition(b"\n")
            self.buffer = bytearray(rest)
            if len(line) > MAX_LINE:
                self.closed = True
                return
            if line.strip():
                if (
                    len(self.lines) >= self.MAX_QUEUED_LINES
                    or self._queued_bytes + len(line) > self.MAX_QUEUED_BYTES
                ):
                    self.closed = True
                    return
                self.lines.append(line)
                self._parsed_lines.append(self._UNPARSED)
                self._queued_bytes += len(line)
        if len(self.buffer) > MAX_LINE:
            self.closed = True  # A message past the bound: the connection ends.

    def next_line(self, timeout: float):
        if not self.lines:
            self._read(timeout)
        if self.lines:
            line = self.lines.popleft()
            if self._parsed_lines:
                self._parsed_lines.popleft()
            self._queued_bytes = max(0, self._queued_bytes - len(line))
            return line
        return _CLOSED if self.closed else None

    def poll(self, identity: Any) -> str | None:
        """'cancelled' when the CLI cancelled request `identity`, 'cut_short' when it went away, else None."""
        self._read(0)
        while len(self._parsed_lines) < len(self.lines):
            self._parsed_lines.append(self._UNPARSED)
        for idx, line in enumerate(list(self.lines)):
            parsed = self._parsed_lines[idx]
            if parsed is self._UNPARSED:
                try:
                    parsed = json.loads(line)
                except (ValueError, UnicodeDecodeError):
                    parsed = None
                self._parsed_lines[idx] = parsed
            if (isinstance(parsed, dict) and parsed.get("method") == "notifications/cancelled"
                    and isinstance(parsed.get("params"), dict) and parsed["params"].get("requestId") == identity):
                del self.lines[idx]
                del self._parsed_lines[idx]
                self._queued_bytes = max(0, self._queued_bytes - len(line))
                return "cancelled"
        return "cut_short" if self.closed else None

    def send(self, reply: dict) -> bool:
        if self.closed:
            return False
        try:
            self.socket.settimeout(5.0)
            self.socket.sendall(json.dumps(reply, separators=(",", ":")).encode("utf-8") + b"\n")
            return True
        except OSError:
            self.closed = True
            return False

    def close(self) -> None:
        try:
            self.socket.close()
        except OSError:
            pass
