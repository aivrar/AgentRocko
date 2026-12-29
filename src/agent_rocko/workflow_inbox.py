"""Finite inbox consumption through the existing workflow series authority.

Selection is journaled before acknowledging a message. A mailbox execution lease
serializes consumers; graph command receipts recover a crash between authorities.
Acknowledgement means accepted input, never successful work. Child completion and
independent review remain the result authority.
"""
import hashlib
import json
import re
import time

from .contract_spine.retained_agent import AgentMailboxMessage

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,191}\Z")
INBOX_MESSAGE_TYPES = ("assignment", "question", "status", "artifact", "evidence", "blocker", "proposal", "completion")


def _json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def validate_inbox(value):
    if type(value) is not dict or set(value) != {"sender_capsule_id", "message_types", "after_sequence"}:
        raise ValueError("inbox needs an exact sender, message types and starting sequence")
    sender, types, sequence = (value[key] for key in ("sender_capsule_id", "message_types", "after_sequence"))
    if not isinstance(sender, str) or not _ID.fullmatch(sender):
        raise ValueError("invalid inbox sender ID")
    if (type(types) is not list or not 1 <= len(types) <= len(INBOX_MESSAGE_TYPES)
            or any(type(kind) is not str or kind not in INBOX_MESSAGE_TYPES for kind in types)
            or len(set(types)) != len(types)):
        raise ValueError("choose distinct supported inbox message types; control messages are not work")
    if type(sequence) is not int or not 0 <= sequence <= 1_000_000:
        raise ValueError("inbox starting sequence must be 0–1000000")
    return dict(sender_capsule_id=sender, message_types=list(types), after_sequence=sequence)


def validate_inbox_input(value):
    if type(value) is not dict or set(value) != {"index", "message", "message_sha256", "selected_at_ns"}:
        raise ValueError("invalid captured inbox input")
    if type(value["index"]) is not int or not 1 <= value["index"] <= 8:
        raise ValueError("invalid inbox input index")
    if type(value["selected_at_ns"]) is not int or value["selected_at_ns"] <= 0:
        raise ValueError("invalid inbox selection time")
    message = AgentMailboxMessage.from_dict(value["message"])
    document = message.as_dict()
    if message.state != "queued" or hashlib.sha256(_json(document)).hexdigest() != value["message_sha256"]:
        raise ValueError("captured inbox message state or hash differs")
    if message.deadline_at_ms is not None and value["selected_at_ns"] >= message.deadline_at_ms * 1_000_000:
        raise ValueError("captured inbox message was already expired")
    return {**value, "message": document}


def validate_selection(state, value):
    value = validate_inbox_input(value)
    config = state["config"]
    policy = validate_inbox(config.get("repeat", {}).get("inbox"))
    captured = state.get("inbox_inputs", [])
    message = value["message"]
    if (value["index"] != len(captured) + 1 or value["index"] > config["repeat"]["count"]
            or message["recipient_agent_id"] != config["owner_capsule_id"]
            or message["sender_agent_id"] != policy["sender_capsule_id"]
            or message["message_type"] not in policy["message_types"]
            or message["sequence"] <= (captured[-1]["message"]["sequence"] if captured else policy["after_sequence"])):
        raise ValueError("inbox selection differs from its authorized series")
    return value


class WorkflowInbox:
    def __init__(self, repetitions):
        self.repetitions = repetitions
        self.runtime = repetitions.runtime
        self.fabric = repetitions.controller.fabric

    def _mailbox(self, state):
        owner = state["config"]["owner_capsule_id"]
        graph = self.fabric.agent_graph.snapshot()
        capsule = next((item for item in graph.capsules if item.capsule_id == owner), None)
        mailbox = next((item for item in graph.mailboxes if item.owner_agent_id == owner), None)
        if capsule is None or mailbox is None:
            raise KeyError(owner)
        return graph, capsule, mailbox

    def _access(self, state):
        owner = state["config"]["owner_capsule_id"]
        sender = state["config"]["repeat"]["inbox"]["sender_capsule_id"]
        self.fabric.require_capsule_permission(principal_id="capsule/" + owner, capsule_id=owner, permission="read_content")
        self.fabric.require_capsule_permission(principal_id="capsule/" + sender, capsule_id=owner, permission="send_messages")

    def next_message(self, state):
        self._access(state)
        _, capsule, mailbox = self._mailbox(state)
        if capsule.status not in {"active", "waiting"}:
            return None
        policy = state["config"]["repeat"]["inbox"]
        captured = state.get("inbox_inputs", [])
        after = captured[-1]["message"]["sequence"] if captured else policy["after_sequence"]
        now = time.time_ns()
        return next((message for message in mailbox.messages
            if message.sequence > after and message.state == "queued"
            and message.sender_agent_id == policy["sender_capsule_id"]
            and message.message_type in policy["message_types"]
            and (message.deadline_at_ms is None or now < message.deadline_at_ms * 1_000_000)), None)

    def available(self, state, index):
        if len(state.get("inbox_inputs", [])) >= index:
            return True
        # A revoked grant must be surfaced by the ordinary driver as a blocked
        # workflow, rather than killing the shared observational dispatcher.
        try:
            return self.next_message(state) is not None
        except (PermissionError, LookupError):
            return True

    def _transition(self, state, captured, target):
        owner = state["config"]["owner_capsule_id"]
        command = "inbox-" + hashlib.sha256(_json([state["workflow_id"], captured["index"], target])).hexdigest()
        store, graph = self.fabric.event_store, self.fabric.agent_graph
        saved = store.read_correlation(graph.stream_id, command)
        if saved:
            if (len(saved) != 1 or saved[0].event_type != "agent_graph.mailbox_message_transitioned"
                    or any(saved[0].payload.get(key) != value for key, value in (
                        ("owner_agent_id", owner), ("message_id", captured["message"]["message_id"]), ("state", target)))):
                raise ValueError("inbox transition receipt differs")
            return
        snapshot, capsule, mailbox = self._mailbox(state)
        if capsule.status not in {"active", "waiting"}:
            raise PermissionError("inbox owner is not active")
        message = next((item for item in mailbox.messages if item.message_id == captured["message"]["message_id"]), None)
        expected = "queued" if target == "delivered" else "delivered"
        if message is None or message.state != expected:
            raise ValueError("inbox message was changed or consumed by another action")
        material = {**message.as_dict(), "state": "queued"}
        if _json(material) != _json(captured["message"]):
            raise ValueError("inbox message differs from its captured input")
        self._access(state)
        graph.transition_message(expected_graph_revision=snapshot.revision,
            owner_agent_id=owner, expected_mailbox_revision=mailbox.revision,
            message_id=message.message_id, state=target, observed_at_ns=time.time_ns(), command_id=command)

    def capture(self, journal, index):
        state = journal.snapshot()
        owner = state["config"]["owner_capsule_id"]
        with self.fabric.event_store.acquire_execution_lease("inbox-consumer-" + hashlib.sha256(owner.encode()).hexdigest()):
            self._access(state)
            captured = state.get("inbox_inputs", [])
            if len(captured) < index:
                while True:
                    message = self.next_message(state)
                    if message is None:
                        return None
                    selected = dict(index=index, message=message.as_dict(),
                        message_sha256=hashlib.sha256(_json(message.as_dict())).hexdigest(), selected_at_ns=time.time_ns())
                    if message.deadline_at_ms is not None and selected["selected_at_ns"] >= message.deadline_at_ms * 1_000_000:
                        return None
                    _, latest_capsule, latest_mailbox = self._mailbox(state)
                    if latest_capsule.status not in {"active", "waiting"}:
                        return None
                    live = next((item for item in latest_mailbox.messages if item.message_id == message.message_id), None)
                    if live is None or live.state != "queued":
                        continue
                    state = journal.select_inbox(selected)
                    break
            selected = state["inbox_inputs"][index - 1]
            # Graph CAS conflicts remain retryable without recapturing input.
            # Each transition has a stable receipt across process interruption.
            self._transition(state, selected, "delivered")
            self._transition(state, selected, "acknowledged")
            self._access(state)
            return selected
