"""Small durable budgets and delivery receipts for workflow continuations.

Reservations precede effects and remain charged after uncertain failures. A new
workflow ID never creates a new allowance for a descendant of the same user task.
All locks are short; callers must release them before invoking a model.
"""

from dataclasses import dataclass
import hashlib
import json
import time

from .harness_event_store import HarnessEventSpec, HarnessStreamPurgedError, operation_stream_id
from .orchestration_workflow_journal import MAX_ROUND_INDEX  # Source305


def _hash(value):
    return hashlib.sha256(json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")).hexdigest()


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _id(value):
    _require(type(value) is str and 0 < len(value.encode("utf-8")) <= 256,
             "invalid delivery identity")
    return value


def validate_parent_workload(value):
    """Validate host-resolved identity only; live ownership is checked by the host."""
    fields = {"workflow_id", "operation_id", "workload_id", "attempt", "capsule_id",
              "round_index", "graph_sha256", "assignment_sha256", "context_sha256",
              "accepted_event"}
    _require(type(value) is dict and set(value) == fields, "invalid parent workload binding")
    for key in ("workflow_id", "operation_id", "workload_id", "capsule_id"):
        _id(value[key])
    _require(type(value["attempt"]) is int and value["attempt"] > 0
             and type(value["round_index"]) is int and 0 <= value["round_index"] <= MAX_ROUND_INDEX,
             "invalid parent workload generation")
    event = value["accepted_event"]
    _require(type(event) is dict and set(event) == {"stream_id", "event_id", "event_hash"},
             "invalid parent model receipt")
    _id(event["stream_id"])
    _id(event["event_id"])
    for digest in (value["graph_sha256"], value["assignment_sha256"],
                   value["context_sha256"], event["event_hash"]):
        _require(type(digest) is str and len(digest) == 64
                 and all(c in "0123456789abcdef" for c in digest),
                 "invalid parent evidence hash")
    return json.loads(json.dumps(value))


# Source309c (auditor item 1 part C): each accepted workflow, and each repair round that made progress, extends the
# request's root. A loop that makes no progress extends nothing, so it can't feed its own growth.
EXTEND_WORKFLOWS, EXTEND_TURNS, EXTEND_CAPSULES = 4, 2, 8  # Two new projects' agents per extension.
MAX_ROOT_WORKFLOWS, MAX_ROOT_TURNS, MAX_ROOT_CAPSULES = 64, 32, 64
MAX_ROOT_LIFETIME_SECONDS = 24 * 60 * 60
# The root's record is read whole, bounded at 256 events. So an extension is written only when a cap grows or the
# expiry moves by at least this much. At the maxima a root then holds at most about 200 events: its creation, 64
# workflows or productions, 32 turns, 64 capsules, up to 16 cap moves and up to 23 hourly expiry moves.
EXTEND_EXPIRY_STEP_NS = 60 * 60 * 1_000_000_000
# Source311a: the request's brief lives on its root. Its text is bounded, its changes are counted and the history
# shown keeps the last few, so the record can't grow. Time the machine slept is credited to the root's time.
MAX_BRIEF_CHARS = 2000
MAX_BRIEF_CHANGES = 16  # With MAX_SLEEP_CREDITS: 200 + 16 + 24 = 240 events at worst, under the 256 read.
BRIEF_HISTORY = 8
MAX_SLEEP_CREDITS = 24
MAX_ROOT_JOB_EXTENSIONS = 24
MAX_ROOT_STREAM_EVENTS = 240


@dataclass(frozen=True)
class WorkflowContinuationLimits:
    max_workflows: int = 16
    max_automatic_turns: int = 8
    max_capsules: int = 32
    lifetime_seconds: int = 6 * 60 * 60
    max_deferrals: int = 32

    def __post_init__(self):
        for name, maximum in (("max_workflows", 64), ("max_automatic_turns", 32),
                              ("max_capsules", 64),
                              ("lifetime_seconds", 24 * 60 * 60),
                              ("max_deferrals", 64)):
            value = getattr(self, name)
            _require(type(value) is int and 1 <= value <= maximum,
                     "invalid continuation limit: " + name)

    def as_dict(self):
        return dict(vars(self))


class WorkflowContinuationExhausted(RuntimeError):
    """The user task needs an explicit decision before additional work."""


class WorkflowDeliveryChanged(RuntimeError):
    """A concurrent explicit control superseded the observed delivery state."""


class WorkflowDeliveryJournal:
    """Domain records in the existing verified event store, with bounded replay."""

    def __init__(self, store, session, *, limits=None, clock=time.time_ns):
        self.store, self.session, self.clock = store, session, clock
        self.limits = limits or WorkflowContinuationLimits()
        if not isinstance(self.limits, WorkflowContinuationLimits):
            raise TypeError("limits must be WorkflowContinuationLimits")

    def _stream(self, kind, identity):
        operation_id = "workflow-" + kind + "-" + _hash(_id(identity))[:40]
        return operation_id, operation_stream_id(self.session, operation_id)

    def _events(self, kind, identity):
        return self.store.read_stream(self._stream(kind, identity)[1], limit=256)

    # Wave 19: streams that belong to one workflow. Each follows that workflow's journal into its owner's branch file;
    # the root stream (one task's shared budget) stays with the core file.
    _WORKFLOW_STREAM_KINDS = frozenset({"delivery", "suggestions", "handover", "jobreport", "review_rows"})

    def _follow_workflow_branch(self, kind, identity, stream_id):
        """Wave 19: before a workflow-owned stream's first event, route it to the branch file that holds the
        workflow's journal (WorkflowJournal's stream), so a branch owner's workflow records never land in core. A
        workflow whose journal was purged with its branch takes no new record at all (ValueError): its route is gone,
        but its tombstone is not, so it is never mistaken for a core workflow. (A purge commits the tombstone before it
        deletes the route, and a core workflow's journal is never tombstoned, so this check can't be overtaken.)"""
        branch_of = getattr(self.store, "stream_branch", None)
        if not callable(branch_of) or branch_of(stream_id) is not None:
            return
        workflow_id = identity.rsplit("/", 1)[0] if kind == "review_rows" else identity
        journal_stream = operation_stream_id(
            self.session, "workflow-" + hashlib.sha256(workflow_id.encode("utf-8")).hexdigest()[:32])
        branch_id = branch_of(journal_stream)
        if branch_id is not None:
            self.store.bind_stream_branch(stream_id, branch_id)
            return
        purged = getattr(self.store, "is_stream_purged", None)
        if callable(purged) and purged(journal_stream):
            raise HarnessStreamPurgedError("the workflow was purged with its branch; nothing more is recorded for it")

    def _append(self, kind, identity, event_type, payload, command):
        operation_id, stream_id = self._stream(kind, identity)
        if kind in self._WORKFLOW_STREAM_KINDS:
            self._follow_workflow_branch(kind, identity, stream_id)
        self.store.append_command(
            command_id=operation_id + "-" + _hash(command),
            command={"event_type": event_type, "payload": payload},
            stream_id=stream_id, stream_kind="operation", session=self.session,
            operation_id=operation_id, correlation_id=identity,
            events=(HarnessEventSpec(event_type, payload),),
        )

    @staticmethod
    def root_id(origin):
        _require(type(origin) is dict and origin.get("kind") in {
            "user_message", "manual_workflow", "mailbox_wake"}, "untrusted continuation origin")
        _require(len(json.dumps(origin).encode("utf-8")) <= 4096,
                 "continuation origin is too large")
        return "workflow-root-" + _hash(origin)

    def root(self, root_id):
        events = self._events("root", root_id)
        if not events:
            raise KeyError(root_id)
        first = events[0]
        _require(first.event_type == "workflow.continuation.created",
                 "missing continuation root")
        result = dict(first.payload)
        _require(set(result) == {"root_id", "origin", "limits", "expires_at_ns"}
                 and result["root_id"] == root_id
                 and self.root_id(result["origin"]) == root_id,
                 "continuation root identity mismatch")
        limits = WorkflowContinuationLimits(**result["limits"])
        _require(type(result["expires_at_ns"]) is int and result["expires_at_ns"] > 0,
                 "invalid continuation expiry")
        created_at_ns = result["expires_at_ns"] - limits.lifetime_seconds * 1_000_000_000
        result.update(workflows={}, turns={}, capsules={})
        for event in events[1:]:
            payload = dict(event.payload)
            if event.event_type == "workflow.continuation.extended":
                # Source309c: caps and expiry only ever grow, within the fixed ceilings.
                _require(set(payload) == {"workflow_id", "kind", "round_index", "max_workflows",
                                          "max_automatic_turns", "max_capsules", "expires_at_ns"}
                         and payload["kind"] in {"accepted", "round", "job"}  # Source327a: extend_for_job.
                         and all(type(payload[key]) is int for key in ("max_workflows", "max_automatic_turns",
                                                                      "max_capsules", "expires_at_ns"))
                         and result["limits"]["max_capsules"] <= payload["max_capsules"] <= MAX_ROOT_CAPSULES
                         and result["limits"]["max_workflows"] <= payload["max_workflows"] <= MAX_ROOT_WORKFLOWS
                         and result["limits"]["max_automatic_turns"] <= payload["max_automatic_turns"] <= MAX_ROOT_TURNS
                         and result["expires_at_ns"] <= payload["expires_at_ns"]
                         <= created_at_ns + MAX_ROOT_LIFETIME_SECONDS * 1_000_000_000,
                         "invalid continuation extension")
                _id(payload["workflow_id"])
                result["limits"] = {**result["limits"], "max_workflows": payload["max_workflows"],
                                    "max_automatic_turns": payload["max_automatic_turns"],
                                    "max_capsules": payload["max_capsules"]}
                if payload["expires_at_ns"] > result["expires_at_ns"]:
                    result["time_extended"] = True  # Progress moved the expiry, not only the caps.
                result["expires_at_ns"] = payload["expires_at_ns"]
                result["extensions"] = result.get("extensions", 0) + 1
                continue
            if event.event_type == "workflow.continuation.brief":
                # Source311a: the brief as it stands after this change; text None keeps the words before it.
                _require(set(payload) == {"text", "wrap_up", "by", "at_ns"}
                         and (payload["text"] is None or type(payload["text"]) is str
                              and 0 < len(payload["text"]) <= MAX_BRIEF_CHARS)
                         and type(payload["wrap_up"]) is bool and type(payload["at_ns"]) is int
                         and type(payload["by"]) is str and 0 < len(payload["by"]) <= 160, "invalid brief change")
                brief = result.setdefault("brief", {"text": None, "wrap_up": False, "changes": 0, "history": []})
                if payload["text"] is not None:
                    brief["text"] = payload["text"]
                brief["wrap_up"] = payload["wrap_up"]
                brief["changes"] += 1
                brief["history"] = (brief["history"] + [payload])[-BRIEF_HISTORY:]
                continue
            if event.event_type == "workflow.continuation.slept":
                # Source311a: the machine was asleep this long while the request was alive; its time moves by it.
                _require(set(payload) == {"slept_ns", "woke_at_ns"} and type(payload["woke_at_ns"]) is int
                         and type(payload["slept_ns"]) is int and payload["slept_ns"] > 0, "invalid sleep credit")
                result["expires_at_ns"] += payload["slept_ns"]
                created_at_ns += payload["slept_ns"]
                result["slept_ns"] = result.get("slept_ns", 0) + payload["slept_ns"]
                result["sleeps"] = result.get("sleeps", 0) + 1
                continue
            if event.event_type == "workflow.continuation.capsule_reserved":
                capsule_id = _id(payload.get("capsule_id"))
                _require(set(payload) == {"capsule_id", "config_sha256"}
                         and capsule_id not in result["capsules"],
                         "conflicting capsule reservation")
                result["capsules"][capsule_id] = payload["config_sha256"]
                continue
            if event.event_type == "workflow.continuation.production_reserved":
                production_id = _id(payload.get("production_id"))
                productions = result.setdefault("productions", {})
                _require(set(payload) == {"production_id", "owner_capsule_id", "request_sha256"}
                         and production_id not in productions, "conflicting production reservation")
                _id(payload["owner_capsule_id"])
                _require(type(payload["request_sha256"]) is str and len(payload["request_sha256"]) == 64,
                         "invalid production fingerprint")
                productions[production_id] = payload
                continue
            if event.event_type == "workflow.continuation.production_turn_reserved":
                key = _id(payload.get("occurrence_id"))
                turns = result.setdefault("production_turns", {})
                _require(set(payload) == {"production_id", "occurrence_id", "request_id"}
                         and payload["production_id"] in result.get("productions", {})
                         and key not in turns, "conflicting production turn")
                _id(payload["request_id"])
                turns[key] = payload
                continue
            workflow_id = _id(payload.get("workflow_id"))
            if event.event_type == "workflow.continuation.workflow_reserved":
                _require(set(payload) in ({"workflow_id", "owner_capsule_id", "config_sha256"},
                                         {"workflow_id", "owner_capsule_id", "config_sha256", "parent"})
                         and workflow_id not in result["workflows"],
                         "conflicting workflow reservation")
                _id(payload["owner_capsule_id"])
                _require(type(payload["config_sha256"]) is str
                         and len(payload["config_sha256"]) == 64,
                         "invalid workflow fingerprint")
                if "parent" in payload:
                    parent = validate_parent_workload(payload["parent"])
                    _require(parent["capsule_id"] == payload["owner_capsule_id"]
                             and parent["workflow_id"] in result["workflows"]
                             and all(row.get("parent", {}).get("operation_id") != parent["operation_id"]
                                     or row.get("parent", {}).get("workload_id") != parent["workload_id"]
                                     for row in result["workflows"].values()),
                             "conflicting nested workflow attachment")
                result["workflows"][workflow_id] = payload
            elif event.event_type == "workflow.continuation.turn_reserved":
                _require(set(payload) == {"workflow_id", "request_id"}
                         and workflow_id in result["workflows"]
                         and workflow_id not in result["turns"],
                         "conflicting continuation turn")
                _id(payload["request_id"])
                result["turns"][workflow_id] = payload["request_id"]
            else:
                raise ValueError("unknown continuation event")
        limits = WorkflowContinuationLimits(**result["limits"])  # As extended.
        _require(len(result["workflows"]) + len(result.get("productions", {})) <= limits.max_workflows
                 and len(result["turns"]) + len(result.get("production_turns", {})) <= limits.max_automatic_turns
                 and len(result["capsules"]) <= limits.max_capsules,
                 "continuation budget exceeded in journal")
        return result

    def extend_root(self, root_id, *, workflow_id, kind, round_index=None):
        """Source309c: record progress on this request: +4 workflows and +2 automatic turns (to 64 and 32), and an
        expiry of at least one more lifetime from now, never past 24 hours after the root was made. One extension
        per accepted workflow and per progressing round; the same progress again changes nothing. Returns the root
        as it stands."""
        _require(kind in {"accepted", "round"} and (round_index is None) == (kind == "accepted"),
                 "invalid continuation extension")
        workflow_id = _id(workflow_id)
        with self.store.acquire_execution_lease(self._stream("root", _id(root_id))[1]):
            state = self.root(root_id)
            if workflow_id not in state["workflows"]:
                return state  # Only work this root lists extends it.
            limits = state["limits"]
            lifetime_ns = limits["lifetime_seconds"] * 1_000_000_000
            events = self._events("root", root_id)
            first = events[0].payload
            ceiling = (first["expires_at_ns"] - lifetime_ns + MAX_ROOT_LIFETIME_SECONDS * 1_000_000_000
                       + state.get("slept_ns", 0))  # Source311a: time asleep doesn't count toward the 24 hours.
            payload = {
                "workflow_id": workflow_id, "kind": kind, "round_index": round_index,
                "max_workflows": min(MAX_ROOT_WORKFLOWS, limits["max_workflows"] + EXTEND_WORKFLOWS),
                "max_automatic_turns": min(MAX_ROOT_TURNS, limits["max_automatic_turns"] + EXTEND_TURNS),
                "max_capsules": min(MAX_ROOT_CAPSULES, limits["max_capsules"] + EXTEND_CAPSULES),
                "expires_at_ns": max(state["expires_at_ns"], min(ceiling, self.clock() + lifetime_ns))}
            command = ["extended", workflow_id, kind, round_index]
            seen = any(event.event_type == "workflow.continuation.extended"
                       and [event.payload["workflow_id"], event.payload["kind"], event.payload["round_index"]]
                       == command[1:] for event in events)
            grows = (payload["max_workflows"] > limits["max_workflows"]
                     or payload["max_automatic_turns"] > limits["max_automatic_turns"]
                     or payload["max_capsules"] > limits["max_capsules"]
                     or payload["expires_at_ns"] - state["expires_at_ns"] >= EXTEND_EXPIRY_STEP_NS)
            if seen or not grows or self.clock() >= state["expires_at_ns"] or len(events) >= MAX_ROOT_STREAM_EVENTS:
                return state  # Done before, nothing to add, root ran out, or root stream reserve reached.
            self._append("root", root_id, "workflow.continuation.extended", payload, command)
            return self.root(root_id)

    def extend_for_job(self, root_id, *, workflow_id, seconds, from_end_ns):
        """Source327a (item 1): move this request's expiry, which is `from_end_ns`, by `seconds` (one job-watch
        period) for a running job its watch vouches for; the rule Source317a gave a workflow's own limit. The caps
        stay as they are. Never past the request's far bound (24 hours after it was made, time asleep left out:
        extend_root's own ceiling). True when the move is in the record, also when it was written before (a try
        repeated after a failed read writes nothing twice); False when the expiry stands: it is not `from_end_ns`
        any more, it has passed its far bound, or this workflow is not one of the request's."""
        _require(type(seconds) is int and 0 < seconds <= 4 * 3600 and type(from_end_ns) is int and from_end_ns > 0,
                 "invalid job extension")
        workflow_id = _id(workflow_id)
        with self.store.acquire_execution_lease(self._stream("root", _id(root_id))[1]):
            state = self.root(root_id)
            command = ["extended", workflow_id, "job", from_end_ns]
            if workflow_id not in state["workflows"]:
                return False
            limits = state["limits"]
            events = self._events("root", root_id)
            first = events[0].payload
            ceiling = (first["expires_at_ns"] - limits["lifetime_seconds"] * 1_000_000_000
                       + MAX_ROOT_LIFETIME_SECONDS * 1_000_000_000 + state.get("slept_ns", 0))
            moved = min(ceiling, from_end_ns + seconds * 1_000_000_000)
            if state["expires_at_ns"] != from_end_ns:
                # Already moved from this end (by this command), or the end is another one now.
                return any(event.event_type == "workflow.continuation.extended" and event.payload["kind"] == "job"
                           and event.payload["workflow_id"] == workflow_id
                           and event.payload["expires_at_ns"] == moved for event in events)
            job_extensions = sum(
                1 for event in events
                if event.event_type == "workflow.continuation.extended" and event.payload.get("kind") == "job"
            )
            if moved <= from_end_ns or job_extensions >= MAX_ROOT_JOB_EXTENSIONS or len(events) >= MAX_ROOT_STREAM_EVENTS:
                return False
            self._append("root", root_id, "workflow.continuation.extended", {
                "workflow_id": workflow_id, "kind": "job", "round_index": None,
                "max_workflows": limits["max_workflows"], "max_automatic_turns": limits["max_automatic_turns"],
                "max_capsules": limits["max_capsules"], "expires_at_ns": moved}, command)
            return True

    def set_brief(self, root_id, *, text=None, wrap_up=None, by):
        """Source311a: change the request's brief: new words, and/or whether it is wrapping up. The same brief
        again changes nothing. Returns the root as it stands."""
        _require(text is None or type(text) is str and 0 < len(text) <= MAX_BRIEF_CHARS, "invalid brief text")
        _require(wrap_up is None or type(wrap_up) is bool, "wrap_up must be true or false")
        _require(text is not None or wrap_up is not None, "a brief change gives brief, wrap_up or both")
        _require(type(by) is str and bool(by), "a brief change says who made it")
        with self.store.acquire_execution_lease(self._stream("root", _id(root_id))[1]):
            state = self.root(root_id)
            brief = state.get("brief") or {"text": None, "wrap_up": False, "changes": 0}
            payload = {"text": None if text == brief["text"] else text,
                       "wrap_up": brief["wrap_up"] if wrap_up is None else wrap_up, "by": by[:160],
                       "at_ns": self.clock()}
            if payload["text"] is None and payload["wrap_up"] == brief["wrap_up"]:
                return state
            _require(brief["changes"] < MAX_BRIEF_CHANGES,
                     f"this request's brief was already changed {MAX_BRIEF_CHANGES} times, the most a request allows")
            self._append("root", root_id, "workflow.continuation.brief", payload, ["brief", brief["changes"]])
            return self.root(root_id)

    def add_sleep(self, root_id, slept_ns, *, woke_at_ns):
        """Source311a: credit time the machine slept to a request that was alive when the sleep began. The same
        wake credits once. Returns the root as it stands."""
        _require(type(slept_ns) is int and slept_ns > 0 and type(woke_at_ns) is int, "invalid sleep credit")
        with self.store.acquire_execution_lease(self._stream("root", _id(root_id))[1]):
            state = self.root(root_id)
            if woke_at_ns - slept_ns >= state["expires_at_ns"] or state.get("sleeps", 0) >= MAX_SLEEP_CREDITS:
                return state  # It had run out before the sleep, or has been credited as often as a root may be.
            if any(event.event_type == "workflow.continuation.slept" and event.payload["woke_at_ns"] == woke_at_ns
                   for event in self._events("root", root_id)):
                return state
            self._append("root", root_id, "workflow.continuation.slept",
                         {"slept_ns": slept_ns, "woke_at_ns": woke_at_ns}, ["slept", woke_at_ns])
            return self.root(root_id)

    def _ensure_root(self, root_id, origin):
        # Caller owns this root's short mutation lease.
        if not self._events("root", root_id):
            _require(origin is not None, "inherited continuation root is missing")
            self._append("root", root_id, "workflow.continuation.created", {
                "root_id": root_id, "origin": origin, "limits": self.limits.as_dict(),
                "expires_at_ns": self.clock() + self.limits.lifetime_seconds * 1_000_000_000,
            }, "create")
        return self.root(root_id)

    def reserve_capsule(self, payload, *, origin=None, root_id=None, require_existing=False):
        """Bound automatic team creation by the same task as its workflows."""
        _require((origin is None) != (root_id is None), "choose origin or inherited root")
        root_id = self.root_id(origin) if origin is not None else _id(root_id)
        capsule_id = _id(payload["capsule_id"])
        fingerprint = _hash(payload)
        with self.store.acquire_execution_lease(self._stream("root", root_id)[1]):
            if require_existing:
                _require(bool(self._events("root", root_id)),
                         "capsule already exists; inspect and reuse it rather than creating it again")
                state = self.root(root_id)
            else:
                state = self._ensure_root(root_id, origin)
            saved = state["capsules"].get(capsule_id)
            if saved is not None:
                _require(saved == fingerprint, "capsule continuation reservation changed")
                return
            _require(not require_existing,
                     "capsule already exists; inspect and reuse it rather than creating it again")
            if self.clock() >= state["expires_at_ns"]:
                raise WorkflowContinuationExhausted("continuation_lifetime_exhausted")
            if len(state["capsules"]) >= state["limits"]["max_capsules"]:
                raise WorkflowContinuationExhausted("descendant_capsule_limit")
            self._append("root", root_id, "workflow.continuation.capsule_reserved",
                         {"capsule_id": capsule_id, "config_sha256": fingerprint},
                         ["capsule", capsule_id])

    def reserve_workflow(self, config, *, origin=None, root_id=None, parent=None):
        """Reserve a validated config before workflow creation; exact retries reuse it.

        `origin` is supplied only by the host's authenticated admission boundary.
        Descendants pass an existing root_id resolved from canonical execution.
        """
        _require((origin is None) != (root_id is None), "choose origin or inherited root")
        if origin is not None:
            root_id = self.root_id(origin)
        _id(root_id)
        workflow_id = _id(config["workflow_id"])
        payload = dict(workflow_id=workflow_id,
                       owner_capsule_id=_id(config["owner_capsule_id"]),
                       config_sha256=_hash(config))
        if parent is not None:
            payload["parent"] = validate_parent_workload(parent)
            _require(origin is None and parent["capsule_id"] == config["owner_capsule_id"]
                     and parent["workflow_id"] != workflow_id, "invalid nested workflow owner")
        with self.store.acquire_execution_lease(self._stream("root", root_id)[1]):
            state = self._ensure_root(root_id, origin)
            saved = state["workflows"].get(workflow_id)
            if saved is not None:
                _require(saved == payload, "workflow continuation reservation changed")
            else:
                if parent is not None:
                    _require(parent["workflow_id"] in state["workflows"],
                             "nested workflow parent is outside this root")
                    _require(all(row.get("parent", {}).get("operation_id") != parent["operation_id"]
                                 or row.get("parent", {}).get("workload_id") != parent["workload_id"]
                                 for row in state["workflows"].values()),
                             "one attached child workflow per workload is allowed")
                if self.clock() >= state["expires_at_ns"]:
                    raise WorkflowContinuationExhausted("continuation_lifetime_exhausted")
                if len(state["workflows"]) + len(state.get("productions", {})) >= state["limits"]["max_workflows"]:
                    raise WorkflowContinuationExhausted("descendant_workflow_limit")
                self._append("root", root_id, "workflow.continuation.workflow_reserved",
                             payload, ["workflow", workflow_id])
        return {"schema_version": 1, "root_id": root_id,
                **({"parent": payload["parent"]} if parent is not None else {})}

    def validate_workflow(self, config):
        delivery = config.get("completion_delivery")
        _require(type(delivery) is dict and set(delivery) in (
                    {"schema_version", "root_id"}, {"schema_version", "root_id", "parent"})
                 and type(delivery["schema_version"]) is int
                 and delivery["schema_version"] == 1, "invalid workflow delivery intent")
        state = self.root(delivery["root_id"])
        original = {k: v for k, v in config.items() if k != "completion_delivery"}
        _require(state["workflows"].get(config["workflow_id"]) == {
            "workflow_id": config["workflow_id"],
            "owner_capsule_id": config["owner_capsule_id"],
            "config_sha256": _hash(original),
            **({"parent": validate_parent_workload(delivery["parent"])}
               if "parent" in delivery else {}),
        }, "workflow differs from its continuation reservation")
        return state

    def reserve_turn(self, config, request_id):
        state = self.validate_workflow(config)
        root_id, workflow_id = state["root_id"], config["workflow_id"]
        _id(request_id)
        with self.store.acquire_execution_lease(self._stream("root", root_id)[1]):
            state = self.validate_workflow(config)
            previous = state["turns"].get(workflow_id)
            if previous is not None:
                _require(previous == request_id, "continuation request identity changed")
                return state
            if self.clock() >= state["expires_at_ns"]:
                raise WorkflowContinuationExhausted("continuation_lifetime_exhausted")
            if len(state["turns"]) + len(state.get("production_turns", {})) >= state["limits"]["max_automatic_turns"]:
                raise WorkflowContinuationExhausted("automatic_turn_limit")
            self._append("root", root_id, "workflow.continuation.turn_reserved",
                         {"workflow_id": workflow_id, "request_id": request_id},
                         ["turn", workflow_id])
            return self.root(root_id)

    def reserve_production(self, identity, *, origin=None, root_id=None):
        _require((origin is None) != (root_id is None), "choose origin or inherited root")
        _require(set(identity) == {"production_id", "owner_capsule_id", "request_sha256"},
                 "invalid production identity")
        root_id = self.root_id(origin) if origin is not None else _id(root_id)
        _id(identity["production_id"])
        _id(identity["owner_capsule_id"])
        with self.store.acquire_execution_lease(self._stream("root", root_id)[1]):
            state = self._ensure_root(root_id, origin)
            saved = state.get("productions", {}).get(identity["production_id"])
            if saved is not None:
                _require(saved == identity, "production continuation reservation changed")
            else:
                if self.clock() >= state["expires_at_ns"]:
                    raise WorkflowContinuationExhausted("continuation_lifetime_exhausted")
                if len(state["workflows"]) + len(state.get("productions", {})) >= state["limits"]["max_workflows"]:
                    raise WorkflowContinuationExhausted("descendant_workflow_limit")
                self._append("root", root_id, "workflow.continuation.production_reserved",
                             identity, ["production", identity["production_id"]])
        return {"schema_version": 1, "root_id": root_id}

    def validate_production(self, identity, intent):
        _require(type(intent) is dict and set(intent) == {"schema_version", "root_id"}
                 and type(intent["schema_version"]) is int and intent["schema_version"] == 1,
                 "invalid production continuation intent")
        state = self.root(intent["root_id"])
        _require(state.get("productions", {}).get(identity["production_id"]) == identity,
                 "production differs from its continuation reservation")
        return state

    def reserve_production_turn(self, identity, intent, occurrence_id, request_id):
        _id(occurrence_id)
        _id(request_id)
        root_id = intent["root_id"]
        payload = dict(production_id=identity["production_id"], occurrence_id=occurrence_id,
                       request_id=request_id)
        with self.store.acquire_execution_lease(self._stream("root", root_id)[1]):
            state = self.validate_production(identity, intent)
            saved = state.get("production_turns", {}).get(occurrence_id)
            if saved is not None:
                _require(saved == payload, "production continuation turn changed")
                return state
            if self.clock() >= state["expires_at_ns"]:
                raise WorkflowContinuationExhausted("continuation_lifetime_exhausted")
            if len(state["turns"]) + len(state.get("production_turns", {})) >= state["limits"]["max_automatic_turns"]:
                raise WorkflowContinuationExhausted("automatic_turn_limit")
            self._append("root", root_id, "workflow.continuation.production_turn_reserved",
                         payload, ["production-turn", occurrence_id])
        return self.root(root_id)

    def delivery(self, workflow_id):
        events = self._events("delivery", workflow_id)
        state = None
        for index, event in enumerate(events):
            payload = dict(event.payload)
            _require(event.event_type == "workflow.delivery.updated"
                     and payload.get("revision") == index + 1
                     and payload.get("workflow_id") == workflow_id,
                     "invalid delivery receipt")
            self._validate_delivery(payload)
            if state is not None:
                _require(payload["request_id"] == state["request_id"]
                         and payload["deferrals"] >= state["deferrals"],
                         "delivery identity or retry count changed")
            state = payload
        return state

    @staticmethod
    def _validate_delivery(payload):
        _require(set(payload) == {"workflow_id", "request_id", "revision", "state",
                                 "reason", "deferrals", "next_attempt_at_ns"},
                 "invalid delivery fields")
        _id(payload["request_id"])
        _require(payload["state"] in {"pending", "delivering", "delivered", "deferred",
                                      "waiting_parent",
                                      "waiting_approval", "resume_requested", "failed", "cancelled",
                                      "indeterminate", "blocked", "cleanup_required"},
                 "invalid delivery state")
        _require(type(payload["deferrals"]) is int and 0 <= payload["deferrals"] <= 64,
                 "invalid delivery retry count")
        _require(type(payload["next_attempt_at_ns"]) is int
                 and payload["next_attempt_at_ns"] >= 0, "invalid delivery retry time")
        _require(payload["reason"] is None or
                 (type(payload["reason"]) is str and len(payload["reason"]) <= 256),
                 "invalid delivery reason")

    def update_delivery(self, workflow_id, request_id, state, *, reason=None,
                        deferrals=None, next_attempt_at_ns=0, expected_revision=None):
        with self.store.acquire_execution_lease(self._stream("delivery", workflow_id)[1]):
            previous = self.delivery(workflow_id)
            if expected_revision is not None:
                if expected_revision != (0 if previous is None else previous["revision"]):
                    raise WorkflowDeliveryChanged("delivery revision changed")
            if previous is not None:
                _require(previous["request_id"] == request_id, "delivery request changed")
                _require(previous["state"] not in {"delivered", "failed", "cancelled",
                         "indeterminate", "blocked"}, "delivery is already terminal")
            payload = dict(workflow_id=workflow_id, request_id=request_id,
                           revision=1 if previous is None else previous["revision"] + 1,
                           state=state, reason=reason,
                           deferrals=(0 if previous is None else previous["deferrals"])
                           if deferrals is None else deferrals,
                           next_attempt_at_ns=next_attempt_at_ns)
            self._validate_delivery(payload)
            _require(previous is None or payload["deferrals"] >= previous["deferrals"],
                     "delivery retry count decreased")
            if previous is not None and all(payload[key] == previous[key]
                                             for key in payload if key != "revision"):
                return previous
            terminal = state in {"delivered", "failed", "cancelled", "indeterminate", "blocked"}
            _require(payload["revision"] <= (256 if terminal else 240),
                     "delivery receipt bound reached")
            self._append("delivery", workflow_id, "workflow.delivery.updated", payload,
                         payload["revision"])
            return payload


    def suggestion_decisions(self, workflow_id):
        """Source302: the lead's recorded decisions on this workflow's suggestions, or None."""
        events = self._events("suggestions", workflow_id)
        if not events:
            return None
        _require(len(events) == 1 and events[0].event_type == "workflow.suggestions.decided"
                 and events[0].payload.get("workflow_id") == workflow_id
                 and type(events[0].payload.get("decisions")) is list, "invalid suggestion decisions")
        return [dict(row) for row in events[0].payload["decisions"]]

    def decide_suggestions(self, workflow_id, decisions, *, command_id):
        """Record the lead's decisions once. The same decisions again replay; different ones are refused."""
        _id(command_id)
        payload = {"workflow_id": _id(workflow_id), "decisions": decisions}
        with self.store.acquire_execution_lease(self._stream("suggestions", workflow_id)[1]):
            saved = self.suggestion_decisions(workflow_id)
            if saved is not None:
                _require(saved == decisions, "this workflow's suggestions are already decided")
                return saved
            self._append("suggestions", workflow_id, "workflow.suggestions.decided", payload, "decided")
            return decisions


__all__ = ["WorkflowContinuationLimits", "WorkflowContinuationExhausted",
           "WorkflowDeliveryJournal"]
