"""Source271: a New chat asked again with the same command_id (a browser that timed out) gets the checkpoint the
first request committed, whether it finished before the repeat or while the repeat was building; a time the caller
gave must still match."""
import pytest

import agent_rocko.orchestrator_fabric as fabric_module

from .test_conversation_branches import events, invoke, seed, setup
from .test_new_chat import NOTICE


def _new_chat(fabric, command='nc-1', **options):
    return fabric.create_context_checkpoint(capsule_id='rocko', checkpoint_id=command, trigger='manual', summary=NOTICE,
        max_projected_bytes=128 * 1024, command_id=command, retain_recent=False, **{'observed_at_ns': None, **options})


def _count(fabric, kind):
    return sum(event.event_type == kind for event in events(fabric, 'rocko'))


def test_a_repeat_after_the_commit_replays_it(tmp_path):
    fabric, executor, _, _ = setup(tmp_path)
    seed(fabric, [('chat.user.message', 'Old plan'), ('chat.assistant.message', 'Old answer')])
    first = _new_chat(fabric)
    again = _new_chat(fabric)
    assert first['replayed'] is False and again['replayed'] is True
    assert again['checkpoint'] == first['checkpoint']
    assert _count(fabric, 'context.checkpoint.committed') == 1 and _count(fabric, 'chat.new_chat.started') == 1


def test_a_time_the_caller_gave_must_still_match(tmp_path):
    fabric, executor, _, _ = setup(tmp_path)
    seed(fabric, [('chat.user.message', 'Old plan')])
    _new_chat(fabric, observed_at_ns=1_000)
    assert _new_chat(fabric, observed_at_ns=1_000)['replayed'] is True
    with pytest.raises(RuntimeError, match='already used with different input'):
        _new_chat(fabric, observed_at_ns=2_000)


def test_a_repeat_that_builds_while_the_first_commits_returns_that_commit(tmp_path, monkeypatch):
    fabric, executor, _, _ = setup(tmp_path)
    seed(fabric, [('chat.user.message', 'Old plan'), ('chat.assistant.message', 'Old answer')])
    build, first = fabric_module.build_verified_context_checkpoint, []

    def build_while_the_first_commits(*args, **kwargs):
        built = build(*args, **kwargs)
        if not first:  # The first request finishes while the repeat is still building.
            first.append(None)
            first[0] = _new_chat(fabric)
        return built
    monkeypatch.setattr(fabric_module, 'build_verified_context_checkpoint', build_while_the_first_commits)
    repeat = _new_chat(fabric)
    assert first[0]['replayed'] is False and repeat['replayed'] is True
    assert repeat['checkpoint'] == first[0]['checkpoint']
    assert _count(fabric, 'context.checkpoint.committed') == 1 and _count(fabric, 'chat.new_chat.started') == 1


def test_the_service_replays_a_repeat_that_gave_no_time(tmp_path):
    fabric, executor, registry, context = setup(tmp_path)
    seed(fabric, [('chat.user.message', 'Old plan')])
    body = {'action': 'context_checkpoint', 'capsule_id': 'rocko', 'checkpoint_id': 'nc-ui', 'trigger': 'manual',
            'summary': NOTICE, 'retain_recent': False, 'command_id': 'nc-ui'}
    assert invoke(registry, context, dict(body))['replayed'] is False
    assert invoke(registry, context, dict(body))['replayed'] is True
