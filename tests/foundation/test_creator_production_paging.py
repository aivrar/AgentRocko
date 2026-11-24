"""Production lists remain bounded and reachable past other owners' records."""
from dataclasses import replace

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceError
from agent_rocko.creator_production import SCHEMA
from .test_creator_production import production


def add(runtime, ident, owner):
    runtime.store.create('production:' + ident, {'production_id': ident, 'owner_id': owner,
        'project': {'kind': 'named', 'name': ident}, 'state': 'completed', 'stage': 'render',
        'receipts': {}, 'failure': None, 'review': None, 'review_token': None},
        document_schema=SCHEMA, document_schema_version=1, command_id='create-' + ident)


def test_owner_index_and_paging_do_not_hide_records_after_first_hundred(tmp_path):
    runtime, provider, manager, render, projects, context, _ = production(tmp_path)
    try:
        for i in range(101):
            add(runtime, f'a-foreign-{i:03}', 'other-owner')
        for i in range(3):
            add(runtime, f'z-owned-{i}', context.principal.principal_id)
        binding = runtime.binding()
        first = binding.handler(context, {'action': 'list', 'limit': 2})
        assert [row['production_id'] for row in first['productions']] == ['z-owned-0', 'z-owned-1']
        assert first['next_cursor'] == 'production:z-owned-1'
        last = binding.handler(context, {'action': 'list', 'limit': 2, 'after_document_id': first['next_cursor']})
        assert [row['production_id'] for row in last['productions']] == ['z-owned-2']
        assert last['next_cursor'] is None
        assert not provider.jobs and not render.calls
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()


def test_delegated_human_can_page_empty_scan_without_seeing_unauthorized_projects(tmp_path):
    runtime, _, _, _, _, context, _ = production(tmp_path)
    class Grants:
        def capsule_permission_allowed(self, *, principal_id, capsule_id, permission):
            return principal_id == 'user' and capsule_id == 'mine'
    human = replace(context, principal=ApplicationPrincipal.internal('user', context.principal.scopes))
    try:
        add(runtime, 'a-secret', 'capsule/other')
        add(runtime, 'z-visible', 'capsule/mine')
        binding = runtime.binding(fabric=Grants())
        first = binding.handler(human, {'action': 'list', 'limit': 1})
        assert first['productions'] == [] and first['next_cursor']
        last = binding.handler(human, {'action': 'list', 'limit': 1, 'after_document_id': first['next_cursor']})
        assert [row['production_id'] for row in last['productions']] == ['z-visible']
        assert last['next_cursor'] is None
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()


def test_full_page_uses_existing_store_limit_and_exposes_remaining_record(tmp_path):
    runtime, _, _, _, _, context, _ = production(tmp_path)
    try:
        for i in range(101):
            add(runtime, f'owned-{i:03}', context.principal.principal_id)
        binding = runtime.binding()
        first = binding.handler(context, {'action': 'list'})
        assert len(first['productions']) == 100 and first['next_cursor']
        last = binding.handler(context, {'action': 'list', 'after_document_id': first['next_cursor']})
        assert [row['production_id'] for row in last['productions']] == ['owned-100']
        assert last['next_cursor'] is None
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()


@pytest.mark.parametrize('limit', [0, 101, True, '10'])
def test_invalid_page_size_does_not_start_work(tmp_path, limit):
    runtime, provider, _, render, _, context, _ = production(tmp_path)
    try:
        with pytest.raises(ApplicationServiceError, match='limit'):
            runtime.binding().handler(context, {'action': 'list', 'limit': limit})
        assert not provider.jobs and not render.calls
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()
