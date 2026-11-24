"""gpufix1: comfy.manage start_options lists the cards live; a start that names no card and is not cpu takes the card
with the most room at that moment (and says which), through the supervisor's own start; a failed read and a machine
with no room say so in plain words. A stand-in GPU inventory and broker: no real GPU load, no model start."""
from types import SimpleNamespace

import pytest

from agent_rocko import comfy_private_supervisor
from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, build_application_service_registry,
)
from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
from agent_rocko.comfy_private_supervisor import ComfyLaunchConfiguration, ComfySupervisorDirectory
from .test_comfy_workflow_runtime import _runtime

BIG, SMALL = "GPU-11111111-2222-3333-4444-555555555555", "GPU-66666666-7777-8888-9999-000000000000"


def _cards(big_free=20000, small_free=11000):
    return [{"id": "cuda:0", "uuid": BIG, "stable_id": BIG, "name": "Big card", "vram_total_mb": 24576,
             "vram_free_mb": big_free, "compute_capability": 8.6, "compute_pids": []},
            {"id": "cuda:1", "uuid": SMALL, "stable_id": SMALL, "name": "Small card", "vram_total_mb": 12288,
             "vram_free_mb": small_free, "compute_capability": 8.6, "compute_pids": []}]


class _Broker:
    def __init__(self, held=None):
        self.held = held or {}

    def active_leases(self):
        return tuple(SimpleNamespace(receipt=SimpleNamespace(request=SimpleNamespace(requested=SimpleNamespace(
            vram_bytes_by_device={uuid: mb * 1024 * 1024})))) for uuid, mb in self.held.items())


class _Directory(ComfySupervisorDirectory):
    """Only what the service reads here: the broker, and start() taking the configuration it is given."""

    def __init__(self, broker, root):  # noqa: D107 - a stand-in; the real directory's start admits through the broker
        self.resource_broker = broker
        self.configuration_root = root  # The real saved-launch binding: _save_configuration and saved_launch.
        self.started = []

    def configure_model_bindings(self, _bindings):
        pass

    def start(self, configuration):
        self._save_configuration(configuration)  # Refuses a changed launch for a bound id, as the real start does.
        self.started.append(configuration)
        return SimpleNamespace(as_dict=lambda: {"instance_id": configuration.instance_id})


def _manage(tmp_path, monkeypatch, cards, *, held=None, read_fails=False):
    def observe():
        if read_fails:
            raise RuntimeError("nvidia-smi is not reachable")
        return cards
    monkeypatch.setattr(comfy_private_supervisor, "observe_nvidia_devices", observe)
    runtime, _ = _runtime(tmp_path, 18390)
    directory = _Directory(_Broker(held), tmp_path / "launches")
    registry = build_application_service_registry(build_comfy_application_service_bindings(
        runtime, supervisors=directory))
    context = ApplicationServiceContext("gpufix1", ApplicationPrincipal.internal("user", ("comfy:manage",)))
    return (lambda payload: registry.invoke("comfy.manage", context, payload)), directory


def _start(configuration, dry_run=True):
    return {"action": "start", "dry_run": dry_run, "configuration": {
        "instance_id": "gpufix1", "port": 18390, "cpu_memory_mb": 8192, **configuration}}


def test_start_options_list_the_cards_with_what_ar_holds(tmp_path, monkeypatch):
    manage, _ = _manage(tmp_path, monkeypatch, _cards(), held={BIG: 16000})
    result = manage({"action": "start_options"})
    assert result.ok, result.as_dict()
    assert result.result["gpu_read"] == "ok"
    by_uuid = {gpu["uuid"]: gpu for gpu in result.result["gpus"]}
    assert by_uuid[BIG] == {"uuid": BIG, "name": "Big card", "vram_total_mb": 24576, "vram_free_mb": 20000,
                            "held_by_ar": True, "held_by_ar_mb": 16000, "room_mb": 20000 - 16000 - 1024}
    assert by_uuid[SMALL]["held_by_ar"] is False and by_uuid[SMALL]["room_mb"] == 11000 - 1024
    assert "takes the card with the most room now" in result.result["gpu_default_rule"]
    assert result.result["groups"] and result.result["configuration_choices"]["vram_mode"]


def test_a_failed_read_says_so_and_a_start_naming_no_card_is_refused_with_the_ways_on(tmp_path, monkeypatch):
    manage, directory = _manage(tmp_path, monkeypatch, _cards(), read_fails=True)
    options = manage({"action": "start_options"}).result
    assert list(options["gpus"]) == [] and options["gpu_read"] == "failed"
    assert "could not be read" in options["gpu_read_error"]
    refused = manage(_start({}, dry_run=False))
    assert not refused.ok and refused.error_code == "comfy.no_gpu_free"
    assert "could not be read" in refused.error_message and "vram_mode cpu" in refused.error_message
    assert "gpu_uuids" in refused.error_message and directory.started == []


@pytest.mark.parametrize("held,taken", [({}, BIG), ({BIG: 16000}, SMALL)])
def test_no_card_named_takes_the_one_with_the_most_room_now(tmp_path, monkeypatch, held, taken):
    manage, _ = _manage(tmp_path, monkeypatch, _cards(), held=held)
    planned = manage(_start({}))
    assert planned.ok, planned.as_dict()
    assert list(planned.result["configuration"]["gpu_uuids"]) == [taken]
    room = {BIG: 20000 - held.get(BIG, 0) - 1024, SMALL: 11000 - 1024}[taken]
    assert dict(planned.result["configuration"]["vram_budget_mb_by_gpu"]) == {taken: room}
    assert planned.result["gpu_taken"]["uuid"] == taken and planned.result["gpu_taken"]["budget_mb"] == room
    assert planned.result["requires_h2"] is True  # A GPU start: AR's admission decides, as for a named card.


def test_the_real_start_hands_the_taken_card_to_the_supervisor_s_own_start(tmp_path, monkeypatch):
    manage, directory = _manage(tmp_path, monkeypatch, _cards(big_free=5000))
    started = manage(_start({"vram_mode": "lowvram"}, dry_run=False))
    assert started.ok, started.as_dict()
    (configuration,) = directory.started
    assert configuration.gpu_uuids == (SMALL,) and configuration.vram_mode == "lowvram"
    assert dict(started.result["gpu_taken"]) == {"uuid": SMALL, "name": "Small card", "vram_free_mb": 11000,
                                           "budget_mb": 11000 - 1024}


def test_a_named_card_and_cpu_mode_are_unchanged(tmp_path, monkeypatch):
    manage, directory = _manage(tmp_path, monkeypatch, _cards())
    named = manage(_start({"gpu_uuids": [SMALL], "vram_budget_mb_by_gpu": {SMALL: 4096}}))
    assert named.ok and list(named.result["configuration"]["gpu_uuids"]) == [SMALL]
    assert dict(named.result["configuration"]["vram_budget_mb_by_gpu"]) == {SMALL: 4096} and "gpu_taken" not in named.result
    cpu = manage(_start({"vram_mode": "cpu"}, dry_run=False))
    assert cpu.ok and "gpu_taken" not in cpu.result
    assert directory.started[-1].gpu_uuids == () and directory.started[-1].vram_mode == "cpu"


def test_no_room_on_any_card_names_the_cards_and_what_is_free(tmp_path, monkeypatch):
    manage, directory = _manage(tmp_path, monkeypatch, _cards(big_free=1500, small_free=900))
    refused = manage(_start({}, dry_run=False))
    assert not refused.ok and refused.error_code == "comfy.no_gpu_free"
    words = refused.error_message
    assert "Big card" in words and "1.5 GiB free" in words and "Small card" in words
    assert "vram_mode cpu" in words and "wait for one to free up" in words and directory.started == []


def test_the_supervisor_s_own_refusal_points_to_a_card_not_only_cpu():
    with pytest.raises(ValueError) as refused:
        ComfyLaunchConfiguration.from_dict({"instance_id": "x", "port": 18390, "gpu_uuids": [],
                                            "vram_mode": "normal"})
    words = str(refused.value)
    assert "gpu_uuids" in words and "start_options" in words and "vram_mode cpu" in words


def test_room_never_overstates_a_lease_not_yet_loaded(tmp_path, monkeypatch):
    """Fix round (1): a 16 GiB card, 4 GiB used by something else, an 8 GiB AR lease not yet loaded: 3 GiB is left."""
    card = [{**_cards()[0], "vram_total_mb": 16384, "vram_free_mb": 12288}]
    manage, _ = _manage(tmp_path, monkeypatch, card, held={BIG: 8192})
    (gpu,) = manage({"action": "start_options"}).result["gpus"]
    assert gpu["room_mb"] == 12288 - 8192 - 1024


def test_a_repeat_start_keeps_the_saved_launch_card_as_free_memory_moves(tmp_path, monkeypatch):
    """Fix round (2): the instance id is bound to its first launch; a repeat naming no card is that same request."""
    cards = _cards()
    manage, directory = _manage(tmp_path, monkeypatch, cards)
    first = manage(_start({}, dry_run=False))
    assert first.ok and first.result["gpu_taken"]["uuid"] == BIG
    cards[0]["vram_free_mb"] = 3000  # Free memory moved: a fresh pick would now take the small card.
    again = manage(_start({}, dry_run=False))
    assert again.ok, again.as_dict()
    assert directory.started[-1] == directory.started[0]
    assert dict(again.result["gpu_taken"]) == {"uuid": BIG, "budget_mb": 20000 - 1024,
                                              "kept": "this instance's saved launch"}


def _refused(manage, configuration):
    try:
        return not manage(_start(configuration)).ok
    except ValueError:
        return True


@pytest.mark.parametrize("configuration", [{"gpu_uuids": []}, {"gpu_uuids": [], "vram_budget_mb_by_gpu": {}}])
def test_an_empty_card_list_with_no_budgets_takes_a_card(tmp_path, monkeypatch, configuration):
    """Fix round (4): a model often sends the empty list; it costs no second try."""
    manage, _ = _manage(tmp_path, monkeypatch, _cards())
    planned = manage(_start(configuration))
    assert planned.ok, planned.as_dict()
    assert list(planned.result["configuration"]["gpu_uuids"]) == [BIG] and planned.result["gpu_taken"]["uuid"] == BIG


@pytest.mark.parametrize("configuration", [{"gpu_uuids": [SMALL]}, {"vram_budget_mb_by_gpu": {SMALL: 4096}}])
def test_one_of_the_two_fields_without_the_other_stays_refused(tmp_path, monkeypatch, configuration):
    manage, _ = _manage(tmp_path, monkeypatch, _cards())
    assert _refused(manage, configuration)
