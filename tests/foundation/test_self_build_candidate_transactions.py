"""Real candidate journals: concurrent writers and interrupted event commits."""
import copy
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agent_rocko.candidate_qualification_authority import (
    create_candidate_qualification, record_candidate_evaluation,
)
from agent_rocko.contract_spine.candidate_delta import candidate_content_hash
from agent_rocko.harness_event_store import (
    HarnessEventStore, HarnessExecutionLeaseUnavailable, operation_stream_id,
)
from agent_rocko.self_build_guardian import SelfBuildCheckResult
from agent_rocko.self_build_qualification import SelfBuildQualificationOutcome
from agent_rocko.staged_self_build import validate_candidate_approval, AUTHOR_PHASE, COMBINED_PHASE
from .test_self_build_baseline import candidate as candidate, authority as authority, _clear


@pytest.fixture
def qualified_candidate(candidate):
    owner, plan, build = candidate
    outcome = SelfBuildQualificationOutcome(1, build.candidate_id, build.build_id,
        plan.sha256(), 'b' * 64,
        (SelfBuildCheckResult(1, 'check-harness-behavior', 'host-check', 'passed', 'c' * 64,
                              plan.created_at_ns + 1),), (), plan.created_at_ns, plan.created_at_ns + 2, True)
    payload = dict(build_sha256=build.sha256(), plan_sha256=plan.sha256(),
                   sbom_sha256=build.sbom_sha256, qualification_sha256=outcome.sha256())
    qualification = create_candidate_qualification(dict(schema_version=1,
        candidate_id=build.candidate_id, candidate_type='code_build', base_version=plan.base_build_id,
        candidate_version=build.build_id, proposer_id='capsule/author',
        created_at_ms=plan.created_at_ns // 1_000_000, content_hash=candidate_content_hash(payload),
        payload=payload, provenance_ids=['fixture-preparation']))
    evidence = 'qualification-' + outcome.sha256()[:32]
    qualification = record_candidate_evaluation(qualification, dict(schema_version=1,
        evaluation_id='fixture-evaluation', candidate_id=build.candidate_id, evaluator_id='host-check',
        passed=True, case_ids=['check-harness-behavior'], evidence_ids=[evidence],
        observed_at_ms=outcome.completed_at_ns // 1_000_000), expected_revision=0).qualification
    journal = owner._read_journal(build.candidate_id)
    journal.update(candidate_qualification=qualification.as_dict(), qualification_outcome=outcome.as_dict(),
                   baseline_result={'state': 'completed', 'fixture': 'preserve this independent evidence'})
    owner._write_journal(journal)
    arguments = dict(review_id='independent-review', reviewer_id='capsule/reviewer', verdict='approved',
                     evidence_ids=[evidence])
    return owner, build, arguments


def _reopen(owner):
    reopened = copy.copy(owner)
    reopened.event_store = HarnessEventStore(owner.state_root / 'events.sqlite3')
    return reopened


def test_same_candidate_writers_cannot_overwrite_review_or_other_evidence(qualified_candidate, monkeypatch):
    owner, build, arguments = qualified_candidate
    entered, release = threading.Event(), threading.Event()
    write = owner._write_journal
    def held_write(journal):
        if journal.get('pending_event'):
            entered.set()
            assert release.wait(10), 'bounded fixture release timed out'
        write(journal)
    monkeypatch.setattr(owner, '_write_journal', held_write)
    second = _reopen(owner)
    second._write_journal = write
    baseline = owner.candidate(build.candidate_id)['baseline_result']
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(owner.review, build.candidate_id, **arguments)
        try:
            assert entered.wait(10)
            # All mutating public operations share the same cross-instance lease.
            calls = (
                lambda: second.review(build.candidate_id, **{**arguments, 'review_id': 'conflict'}),
                lambda: second.qualify(build.candidate_id),
                lambda: second.baseline(build.candidate_id),
                lambda: second.promotion_handoff(build.candidate_id, checkpoint_id='checkpoint', requested_by='user'),
            )
            before = owner._journal_path(build.candidate_id).read_bytes()
            for call in calls:
                with pytest.raises(HarnessExecutionLeaseUnavailable):
                    call()
            assert owner._journal_path(build.candidate_id).read_bytes() == before
            with second._candidate_lease('unrelated-candidate'):
                assert owner.candidate(build.candidate_id)['candidate_qualification']['review'] is None
        finally:
            release.set()
        assert first.result(timeout=10)['review_status'] == 'applied'
    with pytest.raises(ValueError, match='another independent review'):
        second.review(build.candidate_id, **{**arguments, 'review_id': 'conflict'})
    saved = owner.candidate(build.candidate_id)
    assert saved['candidate_qualification']['review']['review_id'] == arguments['review_id']
    assert saved['baseline_result'] == baseline and 'pending_event' not in saved
    assert second.review(build.candidate_id, **arguments)['review_status'] == 'duplicate'
    _clear(owner)


@pytest.mark.parametrize('fault', ['before_append', 'after_append', 'ack_write'])
def test_review_event_recovers_once_without_repeating_review(qualified_candidate, monkeypatch, fault):
    owner, build, arguments = qualified_candidate
    emit, write, session = owner._emit, owner._write_journal, owner.event_session
    def interrupted_emit(**kwargs):
        if fault == 'after_append':
            emit(**kwargs)
        raise OSError('event interruption')
    def interrupted_ack(journal):
        if 'pending_event' not in journal:
            raise OSError('ack interruption')
        write(journal)
    if fault == 'ack_write':
        monkeypatch.setattr(owner, '_write_journal', interrupted_ack)
    else:
        monkeypatch.setattr(owner, '_emit', interrupted_emit)
    with pytest.raises(OSError, match='interruption'):
        owner.review(build.candidate_id, **arguments)
    saved = owner.candidate(build.candidate_id)
    assert saved['candidate_qualification']['status'] == 'qualified'
    assert saved['pending_event']['event_session'] == session.as_dict()
    monkeypatch.setattr(owner, '_write_journal', write)
    monkeypatch.setattr(owner, '_emit', emit)
    reopened = _reopen(owner)
    reopened.event_session = replace(session, instance_id='restarted', session_id='new-session')
    response = reopened.review(build.candidate_id, **arguments)
    assert response['review_status'] == 'duplicate'
    assert response['candidate_qualification'] == saved['candidate_qualification']
    events = reopened.event_store.read_stream(operation_stream_id(session, 'baseline-operation'))
    assert len(events) == 1 and events[0].event_type == 'self_build.production.review_recorded'
    assert reopened.event_store.read_stream(operation_stream_id(reopened.event_session, 'baseline-operation')) == ()
    after = reopened._journal_path(build.candidate_id).read_bytes()
    assert reopened.review(build.candidate_id, **arguments) == response
    assert reopened._journal_path(build.candidate_id).read_bytes() == after
    assert 'pending_event' not in reopened.candidate(build.candidate_id)
    _clear(owner)


@pytest.mark.parametrize('phase', [AUTHOR_PHASE, COMBINED_PHASE])
def test_workflow_approval_requires_exact_candidate_review_for_each_build_lane(qualified_candidate, phase):
    owner, build, arguments = qualified_candidate
    worker = dict(workload_id='author', routing_phase=phase)
    reviewer = dict(workload_id='review', capsule_id='another-independent-reviewer', depends_on=['author'])
    content = dict(candidate_id=build.candidate_id)
    if phase == COMBINED_PHASE:
        content['qualified'] = True
    artifact = owner.artifact_store.put_text(json.dumps(content)).as_dict()
    fabric = SimpleNamespace(self_build=owner, artifact_store=owner.artifact_store)
    def approve():
        validate_candidate_approval(fabric, reviewer, workloads=[worker, reviewer],
            outputs={'author': {'artifact': artifact}})
    with pytest.raises(ValueError, match='independently approved candidate review'):
        approve()
    owner.review(build.candidate_id, **arguments)
    approve()  # Additional reviewers may agree with the canonical independent review.
    saved = owner._read_journal(build.candidate_id)
    saved['qualification_outcome']['work_graph_sha256'] = 'd' * 64
    owner._write_journal(saved)
    with pytest.raises(ValueError, match='exact independently approved candidate review'):
        approve()
