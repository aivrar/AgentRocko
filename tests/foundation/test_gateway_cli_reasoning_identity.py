from types import SimpleNamespace

import pytest

from agent_rocko.chat_activity import model_activity_identity
from agent_rocko.gateway_cli_routes import GatewayCliRoutes, default_routes
from agent_rocko.model_provider import ModelRoute


def test_configured_cli_metadata_distinguishes_effort_without_starting_adapter(tmp_path):
    def forbidden_factory(*args):
        raise AssertionError('Listing configured models must not start an adapter')
    owner = GatewayCliRoutes(tmp_path, installed=lambda transport: True, adapter_factory=forbidden_factory)
    base = dict(default_routes()[1], model='grok-4.7', context_tokens=131072)
    owner.configure([dict(base, id='grok-high', reasoning_effort='high'),
                     dict(base, id='grok-medium', reasoning_effort='medium')])
    rows = owner.configured_model_routes()
    from agent_rocko.model_route_execution import ProductionModelRouteExecutionResolver
    resolver = ProductionModelRouteExecutionResolver(harness=None, model_fleet=None)
    resolver.cli_routes = owner
    display = resolver.model_route_display_metadata()
    assert [(r['route_ref'], display[r['route_ref']]['reasoning_effort'], r['context_tokens']) for r in rows] == [
        ('model-route:cli/grok-high', 'high', 131072),
        ('model-route:cli/grok-medium', 'medium', 131072)]
    assert all('reasoning_effort' not in r for r in rows), 'Strict route inventories keep their shape'
    assert not owner._adapters and not owner._active
    owner.configure([default_routes()[0]])
    # Source315a: no level is set on this route; it sends the one default and the list says so.
    assert resolver.model_route_display_metadata()['model-route:cli/codex']['reasoning_effort'] == 'medium'
    owner.stop()


@pytest.mark.parametrize('private', [False, True])
def test_gateway_progress_forwards_the_executing_adapters_reasoning(tmp_path, private):
    def factory(root, row, log):
        return SimpleNamespace(route=ModelRoute('openai.codex-cli','https://chatgpt.com/cli',
            row['model'],'remote_allowed'), **{'_reasoning_effort' if private else 'reasoning_effort':'high'})
    owner = GatewayCliRoutes(tmp_path, installed=lambda transport: True, adapter_factory=factory)
    owner.configure([dict(default_routes()[0],model='gpt-6.1-sol',reasoning_effort='high')])
    executor = owner.executor('model-route:cli/codex')
    assert model_activity_identity(executor) == {'model':'gpt-6.1-sol','reasoning_effort':'high',
                                                'reasoning_source':'configured','provider_id':'openai.codex-cli'}
    assert not owner._active
    owner.stop()
