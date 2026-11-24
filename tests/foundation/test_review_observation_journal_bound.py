"""Maximum supported mediation fits the reviewer correlation bound, without inference."""
from agent_rocko.model_tool_contracts import ModelToolCall
from .test_mediated_run_limits import compose
from .test_mediated_task_budget import _request
from .test_mediated_tool_execution import _environment, _fixture_registry, _ScriptedProvider


def test_twenty_four_turns_and_sixty_four_calls_fit_review_evidence_bound(tmp_path):
    env = _environment(tmp_path)
    registry = _fixture_registry(lambda context, args: {'accepted': args['value']})
    script = []
    counter = 0
    for turn in range(23):
        calls = []
        for _ in range(3 if turn < 18 else 2):
            counter += 1
            calls.append(ModelToolCall('read-'+str(counter), 'fixture_operation', {'value': counter}))
        script.append(('', tuple(calls)))
    assert counter == 64
    script.append(('Complete.', ()))
    provider = _ScriptedProvider(env.binding.route, script)
    composition = compose(env, provider, registry, turns=24, calls=64)
    outcome = composition.runner.run(_request())
    assert outcome.turn_count == 24 and len(outcome.tool_receipts) == 64
    rows = env.graph.event_store.read_correlation(env.graph.stream_id,
        'model-tools/'+outcome.run_id, limit=512)
    assert len(rows) < 512
    assert any(row.event_type == 'mediated_model_turn.completed' for row in rows)
