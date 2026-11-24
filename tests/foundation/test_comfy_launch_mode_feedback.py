"""An invalid upstream flag must identify AR's exact accepted memory modes."""
import pytest

from agent_rocko.comfy_private_supervisor import COMFY_VRAM_MODES, ComfyLaunchConfiguration


@pytest.mark.parametrize('rejected', ['gpu', 'normalvram'])
def test_launch_mode_failure_names_accepted_controls_without_accepting_aliases(rejected):
    configuration = dict(instance_id='mode-feedback', port=18388,
        gpu_uuids=['GPU-large-1234'], vram_budget_mb_by_gpu={'GPU-large-1234': 8192},
        cpu_memory_mb=8192, vram_mode=rejected)
    with pytest.raises(ValueError) as error:
        ComfyLaunchConfiguration.from_dict(configuration)
    assert 'vram_mode' in str(error.value)
    assert ', '.join(COMFY_VRAM_MODES) in str(error.value)
    corrected = ComfyLaunchConfiguration.from_dict(dict(configuration,vram_mode='normal'))
    assert corrected.as_dict()['vram_mode'] == 'normal'
