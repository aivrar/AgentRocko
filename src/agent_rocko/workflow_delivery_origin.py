"""Resolve continuation lineage from authenticated, owned execution records."""

import json

from .harness_event_store import session_stream_id


def permits_own_capsule_management(fabric, context, target, origin):
    """An own-request effect still needs the caller's existing content authority."""
    if target != origin["capsule_id"] or context.principal.principal_id != "capsule/" + target:
        return False
    fabric.require_capsule_permission(principal_id=context.principal.principal_id,
                                      capsule_id=target, permission="publish_content")
    return True


def resolve_workflow_continuation(runtime, context, *, owner_capsule_id, command_id,
                                  attach_workload=False, include_worker_origin=False,
                                  manual_workflow_id=None, user_turn_only=False):
    fabric = runtime.controller.fabric
    principal = context.principal
    if not principal.principal_id.startswith("capsule/"):
        if (not principal.authenticated or context.mediated_workload_id is not None
                or context.operation_id is not None
                or not (principal.principal_id in {"user", "system"}
                        or principal.principal_id.startswith("first-party-ui:"))):
            raise PermissionError("automatic completion requires a trusted task origin")
        if manual_workflow_id is not None:
            existing = runtime.controller._journal(manual_workflow_id)._read()
            if existing is not None:
                delivery = existing['config'].get('completion_delivery')
                if delivery is not None:
                    saved_origin = runtime.delivery.journal.root(delivery['root_id'])['origin']
                    if 'workflow_id' not in saved_origin:
                        # Keep legacy create retries bound to their original root.
                        manual_workflow_id = None
        return {"origin": {
            "kind": "manual_workflow", "principal_id": (
                "user" if principal.principal_id.startswith("first-party-ui:")
                else principal.principal_id),
            "session_stream_id": session_stream_id(runtime.controller.session),
            "owner_capsule_id": owner_capsule_id, "command_id": command_id,
            **({"workflow_id": manual_workflow_id} if manual_workflow_id is not None else {}),
        }}

    capsule_id = principal.principal_id.removeprefix("capsule/")
    if capsule_id != owner_capsule_id:
        raise PermissionError("workflow completion must return to its calling capsule")
    if context.mediated_workload_id is None:
        raise PermissionError("workflow continuation execution lineage is unresolved")
    capsule = (fabric._retained_capsule(capsule_id) if include_worker_origin
               else fabric._chat_capsule(capsule_id))
    authority = fabric._operation_authority(context.operation_id)
    snapshot = authority.snapshot()
    if snapshot is None:
        raise PermissionError("workflow origin has no owned operation")
    workload = next((w for w in snapshot.workloads
                     if w.workload_id == context.mediated_workload_id), None)
    if (workload is None or workload.owner_capsule_id != capsule_id
            or workload.state not in {"running", "verifying"}
            or workload.lease_id != context.mediated_lease_id
            or workload.fencing_token != context.mediated_fencing_token):
        raise PermissionError("workflow origin workload ownership mismatch")
    node = next(n for n in snapshot.graph.items
                if n.request.workload_id == workload.workload_id)
    view = fabric.resource_broker.lease_view(workload.lease_id)
    if (view.status != "active" or view.receipt.lease_id != workload.lease_id
            or view.receipt.fencing_token != workload.fencing_token
            or view.receipt.request.as_dict() != node.request.as_dict()):
        raise PermissionError("workflow origin lacks its exact live resource lease")

    if node.request.workload_kind == "chat":
        fabric._chat_capsule(capsule_id)
        prefix = "resource/chat/"
        if not node.request.request_id.startswith(prefix):
            raise PermissionError("workflow chat origin identity is invalid")
        request_id = node.request.request_id[len(prefix):]
        expected_operation, expected_workload, expected_graph = fabric._chat_tool_operation_ids(
            capsule_id, request_id,
        )
        if (context.operation_id, workload.workload_id, snapshot.graph.graph_id) != (
                expected_operation, expected_workload, expected_graph):
            raise PermissionError("workflow chat origin graph mismatch")
        events = fabric.event_store.read_correlation(session_stream_id(capsule.session), request_id)
        inputs = [e for e in events if e.event_type in {
            "chat.user.message", "chat.notification.message"}]
        if (len(inputs) != 1
                or not any(e.event_type == "model.execution.started" for e in events)
                or any(e.event_type in {"model.execution.completed", "model.execution.failed",
                                       "model.execution.cancelled"} for e in events)):
            raise PermissionError("workflow origin is not an active canonical model turn")
        source = inputs[0]
        if user_turn_only and source.event_type != "chat.user.message":
            return None
        if (source.event_type != "chat.user.message"
                and json.loads(source.payload["content"]).get("origin") == "model.backup"):
            # A backup turn holds no permission of its own: it uses the turn it stands in for.
            source = fabric.chat_backups.stands_in_for(capsule, source)
            request_id = source.correlation_id
        if source.event_type == "chat.user.message":
            return {"origin": {"kind": "user_message", "stream_id": source.stream_id,
                               "event_id": source.event_id, "event_hash": source.event_hash,
                               "capsule_id": capsule_id}}
        content = json.loads(source.payload["content"])
        if content.get('origin') == 'application.source.result':
            delivery = getattr(fabric, 'application_updates', None)
            if delivery is None:
                raise PermissionError('Application update continuation authority is unavailable')
            notice = delivery.accepted_notice(source)
            return {'origin': delivery.continuation_origin(notice)}
        if attach_workload and source.payload.get("task_continuation_sha256") is not None:
            raise PermissionError("a nested return cannot attach another child workflow")
        if content.get("origin") == "mailbox.wake":
            from .mailbox_wake_notice import MailboxWakeNotice
            delivery = getattr(fabric, "mailbox_wake_delivery", None)
            if delivery is None:
                raise PermissionError("Mailbox wake authority is not composed")
            notice = delivery.accepted_notice(source)
            if not isinstance(notice, MailboxWakeNotice) or notice.request_id != request_id:
                raise PermissionError("Mailbox wake origin notification provenance mismatch")
            return {"origin": {
                "kind": "mailbox_wake",
                "stream_id": source.stream_id,
                "event_id": source.event_id,
                "event_hash": source.event_hash,
                "capsule_id": capsule_id,
                "request_id": request_id,
                "wake_id": notice.as_dict()["wake"]["wake_id"],
            }}
        if content.get("origin") == "production.stage":
            from .production_stage_notice import ProductionStageNotice
            delivery = getattr(runtime, "production_stage_delivery", None)
            if delivery is None:
                raise PermissionError("Production stage authority is not composed")
            notice = delivery.accepted_notice(source)
            if not isinstance(notice, ProductionStageNotice) or notice.request_id != request_id:
                raise PermissionError("Production origin notification provenance mismatch")
            delivery.validate_notice(capsule.session, notice, check_checkpoint=False)
            return {"root_id": notice.as_dict()["stage"]["root_id"]}
        workflow_id = content["completion"]["workflow_id"]
        notice = runtime.completion_notice(workflow_id)
        if notice is None or notice.request_id != request_id:
            raise PermissionError("workflow origin notification provenance mismatch")
        current = notice.as_dict()
        if notice.content != source.payload["content"]:
            from .orchestration_workflow import JOB_REPORT_UNAVAILABLE
            from .workflow_completion_notice import _canonical

            # A transient job-report read failure can change this optional field mid-turn.
            unavailable = {"schema_version": 1, "unavailable": {"line": JOB_REPORT_UNAVAILABLE}}
            if (
                _canonical(content) != source.payload["content"]
                or unavailable not in (content.get("job_report"), current.get("job_report"))
                or _canonical({**content, "job_report": None}) != _canonical({**current, "job_report": None})
            ):
                raise PermissionError("workflow origin notification provenance mismatch")
        if current["completion"]["status"] == "cancelled":
            raise PermissionError("a cancelled workflow cannot launch automatic follow-up work")
    else:
        if user_turn_only:
            return None
        plan = fabric._operation_plan(context.operation_id)
        workflow_context = plan.get("workflow_context")
        if not isinstance(workflow_context, dict):
            raise PermissionError("delegated workflow origin has no continuation lineage")
        workflow_id = workflow_context["workflow_id"]
        state = runtime.controller._journal(workflow_id).snapshot()
        if not any(row["operation_id"] == context.operation_id for row in state["rounds"]):
            raise PermissionError("delegated workflow origin is not an owned round")
    config = runtime.controller._journal(workflow_id).snapshot()["config"]
    root = runtime.delivery.journal.validate_workflow(config)
    result = {"root_id": root["root_id"]}
    if attach_workload and node.request.workload_kind != "chat":
        result["parent"] = runtime.nested.resolve_parent(context, snapshot, plan, state)
    return result


__all__ = ["resolve_workflow_continuation"]
