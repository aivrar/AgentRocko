"""ACE must not reserve a multi-GPU plan its actual native loader ignores."""
from copy import deepcopy
import pytest
from agent_rocko.omni_placement import analyze_omni_placement
from agent_rocko.omni_private_worker import OmniWorkerLaunchConfiguration

GPU_A = "GPU-11111111-1111-1111-1111-111111111111"
GPU_B = "GPU-22222222-2222-2222-2222-222222222222"

def plan(mode="single", *, mapped=False, all_gpus=False, cpu=False):
    return analyze_omni_placement(
        model="ace_step", variant="ace-xl-turbo", placement_family="component_split",
        estimated_vram_mb=12000, legacy_device=None,
        placement={"mode":mode,"primary_device":GPU_A,"eligible_devices":[GPU_A,GPU_B],
            "reserve_mb":1000,"require_all":all_gpus,
            "component_map":{"diffusion":GPU_A,"vae":GPU_B} if mapped else {},
            "allow_cpu":cpu,"cpu_memory_mb":16000 if cpu else 0},
        devices=[{"id":"cuda:0","uuid":GPU_A,"vram_free_mb":24000},
                 {"id":"cuda:1","uuid":GPU_B,"vram_free_mb":10000}],
        available_worker_memory_mb=32000)

def launch(value):
    return OmniWorkerLaunchConfiguration(instance_id="ace-boundary", engine_id="ace_step",
        variant_id="ace-xl-turbo",port=18400,placement_plan=value)

@pytest.mark.parametrize("mode,mapped", [("auto",False),("manual",True)])
def test_ace_unimplemented_split_refused_at_plan_and_launch(mode,mapped):
    result=plan(mode,mapped=mapped,all_gpus=True)
    assert result["valid"] is False
    assert any("single GPU" in reason for reason in result["blockers"])
    # A stale/externally reconstructed plan cannot bypass the launch boundary.
    stale=deepcopy(result)
    stale.update(valid=True,blockers=[])
    with pytest.raises(ValueError,match="single GPU"):
        launch(stale)

@pytest.mark.parametrize("mode,cpu", [("single",False),("auto",False),("single",True)])
def test_ace_single_gpu_and_bounded_cpu_offload_still_admitted(mode,cpu):
    result=plan(mode,cpu=cpu)
    assert result["valid"] is True
    assert len(result["gpu_pool"])==1
    assert launch(result).placement_plan["allow_cpu"] is cpu
