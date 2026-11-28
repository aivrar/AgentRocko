"""One rule for reading a dependency's saved mediated model turn as reviewer evidence.

A failure raises a typed error. Its class name alone is the public cause
(``executor_error:WorkflowEvidenceUnverifiable``); no message text is published.
"""

FINAL_EVENT = 'mediated_model_turn.completed'
STARTUP_MARKERS = frozenset({'mediated_model_turn.context_policy', 'mediated_model_turn.budget_started'})
NO_MEDIATED_OUTCOME = 'no_ar_mediated_outcome'
OWN_TOOLS_UNATTESTED = 'own_tools_job_unattested'


class WorkflowEvidenceUnverifiable(ValueError):
    """Saved workflow evidence did not verify. Fail closed without exposing why."""


def require(condition, message):
    if not condition:
        raise WorkflowEvidenceUnverifiable(message)


def mediated_turn(rows, message):
    """Return ``(final, coverage)`` for one model request's saved correlation rows.

    ``final`` is the single completed turn, or None when AR mediated no outcome.
    An own-tools CLI job opens the mediated composition (it saves the context
    policy and budget start) and then runs its own tools, so no completed turn is
    ever written. That exact shape is honest but unattested; anything else fails.
    """
    finals = [event for event in rows if event.event_type == FINAL_EVENT]
    if finals:
        require(len(finals) == 1, message)
        return finals[0], None
    if not rows:
        return None, NO_MEDIATED_OUTCOME
    kinds = [event.event_type for event in rows]
    require(set(kinds) <= STARTUP_MARKERS and len(set(kinds)) == len(kinds), message)
    return None, OWN_TOOLS_UNATTESTED
