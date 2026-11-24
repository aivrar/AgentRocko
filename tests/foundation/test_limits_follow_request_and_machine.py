"""Limits piece 8: a backup's context floor follows the failed request; workflows at once follow the budget."""
from types import SimpleNamespace

import pytest

from agent_rocko import chat_model_backup as backup
from agent_rocko import cli_route_spread as spread
from agent_rocko.mediated_model_tools import (
    carry_request_size, mediated_tool_schema_reservation_bytes, request_size_tokens)
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest, ModelRoute
from agent_rocko.model_route_selection import BACKUP_MINIMUM_CONTEXT_TOKENS
from agent_rocko.orchestration_workflow_runtime import (
    DEFAULT_ACTIVE_WORKFLOWS, MAX_ACTIVE_WORKFLOWS, workflow_max_active)
from agent_rocko.product_resource_policy import ProductHostCapacity, build_default_product_resource_configuration
from agent_rocko.workflow_failure_recovery import DEFAULT_RECOVERY

from .test_chat_model_backup import Failing, answering, capsule, failed_chat, finish, host, notices

GIB = 1024**3


# Part A: the backup's context floor.


def failed(needed=None):
    error = ModelProviderError('provider_account_unavailable', 'scripted failure')
    if needed is not None:
        error.request_context_tokens = needed
    return error


def test_the_failed_requests_size_is_read_only_when_it_is_a_real_number():
    assert backup.needed_tokens(failed(9000)) == 9000
    assert backup.needed_tokens(failed()) is None
    assert backup.needed_tokens(failed(True)) is None and backup.needed_tokens(failed(100)) is None


def pick(tmp_path, window, *, needed):
    first = Failing('provider.first', 'grok-4.7')
    fabric = host(tmp_path, [('endpoint:first', first, {}),
                             ('endpoint:small', answering('provider.small', 'small-model'),
                              {'usage_policy': 'free_tier', 'context_tokens': window})])
    facts = {}
    chosen = fabric.chat_backups.next_route(capsule(fabric), failed_ref='endpoint:first', tried={'provider.first'},
                                            money=False, needed=needed, facts=facts)
    return (None if chosen is None else chosen['route_ref']), facts


def test_a_request_that_fits_a_16k_model_is_carried_on_there(tmp_path):
    assert pick(tmp_path, 16_384, needed=9_000)[0] == 'endpoint:small'


def test_a_request_larger_than_the_floor_keeps_todays_32k_backup(tmp_path):
    """The backup turn re-packs a long history to its own window, so a big request never raises the floor."""
    chosen, facts = pick(tmp_path, 32_768, needed=40_000)
    assert chosen == 'endpoint:small' and facts['floor_tokens'] == BACKUP_MINIMUM_CONTEXT_TOKENS


def test_a_small_request_refuses_a_model_smaller_than_it_with_the_numbers(tmp_path):
    chosen, facts = pick(tmp_path, 8_192, needed=9_000)
    assert chosen is None and facts['floor_tokens'] == 9_000
    assert facts['context_refused'] == [{
        'route_ref': 'endpoint:small', 'needed_tokens': 9_000, 'context_tokens': 8_192,
        'line': 'small-model is too small: needs about 9000 tokens, this model has 8192'}]


def test_an_unknown_request_keeps_the_shared_floor(tmp_path):
    assert backup.MINIMUM_CONTEXT_TOKENS == BACKUP_MINIMUM_CONTEXT_TOKENS
    assert pick(tmp_path, 16_384, needed=None)[0] is None
    assert pick(tmp_path / 'b', BACKUP_MINIMUM_CONTEXT_TOKENS, needed=None)[0] == 'endpoint:small'


def test_a_failed_chat_turn_carries_its_size_to_the_backup_choice(tmp_path, monkeypatch):
    """Through the real turn: the runner puts the failed request's estimate on the error, and the choice uses it."""
    seen = []
    real = backup.ChatModelBackups.next_route

    def spy(self, *args, **kwargs):
        seen.append(kwargs.get('needed'))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(backup.ChatModelBackups, 'next_route', spy)
    second = answering('provider.second', 'small-model')
    fabric = host(tmp_path, [('endpoint:first', Failing('provider.first', 'grok-4.7'), {}),
                             ('endpoint:second', second, {'usage_policy': 'free_tier', 'context_tokens': 16_384})])
    failed_chat(fabric)
    needed = [value for value in seen if value is not None]
    assert needed and 512 <= needed[-1] < 16_384  # A short chat fits a 16k model, which the old floor refused.
    assert [n.as_dict()['backup']['next_route_ref'] for n in notices(fabric)] == ['endpoint:second']
    assert len(second.requests) == 1


def test_a_backup_too_small_for_the_chat_says_so_with_the_numbers(tmp_path, monkeypatch):
    second = answering('provider.second', 'tiny-model')
    fabric = host(tmp_path, [('endpoint:first', Failing('provider.first', 'grok-4.7'), {}),
                             ('endpoint:second', second, {'usage_policy': 'free_tier', 'context_tokens': 600})])
    rows = []
    emit = fabric._emit

    def keep(**row):
        rows.append(row)
        return emit(**row)

    monkeypatch.setattr(fabric, '_emit', keep)
    failed_chat(fabric)
    finish(fabric)
    skipped = [row for row in rows if row.get('event_type') == 'orchestrator.chat.backup_skipped']
    assert notices(fabric) == [] and second.requests == []
    assert skipped and 'tiny-model is too small: needs about' in skipped[-1]['message']
    assert 'this model has 600' in skipped[-1]['message']
    details = skipped[-1]['details']
    assert details['reason'] == 'no_next_route' and details['floor_tokens'] > details['request_tokens'] > 600
    assert f"needs about {details['floor_tokens']} tokens" in skipped[-1]['message']
    assert details['context_refused'][0]['context_tokens'] == 600


@pytest.mark.parametrize('needed', [600, 9_000, 20_000, 30_000])
def test_the_floor_holds_the_backups_note_and_its_projection_allowance(needed):
    """A window at the floor passes the backup turn's projection check: history room of at least 1024 bytes after
    the failed request (its reply, overhead and instructions), the note and the tool-schema allowance."""
    note = 1_500
    window = backup.backup_window(needed, note)
    reserve = mediated_tool_schema_reservation_bytes(SimpleNamespace(context_tokens=window, route=None),
                                                     max_output_tokens=512)
    assert window * 3 - needed * 3 - note - reserve >= 1024
    assert window > needed + note // 3


def test_a_refusal_in_place_of_a_provider_error_keeps_the_requests_size():
    old, new = failed(9_000), ModelProviderError('context_budget_exhausted', 'refused')
    assert carry_request_size(new, old).request_context_tokens == 9_000
    assert carry_request_size(ModelProviderError('x', 'y'), failed(), 7_000).request_context_tokens == 7_000
    assert not hasattr(carry_request_size(ModelProviderError('x', 'y'), failed()), 'request_context_tokens')


def test_an_image_request_is_sized_with_the_adapters_image_reserve():
    route = ModelRoute(provider_id='provider.vision', endpoint='https://vision.example/v1', model='v',
                       privacy='remote_allowed')
    text = ModelRequest(request_id='r', messages=(ModelMessage('user', 'What is in this picture?'),),
                        max_output_tokens=1024)
    picture = ModelRequest(request_id='r', messages=(ModelMessage('user', 'What is in this picture?',
                                                                  image_artifact_ids=('sha256:' + 'a' * 64,)),),
                           max_output_tokens=1024)
    plain = request_size_tokens(route, text, 131_072)
    assert request_size_tokens(route, picture, 131_072) > plain + 8_192  # The large-window reserve.
    assert plain + 4_096 < request_size_tokens(route, picture, 8_192) < 16_384  # A short image request fits 16k.


def test_choosing_ahead_of_time_keeps_the_shared_floor(monkeypatch):
    """cli_route_spread chooses at an agent's creation (no request yet); workflow recovery's floor is the workflow's
    own saved policy, the shared constant by default."""
    assert spread.MINIMUM_CONTEXT_TOKENS == BACKUP_MINIMUM_CONTEXT_TOKENS
    assert DEFAULT_RECOVERY['minimum_context_tokens'] == BACKUP_MINIMUM_CONTEXT_TOKENS
    monkeypatch.setattr(spread, 'cooling_left', lambda provider, model=None: 0)
    routes = [{'route_ref': 'model-route:cli/grok', 'provider_id': 'xai.grok-cli', 'model': 'm',
               'privacy': 'remote_allowed', 'supported_roles': ['worker'], 'context_tokens': 16_384}]
    statuses = [{'route_ref': 'model-route:cli/grok', 'published': True, 'active_health': True,
                 'available_capacity': 1}]
    runtime = SimpleNamespace(worker=SimpleNamespace(route=SimpleNamespace(provider_id='openai.codex-cli', model='m')))
    # The default's login was given out last, so a free login that holds the floor would come first.
    capsules = [SimpleNamespace(capsule_id='a', capsule_kind='worker', created_at_ns=5, model_route_ref=None,
                                parent_capsule_id=None)]

    def chosen():
        return spread.choose(role='worker', routes=routes, statuses=statuses, capsules=capsules, runtime=runtime,
                             near='ignore')

    assert chosen() is None  # A 16k login is under the floor: the default is inherited.
    routes[0]['context_tokens'] = BACKUP_MINIMUM_CONTEXT_TOKENS
    assert chosen() == 'model-route:cli/grok'


# Part B: workflows at once.


def configuration(cores, ram_gib, gpus=0):
    return build_default_product_resource_configuration(ProductHostCapacity(
        cpu_millicores=cores * 1000, ram_bytes=ram_gib * GIB, process_slots=4096,
        vram_bytes_by_device={f'gpu-{n}': 24 * GIB for n in range(gpus)}))


@pytest.mark.parametrize('cores,ram_gib,gpus,expected', [
    (2, 4, 0, 2),     # A small laptop: never fewer than today's 2; the broker admits each step.
    (4, 16, 0, 2),    # An ordinary four-core machine: today's 2.
    (12, 52, 1, 3),   # This machine (12 CPUs, .wslconfig 52 GB): more than today's 2.
    (64, 256, 2, MAX_ACTIVE_WORKFLOWS),  # A large machine: the runtime's own bound.
])
def test_workflows_at_once_follow_the_budget(cores, ram_gib, gpus, expected):
    config = configuration(cores, ram_gib, gpus)
    active = workflow_max_active(config)
    assert active == expected
    worker, budget = config.phase_resources['worker'], config.budget
    if active > 2:  # Above today's 2, what it admits fits the batch room at each workflow's default width.
        for field in ('cpu_millicores', 'ram_bytes', 'process_slots'):
            room = (getattr(budget.total, field) - getattr(budget.interactive_reserve, field)
                    - getattr(budget.recovery_reserve, field))
            assert active * 4 * getattr(worker, field) <= room


def test_without_a_budget_workflows_at_once_stay_as_today():
    assert workflow_max_active(None) == DEFAULT_ACTIVE_WORKFLOWS == 2
