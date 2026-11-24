"""Offload verification covers execution targets and native int8 scale backing."""

import pytest

from .test_omni_actual_placement import model, worker, fake_tensor


@pytest.mark.parametrize("device", ["cuda:7", "disk", None, True])
def test_unadmitted_offload_execution_never_publishes_loaded_state(device):
    loaded = model("cpu", resident="meta")
    loaded._hf_hook.execution_device = device
    runtime = worker(loaded, cpu_mb=1)
    with pytest.raises(RuntimeError, match="execution|admitted|invalid"):
        runtime["_load_model"]()
    assert runtime["_loaded"] is False and runtime["_loaded_placement"] is None


def int8_model(scale_size=20):
    loaded = model("cpu", resident="meta")
    placeholder = loaded.named_parameters()[0][1]
    placeholder.dtype = "torch.int8"
    loaded._hf_hook.execution_device = "cuda:0"
    loaded._hf_hook.weights_map["layer.weight"].dtype = "torch.int8"
    loaded._hf_hook.weights_map["layer.SCB"] = fake_tensor(
        "cpu", scale_size, element_size=4
    )
    return loaded


@pytest.mark.parametrize("defect", ["oversize", "unadmitted", "gpu_resident"])
def test_int8_companion_scale_cannot_escape_cpu_storage_charge(defect):
    loaded = int8_model(400000 if defect == "oversize" else 20)
    if defect != "oversize":
        loaded._hf_hook.weights_map["layer.SCB"].device = (
            "cuda:7" if defect == "unadmitted" else "cuda:0"
        )
    runtime = worker(loaded, cpu_mb=1)
    with pytest.raises(RuntimeError, match="exceed|admitted|residency"):
        runtime["_load_model"]()
    assert runtime["_loaded"] is False


def test_native_int8_scale_is_charged_once_even_when_it_is_also_registered():
    loaded = int8_model()
    scale = loaded._hf_hook.weights_map["layer.SCB"]
    loaded.named_buffers = lambda **kwargs: [("layer.SCB", scale)]
    runtime = worker(loaded, cpu_mb=1)
    runtime["_load_model"]()
    assert runtime["_loaded_placement"]["weight_bytes_by_device"] == {"cpu": 2128}


def test_native_int8_scale_in_known_prefixed_backing_is_not_omitted():
    loaded = int8_model()
    hook = loaded._hf_hook
    Prefix = type("PrefixedDataset", (), {"__module__": "accelerate.utils.offload"})
    backing = Prefix()
    backing.prefix = "outer."
    backing.dataset = {"outer." + key: value for key, value in hook.weights_map.items()}
    hook.weights_map = backing
    runtime = worker(loaded, cpu_mb=1)
    runtime["_load_model"]()
    assert runtime["_loaded_placement"]["weight_bytes_by_device"] == {"cpu": 2128}


def test_int8_scale_in_disk_index_is_refused_without_materializing_it():
    loaded = int8_model()
    Loader = type(
        "OffloadedWeightsLoader", (), {"__module__": "accelerate.utils.offload"}
    )
    backing = Loader()
    backing.state_dict = {"layer.weight": loaded._hf_hook.weights_map["layer.weight"]}
    backing.index = {"layer.SCB": {"safetensors_file": "must-not-read"}}
    loaded._hf_hook.weights_map = backing
    runtime = worker(loaded, cpu_mb=1)
    with pytest.raises(RuntimeError, match="scale|backing"):
        runtime["_load_model"]()
