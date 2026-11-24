from copy import deepcopy
import json
from pathlib import Path

import jsonschema
import pytest

from agent_rocko.component_packs import validate_component_pack_lock


@pytest.mark.parametrize('engine',['tqllm','magnitude'])
def test_published_contract_accepts_the_existing_native_pack_and_refuses_foreign_layouts(engine):
    root=Path(__file__).resolve().parents[2]
    value=json.loads((root/'config/product/component-packs'/('inference.'+engine+'-linux-x86_64.json')).read_bytes())
    schema=json.loads((root/'contracts/product/component-pack-lock.schema.json').read_bytes())
    validator=jsonschema.Draft202012Validator(schema)
    assert validate_component_pack_lock(value)==value
    validator.validate(value)
    for change in ('foreign-engine','unknown-field','bad-mode','python-activation'):
        other=deepcopy(value)
        if change=='foreign-engine':other['isolated_runtime']['engine']='unreviewed'
        elif change=='unknown-field':other['isolated_runtime']['shell_command']='install latest'
        elif change=='bad-mode':other['isolated_runtime']['archives'][0]['members'][0]['mode']=511
        else:other['activation']='isolated_python_runtime'
        with pytest.raises(jsonschema.ValidationError):validator.validate(other)
