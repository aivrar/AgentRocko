"""Nested task joins projected from existing H1/H3 and delivery receipts.

This helper owns no queue, mutable state, or persistence authority. Model segments
remain independently receipted; only the H3 supervisor completes the parent task.
"""

from dataclasses import replace
import json
import threading
import time

from .harness_artifacts import ImmutableHarnessArtifact
from .harness_context import recalled_user_content
from .harness_event_store import HarnessEventSpec, operation_stream_id, session_stream_id
from .model_provider import ModelExecutionResult
from .orchestration_workflow_journal import WorkflowControlPoll
from .recursive_operation_supervisor import SupervisedAcceptanceEvidence, SupervisedWorkloadOutcome
from .workflow_completion_notice import WorkflowTaskContinuation
from .workflow_delivery_journal import _hash, validate_parent_workload

PREPARED = "orchestrator.workload.child_wait_prepared"
_CLEAR = {"released", "expired", "revoked"}
_DELIVERY_TERMINAL = {"delivered", "failed", "cancelled", "indeterminate", "blocked"}


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def event_reference(event):
    return {key: getattr(event, key) for key in ("stream_id", "event_id", "event_hash")}


class NestedWorkflows:
    def __init__(self, runtime):
        self.runtime = runtime
        self.controller = runtime.controller
        self.fabric = self.controller.fabric
        self.store = self.fabric.event_store
        self.journal = runtime.delivery.journal
        self.clock = time.time_ns

    def deadline(self, config, *, for_delivery=False):
        if "completion_delivery" not in config:
            return None
        root = self.journal.validate_workflow(config)
        deadline = root["expires_at_ns"]
        completed_workflow_id = config["workflow_id"] if for_delivery else None
        seen = set()
        while True:
            _require(config["workflow_id"] not in seen and len(seen) < root["limits"]["max_workflows"],
                     "nested deadline ancestry is cyclic or oversized")
            seen.add(config["workflow_id"])
            state = self.controller._journal(config["workflow_id"]).snapshot()
            if config["workflow_id"] == completed_workflow_id:
                # Reporting completed work belongs to the owner's remaining
                # task budget. Keep the original root and every ancestor limit.
                _require(state["status"] in {"accepted", "blocked", "cancelled"},
                         "delivery deadline requires a terminal workflow")
            elif state["rounds"] or "repeat" in config:
                from .orchestration_workflow import catch_all_of  # Source307b: growth and paused time count.
                deadline = min(deadline, catch_all_of(state, now_ns=self.clock())["ends_at_ns"])
            parent = config["completion_delivery"].get("parent")
            if "repeat_parent" in config:
                self.runtime.repetitions.parent(config)
                parent = config["repeat_parent"]
            if parent is None:
                return deadline
            config = self.controller._journal(parent["workflow_id"]).snapshot()["config"]
            _require(self.journal.validate_workflow(config)["root_id"] == root["root_id"],
                     "nested deadline ancestry changed roots")

    def expired(self, config, *, for_delivery=False):
        deadline = self.deadline(config, for_delivery=for_delivery)
        return deadline is not None and self.clock() >= deadline

    def cancellation(self, child_config, caller, *, for_delivery=False):
        parent = child_config.get("repeat_parent") or child_config.get("completion_delivery", {}).get("parent")
        deadline = self.deadline(child_config, for_delivery=for_delivery)
        if deadline is None:
            return caller
        current = [deadline]  # Source307b: re-read when reached; an ancestor's catch-all may have grown.
        nested = self

        def grew():
            try:
                fresh = nested.deadline(child_config, for_delivery=for_delivery)
            except Exception:
                return False
            if fresh is None or fresh <= current[0]:
                return False
            current[0] = fresh
            return clock() < fresh
        journal = None if parent is None else self.controller._journal(parent["workflow_id"])
        def clock():
            return self.clock()

        class Cancellation:
            def __init__(self):
                from .model_call_watch import HardEndGrace
                self.reason = None
                self.control_poll = WorkflowControlPoll()
                self.lock = threading.Lock()
                self.grace = HardEndGrace()  # Source307b: a call streaming at the ancestry's end gets its quiet window.

            def attach_watch(self, watch):
                from .model_call_watch import attach_watch
                self.grace.attach_watch(watch)
                attach_watch(caller, watch)

            @property
            def deadline_unix_ns(self):
                from .model_cancellation import cancellation_deadline_unix_ns
                outer = cancellation_deadline_unix_ns(caller)
                return current[0] if outer is None else min(current[0], outer)

            def is_set(self):
                with self.lock:
                    if self.reason is not None:
                        return True
                    if caller is not None and caller.is_set():
                        self.reason = getattr(caller, "reason", None) or "caller_cancelled"
                    elif clock() >= current[0] and not grew() and not self.grace.holds():
                        self.reason = "workflow_deadline"
                    elif journal is not None and self.control_poll.is_cancelled(journal):
                        self.reason = "user_cancelled"
                    return self.reason is not None

            def refresh_now(self):
                refresh = getattr(caller, "refresh_now", None)
                if refresh is not None:
                    refresh()
                with self.lock:
                    grew()

        return Cancellation()

    def children(self, config):
        if "completion_delivery" not in config:
            return []
        root = self.journal.validate_workflow(config)
        return [row for row in root["workflows"].values()
                if row.get("parent", {}).get("workflow_id") == config["workflow_id"]]

    def validate_submission(self, context, workflow_id):
        if not context.principal.principal_id.startswith("capsule/"):
            return
        from .workflow_delivery_origin import resolve_workflow_continuation
        caller = context.principal.principal_id.removeprefix("capsule/")
        origin = resolve_workflow_continuation(self.runtime, context,
            owner_capsule_id=caller, command_id=context.request_id, attach_workload=True)
        if "parent" in origin:
            config = self.controller._journal(workflow_id).snapshot()["config"]
            self.journal.validate_workflow(config)
            _require(config["completion_delivery"].get("parent") == origin["parent"],
                     "recursive workflow submission lacks its exact parent attachment")

    def control_children(self, config):
        for row in self.children(config):
            child = self.controller._journal(row["workflow_id"])._read()
            if child is None:
                continue  # A charged create intent never became an executable workflow.
            if child["status"] == "ready" and child["desired_control"] != "cancelled":
                self.runtime.control(row["workflow_id"], "cancel", "nested-cancel-" + _hash(row)[:32])
            notice = self.runtime.completion_notice(row["workflow_id"])
            if notice is not None:
                capsule = self.fabric._chat_capsule(row["owner_capsule_id"])
                events = self.store.read_correlation(session_stream_id(capsule.session), notice.request_id)
                if events:
                    self.fabric.cancel_chat(capsule_id=capsule.capsule_id, request_id=notice.request_id)

    def terminal_children_clear(self, config, *, require_owner_released=False):
        for row in self.children(config):
            child = self.controller._journal(row["workflow_id"])._read()
            if child is None:
                continue
            public = self.controller.read(row["workflow_id"])
            if public["status"] not in {"accepted", "blocked", "cancelled"} or public["resource_status"] != "clear":
                return False
            if require_owner_released and not self.runtime.workflow_owner_released(row["workflow_id"]):
                return False
            # A completion turn can still hold resources after its child job exits.
            notice = self.runtime.completion_notice(row["workflow_id"])
            if notice is not None:
                operation_id, _wid, _gid = self.fabric._chat_tool_operation_ids(
                    row["owner_capsule_id"], notice.request_id)
                operation = self.fabric._operation_authority(operation_id).snapshot()
                if operation is not None and any(w.lease_id is not None and
                        self.fabric.resource_broker.lease_view(w.lease_id).status not in _CLEAR
                        for w in operation.workloads):
                    return False
        return True

    def cleanup_pending(self, workflow_id, *, state=None):
        state = self.controller._journal(workflow_id).snapshot() if state is None else state
        if state["status"] not in {"blocked", "cancelled"} or not self.children(state["config"]):
            return False
        _entry, saved = self.controller._current_operation(state)
        if (state["desired_control"] == "cancelled" and saved is not None
                and saved["operation"]["status"] not in {"completed", "failed", "cancelled"}):
            return False  # Settle the parent's exact Stop before waiting on children.
        return (self.controller._resource_status(state, saved, include_descendants=False) == "clear"
                and not self.terminal_children_clear(state["config"], require_owner_released=True))

    def _source_events(self, parent):
        capsule = self.fabric._chat_capsule(parent["capsule_id"])
        stream = operation_stream_id(capsule.session, parent["operation_id"])
        _require(parent["accepted_event"]["stream_id"] == stream,
                 "nested source model stream changed")
        events = self.store.read_correlation(
            stream, f"recursive-model/{parent['workload_id']}/{parent['attempt']}")
        accepted = [e for e in events if e.event_type == "recursive.model.accepted"]
        _require(len(accepted) == 1 and event_reference(accepted[0]) == parent["accepted_event"],
                 "nested source model acceptance changed")
        _require(accepted[0].payload.get("workload_id") == parent["workload_id"]
                 and accepted[0].payload.get("attempt") == parent["attempt"]
                 and accepted[0].payload.get("role") == "worker",
                 "nested source model assignment changed")
        return accepted[0], events

    def resolve_parent(self, context, snapshot, plan, workflow):
        spec = next(s for s in plan["workloads"] if s["workload_id"] == context.mediated_workload_id)
        state = next(w for w in snapshot.workloads if w.workload_id == context.mediated_workload_id)
        _require(spec["role"] == "worker" and workflow["status"] == "ready"
                 and workflow["desired_control"] == "active" and workflow["rounds"]
                 and workflow["rounds"][-1]["operation_id"] == context.operation_id,
                 "nested workflow requires the current active parent worker")
        capsule = self.fabric._chat_capsule(spec["capsule_id"])
        _require(capsule.capsule_kind == "sub_orchestrator", "nested owner must be a sub-orchestrator")
        stream = operation_stream_id(capsule.session, context.operation_id)
        events = self.store.read_correlation(stream, f"recursive-model/{state.workload_id}/{state.attempt}")
        accepted = [e for e in events if e.event_type == "recursive.model.accepted"]
        _require(len(accepted) == 1 and not any(e.event_type in {
            "recursive.model.completed", "recursive.model.failed"} for e in events),
            "nested workflow requires an active canonical model segment")
        return validate_parent_workload({
            "workflow_id": workflow["workflow_id"], "operation_id": context.operation_id,
            "workload_id": state.workload_id, "attempt": state.attempt,
            "capsule_id": spec["capsule_id"], "round_index": workflow["rounds"][-1]["round_index"],
            "graph_sha256": snapshot.graph.sha256(), "assignment_sha256": _hash(spec),
            "context_sha256": _hash(plan["workflow_context"]),
            "accepted_event": event_reference(accepted[0]),
        })

    def _parent(self, child_config, *, check_authority=True):
        self.journal.validate_workflow(child_config)
        parent = validate_parent_workload(child_config["completion_delivery"]["parent"])
        state = self.controller._journal(parent["workflow_id"]).snapshot()
        root = self.journal.validate_workflow(state["config"])
        _require(root["root_id"] == child_config["completion_delivery"]["root_id"],
                 "nested workflow root changed")
        _require(state["rounds"] and state["rounds"][-1]["operation_id"] == parent["operation_id"]
                 and state["rounds"][-1]["round_index"] == parent["round_index"],
                 "nested parent round is stale")
        plan = self.fabric._operation_plan(parent["operation_id"])
        spec = next(s for s in plan["workloads"] if s["workload_id"] == parent["workload_id"])
        operation = self.fabric._operation_authority(parent["operation_id"]).snapshot()
        workload = next(w for w in operation.workloads if w.workload_id == parent["workload_id"])
        _require(operation.graph.sha256() == parent["graph_sha256"]
                 and _hash(spec) == parent["assignment_sha256"]
                 and _hash(plan["workflow_context"]) == parent["context_sha256"]
                 and workload.attempt == parent["attempt"]
                 and workload.owner_capsule_id == parent["capsule_id"]
                 and child_config["owner_capsule_id"] == parent["capsule_id"],
                 "nested parent assignment changed")
        self._source_events(parent)
        if check_authority:
            self.controller._check_authority(state["config"])
        return parent, state, workload, spec

    def child_for(self, operation_id, workload_id, *, plan=None):
        # A caller that already verified the plan from its own observation passes it: one journal replay, not two.
        plan = self.fabric._operation_plan(operation_id) if plan is None else plan
        context = plan.get("workflow_context")
        if context is None:
            return None
        config = self.controller._journal(context["workflow_id"]).snapshot()["config"]
        if "completion_delivery" not in config:
            return None
        root = self.journal.validate_workflow(config)
        rows = [row for row in root["workflows"].values()
                if row.get("parent", {}).get("operation_id") == operation_id
                and row["parent"]["workload_id"] == workload_id]
        _require(len(rows) <= 1, "duplicate nested workflow attachment")
        if not rows:
            return None
        return self.controller._journal(rows[0]["workflow_id"]).snapshot()["config"]

    def child_reads(self, operation_id, snapshot, *, principal_id, byte_limit, events=None):
        """Links only: exact attachment and existing child content permission.

        Given the caller's observed events, the plan comes from that same observation, so the operation's journal is
        not replayed again per workload and the links can't mix in a write made after the caller's snapshot."""
        plan = (self.fabric._operation_plan(operation_id) if events is None
                else self.fabric._operation_plan_from_events(operation_id, snapshot, events)[0])
        specs = {s['workload_id']: s for s in plan['workloads']}
        rows = []
        used = 0
        for workload in sorted(snapshot.workloads, key=lambda w: w.workload_id):
            if len(rows) >= 8:
                break
            child = self.child_for(operation_id, workload.workload_id, plan=plan)
            if child is None:
                continue
            self.journal.validate_workflow(child)
            parent = validate_parent_workload(child['completion_delivery']['parent'])
            # A historical operation may be read after a later round starts.
            # Verify its immutable assignment, not the parent's latest round.
            spec = specs[workload.workload_id]
            if (parent['operation_id'] != operation_id
                    or parent['workload_id'] != workload.workload_id
                    or parent['attempt'] != workload.attempt
                    or parent['capsule_id'] != workload.owner_capsule_id
                    or parent['graph_sha256'] != snapshot.graph.sha256()
                    or parent['assignment_sha256'] != _hash(spec)
                    or parent['context_sha256'] != _hash(plan['workflow_context'])
                    or child['owner_capsule_id'] != workload.owner_capsule_id):
                continue
            if not self.fabric.capsule_permission_allowed(principal_id=principal_id,
                    capsule_id=child['owner_capsule_id'], permission='read_content'):
                continue
            row = {'workload_id':workload.workload_id,
                   'capability_id':'orchestrators.read',
                   'request':{'action':'workflow','workflow_id':child['workflow_id']}}
            size = len(json.dumps(row, ensure_ascii=False).encode('utf-8'))
            if used + size > byte_limit:
                continue
            rows.append(row)
            used += size
        return rows

    def prepare(self, context, spec, prompt, system_context, outcome, provider):
        child = self.child_for(context.operation_id, spec["workload_id"])
        if child is None:
            return None
        parent, _workflow, workload, _spec = self._parent(child)
        _require(workload.state == "running", "nested parent is not running")
        child_state = self.controller._journal(child["workflow_id"]).snapshot()
        if not child_state["run_requests"]:
            # Never started, so there's nothing to wait for. The worker's own report goes to review and repair.
            self.runtime.control(child["workflow_id"], "cancel", "nested-unstarted-" + _hash(child)[:32])
            return None
        accepted, events = self._source_events(parent)
        completed = [e for e in events if e.event_type == "recursive.model.completed"]
        _require(len(completed) == 1 and completed[0].payload["result"] == outcome.result.as_dict(),
                 "nested parent has no exact completed model segment")
        capsule = self.fabric._chat_capsule(parent["capsule_id"])
        _executor, request, _routed = self.fabric.harness.runtime._recursive_model_request(
            operation_id=context.operation_id, workload_id=workload.workload_id,
            attempt=workload.attempt, role="worker", routing_phase=spec["routing_phase"],
            prompt=prompt, max_output_tokens=spec["max_output_tokens"], stream=False,
            system_context=system_context, executor=provider,
            memory_context=accepted.payload.get("memory_context"))
        _require(_hash(request.as_dict()) == accepted.payload["request_sha256"],
                 "nested original model input changed")
        payload = {
            "operation_id": context.operation_id, "workload_id": workload.workload_id,
            "attempt": workload.attempt, "capsule_id": capsule.capsule_id,
            "child_workflow_id": child["workflow_id"], "binding_sha256": _hash(parent),
            "original_prompt": self.fabric.artifact_store.put_text(prompt).as_dict(),
            "original_system_context": self.fabric.artifact_store.put_text(system_context).as_dict(),
            "original_request": self.fabric.artifact_store.put_bytes(
                json.dumps(request.as_dict(), ensure_ascii=False, sort_keys=True,
                           separators=(",", ":")).encode("utf-8"), media_type="application/json").as_dict(),
            "original_model_completed": event_reference(completed[0]),
        }
        authority = self.fabric._operation_authority(context.operation_id)
        self.store.append_command(
            command_id="nested-wait-" + _hash([context.operation_id, workload.workload_id, workload.attempt]),
            command=payload, stream_id=authority.stream_id, stream_kind="operation",
            session=authority.session, operation_id=context.operation_id,
            correlation_id=workload.workload_id, events=(HarnessEventSpec(PREPARED, payload),))
        event, = [e for e in self.store.read_correlation(authority.stream_id, workload.workload_id)
                  if e.event_type == PREPARED]
        _require(event.payload == payload, "nested wait preparation changed")
        return SupervisedWorkloadOutcome("waiting_children", suspension_evidence_sha256=event.event_hash)

    def _text(self, reference, maximum):
        _require(type(reference) is dict and type(reference.get("size_bytes")) is int
                 and 0 < reference["size_bytes"] <= maximum, "nested input exceeds its bound")
        return self.fabric.artifact_store.read(ImmutableHarnessArtifact(**reference)).decode("utf-8")

    def _wait(self, child_config, *, check_authority=True, recovering=False):
        parent, workflow, workload, spec = self._parent(child_config, check_authority=check_authority)
        authority = self.fabric._operation_authority(parent["operation_id"])
        events = self.store.read_correlation(authority.stream_id, parent["workload_id"])
        waits = [e for e in events if e.event_type == PREPARED]
        _require(len(waits) == 1, "nested parent has no unique prepared wait")
        wait = waits[0]
        value = wait.payload
        _require(value.get("operation_id") == parent["operation_id"]
                 and value.get("workload_id") == parent["workload_id"]
                 and value.get("attempt") == parent["attempt"]
                 and value.get("capsule_id") == parent["capsule_id"]
                 and value.get("child_workflow_id") == child_config["workflow_id"]
                 and value.get("binding_sha256") == _hash(parent)
                 and (workload.suspension_evidence_sha256 == wait.event_hash or
                      (recovering and workload.state == "running"
                       and workload.suspension_evidence_sha256 is None)),
                 "nested suspension receipt changed")
        accepted, original = self._source_events(parent)
        completed = [e for e in original if e.event_type == "recursive.model.completed"]
        _require(len(completed) == 1 and event_reference(completed[0]) == value["original_model_completed"],
                 "nested original terminal receipt changed")
        request = json.loads(self._text(value["original_request"], 512 * 1024))
        _require(_hash(request) == accepted.payload["request_sha256"]
                 and request["request_id"] == completed[0].payload["result"]["request_id"],
                 "nested original request changed")
        prompt = self._text(value["original_prompt"], 256 * 1024)
        system = self._text(value["original_system_context"], 32 * 1024)
        captured_prompt = recalled_user_content(prompt, accepted.payload.get("memory_context"))
        _require(any(m["role"] == "user" and m["content"] == captured_prompt for m in request["messages"])
                 and accepted.payload["routing_phase"] == spec["routing_phase"],
                 "nested original instruction role changed")
        _require(system == self.fabric._capsule_system_context(self._parent_capsule(parent, spec)),
                 "nested parent system context changed")
        return parent, workflow, workload, spec, wait, prompt, system, accepted

    def recover_suspension(self, operation_id, workload):
        """Called only under the supervisor's exclusive H1 execution ownership."""
        child = self.child_for(operation_id, workload.workload_id)
        if child is None:
            return None
        authority = self.fabric._operation_authority(operation_id)
        if not any(e.event_type == PREPARED for e in self.store.read_correlation(
                authority.stream_id, workload.workload_id)):
            return None
        _parent, _workflow, actual, _spec, wait, *_rest = self._wait(child, recovering=True)
        _require(actual == workload and workload.state == "running", "nested recovery generation changed")
        return wait.event_hash

    def delivery_gate(self, child_config):
        if "parent" not in child_config.get("completion_delivery", {}):
            return None
        parent, workflow, workload, _spec = self._parent(child_config, check_authority=False)
        if workflow["desired_control"] == "cancelled" or workflow["status"] in {"cancelled", "blocked"}:
            return "cancelled"
        if self.expired(child_config, for_delivery=True):
            return "blocked"
        if workflow["desired_control"] == "paused":
            return "waiting_parent"
        if workload.state != "waiting_children":
            return "waiting_parent" if workload.state == "running" else "blocked"
        if (self.fabric.resource_broker.lease_view(workload.lease_id).status not in _CLEAR
                or not self.runtime.workflow_owner_released(parent["workflow_id"])):
            return "waiting_parent"
        self._wait(child_config)
        return "ready"

    def task_input(self, child_config):
        parent, workflow, workload, spec, wait, prompt, system, accepted = self._wait(child_config)
        _require(workload.state == "waiting_children" and workflow["desired_control"] == "active"
                 and workflow["status"] == "ready" and not self.expired(child_config, for_delivery=True),
                 "nested parent cannot accept a continuation")
        # Reconstruct the original fixed system context; artifact substitution cannot
        # promote child content into instruction authority.
        capsule = self._parent_capsule(parent, spec)
        _require(system == self.fabric._capsule_system_context(capsule),
                 "nested parent system context changed")
        return WorkflowTaskContinuation(wait.event_hash, accepted.payload["request_sha256"],
                                        prompt, spec["routing_phase"], spec["max_output_tokens"],
                                        memory_context=accepted.payload.get("memory_context")), system

    def _parent_capsule(self, parent, spec):
        """The parent as its turn ran: on the route a workflow recovery moved it to, if any. Its saved system
        context was made on that route, so a check against the agent's own route would never match."""
        capsule = self.fabric._chat_capsule(parent["capsule_id"])
        ref = spec.get("model_route_ref")
        return capsule if ref is None else replace(capsule, model_route_ref=ref)

    def continuation_route(self, notice):
        """The route a workflow recovery moved the waiting parent to, from its own plan row, or None."""
        config = self.controller._journal(notice.as_dict()["completion"]["workflow_id"]).snapshot()["config"]
        if "parent" not in config.get("completion_delivery", {}):
            return None
        _, _, _, spec = self._parent(config, check_authority=False)
        return spec.get("model_route_ref")

    def validate_task_input(self, notice, task, system):
        config = self.controller._journal(notice.as_dict()["completion"]["workflow_id"]).snapshot()["config"]
        if "parent" not in config.get("completion_delivery", {}):
            _require(task is None and system is None, "ordinary delivery cannot replace its task input")
            return
        expected_task, expected_system = self.task_input(config)
        _require(task == expected_task and system == expected_system,
                 "nested delivery task input differs from its saved parent")
        root = self.journal.validate_workflow(config)
        _require(root["turns"].get(config["workflow_id"]) == notice.request_id,
                 "nested delivery lacks its exact reserved automatic turn")

    def waiting_ready(self, operation_id, workload):
        child = self.child_for(operation_id, workload.workload_id)
        _require(child is not None, "nested suspension lost its attachment")
        delivery = self.journal.delivery(child["workflow_id"])
        return delivery is not None and delivery["state"] in _DELIVERY_TERMINAL

    def resolve_wait(self, operation_id, workload):
        child = self.child_for(operation_id, workload.workload_id)
        _require(child is not None, "nested suspension lost its attachment")
        parent, workflow, actual, spec, wait, _prompt, _system, _accepted = self._wait(child)
        _require(actual == workload and actual.state == "waiting_children",
                 "nested parent suspension is stale")
        if workflow["desired_control"] != "active":
            return None
        delivery = self.journal.delivery(child["workflow_id"])
        if delivery is None or delivery["state"] not in _DELIVERY_TERMINAL:
            return None
        if delivery["state"] != "delivered":
            return SupervisedWorkloadOutcome("failed", failure_reason="nested_delivery_" + delivery["state"])
        notice = self.runtime.completion_notice(child["workflow_id"])
        _require(notice is not None and notice.request_id == delivery["request_id"]
                 and self.runtime.completion_owner_released(child["workflow_id"]),
                 "nested child completion is not canonical or clear")
        if notice.as_dict()["completion"]["status"] != "accepted":
            return SupervisedWorkloadOutcome("failed", failure_reason="nested_child_not_accepted")
        capsule = self.fabric._chat_capsule(parent["capsule_id"])
        events = self.store.read_correlation(session_stream_id(capsule.session), notice.request_id)
        inputs = [e for e in events if e.event_type == "chat.notification.message"]
        completed = [e for e in events if e.event_type == "model.execution.completed"]
        task, _system = self.task_input(child)
        _require(len(inputs) == len(completed) == 1 and inputs[0].payload["content"] == notice.content
                 and inputs[0].payload.get("task_continuation_sha256") == task.sha256(),
                 "nested continuation terminal input changed")
        continuation_id, continuation_workload_id, graph_id = self.fabric._chat_tool_operation_ids(
            capsule.capsule_id, notice.request_id)
        continuation = self.fabric._operation_authority(continuation_id).snapshot()
        _require(continuation is not None and continuation.status == "completed"
                 and continuation.owner_capsule_id == capsule.capsule_id
                 and continuation.graph.graph_id == graph_id and len(continuation.workloads) == 1,
                 "nested continuation resource operation is incomplete")
        state = continuation.workloads[0]
        lease = self.fabric.resource_broker.lease_view(state.lease_id)
        _require(state.workload_id == continuation_workload_id and state.state == "completed"
                 and lease.status in _CLEAR and lease.receipt.fencing_token == state.fencing_token
                 and lease.receipt.request.as_dict() == continuation.graph.items[0].request.as_dict(),
                 "nested continuation resources are not clear")
        result = ModelExecutionResult.from_dict(completed[0].payload["result"])
        _require(result.request_id == notice.request_id and result.content.strip(),
                 "nested continuation result is empty or mismatched")
        artifact = self.fabric.artifact_store.put_text(result.content)
        payload = {"operation_id": operation_id, "workload_id": workload.workload_id,
                   "capsule_id": spec["capsule_id"], "role": "worker",
                   "routing_phase": spec["routing_phase"], "attempt": workload.attempt,
                   "artifact": artifact.as_dict(), "model_result_sha256": result.response_sha256,
                   "nested_return": {"suspension_evidence_sha256": wait.event_hash,
                                     "child_completion": notice.as_dict()["source"],
                                     "continuation_completed": event_reference(completed[0]),
                                     "continuation_operation_id": continuation_id}}
        authority = self.fabric._operation_authority(operation_id)
        from .nested_workflow_evidence import build_lifecycle_evidence, read_lifecycle_evidence
        recorded = [event for event in self.store.read_correlation(authority.stream_id, workload.workload_id)
                    if event.event_type == 'orchestrator.workload.output_recorded']
        _require(len(recorded) <= 1, 'nested output has duplicate receipts')
        if recorded:
            # An interruption after H1 append but before H3 completion must reuse
            # its exact old/new receipt, including its original evidence version.
            saved = dict(recorded[0].payload)
            saved_return = {key: value for key, value in saved['nested_return'].items() if key != 'evidence'}
            _require({**saved, 'nested_return': saved_return} == payload,
                     'nested recorded output changed')
            read_lifecycle_evidence(saved, lambda ref: self._text(ref, 128 * 1024))
            payload = saved
        else:
            payload['nested_return']['evidence'] = build_lifecycle_evidence(
                self, child, wait, notice, completed[0], task, payload)
        self.store.append_command(
            command_id="nested-return-" + wait.event_hash,
            command=payload, stream_id=authority.stream_id, stream_kind="operation",
            session=authority.session, operation_id=operation_id, correlation_id=workload.workload_id,
            events=(HarnessEventSpec("orchestrator.workload.output_recorded", payload),))
        return SupervisedWorkloadOutcome("succeeded", (
            SupervisedAcceptanceEvidence("model-output-recorded", "passed", artifact.sha256),))
