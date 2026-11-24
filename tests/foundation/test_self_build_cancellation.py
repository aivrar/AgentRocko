"""Cancellation stops governed candidate checks and does not replay partial work."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from agent_rocko.global_work_scheduler import GlobalScheduledWork, GlobalWorkGraph
from agent_rocko.model_cancellation import CombinedCancellationSignal
from agent_rocko.self_build_qualification import SelfBuildQualificationSpec
from .test_self_build_qualification import _fixture, _qualification_validator


def setup(tmp_path):
    assembler, plan, build, broker, executor, request, log = _fixture(tmp_path)
    first, second = request('feature'), request('static')
    graph = GlobalWorkGraph(1, 'graph-qualified-build', 1, (
        GlobalScheduledWork(first, (), 1, ('check-feature',)),
        GlobalScheduledWork(second, (first.workload_id,), 1, ('check-static',)),
    ))
    specs = {
        first.workload_id: SelfBuildQualificationSpec(1, 'check-feature', 'evaluator-feature', 'python',
            ('-c', 'import time; time.sleep(30)'), None, 10),
        second.workload_id: SelfBuildQualificationSpec(1, 'check-static', 'evaluator-static', 'python',
            ('-c', 'raise AssertionError("cancelled successor must not execute")'), None, 10),
    }
    return assembler, plan, build, broker, executor, graph, specs


def assert_idle(broker):
    snapshot = broker.snapshot()
    assert all(snapshot[k] == 0 for k in ('active_count', 'active_activity_count',
                                         'active_process_count', 'cleanup_required_count'))


def test_precancelled_qualification_admits_nothing_and_replays_terminal_result(tmp_path):
    _, plan, build, broker, executor, graph, specs = setup(tmp_path)
    stop = threading.Event()
    stop.set()
    result = executor.run(plan, build, graph, specs, started_at_ns=time.time_ns(),
                          cancellation=CombinedCancellationSignal(stop))
    assert not result.accepted and not result.native_results
    assert {c.status for c in result.check_results} == {'failed'}
    _qualification_validator().validate(result.as_dict())
    assert broker.events() == ()
    journal = executor._load_journal(plan.candidate_id)
    assert set(journal['failed_workload_ids']) == set(specs)
    assert len(journal['check_results']) == 2
    stop.clear()
    assert executor.run(plan, build, graph, specs, started_at_ns=time.time_ns()) == result
    assert broker.events() == ()
    assert_idle(broker)


def test_running_check_stops_and_dependent_check_is_never_admitted(tmp_path):
    assembler, plan, build, broker, executor, graph, specs = setup(tmp_path)
    stop = threading.Event()
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(executor.run, plan, build, graph, specs,
            started_at_ns=time.time_ns(), cancellation=CombinedCancellationSignal(stop))
        try:
            deadline = time.monotonic() + 8
            while not broker.snapshot()['active_process_count']:
                assert not future.done(), 'qualification exited before its real child started'
                assert time.monotonic() < deadline, 'child did not start within fixture deadline'
                stop.wait(.025)
            started = time.monotonic()
            stop.set()
            result = future.result(timeout=8)
            assert time.monotonic() - started < 8
        finally:
            stop.set()
    assert not result.accepted
    assert len(result.native_results) == 1
    assert result.native_results[0].status == 'cancelled'
    assert len([e for e in broker.events() if e['event_type'] == 'admitted']) == 1
    assert all(c.status == 'failed' for c in result.check_results)
    _qualification_validator().validate(result.as_dict())
    assembler.verify_build(build)
    assert_idle(broker)
