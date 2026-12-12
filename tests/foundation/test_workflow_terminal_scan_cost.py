"""Settled scan avoids needless child-cleanup history reads, without caching truth."""
from collections import Counter

import pytest

from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
from .test_orchestration_workflow import _Scenario


def accepted(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    journal = scenario.controller._journal(scenario.workflow_id)
    journal.request_run('once', command_id='once', requested_at_ns=1)
    assert scenario.run()['status'] == 'accepted'
    runtime = BoundedWorkflowRuntime(scenario.controller)
    runtime._complete(journal)
    return scenario, runtime, journal


def test_accepted_scan_avoids_child_cleanup_probe_but_revalidates_completion(tmp_path, monkeypatch):
    scenario, runtime, journal = accepted(tmp_path)
    calls = Counter()
    original_cleanup = runtime.nested.cleanup_pending
    original_completion = runtime.completion
    def cleanup(key):
        calls['cleanup'] += 1
        return original_cleanup(key)
    def completion(key):
        calls['completion'] += 1
        return original_completion(key)
    monkeypatch.setattr(runtime.nested, 'cleanup_pending', cleanup)
    monkeypatch.setattr(runtime, 'completion', completion)
    assert runtime._eligible(scenario.workflow_id) is False
    assert runtime._eligible(scenario.workflow_id) is False
    assert calls == Counter(completion=2)
    # An intervening resource/child cleanup change must still invalidate the
    # saved completion. No eligibility outcome persists between passes.
    monkeypatch.setattr(scenario.controller, '_resource_status', lambda *a, **k: 'cleanup_required')
    with pytest.raises(ValueError, match='conflicting workflow completion'):
        runtime._eligible(scenario.workflow_id)


def test_accepted_scan_detects_changed_saved_artifact_on_next_pass(tmp_path, monkeypatch):
    scenario, runtime, journal = accepted(tmp_path)
    assert runtime._eligible(scenario.workflow_id) is False
    created = next(e for e in runtime.store.read_stream(journal.stream_id) if e.event_type=='workflow.created')
    digest = created.payload['artifact']['sha256']
    original = scenario.fabric.artifact_store.read
    def changed(reference, *args, **kwargs):
        if reference.sha256 == digest:
            raise ValueError('fixture artifact damage')
        return original(reference, *args, **kwargs)
    monkeypatch.setattr(scenario.fabric.artifact_store, 'read', changed)
    with pytest.raises(ValueError, match='fixture artifact damage'):
        runtime._eligible(scenario.workflow_id)


@pytest.mark.parametrize('status', ['blocked', 'cancelled'])
def test_unsettled_terminal_children_still_block_admission(tmp_path, monkeypatch, status):
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    journal = scenario.controller._journal(scenario.workflow_id)
    journal.request_run('once', command_id='once', requested_at_ns=1)
    scenario.controller._finish(journal, status, 'fixture terminal')
    runtime = BoundedWorkflowRuntime(scenario.controller)
    seen = []
    def cleanup(key, *, state=None):
        seen.append(key)
        return True
    monkeypatch.setattr(runtime.nested, 'cleanup_pending', cleanup)
    assert runtime._eligible(scenario.workflow_id) is False
    assert seen == [scenario.workflow_id]


def test_background_directory_reuses_only_unchanged_heads_and_public_reads_verify(tmp_path, monkeypatch):
    from agent_rocko.harness_event_store import HarnessEventStore
    from agent_rocko.orchestration_workflow_journal import WorkflowJournal
    scenario = _Scenario(tmp_path, mode='approved')
    scenario.create()
    first = scenario.controller._journal(scenario.workflow_id)
    scenario.workflow_id = 'hint-sibling'
    scenario.create()
    second = scenario.controller._journal(scenario.workflow_id)
    runtime = BoundedWorkflowRuntime(scenario.controller)
    original = runtime.store.read_stream
    reads = Counter()
    artifacts = Counter()
    artifact_read = scenario.fabric.artifact_store.read
    def counted(key, **kwargs):
        reads[key] += 1
        return original(key, **kwargs)
    def artifact(ref, **kwargs):
        artifacts[ref.sha256] += 1
        return artifact_read(ref, **kwargs)
    monkeypatch.setattr(runtime.store, 'read_stream', counted)
    monkeypatch.setattr(scenario.fabric.artifact_store, 'read', artifact)
    def background():
        return runtime._directory_page(None,32,'workflow.created',_scan_hints=True)
    initial = background()
    assert not initial['failures']
    assert reads[first.stream_id] == reads[second.stream_id] == 1
    reads.clear(); artifacts.clear()
    assert background() == initial and background() == initial
    assert not reads and not artifacts
    # A separate database owner appends real run intent, not a Python wake hint.
    remote = HarnessEventStore(runtime.store.database_path)
    other = WorkflowJournal(remote, scenario.fabric.artifact_store,
        session=scenario.controller.session, workflow_id=first.workflow_id)
    other.request_run('remote-run',command_id='remote-run',requested_at_ns=1)
    reads.clear(); artifacts.clear()
    changed = background()
    assert reads == {first.stream_id: 1}
    assert len(artifacts) == 1 and sum(artifacts.values()) == 2  # Canonical preflight plus H2 config validation.
    assert next(row for row in changed['items'] if row['workflow_id']==first.workflow_id)['has_run_request']
    reads.clear(); artifacts.clear()
    assert background() == changed and not reads and not artifacts
    # Public discovery is never served from the background hints.
    public = runtime.discover_page()
    assert '_head_hints' not in public and not public['failures']
    assert reads[first.stream_id] == reads[second.stream_id] == 1


def test_settled_dispatch_skips_replay_but_explicit_wake_rechecks(tmp_path, monkeypatch):
    scenario, runtime, journal = accepted(tmp_path)
    page = runtime._directory_page(None,32,'workflow.run_requested',_scan_hints=True)
    head = page['_head_hints'][scenario.workflow_id]
    assert runtime._eligible(scenario.workflow_id,directory_head=head) is False
    reads = Counter()
    original = runtime.store.read_stream
    def counted(key, **kwargs):
        reads[key] += 1
        return original(key, **kwargs)
    monkeypatch.setattr(runtime.store, 'read_stream', counted)
    runtime._state = 'running'
    monkeypatch.setattr(runtime._wake,'wait',lambda _:runtime._stop.set())
    runtime._dispatch()
    assert not reads and not runtime._pending and not runtime._jobs
    runtime._stop.clear()
    runtime._enqueue(scenario.workflow_id)  # Explicit wake cannot be filtered.
    runtime._enqueue(scenario.workflow_id,directory_head=head)
    assert runtime._pending[scenario.workflow_id] is None
    runtime._launch_pending()
    assert reads[journal.stream_id] > 0 and not runtime._jobs


def test_nonterminal_and_cancelled_eligibility_never_create_settled_hints(tmp_path):
    scenario = _Scenario(tmp_path,mode='approved')
    scenario.create()
    journal = scenario.controller._journal(scenario.workflow_id)
    runtime = BoundedWorkflowRuntime(scenario.controller)
    journal.request_run('later',command_id='later',requested_at_ns=1,not_before_at_ms=9_000_000_000_000)
    for _ in range(2):
        assert runtime._eligible(scenario.workflow_id,directory_head=(1,'a'*64)) is False
        assert not runtime._settled
    journal.control('cancel',command_id='cancel')
    for _ in range(2):
        runtime._eligible(scenario.workflow_id,directory_head=(2,'b'*64))
        assert not runtime._settled


def test_bounded_directory_hints_keep_existing_keys_when_scan_exceeds_capacity(tmp_path,monkeypatch):
    from types import SimpleNamespace
    scenario=_Scenario(tmp_path,mode='approved')
    scenario.create()
    runtime=BoundedWorkflowRuntime(scenario.controller)
    descriptors=[]
    for index in range(4096):
        item={'workflow_id':'historical-'+str(index),'status':'accepted'}
        key='historical-stream-'+str(index)
        runtime._directory_memo[key]=((1,'a'*64),item)
        descriptors.append(SimpleNamespace(stream_id=key,sequence=1,head_hash='a'*64))
    before=dict(runtime._directory_memo)
    original=runtime.store.read_stream
    reads=[]
    def counted(key,**kwargs):
        reads.append(key)
        return original(key,**kwargs)
    monkeypatch.setattr(runtime.store,'read_stream',counted)
    real=runtime.store.enumerate_streams(stream_kind='operation',session=scenario.controller.session,
        required_event_type='workflow.created',limit=32)[0]
    for _ in range(2):
        for descriptor in descriptors:
            assert runtime._directory_item(descriptor,use_hint=True)['status']=='accepted'
        assert runtime._directory_item(real,use_hint=True)['workflow_id']==scenario.workflow_id
    assert reads==[real.stream_id,real.stream_id]
    assert runtime._directory_memo==before


@pytest.mark.parametrize('native_status',['no_round',None,'active','cancelled'])
def test_cancelled_settle_requires_positive_completion_and_proven_native_terminal(tmp_path,monkeypatch,native_status):
    scenario=_Scenario(tmp_path,mode='approved')
    scenario.create()
    journal=scenario.controller._journal(scenario.workflow_id)
    journal.request_run('cancelled',command_id='cancelled',requested_at_ns=1)
    journal.control('cancel',command_id='cancel')
    runtime=BoundedWorkflowRuntime(scenario.controller)
    assert journal.snapshot()['status']=='cancelled'
    runtime._complete(journal)
    saved=runtime.completion(scenario.workflow_id)
    assert saved['status']=='cancelled'
    public=scenario.controller.read(scenario.workflow_id)
    if native_status != 'no_round':
        # Exact negative guard boundary: the completion existed before this
        # observation. An absent/prepared or active operation cannot be hinted.
        monkeypatch.setattr(runtime,'_project',lambda _state:dict(public,
            rounds=[{'operation_status':native_status}]))
        monkeypatch.setattr(runtime,'completion',lambda _:saved)
    head=(2,'c'*64)
    result=runtime._eligible(scenario.workflow_id,directory_head=head)
    if native_status=='active':
        assert result is True and not runtime._settled
    else:
        assert result is False
        assert (scenario.workflow_id in runtime._settled)==(native_status in {'no_round','cancelled'})
    runtime._settled.clear()
    monkeypatch.setattr(runtime,'completion',lambda _:None)
    runtime._eligible(scenario.workflow_id,directory_head=head)
    assert not runtime._settled
