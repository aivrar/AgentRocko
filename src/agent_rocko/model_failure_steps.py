"""What a failed model call does next: one table for workflows and chats.

`retry` means the same route again, `fallback` the next route, None stop. Only the codes in STOP end a step, so a
failure nobody has named moves on rather than ending the workflow. A chat's list is narrower than a workflow's:
it replays inside one turn on one small allowance, and a call that spent its whole saved limit isn't repeated, because
that doubles a very long wait.
"""

RETRY = frozenset({"timeout", "transport_error", "name_resolution_failed", "cli_start_busy", "cli_start_failed",
                   "provider_server_error",
                   # Source319a: AR restarted under an own-tools job. The route did nothing wrong, so the step runs
                   # again on it first; the ordinary budget (one retry, then each other route once) still applies.
                   "cli_job_interrupted",
                   # revfix1: a reviewer approved before reading every changed file in full. The same route is
                   # asked once more, told which files; a free route gets its backup instead (the user's rule).
                   "review_evidence_incomplete"})
# Another route wouldn't be safe or wouldn't help: a person or the host stopped it, or the failure is about the run.
STOP = frozenset({"output_limit_changed", "cancelled", "cli_cleanup_failed", "privacy_violation", "provider_quota_settlement_failed",
                  "resource_lease_mismatch", "resource_not_admitted", "resource_release_failed",
                  "stale_resource_lease", "unauthorized_tool_call", "workflow_timeout",
                  # An own-tools job whose project changed under it can't be carried on by any route: say why.
                  # (Source318a: cli_sandbox_unavailable is not here. A refusal can be one route's own problem, its
                  # program folder, login file or hosts list, so it moves on; the step stops when every route refused.)
                  "cli_job_project_changed",
                  # Source327a (item 9): AR's own machine failed the job's copy, run or capture (a full disk, a
                  # read-only or failing filesystem, no file handles or memory left), proven by the system's own
                  # error number (cli_job_fabric._host_fault). Every route runs on this machine, so going through
                  # them all only fails each in turn: the step stops and says why. The three codes a job fault has
                  # without that proof (cli_job_copy_failed, cli_job_capture_failed, cli_job_failed) move on as
                  # before: they can be one route's own problem.
                  "cli_job_host_failed",
                  # Source339a (b): the task's permission is gone (revoked, expired, or not confirmable). Every route
                  # is refused the same way before its job starts, so the step stops and says why.
                  "cli_job_grant_gone",
                  # merge1: a finished job's work clashed with other work in the project copy. What merged is in;
                  # the clash goes to the step's repair round with its files named, never to another route.
                  "capture_clash",
                  # imgfix2 (C3): a fix round's worker changed nothing twice; the step ends blocked, no other route.
                  "worker_no_change",
                  # way2-2 fix 3: the host refused a self-build author job's finished work (its seal, not the route's
                  # fault): every route would be refused the same way, each after a whole CLI job, so the step stops.
                  "self_build_job_refused",
                  # sbfix1 (3): the request's candidate limit is used up; every route would be refused the same way.
                  # (author_no_change is not here: an author that changed nothing moves to the next login.)
                  "candidate_limit_reached"})
_RETRY_STATUS = frozenset({408, 429, 500, 502, 503, 504, 529})
_CHAT_RETRY = frozenset({"provider_server_error", "transport_error", "name_resolution_failed", "cli_exit_error",
                         "provider_unavailable", "provider_cancelled"})
_CHAT_RETRY_STATUS = frozenset({408, 500, 502, 503, 504, 529})
# A stop for thinking too long isn't here: repeating it costs the whole limit again, and a chat has no next route yet.
_CHAT_RETRY_WATCH = frozenset({"no_start", "gone_quiet"})
# Source337a R2: the failures a route itself produced (its transport, its provider's answer, a cut, empty or broken
# reply; the call watch's no_start, gone_quiet and thinking_too_long stop as "timeout"). Only these count against a
# route when a step weighs leaving it; AR's own refusals and stops do not.
ROUTE_FAULTS = frozenset({"upstream_status", "timeout", "transport_error", "name_resolution_failed",
                          "provider_server_error", "provider_unavailable", "truncated_response", "empty_response",
                          "invalid_response", "invalid_json_output"})  # S2: a reply not the JSON it had to be.
# The user's rule: free endpoints get a backup and no retries. One set everywhere.
FREE_POLICIES = frozenset({"free_tier", "trial"})


def next_step(code, status_code=None):
    if code in STOP:
        return None
    if code in RETRY or (code == "upstream_status" and status_code in _RETRY_STATUS):
        return "retry"
    if code == "context_budget_exhausted" and status_code in (400, 413):
        # B2 (Source154): a hosted route named a smaller window; the same route again gets a request that fits it.
        return "retry"
    return "fallback"


def try_next_route_first(code, usage_policy):
    """A timed-out call would likely time out again, and a free route gets a backup rather than a retry."""
    # Source337a R4: a step that left its route as unreliable tries every other route first.
    return code in ("timeout", "route_unreliable") or usage_policy in FREE_POLICIES


def chat_may_retry(error):
    return (error.code in _CHAT_RETRY or getattr(error, "watch_reason", None) in _CHAT_RETRY_WATCH
            or (error.code == "upstream_status" and error.status_code in _CHAT_RETRY_STATUS))
