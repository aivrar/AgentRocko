import pytest
from jsonschema import Draft202012Validator
from agent_rocko.comfy_start_options import startup_options_schema,normalize_startup_options,startup_catalog


def test_published_startup_schema_accepts_every_runtime_choice_and_cpu_threads():
    schema=startup_options_schema()
    Draft202012Validator.check_schema(schema)
    validate=Draft202012Validator(schema).validate
    for group in startup_catalog()['groups']:
        for spec in group['options']:
            choices=([c['value'] for c in spec['choices']] if spec['kind']=='select'
                     else [False,True] if spec['kind']=='boolean' else [spec['min'],spec['max'],spec['default']])
            for choice in choices:
                value={spec['key']:choice}
                assert normalize_startup_options(value)==value
                validate(value)
    assert 'cpu_threads' in schema['properties']


@pytest.mark.parametrize('value',[{'cpu_threads':0},{'cpu_threads':'4'},{'cpu_threads':True},{'unknown':1},{'cpu_threads':1025}])
def test_published_startup_schema_refuses_unknown_or_invalid_controls(value):
    assert list(Draft202012Validator(startup_options_schema()).iter_errors(value))
