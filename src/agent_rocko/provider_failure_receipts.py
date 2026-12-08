"""Closed, bounded failure facts for recovery; never instructions to retry.

Diagnostic text stays in the separately redacted activity record. Reconstruction
uses only these typed facts, never exception names or parsed provider messages.
"""
from collections.abc import Mapping

from .model_provider import (
    MAX_MODEL_REQUEST_BYTES, ModelExecutionCancelled, ModelProviderCleanupError, ModelProviderError, ModelRouteBusy,
)


PROVIDER_FAILURE_CODES = frozenset({
    "cancelled", "capacity_exhausted", "cli_cleanup_failed", "cli_exit_error",
    "cli_identity_failed", "cli_io_failed", "cli_not_found",
    # Source318a: an own-tools job's own stops (cli_job_fabric, cli_job_watch). They were renamed "provider_failed".
    "cli_job_capture_failed", "cli_job_copy_failed", "cli_job_failed", "cli_job_project_changed",
    "cli_job_host_failed",  # Source327a (item 9): a job fault proven to be AR's own machine's.
    "cli_job_grant_gone",  # Source339a (b): the task's permission was gone when the job started or was to be taken.
    "capture_clash",  # merge1: a finished job's work clashed with other work in the same files (cli_job_fabric).
    "worker_no_change",  # imgfix2 (C3): a fix round's worker changed nothing twice (cli_job_fabric.NO_CHANGE).
    "self_build_job_refused",  # way2-2 fix 3: the host refused a self-build author job's work (cli_job_fabric).
    "author_no_change",  # sbfix1 (1): a self-build author job changed no file (cli_job_fabric.AUTHOR_NO_CHANGE).
    "candidate_limit_reached",  # sbfix1 (3): the request's self-build candidate limit is used up.
    "cli_sandbox_unavailable", "job_looping", "job_waiting_input",
    # Source319a: an own-tools job that AR's restart ended (cli_job_fabric.INTERRUPTED).
    "cli_job_interrupted",
    "cli_path_translation_failed", "cli_permission_denied", "cli_start_busy",
    "cli_start_failed", "cli_tool_boundary_unavailable", "context_budget_exhausted",
    # 60588d5: an own-tools job the CLI broke its tool boundary in, or whose CLI refused or outran AR's tool server
    # (cli_job_runner, cli_job_watch). They were renamed "provider_failed".
    "cli_tool_boundary", "cli_tool_bridge_unavailable",
    "empty_response", "invalid_json_output", "invalid_request", "invalid_response", "review_contract_invalid",
    "review_evidence_incomplete",  # revfix1: an approval refused for files the reviewer had not read in full.
    "invalid_tool_protocol", "model_configuration_changed", "model_unloaded",
    "name_resolution_failed", "output_budget_exhausted", "privacy_violation",
    "provider_cancelled", "provider_failed", "provider_quota_settlement_failed",
    "provider_server_error", "provider_rate_limited", "provider_account_unavailable",
    "provider_unavailable",
    "request_too_large", "resource_lease_mismatch", "resource_not_admitted",
    "route_unreliable",  # Source337a: a step left a route it lost more time on than it worked (mediated_model_tools).
    "resource_release_failed", "response_too_large", "stale_resource_lease",
    "task_timeout", "timeout", "transport_error", "truncated_response",
    "unauthorized_tool_call", "unsupported_tool_calls", "upstream_status", "workflow_timeout",
})
_CLEANUP_CODES = frozenset({"cli_cleanup_failed", "resource_release_failed"})
_MAX_DEPTH = 4
_FIELDS = frozenset({"version", "category", "code", "status_code",
                     "process_returncode", "primary_failure"})
# Source329a (fix 1): reviewer_not_independent, a reviewer's route refused at its step's start (orchestrator_fabric).
# markfix1: route_cannot_make_pictures, a picture step's route without the worker_images mark, refused at its start.
RECOVERABLE_ROUTE_CODES = frozenset({'capacity_exhausted', 'generation_changed', 'route_missing', 'route_unhealthy',
                                     'reviewer_not_independent', 'route_cannot_make_pictures'})


class RecordedModelExecutionCancelled(ModelExecutionCancelled):
    """An already recorded cancellation, independent of the current clock."""


def _integer_or_none(value, minimum, maximum):
    return value is None or (type(value) is int and minimum <= value <= maximum)


def request_context_need(error):
    return _context_need(getattr(error, "request_context_need", None))


def _context_need(value):
    if (isinstance(value, (tuple, list)) and len(value) == 2
            and type(value[0]) is int and 0 < value[0] <= 4 * MAX_MODEL_REQUEST_BYTES
            and type(value[1]) is int and 512 <= value[1] <= 2_097_152):
        return tuple(value)
    return None


def capture_provider_failure(error, *, _depth=0):
    """Take a small value snapshot, even when exception attributes were changed."""
    if isinstance(error, ModelRouteBusy) and _depth < _MAX_DEPTH:
        return {'version':2, 'category':'route', 'code':'capacity_exhausted', 'status_code':None,
                'process_returncode':None, 'primary_failure':None}
    if not isinstance(error, ModelProviderError) or _depth >= _MAX_DEPTH:
        if _depth < _MAX_DEPTH:
            from .orchestrator_fabric import ModelRouteExecutionUnavailable
            if isinstance(error, ModelRouteExecutionUnavailable) and error.code in RECOVERABLE_ROUTE_CODES:
                return {'version':2, 'category':'route', 'code':error.code, 'status_code':None,
                        'process_returncode':None, 'primary_failure':None}
        return None
    code = error.code
    if type(code) is not str or code not in PROVIDER_FAILURE_CODES:
        code = "provider_failed"
    category = "provider"
    primary = None
    if isinstance(error, ModelProviderCleanupError) and code in _CLEANUP_CODES:
        category = "cleanup"
        primary = capture_provider_failure(error.primary_error, _depth=_depth + 1)
    elif isinstance(error, ModelExecutionCancelled) and code == "cancelled":
        category = "cancelled"
    status = error.status_code
    exit_code = error.process_returncode
    if not _integer_or_none(status, 100, 599) or category != "provider":
        status = None
    if not _integer_or_none(exit_code, -(2**31), 2**32 - 1) or category != "provider":
        exit_code = None
    need = request_context_need(error) if category == "provider" else None
    return {"version": 1, "category": category, "code": code,
            "status_code": status, "process_returncode": exit_code,
            "primary_failure": primary, **({"request_context_need": list(need)} if need else {})}


def restore_provider_failure(value, *, _depth=0):
    """Reject malformed recovery facts instead of guessing their meaning."""
    if value is None:
        return None
    if (_depth >= _MAX_DEPTH or not isinstance(value, Mapping)
            or set(value) not in (_FIELDS, _FIELDS | {"request_context_need"}) or type(value["version"]) is not int
            or value["version"] not in {1, 2}):
        raise ValueError("invalid provider failure receipt")
    code, category = value["code"], value["category"]
    need = _context_need(value.get("request_context_need"))
    if "request_context_need" in value and (need is None or value["version"] != 1 or category != "provider"):
        raise ValueError("invalid request context need")
    if value['version'] == 2:
        if (category != 'route' or type(code) is not str or code not in RECOVERABLE_ROUTE_CODES
                or any(value[key] is not None for key in ('status_code','process_returncode','primary_failure'))):
            raise ValueError('invalid route failure facts')
        from .orchestrator_fabric import ModelRouteExecutionUnavailable
        return ModelRouteExecutionUnavailable(code, 'Prior exact model route is unavailable: ' + code)
    if (type(code) is not str or code not in PROVIDER_FAILURE_CODES
            or type(category) is not str or category not in {"provider", "cancelled", "cleanup"}
            or not _integer_or_none(value["status_code"], 100, 599)
            or not _integer_or_none(value["process_returncode"], -(2**31), 2**32 - 1)):
        raise ValueError("invalid provider failure facts")
    primary = value["primary_failure"]
    if category == "provider":
        if primary is not None:
            raise ValueError("provider failure cannot own cleanup causes")
        error = ModelProviderError(code, "Prior provider turn reached a durable failure: " + code,
                                   status_code=value["status_code"], process_returncode=value["process_returncode"])
        if need is not None:
            error.request_context_need = need
        return error
    if value["status_code"] is not None or value["process_returncode"] is not None:
        raise ValueError("cleanup or cancellation cannot claim provider status")
    if category == "cancelled":
        if code != "cancelled" or primary is not None:
            raise ValueError("invalid cancellation receipt")
        return RecordedModelExecutionCancelled()
    if code not in _CLEANUP_CODES:
        raise ValueError("invalid cleanup receipt")
    return ModelProviderCleanupError(code, restore_provider_failure(primary, _depth=_depth + 1))
