import pytest
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.vme_production import build_vme_production_project
from tests.foundation.test_vme_production import _plan


@pytest.mark.parametrize('where,key,value,expected',[
    ('audio_tracks','role','sfx','sound_design'),
    ('shots','motion','slow_drift','pan_left'),
])
def test_invalid_known_choice_names_accepted_recovery_values(tmp_path,where,key,value,expected):
    store=ProductArtifactStore(tmp_path/'artifacts')
    plan=_plan(store)
    plan[where][0][key]=value
    with pytest.raises(ValueError,match='choose one of:') as failure:
        build_vme_production_project(store,plan)
    assert expected in str(failure.value)
