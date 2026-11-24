"""imgfix4 (road line 4, after vme-media-54): the lead's image words follow the setting "A worker's image tool starts
ComfyUI when none is running" (on: the worker's tool starts it, so Rocko plans the one step and starts nothing; off:
the words as before), through the real models.fleet binding that builds them and cli.py's own reader of the setting
over a real HarnessSettingsStore; and comfy.manage start's refusals for a missing field and a port outside the pool
are AR's own words, through the real comfy.manage service (no Python error text reaches a model)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from agent_rocko import cli as cli_module
from agent_rocko.component_application_services import (IMAGE_WORKER_SELF_START_WORDS, IMAGE_WORKER_WORDS,
                                                         build_component_application_service_bindings)
from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from agent_rocko.comfy_private_supervisor import (COMFY_DEFAULT_PORT_MAX, COMFY_DEFAULT_PORT_MIN,
                                                 ComfyLaunchConfiguration)
from agent_rocko.harness_settings import HarnessSettingsStore
from agent_rocko.optional_components import OptionalComponentStateAuthority

from .test_comfy_start_takes_free_gpu import _cards, _manage
from .test_component_application_services import _catalog
from .test_planfix1_worker_images import REFS


def _guidance(tmp_path, gateway, reader=None):
    """The real models.fleet binding's short routes view, with one route marked worker_images and cli.py's own
    reader of the setting over `gateway`'s settings root (or `reader` itself)."""
    routes = [{"route_ref": ref, "provider_id": "p", "model": "m"} for ref in REFS]
    resolver = SimpleNamespace(configured_model_routes=lambda: routes, route_statuses=lambda: [],
                               endpoint_pool_error=None)
    binding = {item.capability_id: item for item in build_component_application_service_bindings(
        OptionalComponentStateAuthority(tmp_path / "state", catalog=_catalog()), model_route_resolver=resolver,
        image_worker_routes=lambda: frozenset({REFS[0]}),
        worker_comfy_starts=reader or (lambda: cli_module._worker_comfy_starts(gateway)))}["models.fleet"]
    context = ApplicationServiceContext("imgfix4", ApplicationPrincipal.internal("capsule/rocko", ("models:read",)))
    return binding.handler(context, {"action": "routes"})["guidance"]


def _settings_root(tmp_path, value):
    """A real settings store with the setting as given (None: never saved, the default)."""
    root = tmp_path / "settings"
    store = HarnessSettingsStore(root)
    if value is not None:
        current = store.snapshot()
        store.save({**current["settings"], "worker_image_starts_comfy": value}, expected_revision=current["revision"],
                   command_id="imgfix4-test", actor_id="user")
    return SimpleNamespace(root=root)


@pytest.mark.parametrize("value", [None, True])
def test_with_the_setting_on_rocko_plans_the_one_step_and_starts_nothing(tmp_path, value):
    words = _guidance(tmp_path, _settings_root(tmp_path, value))
    assert words.endswith(IMAGE_WORKER_SELF_START_WORDS)
    assert "ONE worker step" in words and "starts ComfyUI itself when none is running" in words
    assert "Do not start ComfyUI first" in words
    assert "the worker cannot start it" not in words and "start ComfyUI before that step" not in words


def test_with_the_setting_off_the_words_are_as_before(tmp_path):
    words = _guidance(tmp_path, _settings_root(tmp_path, False))
    assert words.endswith(IMAGE_WORKER_WORDS) and "start ComfyUI before that step" in words
    assert IMAGE_WORKER_SELF_START_WORDS not in words


def test_an_unreadable_setting_or_no_reader_reads_as_off(tmp_path):
    assert _guidance(tmp_path, None).endswith(IMAGE_WORKER_WORDS)  # No settings owner composed.
    broken = SimpleNamespace(root=tmp_path / "not-a-dir" / "\0")  # The store can't be read.
    assert _guidance(tmp_path / "b", broken).endswith(IMAGE_WORKER_WORDS)

    def raises():
        raise OSError("settings unreadable")
    assert _guidance(tmp_path / "c", None, reader=raises).endswith(IMAGE_WORKER_WORDS)  # The binding's own guard.


def _refusal(manage, configuration):
    result = manage({"action": "start", "dry_run": True, "configuration": configuration})
    assert not result.ok, result.as_dict()
    error = result.as_dict()["error"]
    return error["code"], error["message"]


@pytest.mark.parametrize("configuration, missing", [
    ({"cpu_memory_mb": 8192}, "instance_id and port"),
    ({"instance_id": "imgfix4"}, "port"),
    ({"port": 18390, "vram_mode": "cpu"}, "instance_id"),
])
def test_a_start_missing_a_required_field_is_refused_naming_it(tmp_path, monkeypatch, configuration, missing):
    manage, directory = _manage(tmp_path, monkeypatch, _cards())
    code, words = _refusal(manage, configuration)
    assert code == "comfy.invalid_request"
    assert words.startswith("Comfy launch configuration is missing " + missing + ":")
    assert f"{COMFY_DEFAULT_PORT_MIN}-{COMFY_DEFAULT_PORT_MAX}" in words and "start_options" in words
    assert "__init__" not in words and "positional" not in words and directory.started == []


@pytest.mark.parametrize("configuration", [
    {"gpu_uuids": 7}, {"vram_budget_mb_by_gpu": [1, 2]}, {"startup_options": "fast"}])
def test_a_wrong_kind_of_list_or_object_is_refused_in_ar_words(tmp_path, monkeypatch, configuration):
    manage, _ = _manage(tmp_path, monkeypatch, _cards())
    code, words = _refusal(manage, {"instance_id": "imgfix4", "port": 18390, **configuration})
    assert code == "comfy.invalid_request" and words.startswith("Comfy ")
    assert "object is not iterable" not in words and "dictionary update" not in words


@pytest.mark.parametrize("port", [3000, COMFY_DEFAULT_PORT_MIN - 1, COMFY_DEFAULT_PORT_MAX + 1])
def test_a_port_outside_the_pool_is_refused_naming_the_pool_that_start_options_lists(tmp_path, monkeypatch, port):
    manage, directory = _manage(tmp_path, monkeypatch, _cards())
    code, words = _refusal(manage, {"instance_id": "imgfix4", "port": port, "vram_mode": "cpu"})
    assert code == "comfy.invalid_request"
    assert words == (f"Comfy port {port} is outside AR's managed private pool {COMFY_DEFAULT_PORT_MIN}-"
                     f"{COMFY_DEFAULT_PORT_MAX}; choose a free port in it (action=start_options lists the pool).")
    options = manage({"action": "start_options"})
    assert options.ok and options.result["port_pool"] == {"first": COMFY_DEFAULT_PORT_MIN,
                                                          "last": COMFY_DEFAULT_PORT_MAX}
    assert directory.started == []


# Fix round 1 -----------------------------------------------------------------------------------------------------

def test_with_no_card_free_a_start_missing_its_fields_is_still_refused_naming_them(tmp_path, monkeypatch):
    manage, directory = _manage(tmp_path, monkeypatch, _cards(big_free=500, small_free=500))  # No card has room.
    code, words = _refusal(manage, {"cpu_memory_mb": 8192})
    assert code == "comfy.invalid_request"  # Not comfy.no_gpu_free: the shape is checked before the card choice.
    assert words.startswith("Comfy launch configuration is missing instance_id and port:")
    assert directory.started == []


@pytest.mark.parametrize("configuration", [
    {"gpu_uuids": [[]]}, {"gpu_uuids": [{"a": 1}]}, {"gpu_uuids": ["not-a-card"]},
    {"gpu_uuids": "GPU-1"}, {"vram_budget_mb_by_gpu": {"not-a-card": 100}},
    {"vram_budget_mb_by_gpu": {"GPU-1": "lots"}}, {"vram_budget_mb_by_gpu": {"GPU-1": 0}},
])
def test_every_entry_is_checked_before_anything_hashes_it(tmp_path, monkeypatch, configuration):
    manage, directory = _manage(tmp_path, monkeypatch, _cards())
    code, words = _refusal(manage, {"instance_id": "imgfix4", "port": 18390, **configuration})
    assert code == "comfy.invalid_request"
    assert "unhashable" not in words and "not iterable" not in words and "object of type" not in words
    assert words.startswith(("Comfy ", "gpu UUID", "GPU identity", "VRAM budget")), words
    assert directory.started == []


def test_null_lists_read_as_left_out_and_take_a_card(tmp_path, monkeypatch):
    manage, _ = _manage(tmp_path, monkeypatch, _cards())
    result = manage({"action": "start", "dry_run": True, "configuration": {
        "instance_id": "imgfix4", "port": 18390, "gpu_uuids": None, "vram_budget_mb_by_gpu": None}})
    assert result.ok, result.as_dict()
    assert result.result["status"] == "planned" and len(result.result["configuration"]["gpu_uuids"]) == 1


def test_from_dict_itself_the_reader_of_saved_launches_gives_ar_words_and_takes_null_lists():
    with pytest.raises(ValueError, match="^Comfy launch configuration is missing port:"):
        ComfyLaunchConfiguration.from_dict({"instance_id": "imgfix4"})
    with pytest.raises(ValueError, match="^Comfy gpu_uuids must hold GPU UUID texts"):
        ComfyLaunchConfiguration.from_dict({"instance_id": "imgfix4", "port": 18390, "gpu_uuids": [[]]})
    launch = ComfyLaunchConfiguration.from_dict({"instance_id": "imgfix4", "port": 18390, "vram_mode": "cpu",
                                                 "gpu_uuids": None, "vram_budget_mb_by_gpu": None})
    assert launch.gpu_uuids == () and dict(launch.vram_budget_mb_by_gpu) == {}
