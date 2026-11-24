"""Preserve a host-owned deadline cause through composed cancellation signals."""
import threading

from .model_provider import CancellationSignal, ModelExecutionCancelled, ModelProviderError


class HostShutdownSignal(threading.Event):
    """Host stop is cancellation, but is not an explicit user Stop."""
    reason = 'host_stopping'


def cancellation_deadline_unix_ns(signal: CancellationSignal | None) -> int | None:
    """Read only explicitly declared Unix deadlines; never infer clock domains."""
    value = getattr(signal, 'deadline_unix_ns', None)
    if value is not None and (type(value) is not int or value < 0):
        raise ValueError('cancellation deadline_unix_ns must be a nonnegative integer')
    return value


class CombinedCancellationSignal:
    def __init__(self, *signals: CancellationSignal | None) -> None:
        self._signals = tuple(signal for signal in signals if signal is not None)

    def is_set(self) -> bool:
        return any(signal.is_set() for signal in self._signals)

    def attach_watch(self, watch) -> None:
        """Source307b: every signal here that judges progress sees the call."""
        from .model_call_watch import attach_watch
        for signal in self._signals:
            attach_watch(signal, watch)

    def refresh_now(self) -> None:
        """Source307b: re-read each signal's deadline now (a workflow's end moves while it is paused)."""
        for signal in self._signals:
            refresh = getattr(signal, "refresh_now", None)
            if refresh is not None:
                refresh()

    @property
    def deadline_unix_ns(self) -> int | None:
        deadlines = [value for signal in self._signals
                     if (value := cancellation_deadline_unix_ns(signal)) is not None]
        return min(deadlines, default=None)

    @property
    def reason(self) -> str | None:
        deadlines = set()
        for signal in self._signals:
            if signal.is_set():
                # A user/transport stop takes precedence if both are active.
                # Unknown signals retain the legacy explicit-cancel behavior.
                reason = getattr(signal, "reason", None)
                if reason not in {"workflow_deadline", "application_deadline", "host_stopping"}:
                    return "cancelled"
                deadlines.add(reason)
        if 'workflow_deadline' in deadlines:
            return 'workflow_deadline'
        if 'application_deadline' in deadlines:
            return 'application_deadline'
        return 'host_stopping' if 'host_stopping' in deadlines else None


CANCEL_CAUSES = ("workflow_deadline", "application_deadline", "user_cancelled", "host_stopping", "caller_cancelled")


def cancellation_cause(signal) -> str | None:
    """Source317a: why a set signal is set, for a record: one of CANCEL_CAUSES, or "cancelled" for anything else. A
    signal that only says its caller stopped it ("caller_cancelled") is looked through to that caller's own cause
    (a host shutdown reaches a workflow's step that way). None when the signal is not set or can't be read."""
    if signal is None:
        return None
    inner = getattr(signal, "_signals", None)
    if isinstance(inner, tuple):
        return next((cause for cause in map(cancellation_cause, inner) if cause), None)
    try:
        if not signal.is_set():
            return None
    except Exception:
        return None
    reason = getattr(signal, "reason", None)
    if reason == "caller_cancelled":
        outer = cancellation_cause(getattr(signal, "caller", None))
        if outer in CANCEL_CAUSES:
            return outer
    return reason if reason in CANCEL_CAUSES else "cancelled"


def raise_model_cancellation(signal: CancellationSignal) -> None:
    """Classify an already observed stop without parsing exception messages."""
    reason = getattr(signal, "reason", None)
    if reason == "workflow_deadline":
        raise ModelProviderError("workflow_timeout", "Workflow time limit reached")
    if reason == "application_deadline":
        raise ModelProviderError("task_timeout", "Application request time limit reached")
    raise ModelExecutionCancelled(cancellation_reason="host_stopping" if reason == "host_stopping" else "cancelled")


def model_cancellation_cause(error, signal) -> str:
    """A later deadline cannot turn captured host shutdown into a user Stop."""
    current = CombinedCancellationSignal(signal).reason
    captured = getattr(error, "cancellation_reason", None)
    if current == "cancelled":
        return "cancelled"
    if captured == "host_stopping" or captured is None and current == "host_stopping":
        return "host_stopping"
    return "cancelled"


def ended_by_person_or_ar(cause) -> bool:
    """STEP1-D (D6): a work end the person (a Stop, a cancel request, the cancel of its workflow), a caller's cancel or
    AR's own shutdown made: a cause of CANCEL_CAUSES, or the plain "cancelled", and not a stop that names a limit
    (cli_job_watch.STOP_LIMITS: the deadlines stay failures). Used by the CLI job's end row (cli_job_fabric) and the
    operation supervisor's end row (recursive_operation_supervisor): such an end declares no failure.
    The plain "cancelled" is only a person's or a caller's cancel (read 2026-11-20): a job's signal is set only by the
    chat turn's Stop (orchestrator_fabric.py explicit_cancellation, a bare Event), its workflow's _Cancellation
    (orchestration_workflow.py: workflow_deadline, application_deadline, caller_cancelled, user_cancelled), the
    runtime's stop it inherits (orchestration_workflow_runtime.py nested.cancellation(config, self._stop)) and AR's
    HostShutdownSignal. A step's own time limit never reaches a CLI job (test_job_end_table.py
    test_a_step_s_own_deadline_is_never_in_the_signal_an_own_tools_job_runs_under), and the job's own limits end it as
    JobStopped with a STOP_LIMITS word, never through the signal (native_cli_provider.py raises ModelExecutionCancelled
    only when the signal is set). A run found without an end at the next start (cli_job_fabric.AR_RESTARTED) is no
    clean cancel: a crash or a kill leaves the same mark."""
    from .cli_job_watch import STOP_LIMITS
    return isinstance(cause, str) and cause not in STOP_LIMITS and cause in (*CANCEL_CAUSES, "cancelled")
