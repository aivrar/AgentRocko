"""Bounded chat input over canonical history; no second conversation store."""
from collections import OrderedDict, deque
from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import dataclass, field
import threading

from .chat_history_budget import DEFAULT_READ_BYTES


_NEW_CHAT_INPUT = object()  # Source272: only read_new_chat_input makes a NewChatInput.


@dataclass(frozen=True)
class NewChatInput:
    """Source272: what read_new_chat_input proved: the kept rows, the receipt (1 to the verified head), the number of
    message events counted on the type index inside the same revision bracket, and the basis. Only that read makes
    one, so a schema 2 checkpoint cannot be built from a hand-made count."""
    rows: tuple
    receipt: object
    count: int
    basis: str
    token: object = field(default=None, repr=False, compare=False)

    def __post_init__(self):
        if self.token is not _NEW_CHAT_INPUT:
            raise TypeError("a NewChatInput comes only from read_new_chat_input")


def new_chat_floor_mark(events, stream_id, *, before_sequence=None):
    """Source272 (auditor (a)): the New chat mark with the highest through_sequence (the later of equal ones), or
    None. A slow New chat can land its mark after a newer one, so the newest mark is not always the floor. Marks are
    one per New chat, read in pages on the event-type index."""
    from .context_checkpoint import NEW_CHAT_EVENT
    best, cursor = None, 0
    while True:
        page = events.read_stream_events_by_type(stream_id, NEW_CHAT_EVENT, after_sequence=cursor, limit=1000)
        if before_sequence is not None:
            page = tuple(mark for mark in page if mark.sequence < before_sequence)
        for mark in page:
            if best is None or mark.payload["through_sequence"] >= best.payload["through_sequence"]:
                best = mark
        if len(page) < 1000:
            return best
        cursor = page[-1].sequence


def _history_event_bytes(event):
    payload = event.payload
    if event.event_type == "model.execution.routing-bound" and "chat_earlier_tool_results" in (payload.get("context_budget") or {}):
        # Optional projection bookkeeping must not shorten the canonical read window.
        budget = dict(payload["context_budget"])
        extra = budget.pop("tool_history_bytes", 0)
        for key in ("chat_earlier_tool_results", "tool_references", "tool_reference_artifact"):
            budget.pop(key, None)
        payload = {**payload, "context_budget": budget}
        for name, key in (("routing_receipt", "message_bytes"), ("context_receipt", "projected_bytes")):
            receipt = payload[name]
            payload[name] = {**receipt, key: receipt[key] - extra}
    return len(str(payload).encode("utf-8"))


class ChatHistoryWindow(tuple):
    """Internal verified selection, with the full canonical range left on disk."""

    def __new__(cls, events, *, owner, source, revision, truncated=False):
        value = super().__new__(cls, events)
        value.owner = owner
        value.sources = (source,)
        value.revision = revision
        value.read_bytes = None
        value.truncated = truncated
        return value


class VerifiedPolicyEvents(tuple):
    """Verified policy snapshot events carrying the exact (revision, last_sequence, head_hash) receipt."""

    def __new__(cls, events, *, receipt=None):
        value = super().__new__(cls, events)
        value.verified_receipt = receipt
        return value


@dataclass(frozen=True)
class _Prefix:
    last_sequence: int
    head_hash: str
    revision: tuple


_SAVE_EVERY_EVENTS = 256  # Source261: the most a restart re-verifies of a stream whose prefix was saved.


class BackgroundPrefixCheckpointing:
    """Wave 11: one thread's background_prefix_checkpointing() scope. verify() saves the stream's verified prefix
    every `every_events` newly verified events of a cold walk and when it yields, so an interrupted background walk
    resumes from there after a restart. uncounted_periodic_streams holds the streams such a save wrote that no later
    save_verified() call on this thread has reported yet: the caller counts each of them once."""

    def __init__(self, every_events):
        self.every_events = every_events
        self.uncounted_periodic_streams = set()


class HistoryCheckUnfinished(Exception):
    """sw28: a history read stopped at its caller's deadline or stop before it finished; nothing is answered from it.
    What verify() proved stays as the stream's prefix (in memory, as a finished walk keeps it), so the next read of
    that stream, by any caller, continues from there. verified and total count events of the source range. Only the
    hash-chain walk stops early: the typed rows read after it keep nothing (event bodies are never cached), so that
    read always runs to its end, as before sw28."""

    stage = "history"

    def __init__(self, verified, total):
        self.verified, self.total = verified, total
        super().__init__(f"history check unfinished: {verified} of {total} events verified")


class ContextHistoryWindows:
    """Cache bounded proof metadata, never lifetime message bodies.

    SQL changes to existing history invalidate every prefix. Appends verify only
    their new suffix; cold/restarted instances verify the entire source in pages.
    """

    def __init__(self, checkpoints):
        self.checkpoints = checkpoints
        self.events = checkpoints.event_store
        self.prefixes = OrderedDict()
        self.lock = threading.RLock()
        # Source261: how far each stream's whole-stream prefix is saved durably, so a restart starts from it.
        self.saved = OrderedDict()
        self.rejected_records = 0  # Saved prefixes whose event didn't match; each meant a full verify.
        self._background = threading.local()  # Wave 11: this thread's BackgroundPrefixCheckpointing, if any.

    @contextmanager
    def background_prefix_checkpointing(self, *, every_events=1024):
        """Wave 11: let verify() on this thread write its verified prefix during a long cold walk (every
        `every_events` events) and when it yields. Off on every thread unless entered; only background passes enter
        it, so a foreground read still writes nothing. A nested scope replaces the outer one until it ends."""
        if isinstance(every_events, bool) or not isinstance(every_events, int) or every_events < 1:
            raise ValueError("every_events must be a positive integer")
        scope = BackgroundPrefixCheckpointing(every_events)
        outer = getattr(self._background, "scope", None)
        self._background.scope = scope
        try:
            yield scope
        finally:
            self._background.scope = outer

    def _read_batch(self):
        """Wave 11: one read_snapshot() for a run of verify() reads (one SQLite connection, not one per page)."""
        opener = getattr(self.events, "read_snapshot", None)
        return opener() if callable(opener) else nullcontext()

    def _outer_snapshot_held(self):
        """A caller's read_snapshot() is open on this thread: verify() can neither leave it nor write inside it."""
        return getattr(getattr(self.events, "_pinned", None), "connection", None) is not None

    def _revision(self, stream_id):
        """Wave 19: the revision guarding this stream's proofs: for a branch stream its branch file's revision folded
        with the core one (a branch rewrite invalidates it), else the core revision. A store without per-stream
        revisions gives its one history revision."""
        reader = getattr(self.events, "stream_history_revision", None)
        return reader(stream_id) if callable(reader) else self.events.context_history_revision()

    def _checkpoint(self, scope, stream_id):
        if self._save_verified(stream_id):
            scope.uncounted_periodic_streams.add(stream_id)

    def verify(self, source, expected=None, *, should_yield=None):
        # sw28: should_yield (a caller's deadline or stop) is checked after each page, so every call makes progress;
        # when it answers True the walk keeps what it proved and raises HistoryCheckUnfinished. With no history
        # revision nothing can be kept, so such a walk never stops early: it runs to its end, as before.
        expected = expected or {}
        revision = self._revision(source.stream_id)  # Wave 19: captured once, before verification.
        key = (source.stream_id, source.first_sequence)
        with self.lock:
            prior = self.prefixes.get(key) if revision is not None else None
        if prior is not None and prior.revision != revision:
            prior = None
        # Wave 11: the reads share one read_snapshot() per batch. A batch ends before every live history-revision
        # check, so an UPDATE or DELETE committed meanwhile by another connection is never hidden by the snapshot.
        # Inside a caller's snapshot the reads simply borrow it, as before, and nothing is written.
        outer_snapshot = self._outer_snapshot_held()
        scope = getattr(self._background, "scope", None)
        if outer_snapshot or revision is None or source.first_sequence != 1:
            scope = None
        batch = ExitStack()
        try:
            batch.enter_context(self._read_batch())
            return self._verify_in_batches(source, expected, should_yield, revision, key, prior, batch, scope)
        finally:
            batch.close()

    def _verify_in_batches(self, source, expected, should_yield, revision, key, prior, batch, scope):
        from .context_checkpoint import ContextCheckpointIntegrityError
        from .harness_event_store import HarnessEventStoreIntegrityError

        if prior is None and revision is not None and source.first_sequence == 1:
            # Source261: after a restart, start from the prefix verified at this exact history revision. Appends
            # only extend a hash-chained stream, and any SQL edit of history changes the revision.
            # A saved record is a claim: its event must exist in this stream at that sequence with that hash, or the
            # whole prefix is verified again (and counted, so the scan log shows it).
            durable = self.events.verified_prefix(source.stream_id, revision)
            if durable is not None:
                try:
                    anchor = self.events.read_event_by_hash(source.stream_id, durable[1])
                except (ValueError, HarnessEventStoreIntegrityError):
                    anchor = None
                if anchor is not None and anchor.sequence == durable[0]:
                    prior = _Prefix(durable[0], durable[1], revision)
                    with self.lock:
                        self.saved[source.stream_id] = (revision, durable[0])
                else:
                    with self.lock:
                        self.rejected_records += 1
        cursor = source.first_sequence - 1
        last_hash = None
        if prior is not None and prior.last_sequence <= source.last_sequence:
            cursor, last_hash = prior.last_sequence, prior.head_hash
        elif prior is not None:
            # A newer verified prefix also covers an older checkpoint. Check
            # its exact boundary without rereading that historical range.
            boundary = self.events.read_event_by_hash(source.stream_id, source.head_event_hash)
            if boundary is None or boundary.sequence != source.last_sequence:
                raise ContextCheckpointIntegrityError("checkpoint source boundary changed")
            cursor, last_hash = source.last_sequence, boundary.event_hash
        observed = {}
        unsaved = 0  # Events verified since this walk's last background checkpoint.
        try:
            while cursor < source.last_sequence:
                page = self.events.read_stream_page(source.stream_id,
                    after_sequence=cursor, limit=min(256, source.last_sequence - cursor))
                if not page.events:
                    raise ContextCheckpointIntegrityError("checkpoint source range is incomplete")
                if last_hash is not None and page.events[0].previous_event_hash != last_hash:
                    raise ContextCheckpointIntegrityError("checkpoint source prefix changed")
                for event in page.events:
                    if event.event_id in expected:
                        observed[event.event_id] = event
                unsaved += page.next_sequence - cursor
                cursor, last_hash = page.next_sequence, page.events[-1].event_hash
                if (should_yield is not None and revision is not None and cursor < source.last_sequence
                        and should_yield()):
                    batch.close()
                    if self._revision(source.stream_id) == revision:
                        self._keep(key, revision, cursor, last_hash)
                        if scope is not None:
                            self._checkpoint(scope, source.stream_id)
                    raise HistoryCheckUnfinished(cursor - source.first_sequence + 1,
                                                 source.last_sequence - source.first_sequence + 1)
                if scope is not None and unsaved >= scope.every_events and cursor < source.last_sequence:
                    # Wave 11: a background walk saves its progress outside the snapshot (no write runs inside
                    # one), then goes on in a fresh one. A changed revision would refuse the walk at its end anyway.
                    batch.close()
                    if self._revision(source.stream_id) != revision:
                        with self.lock:
                            self.prefixes.clear()
                        raise ContextCheckpointIntegrityError("checkpoint source changed during verification")
                    self._keep(key, revision, cursor, last_hash)
                    self._checkpoint(scope, source.stream_id)
                    unsaved = 0
                    batch.enter_context(self._read_batch())
            if last_hash != source.head_event_hash:
                raise ContextCheckpointIntegrityError("checkpoint source head hash mismatch")
            # A cached prefix never substitutes for exact cited message reads.
            missing = expected.keys() - observed.keys()
            for event in self.events.read_events(source.stream_id, missing):
                if source.first_sequence <= event.sequence <= source.last_sequence:
                    observed[event.event_id] = event
            batch.close()
            after = self._revision(source.stream_id)
            if after != revision:
                with self.lock:
                    self.prefixes.clear()
                raise ContextCheckpointIntegrityError("checkpoint source changed during verification")
            self._keep(key, revision, cursor, last_hash)
        except HarnessEventStoreIntegrityError as exc:
            with self.lock:
                self.prefixes.clear()
            raise ContextCheckpointIntegrityError("checkpoint source stream failed integrity verification") from exc
        return observed

    def _keep(self, key, revision, cursor, last_hash):
        """Keep (cursor, last_hash) as key's verified prefix at this history revision; a longer one kept stays."""
        with self.lock:
            if revision is not None:
                current = self.prefixes.get(key)
                self.prefixes[key] = (current if current is not None
                    and current.revision == revision and current.last_sequence > cursor
                    else _Prefix(cursor, last_hash, revision))
                self.prefixes.move_to_end(key)
                while len(self.prefixes) > 32:
                    self.prefixes.popitem(last=False)

    def save_verified(self, stream_id):
        """Source265: write the whole-stream prefix this process already verified, so a restart starts from it.

        A read never writes (a rejected preflight leaves the disk as it was). Paths that already write to the stream
        (a checkpoint commit) and the idle routing pass after startup call this. Written once it spares a restart 256
        or more events of verify, then after each 256 more. A failed write only means a fuller verify after the next
        restart. True when a record was written."""
        if not self._save_verified(stream_id):
            return False
        scope = getattr(self._background, "scope", None)
        if scope is not None:
            # Wave 11: this call reports the stream itself; a periodic save of it is no longer uncounted.
            scope.uncounted_periodic_streams.discard(stream_id)
        return True

    def _save_verified(self, stream_id):
        with self.lock:
            prefix = self.prefixes.get((stream_id, 1))
            saved = self.saved.get(stream_id)
        saved_sequence = (
            saved[1]
            if saved is not None and prefix is not None and saved[0] == prefix.revision
            else 0
        )
        if (prefix is None or prefix.revision is None
                or prefix.last_sequence - saved_sequence < _SAVE_EVERY_EVENTS
                or self._revision(stream_id) != prefix.revision):
            return False
        # Wave 19: the revision captured when this prefix was verified, never a fresh sample; the store writes only
        # while its current revision still equals it (checked under its write lock).
        if not self.events.save_verified_prefix(stream_id, prefix.last_sequence, prefix.head_hash, prefix.revision):
            return False
        with self.lock:
            self.saved[stream_id] = (prefix.revision, prefix.last_sequence)
            self.saved.move_to_end(stream_id)
            while len(self.saved) > 4096:
                self.saved.popitem(last=False)
        return True

    def validate(self, window, *, historical=False):
        from .context_checkpoint import ContextCheckpointIntegrityError
        if window.owner is not self:
            raise ContextCheckpointIntegrityError("history window belongs to another store")
        source = window.sources[0]
        if self._revision(source.stream_id) != window.revision:
            raise ContextCheckpointIntegrityError("history changed after its context window was read")
        if any(event.stream_id != source.stream_id or not source.first_sequence <= event.sequence <= source.last_sequence
               for event in window):
            raise ContextCheckpointIntegrityError("history window exceeds its verified source range")
        expected = {event.event_id: event.event_hash for event in window}
        found = self.verify(source, expected)
        if tuple(sorted(found.values(), key=lambda event: event.sequence)) != tuple(window):
            raise ContextCheckpointIntegrityError("history window differs from its canonical events")
        if historical:
            return  # Verified immutable prefix of an already bound turn.
        # Background bookkeeping may append without the chat's lease; fresh
        # conversational/authority input still requires rebuilding the snapshot.
        allowed = {'task.workspace.effect_reserved', 'task.workspace.revoked',
                   'task.execution.effect_reserved', 'task.execution.revoked',
                   'task.isolated_build.candidate_reserved'}
        cursor = source.last_sequence
        target = None
        while True:
            page = self.events.read_stream_page(source.stream_id, after_sequence=cursor,
                limit=256 if target is None else min(256, target - cursor))
            if target is None:
                target = page.stream_sequence
            if any(event.event_type not in allowed for event in page.events):
                raise ContextCheckpointIntegrityError("conversation advanced after its context window was read")
            if page.next_sequence >= target:
                break
            cursor = page.next_sequence
        if self._revision(source.stream_id) != window.revision:
            raise ContextCheckpointIntegrityError("history changed during window validation")

    def read_policy_events(self, stream_id, *, should_yield=None):
        """Verify the full prefix in pages; select only its latest policies.

        Status does not need checkpoint restoration, conversational projection
        or pin capacity. Its policy events must still belong to one verified
        source boundary, including when unrelated history changes concurrently.
        """
        return self.read_policy_snapshot(stream_id, should_yield=should_yield)[0]

    def read_policy_snapshot(self, stream_id, *, every=(), head=False, should_yield=None):
        """Source266: read_policy_events, plus every event of the types in `every` and the head event when asked, all
        within the one verified prefix captured first. Returns (events, head event or None).

        A routing status or rebind needs a session's blocker events, rebind receipts and head time, not its whole
        history. Events appended after the captured head are outside it. The typed rows are not verified one by one:
        they lie inside the prefix verify() just proved, and the history revision (changed by SQL trigger on any
        update or delete) must be the same before and after they were read."""
        from .context_checkpoint import ContextSourceReceipt, ContextCheckpointIntegrityError
        revision = self.events.context_history_revision()
        if revision is None:
            # Without reliable invalidation, only one SQLite snapshot can prove the
            # chain and the absence of any later policy within its captured head.
            history = self.events.read_stream(stream_id)
            if not history:
                return VerifiedPolicyEvents(()), None
            policies = {}
            selected = {}
            for event in history:
                if event.event_type in ('context.system', 'routing.policy.bound'):
                    policies[event.event_type] = event
                if event.event_type in every:
                    selected[event.sequence] = event
            selected.update((event.sequence, event) for event in policies.values())
            head_event = history[-1] if head else None
            if head_event is not None:
                selected[head_event.sequence] = head_event
            if not policies and not head:
                selected[history[0].sequence] = history[0]
            return VerifiedPolicyEvents(
                tuple(selected[sequence] for sequence in sorted(selected)), receipt=None,
            ), head_event

        first = self.events.read_stream_page(stream_id, limit=1)
        if self.events.context_history_revision() != revision:
            raise ContextCheckpointIntegrityError('history changed while its policy snapshot was read')
        if not first.events:
            return VerifiedPolicyEvents(()), None
        source = ContextSourceReceipt(stream_id, 1, first.stream_sequence,
            first.stream_sequence, first.stream_head_hash)
        self.verify(source, should_yield=should_yield)  # sw28: may stop early and keep its progress.
        selected = []
        for event_type in ('context.system', 'routing.policy.bound'):
            selected.extend(self.events.read_stream_events_by_type(stream_id, event_type,
                before_sequence=source.last_sequence + 1, newest=True, limit=1))
        head_event = None
        if head:
            head_event = self.events.read_event_by_hash(stream_id, source.head_event_hash)
            if head_event is None or head_event.sequence != source.last_sequence:
                raise ContextCheckpointIntegrityError('Policy source head changed')
            selected.append(head_event)
        # A nonempty but invalid session must not look uninitialized.
        checked = {event.event_id: event for event in (selected or first.events)}
        events = tuple(sorted(checked.values(), key=lambda event: event.sequence))
        found = self.verify(source, {event.event_id: event.event_hash for event in events})
        if tuple(sorted(found.values(), key=lambda event: event.sequence)) != events:
            raise ContextCheckpointIntegrityError('Policy differs from its verified source')
        if every:
            rows, cursor = dict(checked), 0
            while True:
                page = self.events.read_stream_events_of_types(stream_id, every, after_sequence=cursor,
                    before_sequence=source.last_sequence + 1, limit=1000)
                rows.update((event.event_id, event) for event in page)
                if len(page) < 1000:
                    break
                cursor = page[-1].sequence
            events = tuple(sorted(rows.values(), key=lambda event: event.sequence))
        if self.events.context_history_revision() != revision:
            raise ContextCheckpointIntegrityError('history changed while its policy snapshot was read')
        return VerifiedPolicyEvents(
            events, receipt=(revision, source.last_sequence, source.head_event_hash),
        ), head_event

    def read_checkpoint_input(self, stream_id, event_types, *, limit):
        """Source268: the events of these types within one verified prefix, and that prefix's receipt (1 to head);
        ((), None) for an empty stream; None when the store has no history revision. The proof: verify() proves the
        prefix (from the saved record, walking only events past it), the typed rows lie inside it, and the history
        revision (changed by SQL trigger on any update or delete) is the same before and after they were read. Without
        a revision nothing proves the typed rows are all of them, so the caller reads the whole stream instead (cx19).
        More than `limit` rows stops the read with the checkpoint builder's own error."""
        from .context_checkpoint import ContextSourceReceipt, ContextCheckpointIntegrityError
        first = self.events.read_stream_page(stream_id, limit=1)
        if not first.events:
            return (), None
        revision = self.events.context_history_revision()
        if revision is None:
            return None
        source = ContextSourceReceipt(stream_id, 1, first.stream_sequence,
            first.stream_sequence, first.stream_head_hash)
        self.verify(source)
        rows = self._rows_of_types(stream_id, event_types, source, limit)
        if self.events.context_history_revision() != revision:
            raise ContextCheckpointIntegrityError('history changed while the checkpoint input was read')
        return rows, source

    def _rows_of_types(self, stream_id, event_types, source, limit):
        rows, cursor = [], 0
        while True:
            page = self.events.read_stream_events_of_types(stream_id, event_types, after_sequence=cursor,
                before_sequence=source.last_sequence + 1, limit=1000)
            rows.extend(page)
            if len(rows) > limit:
                raise ValueError("events must contain a bounded nonempty set")
            if len(page) < 1000:
                break
            cursor = page[-1].sequence
        return tuple(rows)

    def read_new_chat_input(self, stream_id, *, limit):
        """Source272: what a New chat checkpoint needs, inside one verified prefix (receipt 1 to head): the rows it
        keeps (the required message types, and the newest checkpoint commit, its parent) and the number of message
        events through the head, counted on the (stream_id, event_type, sequence) index one type at a time. If a kept
        row belongs to a message group, the group may hold other types, so every message row is read instead and
        must equal the count. The history revision, taken before the prefix is verified and checked after every read,
        brackets the count and the rows. Returns a NewChatInput (no rows and no receipt for an empty stream), or None
        without a history revision (the caller reads the whole stream, as before). Appends past the captured head are
        harmless: the count and rows stop at it, and rows past the stream head are refused."""
        from .context_checkpoint import (ContextSourceReceipt, ContextCheckpointIntegrityError,
                                         NEW_CHAT_KEPT_EVENT_TYPES, OMISSION_MESSAGE_TYPES)
        first = self.events.read_stream_page(stream_id, limit=1)
        if not first.events:
            return NewChatInput((), None, 0, "required_events", _NEW_CHAT_INPUT)
        revision = self.events.context_history_revision()
        if revision is None:
            return None
        source = ContextSourceReceipt(stream_id, 1, first.stream_sequence,
            first.stream_sequence, first.stream_head_hash)
        self.verify(source)
        count = self.events.count_stream_events_of_types(stream_id, OMISSION_MESSAGE_TYPES,
                                                         through_sequence=source.last_sequence)
        # Source274: of the checkpoint commits, only the newest inside the receipt is read. It is the parent, and no
        # reader uses an older one (the fabric's max(prior_commits), newest_checkpoint_commit, read()). Reading every
        # commit cost two random reads each (the row and its predecessor's hash) and grew with every New chat.
        newest = self.events.read_stream_events_by_type(stream_id, "context.checkpoint.committed", newest=True,
                                                        limit=1, before_sequence=source.last_sequence + 1)
        required = tuple(sorted(set(NEW_CHAT_KEPT_EVENT_TYPES) - {"context.checkpoint.committed"}))
        rows = self._rows_of_types(stream_id, required, source, limit)
        basis = "required_events"
        if any(row.payload.get("context_group_id") is not None for row in rows):
            rows = self._rows_of_types(stream_id, OMISSION_MESSAGE_TYPES, source, limit)
            basis = "message_events"
            if len(rows) != count:
                raise ContextCheckpointIntegrityError("message events differ from their counted index")
        rows = tuple(sorted((*rows, *newest), key=lambda row: row.sequence))
        if len(rows) > limit:
            raise ValueError("events must contain a bounded nonempty set")
        if self.events.context_history_revision() != revision:
            raise ContextCheckpointIntegrityError('history changed while the checkpoint input was read')
        return NewChatInput(rows, source, count, basis, _NEW_CHAT_INPUT)

    def read(self, stream_id, *, max_events=2048, max_bytes=DEFAULT_READ_BYTES, head_hash=None):
        # Source295: every read below sees one SQLite snapshot. A turn appending to this chat meanwhile (a delivery's
        # busy check reads without the chat's lease) once tripped the newest-by-type reads and the advanced check.
        with self.events.read_snapshot():
            return self._read(stream_id, max_events=max_events, max_bytes=max_bytes, head_hash=head_hash)

    def _read(self, stream_id, *, max_events, max_bytes, head_hash):
        from .context_checkpoint import ContextCheckpointArtifact, ContextSourceReceipt
        from .context_semantic_memory import memory_rows

        if head_hash is None:
            first = self.events.read_stream_page(stream_id, limit=1)
            if not first.events:
                return ()
            last, digest = first.stream_sequence, first.stream_head_hash
        else:
            anchor = self.events.read_event_by_hash(stream_id, head_hash)
            if anchor is None:
                from .context_checkpoint import ContextCheckpointIntegrityError
                raise ContextCheckpointIntegrityError("bound chat history head is missing")
            last, digest = anchor.sequence, anchor.event_hash
        source = ContextSourceReceipt(stream_id, 1, last, last, digest)
        self.verify(source)
        revision = self._revision(stream_id)
        selected = {}
        commits = self.events.read_stream_events_by_type(stream_id,
            "context.checkpoint.committed", before_sequence=last + 1, newest=True, limit=1)
        prior_last = 0
        if commits:
            commit = commits[0]
            reference = ContextCheckpointArtifact.from_dict({key: commit.payload[key]
                for key in ("checkpoint_id", "checkpoint_sha256", "artifact")})
            checkpoint = self.checkpoints.load(reference)
            self.checkpoints.restore(reference)
            prior_last = max((item.last_sequence for item in checkpoint.sources
                              if item.stream_id == stream_id), default=0)
            ids = {item.source_event_id for item in checkpoint.messages}
            ids.update(row['event_id'] for row in memory_rows(checkpoint.summary) or ())
            for event in self.events.read_events(stream_id, ids):
                selected[event.event_id] = event
            selected[commit.event_id] = commit
        # The new-chat mark goes with every later checkpoint built from this window.
        for event_type in ("context.system", "routing.policy.bound", "chat.session.started",
                           "chat.assistant.message", "chat.turn.failed", "chat.turn.cancelled"):
            for event in self.events.read_stream_events_by_type(stream_id,
                    event_type, before_sequence=last + 1, newest=True, limit=1):
                selected[event.event_id] = event
        mark = new_chat_floor_mark(self.events, stream_id, before_sequence=last + 1)  # Source272: the highest through, not the newest mark.
        if mark is not None:
            selected[mark.event_id] = mark
        # Pins may arrive in the middle of a long tail after a checkpoint too.
        # The existing event-type index finds them without replaying its bodies.
        for event_type in ('operation.objective.accepted', 'operation.constraint.accepted',
                           'operation.steer.accepted'):
            cursor = prior_last
            while True:
                pins = self.events.read_stream_events_by_type(stream_id,
                    event_type, after_sequence=cursor, limit=256)
                if head_hash is not None:
                    pins = tuple(event for event in pins if event.sequence <= last)
                selected.update((event.event_id, event) for event in pins)
                if len(selected) > 4096:
                    from .harness_context import ContextCapacityError
                    raise ContextCapacityError('Exact conversation constraints exceed the working window')
                if len(pins) < 256:
                    break
                cursor = pins[-1].sequence
        for event in self.events.read_stream_events_by_type(stream_id,
                "chat.user.message", before_sequence=last + 1, newest=True, limit=1):
            selected[event.event_id] = event
            for started in self.events.read_stream_events_by_type(stream_id,
                    "model.execution.started", before_sequence=last + 1, newest=True, limit=1):
                if started.correlation_id == event.correlation_id:
                    selected[started.event_id] = started
        start = max(prior_last, source.last_sequence - max_events)
        tail = deque()
        tail_bytes = 0
        byte_truncated = False
        cursor = start
        while cursor < source.last_sequence:
            page = self.events.read_stream_page(stream_id, after_sequence=cursor,
                limit=min(256, source.last_sequence - cursor))
            for event in page.events:
                size = _history_event_bytes(event)
                tail.append((event, size))
                tail_bytes += size
                while tail and tail_bytes > max_bytes:
                    _, removed_size = tail.popleft()
                    tail_bytes -= removed_size
                    byte_truncated = True
            cursor = page.next_sequence
        tail = [event for event, _ in tail]
        used = 0
        dropped = start > prior_last or byte_truncated
        for event in reversed(tail):
            size = _history_event_bytes(event)
            if used + size > max_bytes and selected:
                dropped = True
                continue
            selected[event.event_id] = event
            used += size
        groups = {}
        for event in (*selected.values(), *tail):
            group = event.payload.get('context_group_id')
            if group is not None:
                groups.setdefault(group, set()).add(event.event_id)
        if dropped:
            # A group may begin before the bounded tail. Omit uncertain groups
            # whole; do not display a result without its archived call.
            for ids in groups.values():
                if not any(event_id in selected and selected[event_id].sequence > prior_last for event_id in ids):
                    continue
                if any(selected[event_id].event_type in {
                        'context.system', 'operation.objective.accepted',
                        'operation.constraint.accepted', 'operation.steer.accepted'}
                        or 'conversation_state' in selected[event_id].payload
                        for event_id in ids & selected.keys()):
                    from .harness_context import ContextCapacityError
                    raise ContextCapacityError('A required context group crosses the working window; use an explicit checkpoint')
                for event_id in ids:
                    selected.pop(event_id, None)
        for ids in groups.values():
            if ids & selected.keys() and not ids <= selected.keys():
                if any('conversation_state' in selected[event_id].payload for event_id in ids & selected.keys()):
                    from .harness_context import ContextCapacityError
                    raise ContextCapacityError('A conversation authority group cannot fit the working window')
                dropped = True
                for event_id in ids:
                    selected.pop(event_id, None)
        # Always carry the most recent conversation authority even when a large
        # tool payload consumed the tail budget. It cannot grant new authority.
        state = next((event for event in reversed(tail)
                      if 'conversation_state' in event.payload), None)
        if state is not None:
            if state.payload.get('context_group_id') is not None and state.event_id not in selected:
                from .harness_context import ContextCapacityError
                raise ContextCapacityError('A conversation authority group cannot fit the working window')
            selected[state.event_id] = state
        value = ChatHistoryWindow(sorted(selected.values(), key=lambda e: e.sequence),
            owner=self, source=source, revision=revision, truncated=dropped)
        value.read_bytes = max_bytes
        self.validate(value, historical=head_hash is not None)
        return value if head_hash is None else tuple(value)
