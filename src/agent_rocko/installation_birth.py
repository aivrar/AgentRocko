"""Durable installation facts shared by startup and master chat."""

from datetime import datetime, timezone
import sqlite3
import time

from .harness_event_store import HarnessEventSpec, session_stream_id


BIRTH_RECORD = "installation.birth"
FIRST_CONVERSATION = "installation.first_conversation"
FIRST_GUIDANCE = (
    "\n\nThis is your first conversation here. You just woke up. "
    "For what's next, check setup: lead with a missing second model, unfinished chosen install or expired sign-in. "
    "If ready, suggest a use."
)


def _command(session, kind, events):
    return dict(command_id=kind, command={"record": kind}, stream_id=session_stream_id(session),
                stream_kind="session", session=session, operation_id=None, correlation_id=kind, events=events)


def read_record(store, session, kind):
    rows = store.read_correlation(session_stream_id(session), kind, limit=1)
    return rows[0].payload if rows else None


def record_birth(store, session, archive=None):
    indexed = None
    if archive is not None:
        try:
            indexed = archive.earliest_event_time_ns()
        except (OSError, sqlite3.Error, RuntimeError):
            pass  # The event store is sufficient when the optional index is unavailable.

    def events(connection):
        has_events, oldest = connection.execute(
            "SELECT EXISTS(SELECT 1 FROM harness_events), "
            "(SELECT MIN(occurred_at_ns) FROM harness_events "
            "WHERE typeof(occurred_at_ns)='integer' AND occurred_at_ns>0)"
        ).fetchone()
        now_ns = time.time_ns()
        known = [stamp for stamp in (oldest, indexed) if stamp is not None and stamp > 0]
        if has_events and not known:
            raise ValueError("installation history has no valid timestamps")
        instant_ns = min(known) if known else now_ns
        seconds, nanos = divmod(instant_ns, 1_000_000_000)
        utc = datetime.fromtimestamp(seconds, timezone.utc)
        offset = int(utc.astimezone().utcoffset().total_seconds())
        return (HarnessEventSpec(BIRTH_RECORD, {
            "basis": "earliest_known_record" if known else "first_start",
            "instant_ns": str(instant_ns),
            "utc": f"{utc:%Y-%m-%dT%H:%M:%S}.{nanos:09d}Z",
            "linux_offset_seconds": offset,
        }, occurred_at_ns=now_ns),)

    (event,) = store.append_command(**_command(session, BIRTH_RECORD, events))
    return event.payload


def first_conversation_command(session, identity):
    return _command(session, FIRST_CONVERSATION, (
        HarnessEventSpec(FIRST_CONVERSATION, {"conversation_id": identity}),
    ))


def birth_context(birth):
    if birth is None:
        return ""
    label = "birth" if birth["basis"] == "first_start" else "earliest known record"
    offset = birth.get("linux_offset_seconds", birth.get("local_offset_seconds"))
    return (f"\n\nInstallation {label}: {birth['utc']} "
            f"(Linux UTC offset {offset:+d}s; may differ from the person's clock).")


def age_status(birth, *, now_ns=None):
    if birth is None:
        return ""
    elapsed_ns = (time.time_ns() if now_ns is None else now_ns) - int(birth["instant_ns"])
    days = max(0, elapsed_ns // 86_400_000_000_000)
    return f"Host status: Installation age is {days} whole days."


# Maximum signed-64-bit nanosecond dates and a Linux UTC offset below 24 hours.
# Routed JSON adds two bytes for the escaped leading newlines and one tail message.
_MAX_BIRTH = {"basis": "earliest_known_record", "utc": "2262-04-11T23:47:16.854775807Z",
              "linux_offset_seconds": -86399, "instant_ns": "1"}
MAX_BIRTH_CONTEXT_BYTES = len((birth_context(_MAX_BIRTH) + FIRST_GUIDANCE).encode()) + 4
MAX_AGE_STATUS_BYTES = len(age_status(_MAX_BIRTH, now_ns=2**63 - 1).encode()) + len('{"content":"","role":"user"},')
