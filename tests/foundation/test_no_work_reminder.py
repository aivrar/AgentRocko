"""Source313a: an answer that comes after a turn whose every tool call went to a read-only tool and which did no
work. The lead is told once while it can still act; with no room the person reads the host's sentence above the answer. Each test runs the lead's real
loop with a scripted model and stand-in tools."""
import pytest

from agent_rocko.mediated_tool_contracts import MediatedToolDefinition
from agent_rocko.mediated_tool_registry import MediatedToolRegistry
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.owner_turn_record import NO_WORK_EVENT, NO_WORK_NOTE, NOTHING_RAN
from .test_mediated_tool_execution import _ScriptedProvider
from .test_owner_turn_record import CREATE, LOOK, NOTHING, RUN, name_of, owner_environment, owner_runner, request

OLD = 'Built the checker. All 23 tests passed; the patch is saved.'
EARLIER = 'This was built earlier, by the request before this one. Nothing new was built now.'
REMINDER = 'harness.model_tools.no_work_reminder'


def registry():
    made = MediatedToolRegistry()

    def add(tool_id, schema, handler):
        made.register(MediatedToolDefinition(tool_id=tool_id, version='1.0.0', description='Test stand-in.',
            category='fixture', effect='read_only', required_authorities=('tool.invoke',),
            required_skill_ids=('tts.observe',), approval_required=False, max_result_bytes=4096,
            argument_schema=schema), handler)
    name = {'type': 'string', 'minLength': 1, 'maxLength': 128}
    add(LOOK, {'type': 'object', 'additionalProperties': False, 'required': ['payload'],
               'properties': {'payload': {'type': 'object', 'additionalProperties': False,
                                          'required': ['action', 'workflow_id'],
                                          'properties': {'action': name, 'workflow_id': name}}}},
        lambda _context, _arguments: {'state': 'accepted', 'tests': '23 passed'})
    for tool_id in (CREATE, RUN):
        add(tool_id, {'type': 'object', 'additionalProperties': False, 'required': ['workflow_id'],
                      'properties': {'workflow_id': name}}, lambda _context, _arguments: {'state': 'saved'})
    made.seal()
    return made


def lead(tmp_path, replies, **options):
    """The lead on a person's message. A reply is text, or the name of a tool to call."""
    env = owner_environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [])
    runner = owner_runner(env, provider, registry=registry(), required_tool_ids=(LOOK, CREATE, RUN), **options)
    calls = {'look': (LOOK, {'payload': {'action': 'status', 'workflow_id': 'old-job'}}),
             'create': (CREATE, {'workflow_id': 'new-job'}), 'run': (RUN, {'workflow_id': 'new-job'})}
    provider.responses = [
        ('', (ModelToolCall(f'{reply}-{index}', name_of(runner, calls[reply][0]), calls[reply][1]),))
        if reply in calls else (reply, ()) for index, reply in enumerate(replies)]
    emitted = []
    emit = runner._emit
    runner._emit = lambda **kwargs: (emitted.append(kwargs), emit(**kwargs))[1]
    return env, runner, provider, lambda: [row['outcome'] for row in emitted if row['event_type'] == REMINDER]


def told(sent):
    return any(NO_WORK_NOTE in message.content for message in sent.messages)


def test_an_answer_after_a_look_only_turn_is_held_once_and_the_lead_is_told_nothing_ran(tmp_path):
    _env, runner, provider, outcomes = lead(tmp_path, ['look', OLD, EARLIER])
    progress = []
    result = runner.run(request(), on_stream_event=progress.append)
    assert [told(sent) for sent in provider.requests] == [False, False, True]
    assert result.final_result.content == EARLIER + '\n\n' + NOTHING
    assert outcomes() == ['continued']
    assert any(event.activity and event.activity['activity_id'] == 'no-work-2' for event in progress)


def test_the_lead_is_not_asked_twice(tmp_path):
    _env, runner, provider, outcomes = lead(tmp_path, ['look', OLD, OLD], max_turns=8)
    result = runner.run(request())
    assert len(provider.requests) == 3 and outcomes() == ['continued']
    assert result.final_result.content == OLD + '\n\n' + NOTHING


def test_a_lead_that_then_starts_the_work_is_released_with_the_true_record(tmp_path):
    _env, runner, provider, outcomes = lead(tmp_path, ['look', OLD, 'create', 'run', 'Started the work.'], max_turns=8)
    result = runner.run(request())
    assert len(provider.requests) == 5 and outcomes() == ['continued']
    assert [told(sent) for sent in provider.requests] == [False, False, True, False, False]
    assert result.final_result.content == 'Started the work.\n\nHost record for this turn: started workflow `new-job`.'


def test_a_turn_that_did_work_is_never_told(tmp_path):
    _env, runner, provider, outcomes = lead(tmp_path, ['look', 'create', 'run', 'Started the work.'], max_turns=8)
    runner.run(request())
    assert len(provider.requests) == 4 and outcomes() == [] and not any(told(sent) for sent in provider.requests)


@pytest.mark.parametrize('effect', ['coordination', 'external_effect', 'workspace_write', None])
def test_a_turn_that_called_any_tool_not_declared_read_only_is_never_told(tmp_path, monkeypatch, effect):
    # The stand-in tools here are all read-only; the declared effect of the first call is replaced for this test.
    _env, runner, provider, outcomes = lead(tmp_path, ['look', 'look', 'The audio was generated.'])
    declared = iter([effect])
    monkeypatch.setattr(runner, '_declared_effect', lambda executor, binding: next(declared, 'read_only'))
    assert runner.run(request()).final_result.content == 'The audio was generated.' + chr(10) * 2 + NOTHING
    assert len(provider.requests) == 3 and outcomes() == []


def test_the_declared_effect_is_read_from_the_tools_own_definition_and_unknown_is_not_read_only(tmp_path):
    from types import SimpleNamespace
    _env, runner, _provider, _outcomes = lead(tmp_path, [])
    binding = next(item for item in runner.catalog.bindings if item.tool_id == LOOK)
    assert runner._declared_effect(runner.tool_executor, binding) == 'read_only'
    unknown = SimpleNamespace(tool_id='no.such.tool', tool_version='1.0.0')
    assert runner._declared_effect(runner.tool_executor, unknown) is None
    assert runner._declared_effect(object(), binding) is None


def test_an_answer_that_used_no_tool_is_never_told_and_costs_no_extra_call(tmp_path):
    _env, runner, provider, outcomes = lead(tmp_path, ['Two plus two is four.'])
    assert runner.run(request()).final_result.content == 'Two plus two is four.\n\n' + NOTHING
    assert len(provider.requests) == 1 and outcomes() == []


@pytest.mark.parametrize('max_turns,replies', [(3, ['look', OLD]), (2, ['look', OLD])])
def test_with_no_room_left_the_person_reads_the_hosts_sentence_above_the_answer(tmp_path, max_turns, replies):
    # The next call would be the last one, which takes no tools: the lead could not act on being told.
    _env, runner, provider, outcomes = lead(tmp_path, replies, max_turns=max_turns)
    result = runner.run(request())
    assert len(provider.requests) == 2 and not any(told(sent) for sent in provider.requests)
    assert result.final_result.content == NOTHING_RAN + '\n\n' + OLD
    assert outcomes() == ['delivered_with_notice']


def test_a_job_result_turn_is_left_alone(tmp_path):
    _env, runner, provider, outcomes = lead(tmp_path, ['look', 'The workflow finished and all tests pass.'],
                                             workflow_completion=True)
    assert runner.run(request()).final_result.content == 'The workflow finished and all tests pass.'
    assert len(provider.requests) == 2 and outcomes() == []


def test_a_workers_turn_is_left_alone(tmp_path):
    from .test_mediated_tool_execution import _environment
    env = _environment(tmp_path)
    provider = _ScriptedProvider(env.binding.route, [])
    runner = owner_runner(env, provider)  # A worker's binding and its own read-only tools.
    provider.responses = [('', (ModelToolCall('look-0', name_of(runner, 'repository.manifest'), {}),)), (OLD, ())]
    assert runner.run(request()).final_result.content == OLD and len(provider.requests) == 2


def test_a_run_begun_on_the_old_version_is_left_alone(tmp_path, monkeypatch):
    from agent_rocko import mediated_model_tools
    monkeypatch.setattr(mediated_model_tools, 'CURRENT_CONTEXT_VERSION', 36)
    _env, runner, provider, outcomes = lead(tmp_path, ['look', OLD])
    assert runner.run(request()).final_result.content == OLD and len(provider.requests) == 2 and outcomes() == []


def test_the_telling_is_saved_before_the_next_call_and_a_resume_follows_it(tmp_path, monkeypatch):
    env, runner, provider, outcomes = lead(tmp_path, ['look', OLD, EARLIER])
    observed = runner._observed_turn

    def stop_before_the_third_call(run_id, **kwargs):
        if kwargs['turn'] == 3:
            raise OSError('host stopped')
        return observed(run_id, **kwargs)
    monkeypatch.setattr(runner, '_observed_turn', stop_before_the_third_call)
    with pytest.raises(OSError):
        runner.run(request())
    assert len(provider.requests) == 2 and outcomes() == ['continued']
    saved = [event for event in runner._events(request().request_id) if event.event_type == NO_WORK_EVENT]
    assert [event.payload['turn'] for event in saved] == [2]
    # After the restart nothing in memory says the lead was told. The saved mark does: the held answer is not
    # released, the lead gets the note on its next call, and no second mark is written.
    resumed = owner_runner(env, provider, registry=registry(), required_tool_ids=(LOOK, CREATE, RUN))
    result = resumed.run(request())
    assert len(provider.requests) == 3 and told(provider.requests[2])
    assert result.final_result.content == EARLIER + '\n\n' + NOTHING
    assert len([event for event in resumed._events(request().request_id) if event.event_type == NO_WORK_EVENT]) == 1


def test_a_resume_after_the_answer_was_released_gives_the_same_answer_with_no_new_call(tmp_path, monkeypatch):
    env, runner, provider, _outcomes = lead(tmp_path, ['look', OLD, EARLIER])
    monkeypatch.setattr(runner, '_persist_outcome', lambda *args, **kwargs: (_ for _ in ()).throw(OSError('host stopped')))
    with pytest.raises(OSError):
        runner.run(request())
    assert len(provider.requests) == 3
    resumed = owner_runner(env, provider, registry=registry(), required_tool_ids=(LOOK, CREATE, RUN))
    assert resumed.run(request()).final_result.content == EARLIER + '\n\n' + NOTHING
    assert len(provider.requests) == 3


def test_a_saved_next_call_from_before_this_rule_is_followed_not_overruled(tmp_path, monkeypatch):
    # A run held by the older claim check before a restart: its next call is already saved, so no telling is added.
    from agent_rocko import owner_turn_record
    claim = 'It is queued and will run in the background as workflow `old-job`.'
    env, runner, provider, outcomes = lead(tmp_path, ['look', claim, EARLIER])
    monkeypatch.setattr(owner_turn_record.TurnRecord, 'looked_only', lambda self, calls: False)
    monkeypatch.setattr(runner, '_persist_outcome', lambda *args, **kwargs: (_ for _ in ()).throw(OSError('host stopped')))
    with pytest.raises(OSError):
        runner.run(request())
    assert len(provider.requests) == 3 and outcomes() == []
    monkeypatch.undo()
    resumed = owner_runner(env, provider, registry=registry(), required_tool_ids=(LOOK, CREATE, RUN))
    result = resumed.run(request())
    assert len(provider.requests) == 3
    assert not [event for event in resumed._events(request().request_id) if event.event_type == NO_WORK_EVENT]
    # The saved third call is this run's last with tools, so its answer is one the lead can no longer act on.
    assert result.final_result.content == NOTHING_RAN + '\n\n' + EARLIER
