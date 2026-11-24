"""Source281: harness errors whose cause may be shown to the model and the person.

The supervisor keeps only an exception's class name, because messages can carry keys, host paths or page text
(test_recursive_failure_diagnostics). A limit AR itself enforces is different: its cause is AR's own words and numbers,
and without them nobody can act on it (PR6: the review failed as a bare `executor_error:ValueError`).

So a reportable error is built from a registered template and bounded whole numbers only. No string argument is
accepted, so no outside text can reach the message. Each template keeps the old message as its opening words, so an
existing branch or test that matches that text still matches.

Where it lands: a workload's failure_reason stays a code (`executor_error:<code>`), so every parser and the run
panel's code lookup stay exact; the message, with its numbers, goes to the supervisor's operation log. A workflow
blocked by one says `<code>:<workload>`, and model failure recovery never retries one on another route.

It is a ValueError on purpose: a deterministic limit must not enter the model failure-step table, where an unknown
code means "try another route" (model_failure_steps.next_step).
"""
from __future__ import annotations

MAX_REPORTABLE_MESSAGE_BYTES = 400
MAX_REPORTABLE_NUMBER = 2 ** 53

# One template per site, each saying what that site measured.
REPORTABLE = {
    # workflow_public_source_evidence: one research workload's recorded web results.
    "public_evidence_over_bound": (
        "Public source evidence exceeds byte bound; no sources were silently omitted. The researcher's recorded "
        "results ({bytes} bytes from {sources} web results) are over the reviewer's limit ({limit} bytes). Ask for "
        "fewer page reads, or have the reviewer check copied excerpts."),
    # workflow_public_repair_evidence: the same, accumulated across a repair lineage's rounds.
    "public_evidence_rounds_over_bound": (
        "Public source evidence exceeds byte bound; no sources were silently omitted. The recorded results of this "
        "task's rounds ({bytes} bytes from {sources} web results) are over the reviewer's limit ({limit} bytes). Start "
        "a new task that reuses the saved research instead of reading again."),
    # orchestration_workflow_plan, one dependency's output artifact.
    "evidence_artifact_over_bound": (
        "evidence prompt exceeds byte bound: one dependency's saved output is {bytes} bytes, over the {limit} byte "
        "limit for a reviewer's evidence."),
    # orchestration_workflow_plan, the whole assembled evidence prompt.
    "evidence_prompt_over_bound": (
        "evidence prompt exceeds byte bound: the assembled evidence is {bytes} bytes, over the {limit} byte limit."),
    # workflow_observation_evidence: a workload's recorded host observations.
    "observation_evidence_over_bound": (
        "Workflow observation evidence exceeds byte bound: {bytes} bytes, over the {limit} byte limit."),
}
REPORTABLE_REASONS = frozenset("executor_error:" + code for code in REPORTABLE)
# Source282: what to do about each limit, with no numbers, for the agent that owns the work and for the panels
# (ui/saved-chat-activity.js HARNESS_LIMIT_EXPLANATIONS holds the same sentences; a test keeps them equal).
ADVICE = {
    'public_evidence_over_bound': (
        'The researcher recorded more web results than its reviewer can check at once. No source was dropped silently. Ask for fewer page reads, or have the reviewer check copied excerpts.'),
    'public_evidence_rounds_over_bound': (
        "This task's rounds together recorded more web results than a reviewer can check at once. Start a new task that reuses the saved research instead of reading again."),
    'evidence_artifact_over_bound': (
        "One earlier task's saved output is too large for a reviewer's evidence. Ask for a shorter output, or split the work."),
    'evidence_prompt_over_bound': (
        'The evidence for this review is too large to send at once. Review fewer outputs together, or split the work.'),
    'observation_evidence_over_bound': (
        "This task's recorded host observations are too large for its review. Split the work into smaller tasks."),
}
assert set(ADVICE) == set(REPORTABLE)


class HarnessReportableError(ValueError):
    """A limit AR enforces, with a cause that is safe to show: a registered code and bounded whole numbers."""

    def __init__(self, code: str, **numbers: int) -> None:
        if type(code) is not str or code not in REPORTABLE:
            raise TypeError(f"unregistered reportable code: {code!r}")
        # Exact int: an int subclass could change how it formats.
        if any(type(value) is not int or not 0 <= value <= MAX_REPORTABLE_NUMBER for value in numbers.values()):
            raise TypeError("reportable error arguments must be bounded whole numbers")
        message = REPORTABLE[code].format(**numbers)
        if len(message.encode("utf-8")) > MAX_REPORTABLE_MESSAGE_BYTES:
            raise TypeError("reportable error message is over its bound")
        super().__init__(message)
        # Not `.code`: some callers read `.code` from any exception as a provider failure code.
        self.reportable_code = code
        self.message = message


def reportable(error: BaseException) -> HarnessReportableError | None:
    """The error itself when it is exactly a registered reportable error, else None."""
    if type(error) is HarnessReportableError and error.reportable_code in REPORTABLE:
        return error
    return None


def limit_advice(reason) -> str | None:
    """The advice for a workflow reason such as `<code>:<workload>` or `<code>`, else None."""
    if type(reason) is not str:
        return None
    return ADVICE.get(reason.partition(":")[0])


def reportable_reason_code(failure_reason) -> str | None:
    """The registered code inside a workload failure_reason such as `executor_error:<code>`, else None."""
    if failure_reason in REPORTABLE_REASONS:
        return failure_reason.partition(":")[2]
    return None
