"""Finite sequential workflow series, derived from immutable workflow journals.

No extra scheduler, timer thread or fresh task authority. The series owns no
model lease; each occurrence uses the ordinary bounded workflow runtime.
"""

import hashlib
import time

from .workflow_delivery_journal import WorkflowContinuationExhausted
from .durable_agent_graph import GRAPH_REVISION_MISMATCH, DurableAgentGraphConflict
from .log_failure_note import note_failure

TERMINAL = {"accepted", "blocked", "cancelled"}


def validate_repeat(value):
    if value is None:
        return None
    if (type(value) is not dict or set(value) not in ({"count", "interval_seconds"}, {"count", "interval_seconds", "inbox"})
            or type(value["count"]) is not int or not (1 if "inbox" in value else 2) <= value["count"] <= 8
            or type(value["interval_seconds"]) is not int
            or not 1 <= value["interval_seconds"] <= 21600):
        raise ValueError("repeat requires 2–8 runs and an interval of 1–21600 seconds")
    if "inbox" in value:
        from .workflow_inbox import validate_inbox
        return {**value, "inbox": validate_inbox(value["inbox"])}
    return dict(value)


class WorkflowRepetitions:
    def __init__(self, runtime):
        self.runtime = runtime
        self.controller = runtime.controller
        self.clock = time.time_ns
        from .workflow_inbox import WorkflowInbox
        self.inbox = WorkflowInbox(self)

    @staticmethod
    def child_id(workflow_id, index):
        return "repeat-" + hashlib.sha256(workflow_id.encode()).hexdigest()[:40] + "-" + str(index)

    def parent(self, config):
        link = config.get("repeat_parent")
        if (type(link) is not dict or set(link) != {"workflow_id", "index"}
                or type(link["index"]) is not int):
            raise ValueError("invalid repetition parent")
        state = self.controller._journal(link["workflow_id"]).snapshot()
        parent = state["config"]
        repeat = validate_repeat(parent.get("repeat"))
        if (repeat is None or "repeat_parent" in parent or "repeat" in config
                or not 1 <= link["index"] <= repeat["count"]
                or self.child_id(state["workflow_id"], link["index"]) != config["workflow_id"]
                or any(config.get(key) != parent.get(key) for key in (
                    "owner_capsule_id", "original_workloads", "policy", "authority_fingerprint", "original_request"))):
            raise ValueError("repetition differs from its immutable series")
        journal = self.runtime.delivery.journal
        if journal.validate_workflow(config)["root_id"] != journal.validate_workflow(parent)["root_id"]:
            raise ValueError("repetition changed task roots")
        if "inbox" in repeat:
            inputs = state.get("inbox_inputs", [])
            if len(inputs) < link["index"] or config.get("inbox_input") != inputs[link["index"] - 1]:
                raise ValueError("repetition changed its accepted inbox input")
        elif "inbox_input" in config:
            raise ValueError("ordinary repetition cannot invent inbox input")
        return state

    def children(self, state):
        repeat = validate_repeat(state["config"].get("repeat"))
        if repeat is None:
            return []
        children = []
        missing = False
        for index in range(1, repeat["count"] + 1):
            child = self.controller._journal(self.child_id(state["workflow_id"], index))._read()
            if child is None:
                missing = True
                continue
            if missing or self.parent(child["config"])["workflow_id"] != state["workflow_id"]:
                raise ValueError("repetition sequence is not contiguous")
            children.append(child)
        return children

    def cleared(self, child, *, ownership=False):
        if child["status"] not in TERMINAL:
            return False
        return (self.runtime.completion_owner_released(child["workflow_id"]) if ownership
                else self.controller.read(child["workflow_id"])["resource_status"] == "clear")

    def resource_status(self, state):
        statuses = [self.controller.read(child["workflow_id"])["resource_status"]
                    for child in self.children(state)]
        return ("cleanup_required" if "cleanup_required" in statuses else
                "active" if any(status != "clear" for status in statuses) else "clear")

    def completion_clear(self, state):
        return all(self.cleared(child, ownership=True) for child in self.children(state))

    def next_at_ns(self, children):
        if not children:
            return 0
        child = children[-1]
        if not self.cleared(child, ownership=True):
            return None
        _, stream = self.runtime._completion_stream(self.controller._journal(child["workflow_id"]))
        event, = self.runtime.store.read_stream(stream, limit=1)
        parent = self.parent(child["config"])
        return event.occurred_at_ns + parent["config"]["repeat"]["interval_seconds"] * 1_000_000_000

    def projection(self, state):
        children = self.children(state)
        due = self.next_at_ns(children) if children and len(children) < state["config"]["repeat"]["count"] else None
        return {**state["config"]["repeat"], "completed": sum(c["status"] == "accepted" for c in children),
                **({"inputs": [{"index": item["index"], "message_id": item["message"]["message_id"],
                               "sender_capsule_id": item["message"]["sender_agent_id"],
                               "sequence": item["message"]["sequence"], "message_sha256": item["message_sha256"]}
                              for item in state.get("inbox_inputs", [])]}
                   if "inbox" in state["config"]["repeat"] else {}),
                "next_at_ms": None if due is None or state["status"] in TERMINAL else due // 1_000_000,
                "runs": [{"index": c["config"]["repeat_parent"]["index"],
                          "workflow_id": c["workflow_id"], "status": self.controller.read(c["workflow_id"])["status"]}
                         for c in children]}

    def sync_controls(self, state):
        action = ("cancel" if state["status"] in {"blocked", "cancelled"}
                  or state["desired_control"] == "cancelled" else
                  "pause" if state["desired_control"] == "paused" else "resume")
        desired = {"cancel": "cancelled", "pause": "paused", "resume": "active"}[action]
        for child in self.children(state):
            if child["status"] not in TERMINAL and child["desired_control"] != desired:
                self.runtime.control(child["workflow_id"], action,
                    "series-control-" + str(state["revision"]) + "-" + str(child["revision"]) + "-" + desired)

    def eligible(self, state):
        children = self.children(state)
        if state["status"] in TERMINAL:
            return (any(c["status"] not in TERMINAL for c in children)
                    or self.completion_clear(state) and self.runtime.completion(state["workflow_id"]) is None)
        if self.runtime.nested.expired(state["config"]):
            return True
        if state["desired_control"] == "paused":
            return any(c["status"] not in TERMINAL and c["desired_control"] != "paused" for c in children)
        if not children:
            return self.inbox.available(state, 1) if "inbox" in state["config"]["repeat"] else True
        child = children[-1]
        if child["status"] not in TERMINAL:
            return not child["run_requests"] or child["desired_control"] != "active"
        if not self.cleared(child, ownership=True):
            return False
        if child["status"] != "accepted" or len(children) == state["config"]["repeat"]["count"]:
            return True
        due = self.next_at_ns(children)
        return (due is not None and self.clock() >= due
                and ("inbox" not in state["config"]["repeat"] or self.inbox.available(state, len(children) + 1)))

    def child_gate(self, journal):
        """A direct child run cannot bypass series control or sequential admission."""
        state = journal.snapshot()
        parent = self.parent(state["config"])
        if parent["status"] in TERMINAL or parent["desired_control"] != "active":
            self.sync_controls(parent)
            return False
        index = state["config"]["repeat_parent"]["index"]
        if index > 1:
            previous = self.controller._journal(self.child_id(parent["workflow_id"], index - 1)).snapshot()
            if previous["status"] != "accepted" or not self.cleared(previous, ownership=True):
                return False
            due = self.next_at_ns([previous])
            if due is None or self.clock() < due:
                return False
        return bool(parent["run_requests"])

    def step(self, journal):
        state = journal.snapshot()
        self.sync_controls(state)
        if not state["run_requests"] or state["status"] in TERMINAL or state["desired_control"] != "active":
            return self.controller.read(state["workflow_id"])
        config = state["config"]
        children = self.children(state)
        if children:
            child = children[-1]
            if child["status"] in TERMINAL:
                if not self.cleared(child, ownership=True):
                    return self.controller.read(state["workflow_id"])
                if child["status"] != "accepted":
                    return self.controller._finish(journal, "blocked", "repetition_not_accepted:" + child["workflow_id"])
                if len(children) == config["repeat"]["count"]:
                    return self.controller._finish(journal, "accepted", "all_repetitions_accepted")
                due = self.next_at_ns(children)
                if due is None or self.clock() < due:
                    return self.controller.read(state["workflow_id"])
            elif child["run_requests"]:
                return self.controller.read(state["workflow_id"])
        if not children or children[-1]["status"] in TERMINAL:
            index = len(children) + 1
            child_id = self.child_id(state["workflow_id"], index)
            try:
                selected = None
                if "inbox" in config["repeat"]:
                    selected = self.inbox.capture(journal, index)
                    if selected is None:
                        return self.controller.read(state["workflow_id"])
                self.controller.create(workflow_id=child_id, owner_capsule_id=config["owner_capsule_id"],
                    workloads=config["original_workloads"], policy=config["policy"], command_id=child_id,
                    _continuation={"root_id": config["completion_delivery"]["root_id"]},
                    _repeat_parent={"workflow_id": state["workflow_id"], "index": index},
                    _deadline_set=config.get("deadline_set", True),  # Source307a: the parent's flag.
                    **({"_inbox_input": selected} if selected is not None else {}))
            except DurableAgentGraphConflict as noted:
                if str(noted) != GRAPH_REVISION_MISMATCH:  # A revision mismatch is the ordinary race, read again next pass.
                    note_failure("workflow.series_child_conflict",
                                 "The series' next run could not be created because the agent graph refused it; it is not created this pass.",
                                 component="workflow_repetitions", error=noted, code="series_child_conflict",
                                 correlation={"workflow_id": state.get("workflow_id")}, child_index=index)
                return self.controller.read(state["workflow_id"])
            except WorkflowContinuationExhausted as error:
                note_failure("workflow.series_continuation_exhausted",
                             "The series' next run could not be created because the request's continuation lifetime is used up; the series stops as blocked.",
                             component="workflow_repetitions", error=error, code="series_continuation_exhausted",
                             correlation={"workflow_id": state.get("workflow_id")}, child_index=index)
                return self.controller._finish(journal, "blocked", str(error))
            except (ValueError, PermissionError, KeyError) as error:
                latest = journal.snapshot()
                if latest["desired_control"] != "active" or latest["status"] in TERMINAL:
                    return self.controller.read(state["workflow_id"])
                note_failure("workflow.series_input_unavailable",
                             "The series' next run's input could not be captured or its run created; the series stops as blocked.",
                             component="workflow_repetitions", error=error, code="series_input_unavailable",
                             correlation={"workflow_id": state.get("workflow_id")}, child_index=index)
                return self.controller._finish(journal, "blocked", "series_input_unavailable:" + str(error)[:230])
        else:
            child_id = children[-1]["workflow_id"]
        # Recheck durable control after creation. A crash here resumes the same
        # deterministic child; an uncertain reservation never gains new budget.
        latest = journal.snapshot()
        if latest["status"] not in TERMINAL and latest["desired_control"] == "active":
            self.runtime.submit(child_id, "repeat-run-" + child_id)
        else:
            self.sync_controls(latest)
        return self.controller.read(state["workflow_id"])
