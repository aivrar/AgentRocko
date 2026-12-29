"""Wave 6 core modularization: the active chat turn registry and the declarative Full auto grant table.

Registry tests use plain threads and Events; the fabric tests use local executor doubles, no model server.
"""

from __future__ import annotations

import threading
from types import MappingProxyType

import pytest

import agent_rocko.task_execution_authorization as tea
from agent_rocko.orchestrator_chat_lifecycle import ActiveChatTurnRegistry
from agent_rocko.task_connection_setup import ACTIONS as CONNECTION_ACTIONS


class _Abort(BaseException):
    """A BaseException that is not an Exception, like KeyboardInterrupt or a generator exit."""


# ----------------------------------------------------------------------------------------------------------------
# ActiveChatTurnRegistry


def test_normal_exit_unregisters_the_turn():
    registry = ActiveChatTurnRegistry()
    with registry.turn("rocko", "r1") as event:
        assert isinstance(event, threading.Event) and not event.is_set()
        assert registry.is_registered("rocko", "r1")
        assert registry.has_any() and registry.has_capsule("rocko") and not registry.has_capsule("other")
        assert registry.get("rocko", "r1") is event
        assert registry.snapshot_items() == [(("rocko", "r1"), event)]
    assert registry.cancellations == {}
    assert not registry.has_any() and not registry.has_capsule("rocko")
    assert registry.get("rocko", "r1") is None


def test_turn_registers_the_event_it_is_given():
    registry = ActiveChatTurnRegistry()
    given = threading.Event()
    with registry.turn("rocko", "r1", event=given) as event:
        assert event is given and registry.cancellations[("rocko", "r1")] is given
    assert registry.cancellations == {}


@pytest.mark.parametrize("error", [RuntimeError("boom"), _Abort()])
def test_any_exception_exit_unregisters_and_the_key_is_free_again(error):
    registry = ActiveChatTurnRegistry()
    with pytest.raises(type(error)):
        with registry.turn("rocko", "r1"):
            raise error
    assert registry.cancellations == {}
    with registry.turn("rocko", "r1") as again:
        assert registry.get("rocko", "r1") is again
    assert registry.cancellations == {}


def test_duplicate_is_refused_and_leaves_the_active_turn_intact():
    registry = ActiveChatTurnRegistry()
    with registry.turn("rocko", "r1") as original:
        with pytest.raises(ValueError):
            with registry.turn("rocko", "r1"):
                pytest.fail("a duplicate turn must not run")
        with pytest.raises(LookupError, match="busy"):
            with registry.turn("rocko", "r1", duplicate_error_factory=lambda: LookupError("busy")):
                pytest.fail("a duplicate turn must not run")
        assert registry.cancellations == {("rocko", "r1"): original}
        assert not original.is_set()
        with registry.turn("rocko", "r2"):  # Another request of the same capsule is independent.
            assert len(registry.cancellations) == 2
        assert registry.get("rocko", "r1") is original
    assert registry.cancellations == {}


def test_on_register_runs_under_the_lock_and_a_failure_undoes_the_registration():
    registry = ActiveChatTurnRegistry()
    seen = []

    def check(event):
        assert registry.lock.locked()
        seen.append(registry.cancellations.get(("rocko", "r1")) is event)
        event.set()

    with registry.turn("rocko", "r1", on_register=check) as event:
        assert event.is_set()
    assert seen == [True]

    def fail(_event):
        raise RuntimeError("interrupt failed")

    with pytest.raises(RuntimeError, match="interrupt failed"):
        with registry.turn("rocko", "r1", on_register=fail):
            pytest.fail("the body must not run")
    assert registry.cancellations == {} and not registry.lock.locked()


def test_exit_never_removes_a_newer_turns_entry():
    registry = ActiveChatTurnRegistry()
    newer = threading.Event()
    with registry.turn("rocko", "r1"):
        with registry.lock:
            registry.cancellations[("rocko", "r1")] = newer  # Replaced while the first turn still runs.
    assert registry.cancellations == {("rocko", "r1"): newer}


def test_cancel_sets_the_registered_event_and_unknown_keys_return_none():
    registry = ActiveChatTurnRegistry()
    assert registry.cancel("rocko", "missing") is None
    with registry.turn("rocko", "r1") as event:
        assert registry.cancel("rocko", "r1") is event
        assert event.is_set()
        assert registry.cancel("rocko", "other") is None
        assert registry.cancel("other", "r1") is None
    assert registry.cancel("rocko", "r1") is None


def test_concurrent_turns_leave_nothing_behind_and_refuse_exactly_the_collisions():
    registry = ActiveChatTurnRegistry()
    colliders, distinct = 12, 24
    release, attempted_all = threading.Event(), threading.Event()
    counter_lock = threading.Lock()
    counts = {"attempted": 0, "won": 0, "refused": 0, "cancelled_seen": 0, "errors": 0}

    def attempted():
        with counter_lock:
            counts["attempted"] += 1
            if counts["attempted"] == colliders:
                attempted_all.set()

    def collide():
        try:
            with registry.turn("shared", "same", duplicate_error_factory=lambda: KeyError("busy")):
                with counter_lock:
                    counts["won"] += 1
                attempted()
                assert release.wait(10)
        except KeyError:
            with counter_lock:
                counts["refused"] += 1
            attempted()
        except BaseException:
            with counter_lock:
                counts["errors"] += 1
            attempted()

    def own(index):
        try:
            with registry.turn(f"capsule-{index % 3}", f"request-{index}") as event:
                assert registry.cancel(f"capsule-{index % 3}", f"request-{index}") is event
                if event.is_set():
                    with counter_lock:
                        counts["cancelled_seen"] += 1
                registry.snapshot_items()
                registry.has_capsule(f"capsule-{index % 3}")
                if index % 4 == 0:
                    raise RuntimeError("a failed turn")
        except RuntimeError:
            pass
        except BaseException:
            with counter_lock:
                counts["errors"] += 1

    threads = [threading.Thread(target=collide) for _ in range(colliders)]
    threads += [threading.Thread(target=own, args=(index,)) for index in range(distinct)]
    for thread in threads:
        thread.start()
    assert attempted_all.wait(10)
    assert registry.is_registered("shared", "same")
    release.set()
    for thread in threads:
        thread.join(10)
        assert not thread.is_alive()
    assert counts == {"attempted": colliders, "won": 1, "refused": colliders - 1,
                      "cancelled_seen": distinct, "errors": 0}
    assert registry.cancellations == {} and not registry.has_any() and not registry.lock.locked()


# ----------------------------------------------------------------------------------------------------------------
# OrchestratorFabric keeps the registry's own objects under its old attribute names


def test_fabric_attributes_are_the_registrys_own_objects(tmp_path):
    from .test_orchestrator_fabric import _fabric

    fabric = _fabric(tmp_path)
    registry = fabric._active_chat_registry
    assert isinstance(registry, ActiveChatTurnRegistry)
    assert fabric._active_chat_cancellations is registry.cancellations
    assert fabric._active_chat_lock is registry.lock
    assert fabric._waiting_cards is registry.waiting_cards
    assert not fabric.has_active_chat() and not fabric._work_running()
    with registry.turn("rocko", "r1") as event:
        assert fabric._active_chat_cancellations[("rocko", "r1")] is event
        assert fabric.has_active_chat() and fabric._work_running()
    with fabric._active_chat_lock:  # Direct readers and writers see the same state.
        fabric._active_chat_cancellations[("rocko", "direct")] = threading.Event()
    assert registry.is_registered("rocko", "direct")
    with fabric._active_chat_lock:
        del fabric._active_chat_cancellations[("rocko", "direct")]
    assert not registry.has_any() and not fabric.has_active_chat()


@pytest.mark.parametrize("error", [RuntimeError("runtime failed"), _Abort()])
def test_a_failed_chat_turn_never_stays_active(tmp_path, monkeypatch, error):
    from .test_orchestrator_chat_activity import _fabric

    fabric, _ = _fabric(tmp_path)

    def fail(*_args, **_kwargs):
        assert fabric._active_chat_registry.is_registered("rocko", "leak-check")
        raise error

    monkeypatch.setattr(fabric.harness.runtime, "chat", fail)
    with pytest.raises(type(error)):
        fabric.chat(capsule_id="rocko", request_id="leak-check", prompt="A bounded test prompt.")
    assert fabric._active_chat_cancellations == {}
    assert fabric.chat_activity(capsule_id="rocko")["active_requests"] == []


def test_chat_refuses_an_active_request_and_keeps_its_event(tmp_path):
    from .test_orchestrator_chat_activity import _fabric

    fabric, worker = _fabric(tmp_path)
    with fabric._active_chat_registry.turn("rocko", "busy") as original:
        with pytest.raises(RuntimeError, match="already has an active executor"):
            fabric.chat(capsule_id="rocko", request_id="busy", prompt="A bounded test prompt.")
        assert fabric._active_chat_cancellations == {("rocko", "busy"): original}
        assert not original.is_set()
        assert fabric.cancel_chat(capsule_id="rocko", request_id="busy")["status"] == "cancel_requested"
        assert original.is_set()
    assert worker.requests == []
    assert fabric._active_chat_cancellations == {}


# ----------------------------------------------------------------------------------------------------------------
# task_execution_authorization: the declarative versioned grant table

VERSIONS = (1, 2, 3, 20, 22, 23, 24, 26, 28, 30, 31, 40, 42, 50, 51, 53, 54, 55, 56, 57, 58, 67, 68, 69, 71, 81, 82, 83, 84, 86, 87)
# Table -> the first policy version that uses it (V3 starts at 14; V2 covers 2..13).
FIRST_POLICY = {**{version: version for version in VERSIONS}, 3: 14}
WM = "application.workspaces.manage"
# Each milestone's exact additions over the table before it (V82 is checked against the observe projections).
EXPECTED_DELTAS = {
    3: {"application.vme.projects": {"load"}},
    20: {"application.comfy.workflows": {"wait"}, "application.comfy.manage": {"instances", "supervisor_status"}},
    22: {"application.vme.render": {"analyze", "capabilities", "events", "operation"},
         "application.media.finish": {"analyze", "capabilities", "events", "status"}},
    23: {"application.vme.production": {"preview", "status", "list"}},
    24: {"application.tts.manage": {"transcription_status"}, "application.tts.transcribe": {"recover_result"}},
    26: {"application.omni.generate": {"schema", "status", "dry_run"}},
    28: {"application.vme.projects": {"production_preview"}},
    30: {"application.tts.manage": {"whisper_status"}},
    31: {"application.vme.beats": {"capabilities", "dry_run", "events", "manual_preview", "operation"}},
    40: {"application.models.fleet.effects": set(CONNECTION_ACTIONS)},
    42: {"application.models.hub.read": {"credential_status", "status", "search", "info", "model_card", "downloads",
                                         "inventory", "download_review", "url_review"},
         "application.models.fleet.effects": {"lmstudio.inventory", "lmstudio.fit", "lmstudio.load"}},
    50: {"application.vme.timeline": {"preview"}},
    51: {"application.comfy.manage": {"model_bind"}, "application.comfy.workflows": {"compile", "preview"}},
    53: {"application.orchestrators.manage": {"capture_skill_candidate"},
         "application.orchestrators.capture_skill_candidate": {"capture_skill_candidate"}},
    54: {"application.vme.projects": {"capabilities", "list"},
         "application.vme.audio": {"capabilities", "dry_run", "operation", "styles"},
         "application.vme.timeline": {"capabilities", "events", "render_contract", "render_preflight"},
         "application.media.audio": {"capabilities", "dry_run", "operation", "peaks"}},
    55: {"application.comfy.workflows": {"history", "placement"}},
    56: {"application.orchestrators.manage": {"message"}},
    57: {"application.tts.synthesize": {"dry_run"}},
    58: {"application.tts.synthesize": {"history"}},
    67: {"application.self_build.application_update": {"apply"}},
    68: {WM: {"checkpoint_capture", "experiment_materialize"}},
    69: {WM: {"patch"}},
    71: {WM: {"write_back_prepare"}},
    81: {"application.self_build.application_restart": {"restart"}},
    83: {"application.orchestrators.manage": {"recover_workflow"}},
    84: {"application.orchestrators.manage": {"memory_save"},
         "application.orchestrators.memory_save": {"memory_save"}},
    86: {"application.apps.actions": {"invoke", "preflight", "install_preview"}},
    87: {"application.apps.actions": {"start_job", "cancel_job", "promote_artifact"}},
}


def _table(version):
    return getattr(tea, f"_ACTIONS_V{version}")


def _delta(older, newer):
    changed = {}
    for tool, actions in newer.items():
        added = set(actions - older.get(tool, frozenset()))
        if added:
            changed[tool] = added
    return changed


def test_all_version_tables_exist_as_frozen_maps():
    names = sorted((name for name in vars(tea) if name.startswith("_ACTIONS_V")), key=lambda name: int(name[10:]))
    assert names == [f"_ACTIONS_V{version}" for version in VERSIONS]
    for version in VERSIONS:
        table = _table(version)
        assert type(table) is MappingProxyType
        assert table and all(isinstance(tool, str) and type(actions) is frozenset and actions
                              and all(isinstance(action, str) for action in actions)
                              for tool, actions in table.items())
    assert [name for _, name, _ in tea._POLICY_ACTION_TABLE] == names
    assert all(table is _table(version)
               for version, (_, _, table) in zip(VERSIONS, tea._POLICY_ACTION_TABLE))


def test_v2_removes_exactly_the_lifecycle_actions():
    v1, v2 = tea._ACTIONS_V1, tea._ACTIONS_V2
    assert set(v1) == set(v2)
    for tool, actions in v1.items():
        assert v2[tool] == actions - tea._LIFECYCLE_ACTIONS.get(tool, frozenset())
    removed = {tool: v1[tool] - v2[tool] for tool in v1 if v1[tool] - v2[tool]}
    assert removed == dict(tea._LIFECYCLE_ACTIONS)


def test_later_versions_only_add_with_the_exact_milestone_deltas():
    for older, newer in zip(VERSIONS[1:], VERSIONS[2:]):
        before, after = _table(older), _table(newer)
        assert set(before) <= set(after), newer
        assert all(before[tool] <= after[tool] for tool in before), newer
        for tool, lifecycle in tea._LIFECYCLE_ACTIONS.items():
            assert not after.get(tool, frozenset()) & lifecycle, (newer, tool)
        if newer != 82:
            assert _delta(before, after) == EXPECTED_DELTAS[newer], newer
    own_reads = {tool: set(actions) for tool, actions in tea._OWN_READS.items() if tool in tea._ACTIONS_V81}
    added = _delta(tea._ACTIONS_V81, tea._ACTIONS_V82)
    assert set(tea._ACTIONS_V82) == set(tea._ACTIONS_V81)
    assert added == {tool: actions - tea._ACTIONS_V81[tool] for tool, actions in own_reads.items()
                     if actions - tea._ACTIONS_V81[tool]}


@pytest.mark.parametrize("policy_version", range(1, 89))
def test_policy_actions_for_version_matches_the_threshold_ladder(policy_version):
    if policy_version == 1:
        expected = 1
    elif policy_version < 14:
        expected = 2
    else:
        expected = max(version for version in VERSIONS if version >= 3 and FIRST_POLICY[version] <= policy_version)
    assert tea.policy_actions_for_version(policy_version) is _table(expected)


@pytest.mark.parametrize("policy_version,expected", [(0, 2), (-1, 2), (13, 2), (14, 3), (19, 3), (20, 20), (81, 81),
                                                     (82, 82), (83, 83), (84, 84), (86, 86), (87, 87), (10**6, 87)])
def test_policy_actions_for_version_edges(policy_version, expected):
    assert tea.policy_actions_for_version(policy_version) is _table(expected)
