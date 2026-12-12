"""A closed research surface must keep fetching available after archive recall."""
from dataclasses import replace

import pytest

from agent_rocko.mediated_context_rollover import CURRENT_CONTEXT_VERSION
from agent_rocko.mediated_model_tools import MediatedModelToolTurnError
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.mediated_backend_tools import MediatedBackendToolCatalog
from agent_rocko.web_page_reader import WebPageReader
from agent_rocko.web_search import WebSearchRunner
from agent_rocko.model_provider import ModelMessage, ModelProviderError, ModelRequest
from agent_rocko.model_request_context import encode_http_model_request, estimate_http_context_tokens
from .test_research_final_answer import research_fixture
from .test_mediated_tool_execution import _turn_runner
from .test_web_page_reader import Pages
from .test_web_search import _Transport, RESULTS_HTML


def setup(tmp_path):
    env, provider, _, _ = research_fixture(tmp_path, [])
    provider.context_tokens=16384
    backend=MediatedBackendToolCatalog((WebPageReader(Pages(occupied=1)).binding(),
        WebSearchRunner(env.broker,transport=_Transport(RESULTS_HTML)).binding()))
    runner,_=_turn_runner(env,provider,default_mediated_tool_registry(include_model_discovery=True,
        backend_tool_catalog=backend,discovery_version=66))
    request=ModelRequest('complete-research',(
        ModelMessage('system','Research the assigned public sources.'),
        ModelMessage('user','Read the next missing source section.'),
        ModelMessage('assistant','Saved source evidence. '+'e'*29000)),
        max_output_tokens=4500,stream=False)
    return runner,provider,request


# Visibility entries the later context versions add on purpose: v36 (the paging guard's counts) and v43 (Source349a:
# the tools the person's latest message names). A saved v33 never had them. Everything else must still match exactly.
ADDED_SINCE_V33={'deferred_known_tool_ids','backtracked_schema_count','schema_fit_candidate_count',
    'native_counter_call_count','named_tool_ids'}


def _expected_v45_from_v33_tool(tool):
    if tool.name != 'context_read_tool_result':
        return tool
    from agent_rocko.model_tool_contracts import ModelToolDefinition
    params = {
        key: ({k: ({**v, 'maximum': 32768} if k == 'limit' else dict(v)) for k, v in val.items()}
              if key == 'properties' else ('offset', 'result') if key == 'required' else val)
        for key, val in tool.parameters.items()
    }
    return ModelToolDefinition(
        name=tool.name,
        description=tool.description.replace('limit up to8192', 'optional limit up to 32768 (default 32768)', 1),
        parameters=params,
        strict=tool.strict,
    )


def assert_same_page_as_v33(new,old):
    """The current version gives the same tools and bindings as a saved v33 (with v45's intentional
    context_read_tool_result limit upgrade), and the same value for every visibility entry v33 had;
    the only difference is exactly the entries added since."""
    from agent_rocko.mediated_context_tools import context_read_definitions
    expected_tools = tuple(_expected_v45_from_v33_tool(tool) for tool in old[0])
    assert new[0] == expected_tools
    expected_bindings = dict(old[1])
    if 'context_read_tool_result' in expected_bindings:
        current_reader = context_read_definitions()[CURRENT_CONTEXT_VERSION]
        expected_bindings['context_read_tool_result'] = replace(
            expected_bindings['context_read_tool_result'],
            tool_version=current_reader.version,
            definition_sha256=current_reader.definition_sha256,
        )
    assert dict(new[1]) == expected_bindings
    assert set(old[2])<=set(new[2]) and set(new[2])-set(old[2])==ADDED_SINCE_V33,set(new[2])^set(old[2])
    if 'context_read_tool_result' in expected_bindings:
        v33_reader = next(t for t in old[0] if t.name == 'context_read_tool_result')
        v45_reader = next(t for t in expected_tools if t.name == 'context_read_tool_result')
        from agent_rocko.mediated_model_tools import context_encoded
        schema_delta = len(context_encoded(v45_reader.as_dict())) - len(context_encoded(v33_reader.as_dict()))
        assert new[2]['schema_bytes'] == old[2]['schema_bytes'] + schema_delta
        changed = sorted(key for key in old[2] if key != 'schema_bytes' and new[2][key] != old[2][key])
    else:
        changed = sorted(key for key in old[2] if new[2][key] != old[2][key])
    assert not changed, changed


@pytest.mark.parametrize('context_read',[False,True])
def test_small_research_surface_remains_complete_without_discovery(tmp_path,context_read):
    runner,provider,request=setup(tmp_path)
    tools,bindings,visibility=runner._turn_catalog(request,request.messages,set(),
        context_read=context_read,context_version=CURRENT_CONTEXT_VERSION,
        complete_research_tools=True)
    expected={'web_read_page','web_search'} | ({'context_read_tool_result'} if context_read else set())
    assert {t.name for t in tools}==expected
    assert set(bindings)==expected
    assert not (set(visibility['hidden_tool_ids'])-{'tool.schema','tool.catalog_page'})
    assert estimate_http_context_tokens(encode_http_model_request(provider.route,
        replace(request,tools=tools)),request.max_output_tokens)<=provider.context_tokens
    assert not provider.requests


@pytest.mark.parametrize('discovery_id',['tool.schema','tool.catalog_page'])
def test_explicit_discovery_requirement_is_respected(tmp_path,discovery_id):
    runner,_,request=setup(tmp_path)
    runner.required_tool_ids=(discovery_id,)
    new=runner._turn_catalog(request,request.messages,set(),context_read=True,
        context_version=CURRENT_CONTEXT_VERSION,complete_research_tools=True)
    old=runner._turn_catalog(request,request.messages,set(),context_read=True,
        context_version=33,complete_research_tools=True)
    assert_same_page_as_v33(new,old)
    assert discovery_id in new[2]['advertised_tool_ids']


def test_insufficient_context_still_refuses_instead_of_hiding_fetch_tools(tmp_path):
    runner,provider,request=setup(tmp_path)
    request=replace(request,messages=(ModelMessage('user','x'*34000),))
    with pytest.raises(ModelProviderError) as error:
        runner._turn_catalog(request,request.messages,set(),context_read=True,
            context_version=CURRENT_CONTEXT_VERSION,complete_research_tools=True)
    assert error.value.code=='context_budget_exhausted' and not provider.requests


def test_saved_v33_keeps_its_discovery_page(tmp_path):
    runner,_,request=setup(tmp_path)
    tools,_,_=runner._turn_catalog(request,request.messages,set(),context_read=True,
        context_version=33,complete_research_tools=True)
    assert {'tool_catalog_page','tool_schema'} <= {t.name for t in tools}


def test_no_change_to_other_role_selector(tmp_path):
    runner,_,request=setup(tmp_path)
    runner.routing_binding=replace(runner.routing_binding,phase='operation.repository-tool.worker')
    new=runner._turn_catalog(request,request.messages,set(),context_read=True,
        context_version=CURRENT_CONTEXT_VERSION)
    old=runner._turn_catalog(request,request.messages,set(),context_read=True,context_version=33)
    assert_same_page_as_v33(new,old)


def test_unknown_promotion_is_still_rejected(tmp_path):
    runner,_,request=setup(tmp_path)
    with pytest.raises(MediatedModelToolTurnError,match='outside the exact routed catalog'):
        runner._turn_catalog(request,request.messages,{'foreign.tool'},context_read=True,
            context_version=CURRENT_CONTEXT_VERSION,complete_research_tools=True)
