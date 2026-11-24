"""Review supports the same path length accepted by candidate preparation."""
import pytest
from jsonschema import Draft202012Validator

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry
from agent_rocko.harness_request_schemas import harness_request_schemas
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
from .test_mediated_application_services import _specialist_service
from .test_orchestrator_fabric import _fabric


@pytest.mark.parametrize("value, problem", [
    (None, "it is missing"), ("", "it is missing"), (7, "it is int, not text"),
    ("x" * 257, "it is longer than 256 bytes"),
])
def test_an_orchestrator_field_says_which_way_it_is_wrong(value, problem):
    # G7 (Source148): "path must be bounded nonempty text" alone did not say whether path was missing.
    from agent_rocko.application_services import ApplicationServiceError
    from agent_rocko.orchestrator_application_services import _text
    with pytest.raises(ApplicationServiceError) as refused:
        _text(value, "path")
    assert refused.value.message == f"path must be bounded nonempty text: {problem}"


@pytest.mark.parametrize('surface', ['model', 'schema', 'api'])
@pytest.mark.parametrize('action,tool', [('candidate_file','review_file'),
                                        ('candidate_diff','review_diff'),
                                        ('candidate_search','review_search')])
def test_review_accepts_long_preparable_paths(tmp_path, monkeypatch, surface, action, tool):
    path = 'src/' + '/'.join(['segment' * 10] * 8) + '/example.py'
    assert 512 < len(path) < 4096
    arguments = dict(candidate_id='candidate-from-real-receipt', path=path,
                     limit=20 if action == 'candidate_search' else 16384)
    if action == 'candidate_search':
        arguments['query'] = 'needle'
    if surface == 'model':
        version = 26 if action == 'candidate_search' else 1
        registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
            _specialist_service('self_build.manage', []), principal_id='capsule/reviewer',
            discovery_version=version), discovery_version=version)
        definition = registry.resolve('application.self_build.' + tool, '1.0.0').definition
        assert definition.validate_arguments(arguments)['path'] == path
    elif surface == 'schema':
        Draft202012Validator(harness_request_schemas()['self-build-request.schema.json']).validate(
            dict(action=action, **arguments))
    else:
        fabric = _fabric(tmp_path)
        reads = []
        def read(candidate_id, **kwargs):
            reads.append(dict(candidate_id=candidate_id, **kwargs))
            return dict(path=kwargs['path'])
        monkeypatch.setattr(fabric.self_build, action, read)
        services = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
        result = services.invoke('self_build.manage', ApplicationServiceContext('read-long-candidate',
            ApplicationPrincipal.internal('user', ('self-build:manage',))), dict(action=action, **arguments))
        assert result.ok, result.as_dict()
        assert result.result['path'] == path and len(reads) == 1
