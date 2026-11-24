"""STEP1-G (G-1): one counted failure per failed thing on the operation path, by one mark.

A failure's counted row, once WRITTEN, leaves a mark on the error object that carries the failure onward: the code and
kind of the failure the row holds, read by the log readers' own rule (log_failure.failure_of). A writer further out
that is about to log the same failure reads the mark: when its own row's code is the mark's code, its row carries
log_failure.passed_on_fields(code, kind) and is not counted again; with no mark, or another code, it counts and marks.

In doubt it counts:
- a mark is set only after the row's write returned, and only for a row that counts with a code of AR's own (never
  "unstated"), and only when the error carries that code itself or carries no code;
- the mark is read on the error itself or, through a wrap (`raise New(...) from old`), on its __cause__ chain for at
  most CAUSE_STEPS steps; always with the code check, so a different failure with its own code still counts, and a
  new error that merely has the same code (no __cause__ link) has no mark at all.
A translation (a layer that re-labels the same failure with a code of its own, `raise New(...) from old`) vouches for
it with carried(new, old): the new error holds old's mark as a carried one, which its rows pass on whatever code they
write. A carried mark speaks only for the object it was carried to: a further wrap must carry it again.
The mark holds only AR's own code token and kind: no message, path or name. Nothing here raises, and nothing here
changes what a caller does: the helpers only read and set two attributes.
"""
from __future__ import annotations

from collections.abc import Mapping

MARK = "_ar_counted_failure"
CARRIED = "_ar_counted_failure_carried"  # Review H15: the same (code, kind) as MARK, set only by carried().
CAUSE_STEPS = 3


def _valid(mark) -> tuple[str, str] | None:
    from .log_failure import FAILURE_KINDS, _code_value
    if (type(mark) is tuple and len(mark) == 2 and isinstance(mark[0], str) and mark[0] != "unstated"
            and _code_value(mark[0]) == mark[0] and mark[1] in FAILURE_KINDS):
        return mark
    return None


def _own(error) -> tuple[tuple[str, str] | None, bool]:
    """The mark on this very object (never through __cause__), and whether a translation carried it there."""
    own = vars(error) if isinstance(error, BaseException) and hasattr(error, "__dict__") else {}
    mark = _valid(own.get(MARK))
    return mark, mark is not None and own.get(CARRIED) == mark


def mark_of(error) -> tuple[str, str] | None:
    """The (code, kind) mark on `error`, else on its __cause__ chain (at most CAUSE_STEPS steps); else None. A carried
    mark counts only on the error itself: met further down the chain it ends the look (it must be carried again)."""
    try:
        seen = error
        for step in range(CAUSE_STEPS + 1):
            if not isinstance(seen, BaseException):
                return None
            mark, carried = _own(seen)
            if carried and step > 0:
                return None
            if mark is not None:
                return mark
            seen = seen.__cause__
    except Exception:
        pass
    return None


def carried(new, old) -> None:
    """Review H15: a translation re-labels the same failure (`raise new from old`): when old carries a mark, new holds
    the same (code, kind) as a carried mark, so new's rows pass it on under any code. Nothing when old has none.
    Never raises."""
    try:
        mark = mark_of(old)
        if mark is None or not isinstance(new, BaseException):
            return
        setattr(new, MARK, mark)
        setattr(new, CARRIED, mark)
    except Exception:
        pass


def passing_on(error, *, event_type: str, outcome: str | None, details: Mapping) -> Mapping:
    """The details a writer is about to log for `error`: with passed_on_fields(code, kind) added when the row would
    count and the error's mark is that same failure; passed_on_code stays the mark's. The same failure is:
    - the mark's code is the code this row would count with;
    - or the error itself carries the mark's code (review H3: a writer that rewrites a code it does not list, as the
      runner's capture does to provider_failed, logs the same failure);
    - or the error carries no code of its own and the mark is on this very object (review H12);
    - or the mark on this very object was carried by a translation (review H15), whatever code the row writes.
    Else the details as given (the row counts)."""
    try:
        from .log_failure import failure_of, passed_on_fields
        mark = mark_of(error)
        if mark is None:
            return details
        block = failure_of({"event_type": event_type, "outcome": outcome, "details": details})
        if block is None:
            return details
        own_mark, was_carried = _own(error)
        code = getattr(error, "code", None)
        if (was_carried or mark[0] == block.get("code") or (isinstance(code, str) and code == mark[0])
                or (not isinstance(code, str) and own_mark == mark)):
            return {**details, **passed_on_fields(mark[0], mark[1])}
    except Exception:
        pass
    return details


def written(error, *, event_type: str, outcome: str | None, details: Mapping) -> None:
    """After a row was written: marks `error` with the row's counted failure (code, kind). Nothing for a row that does
    not count (or passes one on), for a code that is not AR's own, for an error that carries another code, or for an
    error that holds a carried mark (review H15: the translation's mark stays)."""
    try:
        from .log_failure import failure_of
        if error is None or not isinstance(details, Mapping):
            return
        if _own(error)[1]:
            return
        block = failure_of({"event_type": event_type, "outcome": outcome, "details": details})
        mark = None if block is None else _valid((block.get("code"), block.get("kind")))
        own = getattr(error, "code", None)
        if mark is None or (isinstance(own, str) and own != mark[0]):
            return
        setattr(error, MARK, mark)
    except Exception:
        pass
