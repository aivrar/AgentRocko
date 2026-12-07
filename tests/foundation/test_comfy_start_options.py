import json
import runpy
from pathlib import Path

import pytest

from agent_rocko.comfy_start_options import startup_catalog, startup_args, normalize_startup_options, validate_installed_flags
from agent_rocko.comfy_private_supervisor import ComfyLaunchConfiguration, ComfySupervisorError
from .test_comfy_private_supervisor import _supervisor

ROOT = Path(__file__).resolve().parents[2]


def test_all_guided_choices_parse_with_bundled_comfy_parser(monkeypatch):
    source = ROOT / "engines/comfy/upstream"
    monkeypatch.syspath_prepend(str(source))
    parser = runpy.run_path(str(source / "comfy/cli_args.py"))["parser"]
    for group in startup_catalog()["groups"]:
        for spec in group["options"]:
            values = ([choice["value"] for choice in spec["choices"]] if spec["kind"] == "select"
                      else [False, True] if spec["kind"] == "boolean" else [spec["min"], spec["max"]])
            for value in values:
                flags = startup_args({spec["key"]: value}, "fp16")
                validate_installed_flags(source, flags)
                parser.parse_args(flags)


def test_precision_overrides_replace_preset_without_conflicting_force_flags():
    flags = startup_args({"unet_precision": "fp8_e4m3fn", "vae_precision": "fp32", "text_encoder_precision": "inherit"}, "fp16")
    assert flags == ["--fp8_e4m3fn-unet", "--fp32-vae", "--fp16-text-enc"]
    assert "--force-fp16" not in flags
    assert startup_args({"unet_precision": "inherit"}, "auto") == []
    flags = startup_args({"disable_all_custom_nodes": True})
    assert flags == ["--disable-all-custom-nodes", "--whitelist-custom-nodes", "omni_bridge"]


def test_invalid_numbers_and_unmanaged_policies_are_rejected_before_launch():
    for value in [float("nan"), float("inf"), -1, 129, True, "4"]:
        with pytest.raises(ValueError):
            normalize_startup_options({"reserve_vram": value})
    for value in [64.5, 4097, None]:
        with pytest.raises(ValueError):
            normalize_startup_options({"preview_size": value})
    for key in startup_catalog()["policy"]:
        with pytest.raises(ValueError, match=key):
            normalize_startup_options({key: True})
    assert normalize_startup_options({"reserve_vram": 0, "deterministic": False}) == {"reserve_vram": 0, "deterministic": False}


def test_unsupported_installed_flag_is_a_prelaunch_error(tmp_path):
    supervisor, *_ = _supervisor(tmp_path)
    supervisor.configuration = ComfyLaunchConfiguration.from_dict({**supervisor.configuration.as_dict(), "startup_options": {"cache_policy": "lru_10"}})
    cli = supervisor.source_root / "comfy/cli_args.py"
    cli.parent.mkdir()
    cli.write_text('parser.add_argument("--cache-none")', encoding="utf-8")
    with pytest.raises(ComfySupervisorError, match="cache-lru"):
        supervisor.start()
    assert supervisor.containment.active() == ()


def test_headroom_enforces_budget_floor_and_keeps_larger_explicit_choice(tmp_path, monkeypatch):
    supervisor, *_ = _supervisor(tmp_path)
    gpu = "GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    monkeypatch.setattr("agent_rocko.comfy_private_supervisor.observe_nvidia_devices", lambda: [{"uuid": gpu, "vram_total_mb": 12288}])
    base = {**supervisor.configuration.as_dict(), "gpu_uuids": [gpu], "vram_budget_mb_by_gpu": {gpu: 8192}, "vram_mode": "lowvram"}
    for requested, expected in [(0, 4), (6, 6), (None, 4)]:
        supervisor.configuration = ComfyLaunchConfiguration.from_dict({**base, "startup_options": {"reserve_vram": requested}})
        flags = supervisor._command()
        assert float(flags[flags.index("--reserve-vram") + 1]) == expected
        assert "--offline" in flags and "--disable-api-nodes" not in flags and "--disable-manager-ui" in flags
        assert json.loads(json.dumps(supervisor.configuration.as_dict()))["startup_options"]["reserve_vram"] == requested


def test_source_catalog_has_each_donor_option_or_explicit_policy_disposition():
    reviewed = json.loads((ROOT / "docs/reports/audits/2026-09-26-four-donor/loader-parameter-comparison.json").read_text(encoding="utf-8"))
    catalog = startup_catalog()
    available = {option["key"] for group in catalog["groups"] for option in group["options"]}
    assert available.isdisjoint(catalog["policy"])
    # CPU capacity is an AR-owned launch control, additional to donor flags.
    assert (available - {"cpu_threads"}) | set(catalog["policy"]) == {item["key"] for item in reviewed["comfy_start_options"]}


def test_misplaced_advanced_control_names_the_field_and_supported_recovery():
    with pytest.raises(ValueError) as refused:
        ComfyLaunchConfiguration.from_dict({"cpu_vae": True})
    message = str(refused.value)
    assert "unsupported fields: cpu_vae" in message
    assert "inside startup_options" in message and "start_options" in message


def test_cpu_vae_fp32_override_reaches_the_actual_launch_command(tmp_path):
    supervisor, *_ = _supervisor(tmp_path)
    supervisor.configuration = ComfyLaunchConfiguration.from_dict({
        **supervisor.configuration.as_dict(), "precision": "fp16",
        "startup_options": {"cpu_vae": True, "vae_precision": "fp32"}})
    flags = supervisor._command()
    assert "--cpu-vae" in flags and "--fp32-vae" in flags
    assert "--fp16-unet" in flags and "--fp16-text-enc" in flags
    assert "--fp16-vae" not in flags
