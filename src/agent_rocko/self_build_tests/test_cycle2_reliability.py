"""Cycle 2d: NEW-7 reviewer verdict reason codes, NEW-8 citation dedupe, LD9 tool failure level and the
WorkspacePathMissing input classification, each through the real functions (imports stay inside the tests so
the file still loads against code that lacks the new names)."""

import json
import logging

EVIDENCE, OTHER = "b" * 64, "c" * 64


def _verdict(**changes):
    value = {"verdict": "approved", "summary": "Checked.", "evidence_sha256": [EVIDENCE],
             "blocking_findings": []}
    value.update(changes)
    return value


def _rejection(content, expected=(EVIDENCE,)):
    from agent_rocko.reviewer_contract import ReviewerVerdictError, parse_strict_reviewer_verdict
    try:
        parse_strict_reviewer_verdict(content, expected)
    except ReviewerVerdictError as error:
        assert isinstance(error, ValueError)
        return error.reason_code, str(error)
    raise AssertionError("verdict was accepted: " + repr(content)[:80])


def test_reviewer_verdict_error_is_exported_value_error():
    from agent_rocko import reviewer_contract
    assert "ReviewerVerdictError" in reviewer_contract.__all__
    assert issubclass(reviewer_contract.ReviewerVerdictError, ValueError)


def test_duplicate_citations_are_deduped_in_first_seen_order():
    from agent_rocko.reviewer_contract import parse_strict_reviewer_verdict
    content = json.dumps(_verdict(evidence_sha256=[OTHER, EVIDENCE, OTHER, EVIDENCE]))
    parsed = parse_strict_reviewer_verdict(content, [EVIDENCE, OTHER, EVIDENCE])
    assert parsed["evidence_sha256"] == [OTHER, EVIDENCE]
    assert parse_strict_reviewer_verdict(json.dumps(_verdict()), [EVIDENCE]) == _verdict()


def test_unknown_or_missing_citations_are_still_rejected():
    mismatch = ("citations_mismatch", "reviewer evidence citations do not match dependency artifacts")
    assert _rejection(json.dumps(_verdict(evidence_sha256=[EVIDENCE, OTHER]))) == mismatch
    assert _rejection(json.dumps(_verdict(evidence_sha256=[EVIDENCE, EVIDENCE])), (EVIDENCE, OTHER)) == mismatch
    assert _rejection(json.dumps(_verdict(evidence_sha256=[]))) == mismatch


def test_every_rejection_has_its_reason_code_and_unchanged_message():
    raw = json.dumps(_verdict())
    cases = [
        ("{", ("not_json", "reviewer verdict must be one finite JSON object")),
        (raw.replace('"verdict": "approved"', '"verdict": "approved", "verdict": "approved"'),
         ("duplicate_key", "reviewer verdict must be one finite JSON object")),
        (json.dumps(_verdict(extra=1)), ("fields", "reviewer verdict fields differ from the exact contract")),
        (json.dumps(_verdict(verdict="maybe")), ("verdict", "reviewer verdict must be approved or rejected")),
        (json.dumps(_verdict(summary=" ")), ("summary", "reviewer summary is invalid")),
        (json.dumps(_verdict(evidence_sha256=["B" * 64])),
         ("citations_format", "reviewer evidence_sha256 must be an array of lowercase SHA-256")),
        (json.dumps(_verdict(blocking_findings={})), ("findings", "reviewer blocking_findings is invalid")),
        (json.dumps(_verdict(blocking_findings=[""])), ("findings", "reviewer blocking_findings is invalid")),
        (json.dumps(_verdict(blocking_findings=["Defect."])),
         ("verdict_findings_mismatch", "reviewer verdict does not match blocking_findings")),
        (raw.replace('"blocking_findings": []', '"blocking_findings": [NaN]'),
         ("not_json", "reviewer verdict must be one finite JSON object")),
    ]
    for content, expected in cases:
        assert _rejection(content) == expected, (content, expected)
    from agent_rocko.reviewer_contract import ReviewerVerdictError, parse_strict_reviewer_verdict
    try:
        parse_strict_reviewer_verdict(None, ())
    except ReviewerVerdictError as error:
        assert error.reason_code == "not_json"
    else:
        raise AssertionError("None was accepted")


def test_lone_surrogate_escapes_are_typed_rejections():
    summary = json.dumps(_verdict(summary="x")).replace('"summary": "x"', '"summary": "\\ud800"')
    assert "\\ud800" in summary
    assert _rejection(summary) == ("summary", "reviewer summary is invalid")
    finding = json.dumps(_verdict(verdict="rejected", blocking_findings=["x"])).replace(
        '"blocking_findings": ["x"]', '"blocking_findings": ["\\udfff"]')
    assert _rejection(finding) == ("findings", "reviewer blocking_findings is invalid")
    raw_surrogate = json.dumps(_verdict(summary="x"), ensure_ascii=False).replace('"x"', '"\ud800"')
    assert _rejection(raw_surrogate)[0] == "not_json"


def test_workflow_review_returns_deduped_citations():
    from agent_rocko.orchestration_review import parse_workflow_review
    plan = "a" * 64
    value = {"schema_version": 2, "plan_sha256": plan, "verdict": "approved", "summary": "Fine.",
             "evidence_sha256": [EVIDENCE, EVIDENCE], "blocking_findings": [], "suggested_tasks": []}
    parsed = parse_workflow_review(json.dumps(value), [EVIDENCE], plan_sha256=plan, worker_ids=["worker"])
    assert parsed["evidence_sha256"] == [EVIDENCE]


class _Recorder:
    def __init__(self):
        self.rows = []

    def _emit(self, **row):
        self.rows.append(row)
        return True


def test_supervisor_failure_cause_logs_only_the_reason_code():
    from agent_rocko.recursive_operation_supervisor import RecursiveOperationSupervisor
    from agent_rocko.reviewer_contract import ReviewerVerdictError
    recorder = _Recorder()
    error = ReviewerVerdictError("citations_mismatch", "secret verdict text")
    cause = RecursiveOperationSupervisor._failure_cause(recorder, error, run_id="run-1", workload_id="review")
    assert cause == "ReviewerVerdictError"
    assert len(recorder.rows) == 1
    row = recorder.rows[0]
    assert row["event_type"] == "harness.supervisor.workload.reviewer_verdict_invalid"
    assert row["level"] == "INFO"
    assert row["details"] == {"workload_id": "review", "code": "citations_mismatch"}
    assert "secret" not in json.dumps(row)
    other = _Recorder()
    assert RecursiveOperationSupervisor._failure_cause(other, ValueError("x"), run_id="r", workload_id="w") == "ValueError"
    assert other.rows == []


def test_workspace_path_missing_is_input_and_warns_end_to_end():
    from agent_rocko.mediated_tool_builtin import WorkspacePathMissing
    from agent_rocko.mediated_tool_execution import _service_failure, _tool_failure_level
    error = WorkspacePathMissing("missing.txt")
    block = _service_failure(error, None)
    failure = block["failure"]
    assert failure["kind"] == "input"
    assert failure["code"] == "handler_failed"
    assert failure["error_class"] == "WorkspacePathMissing"
    assert "missing.txt" not in json.dumps(block)
    assert _tool_failure_level(error, block) == logging.WARNING


def test_other_handler_errors_keep_their_levels():
    from agent_rocko.mediated_tool_execution import _service_failure, _tool_failure_level
    value_error = ValueError("x")
    value_block = _service_failure(value_error, None)
    assert value_block["failure"]["kind"] == "input"
    assert _tool_failure_level(value_error, value_block) == logging.ERROR
    lookup_error = LookupError("x")
    lookup_block = _service_failure(lookup_error, None)
    assert lookup_block["failure"]["kind"] == "input"
    assert _tool_failure_level(lookup_error, lookup_block) == logging.WARNING
    runtime_error = RuntimeError("x")
    assert _tool_failure_level(runtime_error, _service_failure(runtime_error, None)) == logging.ERROR
    assert _tool_failure_level(lookup_error, {}) == logging.ERROR


def test_service_refusal_levels_follow_status():
    from agent_rocko.application_services import ApplicationServiceError
    from agent_rocko.mediated_tool_execution import _service_failure, _tool_failure_level
    refused = ApplicationServiceError("invalid_request", "bad argument", status=400)
    block = _service_failure(refused, None)
    assert block["failure"]["kind"] == "input"
    assert _tool_failure_level(refused, block) == logging.WARNING
    limited = ApplicationServiceError("invalid_request", "slow down", status=429)
    assert _tool_failure_level(limited, _service_failure(limited, None)) == logging.ERROR
    broken = ApplicationServiceError("server_error", "broken", status=500)
    assert _tool_failure_level(broken, _service_failure(broken, None)) == logging.ERROR
