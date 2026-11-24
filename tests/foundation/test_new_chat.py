"""New chat: the model starts clean, saved messages stay, and the agent keeps its powers."""
import time

import pytest

from .test_conversation_branches import events, seed, setup

NOTICE = 'The user started a new chat.'
SYSTEM = 1  # A checkpoint always keeps the agent's own instructions (`build_verified_context_checkpoint`).


def start(fabric, number=1, **options):
    return fabric.create_context_checkpoint(capsule_id='rocko', checkpoint_id=f'new-chat-{number}', trigger='manual',
        summary=NOTICE, max_projected_bytes=128 * 1024, observed_at_ns=time.time_ns(), command_id=f'new-chat-{number}', **options)


def sent(executor):
    return ' '.join(message.content for message in executor.requests[-1].messages)


def test_the_model_starts_clean_and_old_messages_stay_saved(tmp_path):
    fabric, executor, _, _ = setup(tmp_path)
    seed(fabric, [('chat.user.message', 'Old plan'), ('chat.assistant.message', 'Old answer')])
    assert start(fabric, retain_recent=False)['retained_message_count'] == SYSTEM
    fabric.chat(capsule_id='rocko', request_id='new-turn', prompt='Hello again')
    assert 'Old plan' not in sent(executor) and 'Old answer' not in sent(executor)
    assert 'Hello again' in sent(executor) and NOTICE in sent(executor)
    assert any(event.payload.get('content') == 'Old plan' for event in events(fabric, 'rocko'))


def test_an_ordinary_checkpoint_still_keeps_recent_messages(tmp_path):
    fabric, executor, _, _ = setup(tmp_path)
    seed(fabric, [('chat.user.message', 'Old plan')])
    assert start(fabric)['retained_message_count'] == SYSTEM + 1
    fabric.chat(capsule_id='rocko', request_id='new-turn', prompt='Hello again')
    assert 'Old plan' in sent(executor)


def test_later_messages_stay_in_the_new_chat(tmp_path):
    fabric, executor, _, _ = setup(tmp_path)
    seed(fabric, [('chat.user.message', 'Old plan')])
    start(fabric, retain_recent=False)
    fabric.chat(capsule_id='rocko', request_id='first', prompt='First new message')
    fabric.chat(capsule_id='rocko', request_id='second', prompt='Second new message')
    assert 'First new message' in sent(executor) and 'Old plan' not in sent(executor)


def test_a_second_new_chat_clears_the_first(tmp_path):
    fabric, executor, _, _ = setup(tmp_path)
    seed(fabric, [('chat.user.message', 'Old plan')])
    start(fabric, 1, retain_recent=False)
    fabric.chat(capsule_id='rocko', request_id='first', prompt='First new message')
    start(fabric, 2, retain_recent=False)
    fabric.chat(capsule_id='rocko', request_id='second', prompt='Second new message')
    assert 'First new message' not in sent(executor) and 'Second new message' in sent(executor)


def test_recall_does_not_bring_old_chats_back(tmp_path):
    fabric, executor, _, _ = setup(tmp_path)
    seed(fabric, [('chat.user.message', 'Zebra migration notes')])
    start(fabric, 1, retain_recent=False)
    fabric.chat(capsule_id='rocko', request_id='asks', prompt='Tell me about zebra migration')
    assert 'Zebra migration notes' not in sent(executor)


def test_a_later_checkpoint_does_not_reopen_old_chats(tmp_path):
    fabric, executor, _, _ = setup(tmp_path)
    seed(fabric, [('chat.user.message', 'Zebra migration notes')])
    start(fabric, 1, retain_recent=False)
    fabric.chat(capsule_id='rocko', request_id='first', prompt='Something else')
    start(fabric, 2)
    fabric.chat(capsule_id='rocko', request_id='asks', prompt='Tell me about zebra migration')
    assert 'Zebra migration notes' not in sent(executor)


def test_the_working_window_carries_the_mark_past_a_later_checkpoint(tmp_path):
    fabric, _, _, _ = setup(tmp_path)
    seed(fabric, [('chat.user.message', 'Old plan')])
    start(fabric, 1, retain_recent=False)
    fabric.chat(capsule_id='rocko', request_id='first', prompt='Something else')
    start(fabric, 2)
    stream = events(fabric, 'rocko')[0].stream_id
    assert any(event.event_type == 'chat.new_chat.started' for event in fabric.context_checkpoints.read_chat_window(stream))


def test_a_new_chat_with_nothing_older_never_searches(tmp_path, monkeypatch):
    fabric, _, _, _ = setup(tmp_path)
    seed(fabric, [('chat.user.message', 'Zebra migration notes')])
    start(fabric, 1, retain_recent=False)
    def forbidden(*args, **kwargs):
        raise AssertionError('there is nothing to search')
    monkeypatch.setattr(fabric.historical_archive, 'search', forbidden)
    monkeypatch.setattr(fabric.historical_archive, 'refresh', forbidden)
    assert fabric._chat_memory_context(fabric._chat_capsule('rocko'), 'Tell me about zebra migration', None) is None


def test_recall_still_reaches_older_messages_of_the_new_chat(tmp_path):
    fabric, _, _, _ = setup(tmp_path)
    seed(fabric, [('chat.user.message', 'Zebra migration notes from the old chat')])
    start(fabric, 1, retain_recent=False)
    seed(fabric, [('chat.user.message', 'Zebra plan from this chat ' + 'x' * 2048)], key='inside')
    fabric.create_context_checkpoint(capsule_id='rocko', checkpoint_id='small', trigger='manual', summary=NOTICE,
        max_projected_bytes=1024, observed_at_ns=time.time_ns(), command_id='small')
    value = fabric._chat_memory_context(fabric._chat_capsule('rocko'), 'Tell me about zebra', None)
    assert value is not None and 'Zebra plan from this chat' in value
    assert 'old chat' not in value


def test_recall_without_a_new_chat_is_unchanged(tmp_path):
    fabric, executor, _, _ = setup(tmp_path)
    seed(fabric, [('chat.user.message', 'Zebra migration notes')])
    fabric.create_context_checkpoint(capsule_id='rocko', checkpoint_id='small', trigger='manual', summary=NOTICE,
        max_projected_bytes=1024, observed_at_ns=time.time_ns(), command_id='small')
    fabric.chat(capsule_id='rocko', request_id='asks', prompt='Tell me about zebra migration')
    assert 'zebra' in sent(executor).casefold()


def test_the_same_press_repeated_changes_nothing(tmp_path):
    fabric, _, _, _ = setup(tmp_path)
    seed(fabric, [('chat.user.message', 'Old plan')])
    first = fabric.create_context_checkpoint(capsule_id='rocko', checkpoint_id='once', trigger='manual', summary=NOTICE,
        max_projected_bytes=128 * 1024, observed_at_ns=5, command_id='once', retain_recent=False)
    again = fabric.create_context_checkpoint(capsule_id='rocko', checkpoint_id='once', trigger='manual', summary=NOTICE,
        max_projected_bytes=128 * 1024, observed_at_ns=5, command_id='once', retain_recent=False)
    assert again['replayed'] is True and again['checkpoint'] == first['checkpoint']
    assert sum(event.event_type == 'chat.new_chat.started' for event in events(fabric, 'rocko')) == 1


def test_an_action_call_can_ask_for_a_clean_chat(tmp_path):
    fabric, _, registry, context = setup(tmp_path)
    seed(fabric, [('chat.user.message', 'Old plan')])
    done = registry.invoke('orchestrators.manage', context, {'action': 'context_checkpoint', 'capsule_id': 'rocko', 'checkpoint_id': 'by-action',
        'trigger': 'manual', 'summary': NOTICE, 'command_id': 'by-action', 'retain_recent': False})
    assert done.status == 200 and done.result['retained_message_count'] == SYSTEM


@pytest.mark.parametrize('value', ['no', 0])
def test_the_flag_must_be_true_or_false(tmp_path, value):
    fabric, _, registry, context = setup(tmp_path)
    seed(fabric, [('chat.user.message', 'Old plan')])
    done = registry.invoke('orchestrators.manage', context, {'action': 'context_checkpoint', 'capsule_id': 'rocko', 'checkpoint_id': 'bad',
        'trigger': 'manual', 'summary': NOTICE, 'command_id': 'bad', 'retain_recent': value})
    assert done.status == 400


def test_the_page_script_has_room_to_grow():
    from importlib import resources
    from agent_rocko.served_ui import MAX_UI_ASSET_BYTES
    size = len(resources.files('agent_rocko').joinpath('ui/app.js').read_bytes())
    assert size * 2 < MAX_UI_ASSET_BYTES
