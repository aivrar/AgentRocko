"""approve1: what happens to an approval card nobody answers. It never changes what needs a card.

A card ends unapproved in exactly three ways, each a fixed reason token (mediated_tool_contracts.APPROVAL_LAPSE_REASONS):
- "declined": the person's own Decline on that chat's card (orchestrators.chat action "decline", the same permission
  as Approve, then the page's own resume);
- "not_answered": the server's sweep, on the delivery loop (so with no page open), once the oldest waiting card of a
  turn is older than the setting chat_approval_answer_minutes (unset: 15) and the turn's own budget has not run out;
  the turn then goes on through the same call the page's resume sends (orchestrators.chat "send" with its saved
  prompt, or "resume_notification" with its owner's id), through the registry and its checks, as the person (fix
  round 1). A resume owed is found from the saved turn (paused on a card that ended not_answered), so a full worker
  pool, a failed resume or a restart only delays it; it is tried a bounded number of times. When the person may no
  longer use that chat, or the turn's budget runs out first, the existing expiry settlement closes the turn instead;
- "superseded": a new message from the person in that chat while a card waits: the card is declined, the waiting
  turn is cancelled through the existing Stop path (awaiting_reply -> active), and the new message is taken in the
  same send (active -> awaiting_reply).
The decline itself is MediatedToolControlAuthority.decline -> MediatedToolExecutor.decline: it can only end a call
that has not run, and a declined call is never approved afterwards (a late Approve answers that it lapsed).
No model tool reaches any of this: orchestrators.chat is never projected as a model tool (RECURSIVE_CHAT_CAPABILITIES).
"""
from __future__ import annotations

import threading
import time
import uuid

from .harness_event_store import session_stream_id
from .log_failure import _code_value
from .log_failure_note import note_failure
from .mediated_tool_contracts import APPROVAL_LAPSE_CODES, MediatedToolPermissionDenied

ANSWER_SETTING = "chat_approval_answer_minutes"
DEFAULT_ANSWER_MINUTES = 15
LAPSED_WORDS = {"declined": "it was declined", "not_answered": "nobody answered it in time",
                "superseded": "a new message replaced it"}
_TERMINAL = frozenset({"model.execution.completed", "model.execution.failed", "model.execution.cancelled",
                       "chat.notification.cancelled"})
_NOTIFICATION_KEYS = ("model_backup_id", "application_update_id", "production_id", "wake_id", "workflow_id")
MAX_RESUMES = 8  # Server resumes running at once; more wait for the next scan.
MAX_RESUME_TRIES = 5  # Fix round 1 (1): tries of one owed resume, each RESUME_RETRY_SECONDS * 2**(n-1) after the last.
RESUME_RETRY_SECONDS = 30
SEED_PER_SCAN = 32  # Fix round 1 (4): chats read by the seed after a start, per scan, until all were read.
# Fix round 1 (2): the server's resume is the person's own resume. Every principal the page sends or resumes a chat
# as ("user" and "first-party-ui:*") is the grantee user (orchestrator_fabric.capsule_permission_allowed).
RESUME_PRINCIPAL = "user"
WAITING_FIRST = "Answer or decline the waiting approval first."


class ChatApprovalWaiting(ValueError):
    """Fix round 1 (3): a new message refused because its chat's waiting card could not be declined. Nothing was
    cancelled; the card still waits."""


def lapsed_reason(fabric, capsule, request_id: str, invocation_id: str) -> str | None:
    """The fixed reason a card ended unapproved, read from its own saved terminal event; None when it did not."""
    operation_id, _, _ = fabric._chat_tool_operation_ids(capsule.capsule_id, request_id)
    authority = fabric._operation_authority(operation_id)
    for event in authority.event_store.read_correlation(authority.stream_id, "tool/" + invocation_id):
        code = event.payload.get("error_code") if event.event_type == "mediated_tool.failed" else None
        if code in APPROVAL_LAPSE_CODES:
            return code.removeprefix("approval_")
    return None


def lapsed_message(reason: str) -> str:
    return f"This approval lapsed: {LAPSED_WORDS[reason]}. Nothing ran, and it can't be approved now."


def _prior(fabric, capsule, request_id):
    from .orchestrator_fabric import MAX_CHAT_CORRELATION_EVENTS
    return fabric.event_store.read_correlation(session_stream_id(capsule.session), request_id,
                                               limit=MAX_CHAT_CORRELATION_EVENTS)


def _row(fabric, event_type, message, details, outcome, level="INFO"):
    try:
        fabric._emit(level=level, event_type=event_type, message=message, details=details, outcome=outcome)
    except Exception:
        pass  # A row is advisory; it never stops the decline or the message.


def decline_turn_cards(fabric, capsule, request_id: str, reason: str, *, prior=None) -> int:
    """Decline every card of one paused turn with one fixed reason; returns how many. The control comes from the
    turn's saved receipts (no model, dispatch or reservation)."""
    prior = _prior(fabric, capsule, request_id) if prior is None else prior
    operation_id, _, _ = fabric._chat_tool_operation_ids(capsule.capsule_id, request_id)
    control = fabric._saved_chat_work_control(capsule, request_id, fabric._operation_authority(operation_id), prior)
    declined = 0
    for pending in control.pending():
        control.decline(pending.invocation.invocation_id,
                        expected_invocation_sha256=pending.invocation.invocation_sha256, reason=reason)
        declined += 1
    if declined:
        lapsed_row(fabric, capsule.capsule_id, request_id, reason, declined)
    return declined


def lapsed_row(fabric, capsule_id, request_id, reason, declined):
    _row(fabric, "orchestrator.chat.approval_lapsed", "An approval card ended unapproved; the call it asked for did "
         "not run.", {"capsule_id": capsule_id, "request_id": request_id, "reason": reason, "declined": declined},
         "lapsed", level="WARNING")


def _waiting_turns(fabric, capsule, *, limit=8):
    """Request ids of this chat's paused turns that have not ended, newest first (the expiry settlement's search)."""
    stream_id = session_stream_id(capsule.session)
    seen, found = set(), []
    for pause in fabric.event_store.read_stream_events_by_type(stream_id, "model.execution.paused", limit=limit,
                                                               newest=True):
        if pause.correlation_id in seen:
            continue
        seen.add(pause.correlation_id)
        if not any(event.event_type in _TERMINAL for event in _prior(fabric, capsule, pause.correlation_id)):
            found.append(pause.correlation_id)
    return found


def supersede_waiting_turns(fabric, capsule, request_id: str) -> None:
    """approve1 (C): the person's new message while a card waits in this chat. Each waiting turn's cards are declined
    ("superseded") and the turn is cancelled through the existing Stop path; fabric.chat calls this after every check
    of its own that can refuse the message, just before the runtime admits it. A turn with an executor running
    (resumed) is left alone: it has no waiting card. Fix round 1 (3): when a decline raises, that turn is not
    cancelled and the message is refused plainly (ChatApprovalWaiting); when the cancel raises after its cards were
    declined, the message is refused the same way (sending again cancels it). A failure to read the waiting turns is a
    row, and the message then meets the chat's ordinary admission as before."""
    try:
        if _prior(fabric, capsule, request_id):
            return  # Not a new message: a resume or a replay of this same request.
        waiting = [old for old in _waiting_turns(fabric, capsule) if old != request_id]
    except Exception as error:
        _row(fabric, "orchestrator.chat.approval_superseded", "A waiting approval could not be checked before a new "
             "message.", {"capsule_id": capsule.capsule_id, "error_type": type(error).__name__}, "failed", "WARNING")
        return
    for old in waiting:
        with fabric._active_chat_lock:
            if (capsule.capsule_id, old) in fabric._active_chat_cancellations:
                continue
        details = {"capsule_id": capsule.capsule_id, "request_id": old, "superseded_by": request_id,
                   "reason": "superseded"}
        try:
            declined = decline_turn_cards(fabric, capsule, old, "superseded")
        except Exception as error:
            _row(fabric, "orchestrator.chat.approval_superseded", "A waiting approval could not be declined; the new "
                 "message was refused and nothing was cancelled.",
                 {**details, "declined": None, "turn": None, "error_type": type(error).__name__}, "refused", "WARNING")
            raise ChatApprovalWaiting(WAITING_FIRST) from None
        try:
            status = fabric.cancel_chat(capsule_id=capsule.capsule_id, request_id=old)["status"]
        except Exception as error:
            _row(fabric, "orchestrator.chat.approval_superseded", "A waiting approval was declined but its turn could "
                 "not be stopped; the new message was refused.",
                 {**details, "declined": declined, "turn": None, "error_type": type(error).__name__}, "refused",
                 "WARNING")
            raise ChatApprovalWaiting(WAITING_FIRST) from None
        _row(fabric, "orchestrator.chat.approval_superseded", "A new message replaced a waiting approval; the waiting "
             "turn was cancelled and the message taken.",
             {**details, "declined": declined, "turn": status, "error_type": None}, "superseded", "INFO")


LEFT_LOOK = 8  # 5b fix round (2): a chat's newest turns the seed looks at for a card a held call left.


def settle_left_cards(fabric, capsule, tally=None) -> int:
    """5b fix round (2): a card a turn's held CLI call left waiting when AR stopped under it (the hold closes every
    card it can; only a cut process leaves one). Such a turn never paused, so neither this sweep nor the expiry
    settlement sees it. At the seed after a start: each of the chat's newest LEFT_LOOK user turns that is not running
    here, not held here and not paused on its card has its waiting cards declined "not_answered" (one row per turn).
    A paused turn's card stays the sweep's. Returns how many were declined. A turn that cannot be read is left as it
    is, and so is a card whose operation has closed (a Stop closed the cut turn first): the executor refuses every
    write to a closed operation's call, its approval included (mediated_tool_execution._validate_active_workload),
    so such a card can never be approved or run; it stays an inert record.
    STEP1-D (D2): with a `tally` (the seed pass's), a turn that cannot be read is counted there (looked, unreadable,
    by error class) and the pass writes ONE row for all of them (left_cards_row); without one, one row per turn."""
    from .chat_tool_catalog_snapshot import ExpiredTurnCatalogChanged
    from .chat_tool_server import held_call
    from .orchestrator_fabric import ExpiredTurnAuthorityChanged
    # Expected history, not a fault: a Stop closed the cut turn first (permission denied), or the turn ran under an
    # earlier routing policy or tool catalog (an update since). Neither card can be approved or run; neither is counted.
    expected = (MediatedToolPermissionDenied, ExpiredTurnAuthorityChanged, ExpiredTurnCatalogChanged)
    stream_id = session_stream_id(capsule.session)
    declined, seen = 0, set()
    for message in fabric.event_store.read_stream_events_by_type(stream_id, "chat.user.message", limit=LEFT_LOOK,
                                                                 newest=True):
        request_id = message.correlation_id
        if request_id in seen:
            continue
        seen.add(request_id)
        if tally is not None:
            tally["looked"] += 1
        try:
            prior = _prior(fabric, capsule, request_id)
            if any(event.event_type in _TERMINAL for event in prior):
                continue  # Already completed, failed, or cancelled: not an open cut turn.
            lifecycle = [event for event in prior if event.event_type.startswith("model.execution.")]
            if lifecycle and lifecycle[-1].event_type == "model.execution.paused":
                continue  # The sweep's own card.
            operation_id, _, _ = fabric._chat_tool_operation_ids(capsule.capsule_id, request_id)
            control = fabric._saved_chat_work_control(capsule, request_id, fabric._operation_authority(operation_id),
                                                      prior)
            pending = control.pending()
            if not pending:
                continue
            with fabric._active_chat_lock:
                running = (capsule.capsule_id, request_id) in fabric._active_chat_cancellations
            if running or held_call(capsule.capsule_id, request_id) is not None:
                continue  # Read after the cards: a card of a turn running now is that turn's own.
            for item in pending:
                control.decline(item.invocation.invocation_id,
                                expected_invocation_sha256=item.invocation.invocation_sha256, reason="not_answered")
                declined += 1
            lapsed_row(fabric, capsule.capsule_id, request_id, "not_answered", len(pending))
        except Exception as noted:
            if not isinstance(noted, expected) and tally is not None:
                tally["unreadable"] += 1  # STEP1-D (D2): counted for the pass's one row.
                tally["classes"][type(noted).__name__[:64]] += 1
                _sample_turn(tally, capsule.capsule_id, request_id, noted)
            elif not isinstance(noted, expected):  # A Stop closed the cut turn first: normal.
                note_failure("chat_approval_answer.left_cards_failed",
                             "The approval cards a cut turn left could not be read or declined; the turn was skipped and any card not yet declined stays waiting.",
                             component="chat_approval_answer", error=noted, code="left_cards_unreadable",
                             correlation={"request_id": request_id})
            continue
    return declined


LEFT_SAMPLE = 8  # Distinct failing turns a pass names (typed safe data only), however many failed.


def _sample_turn(tally, capsule_id, request_id, error) -> None:
    """Best effort: remember one failing turn's IDs, safe class token and structured code (never text or args)."""
    try:
        sample = tally.setdefault("sample", [])
        if len(sample) >= LEFT_SAMPLE or any(item[:2] == (capsule_id, request_id) for item in sample):
            return
        code = getattr(error, "code", None)
        sample.append((capsule_id, request_id, type(error).__name__[:64], _code_value(code)))
    except Exception:
        pass


def new_left_tally() -> dict:
    """STEP1-D (D2): one seed pass's count of the turns it looked at and could not read."""
    from collections import Counter
    return {"looked": 0, "unreadable": 0, "chats": 0, "classes": Counter()}


def left_cards_row(tally) -> None:
    """STEP1-D (D2): ONE row for a seed pass's unreadable turns (none when every turn was read): the count, the turns
    looked at, the chats read and the most common error class. Never raises."""
    try:
        if not tally or tally["unreadable"] <= 0:
            return
        # F7: the error classes as a short list of [class, count], the most common first (at most 8), written
        # through the log directly (note_failure keeps only typed single values as facts).
        classes = [[name, count] for name, count in tally["classes"].most_common(8)]
        sample = list(tally.get("sample") or [])[:LEFT_SAMPLE]
        correlation = {}
        for index, (capsule_id, request_id, error_class, error_code) in enumerate(sample, 1):
            correlation[f"turn_{index}_capsule_id"] = capsule_id
            correlation[f"turn_{index}_request_id"] = request_id
            correlation[f"turn_{index}_error_class"] = error_class
            if error_code:
                correlation[f"turn_{index}_error_code"] = error_code
        note_failure("chat_approval_answer.left_cards_failed",
                     "The approval cards cut turns left could not be read or declined in this start pass; those turns were skipped and any card not yet declined stays waiting.",
                     component="chat_approval_answer", code="left_cards_unreadable",
                     turns_unreadable=tally["unreadable"], turns_looked_at=tally["looked"], chats_read=tally["chats"],
                     error_class=classes[0][0], error_classes=len(tally["classes"]), turns_sampled=len(sample),
                     correlation=correlation,
                     **{f"error_class_{index}": f"{name}:{count}" for index, (name, count) in enumerate(classes, 1)})
    except Exception:
        pass


def note_waiting(fabric, capsule_id: str, request_id: str) -> None:
    """A turn paused for a card: the sweep looks at it from now on (no store walk per tick)."""
    with fabric._active_chat_lock:
        fabric._waiting_cards.add((capsule_id, request_id))


class ApprovalAnswerSweep:
    """approve1 (B): on the delivery loop. Declines a card nobody answered within the setting and resumes its turn
    the page's way, as the person; settles a turn whose own budget ran out. Looks only at turns that paused since
    start, and at the newest pauses of every chat once after a start (the seed)."""

    def __init__(self, fabric, *, clock=time.time_ns, monotonic=time.monotonic):
        self.fabric = fabric
        self._clock = clock
        self._monotonic = monotonic
        self._seeded = False
        self._seed_done: set[str] = set()  # Chats the seed read in full.
        self._seed_deferred: set[str] = set()  # Failed chats to retry after this pass.
        self._left_tally: dict | None = None  # STEP1-D (F14): the seeding's tally, across its scans.
        self._lock = threading.Lock()
        self._resuming: dict[tuple[str, str], threading.Thread] = {}
        # Fix round 1 (1): per owed resume, {"tries", "next_at", "last"}; the row is written when "last" changes.
        self._tries: dict[tuple[str, str], dict] = {}

    def scan_page(self) -> bool:
        fabric = self.fabric
        if not self._seeded:
            self._seed()
        with fabric._active_chat_lock:
            keys = sorted(fabric._waiting_cards)
        if not keys:
            return False
        limit_ns = self._limit_minutes() * 60 * 1_000_000_000
        for key in keys:
            try:
                self._check(key, limit_ns)
            except Exception as error:
                _row(fabric, "orchestrator.chat.approval_sweep_failed", "An unanswered approval could not be checked "
                     "this time; it is checked again on the next scan.",
                     {"capsule_id": key[0], "request_id": key[1], "error_type": type(error).__name__}, "failed",
                     "WARNING")
        return False

    def _seed(self) -> None:
        """Read at most SEED_PER_SCAN chats per scan and retry failed chats after each pass.
        Seeding finishes once every chat has been read. Capsules without sessions are skipped."""
        fabric = self.fabric
        try:
            capsules = fabric.agent_graph.snapshot().capsules
        except Exception as noted:
            note_failure("chat_approval_answer.seed_chat_list_failed",
                         "The chat list could not be read for the start sweep; it is tried again on the next scan and cards waiting from before the start are not swept meanwhile.",
                         component="chat_approval_answer", error=noted, code="seed_chat_list_unreadable")
            return
        # STEP1-D (D2, F14): one tally for the whole seeding (it may take several scans of SEED_PER_SCAN chats); its ONE
        # row is written when the seeding ends, or when a scan leaves it early (an error, a raise), never per scan, so
        # the log's once-a-minute guard (log_failure_note) cannot swallow a second scan's counts.
        tally = self._left_tally if self._left_tally is not None else new_left_tally()
        self._left_tally, more = tally, False
        try:
            more = self._seed_chats(capsules, 0, tally)
        finally:
            if not more:
                self._left_tally = None
                left_cards_row(tally)

    def _seed_chats(self, capsules, read, tally) -> bool:
        """True when this scan stopped at SEED_PER_SCAN with chats left for the next scan."""
        fabric = self.fabric
        for capsule in capsules:
            if capsule.capsule_id in self._seed_done or capsule.capsule_id in self._seed_deferred:
                continue
            if read >= SEED_PER_SCAN:
                return True
            read += 1
            if getattr(capsule, "session", None) is None:
                self._seed_done.add(capsule.capsule_id)
                continue
            try:
                for request_id in _waiting_turns(fabric, capsule):
                    note_waiting(fabric, capsule.capsule_id, request_id)
            except Exception as noted:
                self._seed_deferred.add(capsule.capsule_id)
                note_failure("chat_approval_answer.seed_turns_failed",
                             "A chat's turns could not be read for the start sweep. It will be retried after this pass.",
                             component="chat_approval_answer", error=noted, code="seed_turns_unreadable",
                             correlation={"capsule_id": getattr(capsule, "capsule_id", None)})
                continue
            tally["chats"] += 1
            settle_left_cards(fabric, capsule, tally)
            self._seed_done.add(capsule.capsule_id)
        self._seeded = not self._seed_deferred
        self._seed_deferred.clear()
        return False

    def _limit_minutes(self) -> int:
        from .harness_settings import HarnessSettingsStore
        try:
            value = HarnessSettingsStore(self.fabric.state_root).snapshot()["settings"].get(ANSWER_SETTING)
        except Exception as noted:
            note_failure("chat_approval_answer.answer_minutes_read_failed",
                         "The saved chat approval answer time could not be read; the default time was used.",
                         component="chat_approval_answer", error=noted, code="answer_minutes_unreadable")
            value = None
        return value if type(value) is int and 1 <= value <= 1440 else DEFAULT_ANSWER_MINUTES

    def _forget(self, key):
        with self.fabric._active_chat_lock:
            self.fabric._waiting_cards.discard(key)
        with self._lock:
            self._tries.pop(key, None)

    def _check(self, key, limit_ns):
        fabric = self.fabric
        capsule_id, request_id = key
        with fabric._active_chat_lock:
            if key in fabric._active_chat_cancellations:
                return  # Running (resumed): no card is waiting now.
        with self._lock:
            if key in self._resuming:
                return
        capsule = fabric._chat_capsule(capsule_id)
        prior = _prior(fabric, capsule, request_id)
        if any(event.event_type in _TERMINAL for event in prior):
            self._forget(key)
            return
        lifecycle = [event for event in prior if event.event_type.startswith("model.execution.")]
        if not lifecycle or lifecycle[-1].event_type != "model.execution.paused":
            return
        operation_id, _, _ = fabric._chat_tool_operation_ids(capsule_id, request_id)
        control = fabric._saved_chat_work_control(capsule, request_id, fabric._operation_authority(operation_id), prior)
        window = control.approval_window()
        if window is None:
            return
        if window["expired"]:
            # Never past the turn's own budget: the existing settlement closes it, with its own row.
            settled = fabric._settle_expired_chat_approval(capsule, request_id)
            if not (isinstance(settled, dict) and settled.get("close_deferred") and not settled.get("turn_closed")):
                self._forget(key)
            return
        pending = control.pending()
        if pending:
            if self._clock() < min(item.requested_at_ns for item in pending) + limit_ns:
                return
            declined = 0
            for item in pending:
                control.decline(item.invocation.invocation_id,
                                expected_invocation_sha256=item.invocation.invocation_sha256, reason="not_answered")
                declined += 1
            lapsed_row(fabric, capsule_id, request_id, "not_answered", declined)
        elif not self._resume_owed(capsule, request_id, lifecycle[-1]):
            return  # Nothing waits and nothing is owed (e.g. a person's Decline: the page resumes it).
        self._resume(capsule, request_id, prior, window)

    def _resume_owed(self, capsule, request_id, pause) -> bool:
        """Fix round 1 (1): from the saved turn alone. Paused on a card that ended not_answered, and not gone on since
        (the pause is still the turn's last lifecycle event): the resume this sweep owes."""
        pause_id = pause.payload.get("pause_id")
        return isinstance(pause_id, str) and lapsed_reason(self.fabric, capsule, request_id, pause_id) == "not_answered"

    def _payload(self, capsule, request_id, prior):
        user = next((event for event in prior if event.event_type == "chat.user.message"), None)
        if user is not None:
            return {"action": "send", "capsule_id": capsule.capsule_id, "request_id": request_id,
                    "prompt": user.payload["content"]}
        turn = self.fabric._chat_turn(prior) or {}
        notification = turn.get("notification") or {}
        key = next((name for name in _NOTIFICATION_KEYS if notification.get(name)), None)
        if key is None:
            raise RuntimeError("the paused turn names no owner to resume it")
        return {"action": "resume_notification", "capsule_id": capsule.capsule_id, "request_id": request_id,
                key: notification[key]}

    def _resume(self, capsule, request_id, prior, window):
        """The page's own resume call, through the registry and every check it has; never a second way to go on.
        Fix round 1 (1): bounded tries, spaced; a full pool or a later scan picks it up again."""
        key = (capsule.capsule_id, request_id)
        payload = self._payload(capsule, request_id, prior)
        with self._lock:
            state = self._tries.get(key)
            if key in self._resuming or len(self._resuming) >= MAX_RESUMES:
                return
            if state is not None and (state["tries"] >= MAX_RESUME_TRIES or self._monotonic() < state["next_at"]):
                return
            worker = threading.Thread(target=self._run_resume, args=(key, payload, window), name="ar-approval-resume",
                                      daemon=True)
            self._resuming[key] = worker
        try:
            worker.start()
        except Exception:
            with self._lock:
                if self._resuming.get(key) is worker:
                    self._resuming.pop(key, None)
            raise

    def _run_resume(self, key, payload, window):
        from .application_services import ApplicationPrincipal, ApplicationServiceContext
        fabric = self.fabric
        outcome, error_code = "failed", None
        # Wave 14: the key stays claimed until its tries and its row are recorded, so a sweep in between can neither
        # start a second resume nor read a try count that hasn't counted this one yet.
        try:
            try:
                registry = fabric._application_services
                definition = registry.definition("orchestrators.chat")
                if definition is None:
                    raise RuntimeError("orchestrators.chat is not registered")
                left_ns = max(1, window["deadline_at_ms"] * 1_000_000 - time.time_ns())
                # Fix round 1 (2): as the person, so the handler's own checks for the person decide (capsule
                # permission publish_content; for a notification, its workflow read too). A refusal is no resume.
                result = registry.invoke("orchestrators.chat", ApplicationServiceContext(
                    request_id="approval-resume/" + uuid.uuid4().hex,
                    principal=ApplicationPrincipal.internal(RESUME_PRINCIPAL, definition.required_scopes),
                    deadline_monotonic_ns=time.monotonic_ns() + left_ns), payload)
                outcome = "resumed" if result.ok else ("refused" if result.status == 403 else "failed")
                error_code = None if result.ok else result.error_code
            except Exception as error:
                error_code = type(error).__name__
            with self._lock:
                state = self._tries.setdefault(key, {"tries": 0, "next_at": 0.0, "last": None})
                state["tries"] += 1
                if outcome == "refused":
                    # Not the person's to go on with: left to its budget's settlement.
                    state["tries"] = MAX_RESUME_TRIES
                elif outcome == "failed" and state["tries"] >= MAX_RESUME_TRIES:
                    outcome = "given_up"  # Bounded: left to its budget's settlement.
                state["next_at"] = self._monotonic() + RESUME_RETRY_SECONDS * 2 ** (state["tries"] - 1)
                changed, state["last"] = state["last"] != outcome, outcome
                if outcome == "resumed":
                    self._tries.pop(key, None)  # It went on; a later pause starts afresh.
            if changed:
                _row(fabric, "orchestrator.chat.approval_resumed",
                     "The turn whose card nobody answered: what its resume did.",
                     {"capsule_id": key[0], "request_id": key[1], "action": payload["action"], "error_code": error_code},
                     outcome, "INFO" if outcome == "resumed" else "WARNING")
        finally:
            with self._lock:
                self._resuming.pop(key, None)
