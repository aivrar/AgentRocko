"""Closed Comfy startup controls adapted from Omni Studio, with AR policy."""
from __future__ import annotations

import ast
import math
from copy import deepcopy
from pathlib import Path
from collections.abc import Mapping


def startup_catalog():
    groups = deepcopy(_GROUPS)
    for group in groups:
        for option in group["options"]:
            option.pop("flag", None)
            option.pop("omit_default", None)
            for choice in option.get("choices", []):
                choice.pop("args", None)
    return {"groups": groups, "policy": dict(POLICY)}


def startup_options_schema():
    """Publish the same closed typed options used by runtime and guided UI."""
    properties = {}
    for group in _GROUPS:
        for spec in group["options"]:
            kind = spec["kind"]
            if kind == "select":
                schema = {"enum": [choice["value"] for choice in spec["choices"]]}
            elif kind == "boolean":
                schema = {"type": "boolean"}
            else:
                schema = {"type": [kind, "null"] if spec["default"] is None else kind,
                          "minimum": spec["min"], "maximum": spec["max"]}
            properties[spec["key"]] = {**schema, "description": spec["description"]}
    return {"type": "object", "maxProperties": 32, "additionalProperties": False,
            "properties": properties}


def normalize_startup_options(value):
    if not isinstance(value, Mapping) or len(value) > 32:
        raise ValueError("Comfy startup_options must be a bounded object")
    specs = {spec["key"]: spec for group in _GROUPS for spec in group["options"]}
    result = {}
    for key, selected in value.items():
        if key in POLICY:
            raise ValueError(f"{key}: {POLICY[key]}")
        if key not in specs:
            raise ValueError(f"Unsupported Comfy startup option: {key}")
        spec = specs[key]
        kind = spec["kind"]
        if kind == "boolean":
            if type(selected) is not bool:
                raise ValueError(f"{key} must be boolean")
        elif kind == "select":
            if not isinstance(selected, str) or selected not in {c["value"] for c in spec["choices"]}:
                raise ValueError(f"{key} is unsupported")
        elif selected is not None:
            if (isinstance(selected, bool) or not isinstance(selected, (int, float))
                    or not math.isfinite(selected) or not spec["min"] <= selected <= spec["max"]
                    or (kind == "integer" and isinstance(selected, float) and not selected.is_integer())):
                raise ValueError(f"{key} must be a finite {kind} within {spec['min']}..{spec['max']}")
            if kind == "integer":
                selected = int(selected)
        elif spec["default"] is not None:
            raise ValueError(f"{key} does not accept null")
        # Keep explicit choices, including false and zero, for review/round-trip.
        result[key] = selected
    return result


def startup_args(options, precision="auto"):
    selected = normalize_startup_options(options)
    argv = []
    for group in _GROUPS:
        for spec in group["options"]:
            key = spec["key"]
            if key not in selected or key in {"unet_precision", "vae_precision", "text_encoder_precision", "cpu_threads"}:
                continue
            value = selected[key]
            if spec["kind"] == "boolean":
                if value:
                    argv.append(spec["flag"])
                    if key == "disable_all_custom_nodes":
                        argv.extend(("--whitelist-custom-nodes", "omni_bridge"))
            elif spec["kind"] == "select":
                argv.extend(next(c["args"] for c in spec["choices"] if c["value"] == value))
            elif value is not None and not (spec.get("omit_default") and value == spec["default"]):
                argv.extend((spec["flag"], str(value)))
    # Per-component flags avoid --force-fp16 reasserting a different UNet type
    # after upstream argument parsing. Explicit overrides win over the preset.
    for key, suffix in (("unet_precision", "unet"), ("vae_precision", "vae"), ("text_encoder_precision", "text-enc")):
        value = selected.get(key, "inherit")
        if value == "inherit":
            value = precision
        if value != "auto":
            argv.append(f"--{value}-{suffix}")
    return argv


def validate_installed_flags(source_root, flags):
    """Inspect the qualified parser without importing Torch or starting Comfy."""
    path = Path(source_root) / "comfy" / "cli_args.py"
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 256 * 1024:
        raise ValueError("Installed Comfy option parser is unavailable or invalid")
    tree = ast.parse(path.read_text(encoding="utf-8"))
    supported = {arg.value for node in ast.walk(tree)
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "add_argument"
                 for arg in node.args if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value.startswith("--")}
    missing = sorted({flag for flag in flags if flag.startswith("--")} - supported)
    if missing:
        raise ValueError("Installed Comfy does not support requested flags: " + ", ".join(missing))

_GROUPS = [{'name': 'CPU resources',
  'options': [{'key': 'cpu_threads', 'label': 'CPU worker threads', 'kind': 'integer',
               'default': None, 'min': 1, 'max': 1024, 'step': 1,
               'description': 'Reserve CPU capacity for this worker before it starts. Use multiple threads for CPU decoding or offload computation. Admission checks available capacity; the maximum accepted is the host usable background CPU count. Larger values are refused before start. Background affinity retains host headroom. Unset preserves the existing one-thread GPU worker.'}]},
 {'name': 'Memory & caching',
  'options': [{'key': 'cache_policy',
               'label': 'Cache policy',
               'kind': 'select',
               'default': 'auto',
               'description': 'LRU bounds cached results; RAM-pressure modes release entries when system free RAM '
                              'is low. Caches share the instance RAM/VRAM budget.',
               'choices': [{'value': 'auto', 'label': 'Automatic', 'args': []},
                           {'value': 'classic', 'label': 'Classic / aggressive', 'args': ['--cache-classic']},
                           {'value': 'lru_10', 'label': 'LRU - 10 results', 'args': ['--cache-lru', '10']},
                           {'value': 'lru_50', 'label': 'LRU - 50 results', 'args': ['--cache-lru', '50']},
                           {'value': 'lru_100', 'label': 'LRU - 100 results', 'args': ['--cache-lru', '100']},
                           {'value': 'ram_auto', 'label': 'RAM pressure - automatic', 'args': ['--cache-ram']},
                           {'value': 'ram_4',
                            'label': 'RAM pressure - 4 GB headroom',
                            'args': ['--cache-ram', '4']},
                           {'value': 'ram_8',
                            'label': 'RAM pressure - 8 GB headroom',
                            'args': ['--cache-ram', '8']},
                           {'value': 'none', 'label': 'No cache', 'args': ['--cache-none']}]},
              {'key': 'reserve_vram',
               'label': 'GPU headroom (GiB)',
               'kind': 'number',
               'default': None,
               'min': 0,
               'max': 128,
               'step': 0.25,
               'flag': '--reserve-vram',
               'description': 'Leave GPU memory for other software. AR also enforces at least the headroom '
                              'implied by the reserved GPU budget; this control does not change the reservation.'},
              {'key': 'async_offload',
               'label': 'Async weight offload',
               'kind': 'select',
               'default': 'auto',
               'description': 'Control asynchronous model offloading.',
               'choices': [{'value': 'auto', 'label': 'Automatic', 'args': []},
                           {'value': 'enabled', 'label': 'Enabled', 'args': ['--async-offload']},
                           {'value': 'disabled', 'label': 'Disabled', 'args': ['--disable-async-offload']}]},
              {'key': 'dynamic_vram',
               'label': 'Dynamic VRAM',
               'kind': 'select',
               'default': 'auto',
               'description': "Override ComfyUI's platform default.",
               'choices': [{'value': 'auto', 'label': 'Automatic', 'args': []},
                           {'value': 'enabled', 'label': 'Enabled', 'args': ['--enable-dynamic-vram']},
                           {'value': 'disabled', 'label': 'Disabled', 'args': ['--disable-dynamic-vram']}]},
              {'key': 'mmap_mode',
               'label': 'Model file mmap',
               'kind': 'select',
               'default': 'auto',
               'description': 'Control memory-mapped checkpoint loading.',
               'choices': [{'value': 'auto', 'label': 'Automatic', 'args': []},
                           {'value': 'torch', 'label': 'mmap Torch files', 'args': ['--mmap-torch-files']},
                           {'value': 'disabled',
                            'label': 'Disable safetensors mmap',
                            'args': ['--disable-mmap']}]},
              {'key': 'disable_smart_memory',
               'label': 'Aggressive RAM offload',
               'kind': 'boolean',
               'default': False,
               'flag': '--disable-smart-memory',
               'description': 'Offload models to regular RAM instead of retaining them in VRAM.'}]},
 {'name': 'Component precision',
  'options': [{'key': 'unet_precision',
               'label': 'Diffusion model / UNet',
               'kind': 'select',
               'default': 'inherit',
               'description': 'Override the main precision preset for the diffusion model.',
               'choices': [{'value': 'inherit', 'label': 'Inherit preset', 'args': []},
                           {'value': 'fp64', 'label': 'fp64', 'args': ['--fp64-unet']},
                           {'value': 'fp32', 'label': 'fp32', 'args': ['--fp32-unet']},
                           {'value': 'bf16', 'label': 'bf16', 'args': ['--bf16-unet']},
                           {'value': 'fp16', 'label': 'fp16', 'args': ['--fp16-unet']},
                           {'value': 'fp8_e4m3fn', 'label': 'fp8 e4m3fn', 'args': ['--fp8_e4m3fn-unet']},
                           {'value': 'fp8_e5m2', 'label': 'fp8 e5m2', 'args': ['--fp8_e5m2-unet']},
                           {'value': 'fp8_e8m0fnu', 'label': 'fp8 e8m0fnu', 'args': ['--fp8_e8m0fnu-unet']}]},
              {'key': 'vae_precision',
               'label': 'VAE precision',
               'kind': 'select',
               'default': 'inherit',
               'description': 'Override VAE precision. For CPU VAE use fp32; inheriting an fp16 preset also forces FP16 on CPU and can be very slow.',
               'choices': [{'value': 'inherit', 'label': 'Inherit preset', 'args': []},
                           {'value': 'fp32', 'label': 'fp32', 'args': ['--fp32-vae']},
                           {'value': 'bf16', 'label': 'bf16', 'args': ['--bf16-vae']},
                           {'value': 'fp16', 'label': 'fp16 (may cause black images)', 'args': ['--fp16-vae']}]},
              {'key': 'text_encoder_precision',
               'label': 'Text encoder precision',
               'kind': 'select',
               'default': 'inherit',
               'description': 'Override CLIP/text-encoder precision. For CPU routing consider fp32; an fp16 preset also forces FP16 on CPU. Choose a precision supported by the host and model.',
               'choices': [{'value': 'inherit', 'label': 'Inherit preset', 'args': []},
                           {'value': 'fp32', 'label': 'fp32', 'args': ['--fp32-text-enc']},
                           {'value': 'bf16', 'label': 'bf16', 'args': ['--bf16-text-enc']},
                           {'value': 'fp16', 'label': 'fp16', 'args': ['--fp16-text-enc']},
                           {'value': 'fp8_e4m3fn', 'label': 'fp8 e4m3fn', 'args': ['--fp8_e4m3fn-text-enc']},
                           {'value': 'fp8_e5m2', 'label': 'fp8 e5m2', 'args': ['--fp8_e5m2-text-enc']}]},
              {'key': 'cpu_vae',
               'label': 'Run VAE on CPU',
               'kind': 'boolean',
               'default': False,
               'flag': '--cpu-vae',
               'description': 'Save VRAM by moving VAE execution to the CPU.'},
              {'key': 'fp16_intermediates',
               'label': 'fp16 intermediates (experimental)',
               'kind': 'boolean',
               'default': False,
               'flag': '--fp16-intermediates',
               'description': 'Use fp16 tensors between nodes instead of fp32.'}]},
 {'name': 'Attention & performance',
  'options': [{'key': 'attention',
               'label': 'Cross-attention backend',
               'kind': 'select',
               'default': 'auto',
               'description': 'Force a supported attention implementation.',
               'choices': [{'value': 'auto', 'label': 'Automatic', 'args': []},
                           {'value': 'split',
                            'label': 'Split (--use-split-cross-attention)',
                            'args': ['--use-split-cross-attention']},
                           {'value': 'quad',
                            'label': 'Sub-quadratic (--use-quad-cross-attention)',
                            'args': ['--use-quad-cross-attention']},
                           {'value': 'pytorch',
                            'label': 'PyTorch (--use-pytorch-cross-attention)',
                            'args': ['--use-pytorch-cross-attention']},
                           {'value': 'sage',
                            'label': 'SageAttention (--use-sage-attention)',
                            'args': ['--use-sage-attention']},
                           {'value': 'flash',
                            'label': 'FlashAttention (--use-flash-attention)',
                            'args': ['--use-flash-attention']}]},
              {'key': 'cuda_malloc',
               'label': 'cudaMallocAsync',
               'kind': 'select',
               'default': 'auto',
               'description': 'Override the CUDA allocator default.',
               'choices': [{'value': 'auto', 'label': 'Automatic', 'args': []},
                           {'value': 'enabled', 'label': 'Enabled', 'args': ['--cuda-malloc']},
                           {'value': 'disabled', 'label': 'Disabled', 'args': ['--disable-cuda-malloc']}]},
              {'key': 'attention_upcast',
               'label': 'Attention upcasting',
               'kind': 'select',
               'default': 'auto',
               'description': 'Force or suppress attention upcasting.',
               'choices': [{'value': 'auto', 'label': 'Automatic', 'args': []},
                           {'value': 'force', 'label': 'Force upcast', 'args': ['--force-upcast-attention']},
                           {'value': 'disabled', 'label': 'Never upcast', 'args': ['--dont-upcast-attention']}]},
              {'key': 'disable_xformers',
               'label': 'Disable xFormers',
               'kind': 'boolean',
               'default': False,
               'flag': '--disable-xformers',
               'description': 'Use another attention implementation even when xFormers is installed.'},
              {'key': 'enable_triton_backend',
               'label': 'Enable Triton backend',
               'kind': 'boolean',
               'default': False,
               'flag': '--enable-triton-backend',
               'description': 'Enable the optional comfy-kitchen Triton backend.'},
              {'key': 'force_channels_last',
               'label': 'Channels-last tensors',
               'kind': 'boolean',
               'default': False,
               'flag': '--force-channels-last',
               'description': 'Force channels-last inference format.'},
              {'key': 'force_non_blocking',
               'label': 'Force non-blocking operations',
               'kind': 'boolean',
               'default': False,
               'flag': '--force-non-blocking',
               'description': 'May improve performance on some non-NVIDIA systems.'},
              {'key': 'fast',
               'label': 'Experimental fast features',
               'kind': 'boolean',
               'default': False,
               'flag': '--fast',
               'description': 'Opt in to all upstream fast features. May reduce quality or stability; leave off '
                              'for dependable output.'},
              {'key': 'deterministic',
               'label': 'Deterministic algorithms',
               'kind': 'boolean',
               'default': False,
               'flag': '--deterministic',
               'description': 'Prefer slower deterministic PyTorch algorithms where available.'}]},
 {'name': 'Server behavior',
  'options': [{'key': 'preview_size',
               'label': 'Preview maximum size',
               'kind': 'integer',
               'default': 512,
               'min': 64,
               'max': 4096,
               'step': 64,
               'flag': '--preview-size',
               'omit_default': True,
               'description': 'Maximum sampler preview dimension in pixels.'},
              {'key': 'verbose',
               'label': 'Log level',
               'kind': 'select',
               'default': 'INFO',
               'description': 'ComfyUI process logging verbosity.',
               'choices': [{'value': 'DEBUG', 'label': 'Debug', 'args': ['--verbose', 'DEBUG']},
                           {'value': 'INFO', 'label': 'Info', 'args': []},
                           {'value': 'WARNING', 'label': 'Warning', 'args': ['--verbose', 'WARNING']},
                           {'value': 'ERROR', 'label': 'Error', 'args': ['--verbose', 'ERROR']},
                           {'value': 'CRITICAL', 'label': 'Critical', 'args': ['--verbose', 'CRITICAL']}]},
              {'key': 'disable_metadata',
               'label': 'Do not save prompt metadata',
               'kind': 'boolean',
               'default': False,
               'flag': '--disable-metadata',
               'description': 'Exclude workflow/prompt metadata from generated files.'},
              {'key': 'disable_all_custom_nodes',
               'label': 'Custom-node safe mode',
               'kind': 'boolean',
               'default': False,
               'flag': '--disable-all-custom-nodes',
               'description': 'Disable optional custom nodes while preserving the required AR Omni bridge.'}]}]

POLICY = {'supports_fp8_compute': 'Hardware support is detected by the engine; AR does not fabricate FP8 capability.',
 'max_upload_size': 'AR stages authenticated artifacts with its own byte limits; the private upload cap stays 100 '
                    'MiB.',
 'hashing': 'SHA-256 remains the identity algorithm for AR and private file comparisons.',
 'manager_ui': 'AR owns component lifecycle; the built-in Manager is not enabled and its private UI is disabled.',
 'disable_api_nodes': 'Always enabled: hosted requests use AR provider permissions, not unrestricted Comfy API '
                      'nodes.',
 'multi_user': 'AR principal/grant ownership replaces a second independent user store.',
 'enable_assets': 'AR owns the media index; no duplicate background asset scanner.',
 'compress_responses': 'Local private transport keeps its uncompressed default.'}
