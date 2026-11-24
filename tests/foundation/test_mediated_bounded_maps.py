"""Current workflow catalog and bounded recovery maps cross real tool authority."""
import copy
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_orchestrator_tools import WORKFLOW_FAILURE_RECOVERY
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from .test_mediated_application_services import _specialist_service
from .test_mediated_nested_tool_schema import _definition
from .test_mediated_workflow_tools import _arguments


def definition(schema=None):
    return _definition({'type':'object','additionalProperties':False,
        'properties':{'recovery': schema or WORKFLOW_FAILURE_RECOVERY},'required':['recovery']})


def policy(backups):
    return {'retry_once':True,'fallback_capsules':backups,'minimum_context_tokens':16384,'privacy':'local_only'}


def test_current_catalog_accepts_exact_bounded_backup_mapping():
    catalog=application_service_tool_catalog(_specialist_service('orchestrators.manage',[]),
        principal_id='capsule/rocko',discovery_version=31)
    registry=default_mediated_tool_registry(application_tool_catalog=catalog,discovery_version=31)
    tool=registry.resolve('application.orchestrators.create_workflow','1.0.0')
    arguments={**_arguments('create_workflow'),'policy':{'failure_recovery':policy({'Work:1':['backup-a','backup-b']})}}
    assert tool.definition.validate_arguments(arguments)==arguments
    contract=json.loads((Path(__file__).resolve().parents[2]/'contracts/product/mediated-tool-definition.schema.json').read_text())
    Draft202012Validator(contract).validate(tool.definition.as_dict())


@pytest.mark.parametrize('backups',[{}, {'task':['one','two']}, {str(i):['one'] for i in range(64)}])
def test_map_accepts_empty_and_exact_bounds(backups):
    assert definition().validate_arguments({'recovery':policy(backups)})['recovery']==policy(backups)


@pytest.mark.parametrize('backups',[
    {'task':['same','same']}, {'task':['one']*5}, {'task':[]}, {'task':[1]},
    {str(i):['one'] for i in range(65)}, {'task':{'one':True}},
])
def test_map_rejects_invalid_counts_duplicates_and_values(backups):
    with pytest.raises(ValueError):definition().validate_arguments({'recovery':policy(backups)})


@pytest.mark.parametrize('changes',[{'maxProperties':None},{'maxProperties':65},{'maxProperties':True},
    {'additionalProperties':True},{'properties':{'extra':{'type':'string'}}},{'required':['extra']}])
def test_map_does_not_allow_unbounded_or_mixed_schemas(changes):
    schema=copy.deepcopy(WORKFLOW_FAILURE_RECOVERY)
    child=schema['properties']['fallback_capsules']
    child.update(changes)
    if child.get('maxProperties') is None:child.pop('maxProperties')
    with pytest.raises(ValueError):definition(schema)


def test_unique_numbers_use_json_numeric_equality_after_type_validation():
    numeric=_definition({'type':'object','additionalProperties':False,'properties':{
        'values':{'type':'array','maxItems':4,'uniqueItems':True,'items':{'type':'number'}}},'required':['values']})
    assert numeric.validate_arguments({'values':[1,2.0]})=={'values':[1,2.0]}
    with pytest.raises(ValueError,match='duplicate'):numeric.validate_arguments({'values':[1,1.0]})
    with pytest.raises(ValueError,match='must be number'):numeric.validate_arguments({'values':[1,True]})
