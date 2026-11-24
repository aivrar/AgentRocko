"""The documented CPU text precision uses existing flags, keeping GPU UNet."""
from agent_rocko.comfy_private_supervisor import ComfyLaunchConfiguration

from .test_comfy_private_supervisor import _supervisor


def test_cpu_component_fp32_choices_do_not_force_fp32_diffusion(tmp_path):
    supervisor, *_ = _supervisor(tmp_path)
    supervisor.configuration = ComfyLaunchConfiguration.from_dict({
        **supervisor.configuration.as_dict(), 'precision': 'fp16',
        'startup_options': {'cpu_vae': True, 'vae_precision': 'fp32', 'text_encoder_precision': 'fp32'}})
    flags = supervisor._command()
    assert '--cpu-vae' in flags and '--fp32-vae' in flags and '--fp32-text-enc' in flags
    assert '--fp16-unet' in flags
    assert '--fp16-vae' not in flags and '--fp16-text-enc' not in flags
