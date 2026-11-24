"""Human recipe control uses real capsule grants and keeps child ownership."""
from dataclasses import replace

import pytest

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceError
from .test_creator_production import production, finish
from .test_orchestrator_fabric import _fabric


def prepared(tmp_path):
    runtime, provider, manager, render, projects, context, request = production(tmp_path)
    owner = replace(context, principal=ApplicationPrincipal.internal('capsule/rocko', context.principal.scopes))
    human = replace(context, principal=ApplicationPrincipal('first-party-ui:owner-test', 'http', context.principal.scopes, True, False))
    fabric = _fabric(tmp_path / 'graph')
    return runtime, provider, manager, render, owner, human, request, fabric


def test_user_reads_and_approves_model_recipe_without_reowning_children(tmp_path):
    runtime, provider, manager, render, owner, human, request, fabric = prepared(tmp_path)
    binding = runtime.binding(fabric=fabric)
    try:
        runtime.start(owner, request)
        first = finish(runtime, owner)
        assert binding.handler(human, {'action': 'list'})['productions'][0]['production_id'] == 'production-one'
        assert binding.handler(human, {'action': 'status', 'production_id': 'production-one'}) == first
        assert not render.calls
        binding.handler(human, {'action': 'approve', 'production_id': 'production-one', 'expected_review_token': first['review_token']})
        assert finish(runtime, owner)['state'] == 'completed'
        assert render.calls[0]['owner_id'] == 'capsule/rocko'
        row = runtime.store.load('production:production-one').document
        assert row['owner_id'] == 'capsule/rocko'
        assert row['approved_review']['approved_by'] == human.principal.principal_id
        batch = runtime.speech.store.load('speech-batch:'+row['receipts']['speech_request']['batch_id']).document
        assert batch['owner_id'] == 'capsule/rocko'
        with pytest.raises(ApplicationServiceError, match='not found'):
            binding.handler(human, request)  # Start cannot adopt another owner's identity.
        assert len(render.calls) == 1 and len(provider.jobs) == 2
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()


def test_read_grant_never_controls_and_revocation_hides_saved_recipe(tmp_path):
    runtime, provider, manager, render, owner, human, request, fabric = prepared(tmp_path)
    observer = replace(human, principal=ApplicationPrincipal.internal('observer', human.principal.scopes))
    fabric.grant_visibility(grant_id='observer-read', subject_capsule_id='rocko', grantee_kind='user',
        grantee_id='observer', scope_kind='capsule', scope_id='rocko', permissions=['read_content'],
        expires_at_ns=None, command_id='observer-read')
    binding = runtime.binding(fabric=fabric)
    try:
        runtime.start(owner, request)
        first = finish(runtime, owner)
        assert binding.handler(observer, {'action': 'status', 'production_id': 'production-one'}) == first
        for action in ('approve', 'resume', 'cancel', 'forget'):
            with pytest.raises(ApplicationServiceError, match='not found'):
                binding.handler(observer, {'action': action, 'production_id': 'production-one'})
        assert not render.calls and len(provider.jobs) == 2
        fabric.revoke_visibility(grant_id='observer-read', command_id='revoke-observer')
        assert binding.handler(observer, {'action': 'list'})['productions'] == []
        with pytest.raises(ApplicationServiceError, match='not found'):
            binding.handler(observer, {'action': 'status', 'production_id': 'production-one'})
        with pytest.raises(ApplicationServiceError, match='not found'):
            runtime.binding().handler(human, {'action': 'status', 'production_id': 'production-one'})
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()


def test_human_cancel_preserves_saved_speech_owner_and_cleans_only_owned_worker(tmp_path):
    runtime, provider, manager, render, owner, human, request, fabric = prepared(tmp_path)
    provider.hold = True
    try:
        runtime.start(owner, request)
        assert provider.entered.wait(10)
        runtime.binding(fabric=fabric).handler(human, {'action': 'cancel', 'production_id': 'production-one'})
        result = finish(runtime, owner)
        assert result['state'] == 'paused'
        assert not runtime.speech.status(result['receipts']['speech_request']['batch_id'], 'capsule/rocko')['active']
        assert manager.workers == {manager.shared} and not render.calls
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()


def test_other_model_and_unknown_user_cannot_borrow_recipe_identity(tmp_path):
    runtime, provider, manager, render, owner, human, request, fabric = prepared(tmp_path)
    binding = runtime.binding(fabric=fabric)
    try:
        runtime.start(owner, request)
        finish(runtime, owner)
        for actor in ('capsule/other', 'unknown'):
            other = replace(human, principal=ApplicationPrincipal.internal(actor, human.principal.scopes))
            assert binding.handler(other, {'action': 'list'})['productions'] == []
            for action in ('status', 'resume', 'cancel', 'approve', 'forget'):
                with pytest.raises(ApplicationServiceError, match='not found'):
                    binding.handler(other, {'action': action, 'production_id': 'production-one'})
        assert not render.calls and len(provider.jobs) == 2
    finally:
        runtime.shutdown()
        runtime.speech.shutdown()
