"""Focused Wave 2 regression tests for VME API/UI parity and audit fixes."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest

from agent_rocko.application_services import ApplicationServiceError
from .test_vme_application_services import _runtime
from .test_vme_layers import _apply, _image


def test_transition_pairs_idless_add_remove_and_remove_clip_inverse_replay(tmp_path: Path):
    projects, artifacts, authority, bindings, context = _runtime(tmp_path)
    _image(artifacts, projects, bindings, context, "scene-1", 0, 0.0)
    _image(artifacts, projects, bindings, context, "scene-2", 0, 2.0)

    pair = {
        "from_clip_id": "scene-1",
        "to_clip_id": "scene-2",
        "type": "fade",
        "duration": 0.5,
    }
    added = _apply(
        projects,
        bindings,
        context,
        {"type": "add_transition", "collection": "transition_pairs", "transition": pair},
        "add-idless-pair",
    )
    saved_pairs = projects.load_current()["project"]["timeline"]["transition_pairs"]
    assert saved_pairs == [pair]
    assert "id" not in saved_pairs[0]
    assert added["affected_entity_ids"][0].startswith("transition-pair:")
    assert added["inverse"] == {
        "type": "remove_transition",
        "collection": "transition_pairs",
        "from_clip_id": "scene-1",
        "to_clip_id": "scene-2",
    }

    # Duplicate endpoint pair must conflict with 409.
    with pytest.raises(ApplicationServiceError) as dup:
        _apply(
            projects,
            bindings,
            context,
            {"type": "add_transition", "collection": "transition_pairs", "transition": pair},
            "dup-idless-pair",
        )
    assert dup.value.code == "vme.transition_conflict"
    assert dup.value.status == 409

    # Render preflight sees the added transition pair.
    preflight = bindings["vme.timeline"].handler(
        context, {"action": "render_preflight", "project": {"kind": "current"}}
    )
    assert preflight["preflight"]["ok"] is True
    assert preflight["preflight"]["estimates"]["transition_count"] == 1

    # Removing a clip deletes the attached ID-less transition_pair, and replaying its
    # inverse restores BOTH the clip AND the ID-less transition_pair cleanly.
    before_clip_remove = deepcopy(projects.load_current()["project"]["timeline"])
    removed_clip = _apply(
        projects,
        bindings,
        context,
        {"type": "remove_clip", "clip_id": "scene-2"},
        "remove-scene-2",
    )
    assert projects.load_current()["project"]["timeline"]["transition_pairs"] == []
    _apply(projects, bindings, context, removed_clip["inverse"], "undo-remove-scene-2")
    assert projects.load_current()["project"]["timeline"] == before_clip_remove

    # Direct endpoint-selected remove_transition + inverse replay.
    removed_pair = _apply(projects, bindings, context, added["inverse"], "remove-idless-pair")
    assert projects.load_current()["project"]["timeline"]["transition_pairs"] == []
    assert removed_pair["inverse"] == {
        "type": "add_transition",
        "collection": "transition_pairs",
        "transition": pair,
    }
    _apply(projects, bindings, context, removed_pair["inverse"], "re-add-idless-pair")
    assert projects.load_current()["project"]["timeline"]["transition_pairs"] == [pair]


def test_single_axis_move_clip_preserves_other_field_and_rejects_empty_or_null(tmp_path: Path):
    projects, artifacts, authority, bindings, context = _runtime(tmp_path)
    _image(artifacts, projects, bindings, context, "clip-1", 0, 1.0)

    # Move only timeline_start -> track 0 stays intact.
    moved = _apply(
        projects,
        bindings,
        context,
        {"type": "move_clip", "clip_id": "clip-1", "timeline_start": 4.5},
        "move-time-only",
    )
    clip = projects.load_current()["project"]["timeline"]["clips"][0]
    assert clip["timeline_start"] == 4.5
    assert clip["track"] == 0
    assert moved["inverse"]["patch"] == {"timeline_start": 1.0}

    # Move only track -> timeline_start 4.5 stays intact.
    _apply(
        projects,
        bindings,
        context,
        {"type": "add_track", "track": {"track": 3, "type": "video"}},
        "add-track-3",
    )
    _apply(
        projects,
        bindings,
        context,
        {"type": "move_clip", "clip_id": "clip-1", "track": 3},
        "move-track-only",
    )
    clip = projects.load_current()["project"]["timeline"]["clips"][0]
    assert clip["timeline_start"] == 4.5
    assert clip["track"] == 3

    # Empty or explicit None fields are cleanly refused.
    for cid, bad in [
        ("empty-move", {"type": "move_clip", "clip_id": "clip-1"}),
        ("null-start", {"type": "move_clip", "clip_id": "clip-1", "timeline_start": None}),
        ("null-track", {"type": "move_clip", "clip_id": "clip-1", "track": None}),
    ]:
        with pytest.raises(ApplicationServiceError) as exc:
            _apply(projects, bindings, context, bad, cid)
        assert exc.value.code == "vme.invalid_request"


def test_resolve_placeholder_requires_valid_media_id(tmp_path: Path):
    projects, artifacts, authority, bindings, context = _runtime(tmp_path)
    _apply(
        projects,
        bindings,
        context,
        {
            "type": "add_clip",
            "clip": {
                "id": "pending-audio",
                "type": "audio",
                "track": 1,
                "timeline_start": 0,
                "duration": 2,
                "placeholder": {"state": "pending"},
            },
        },
        "add-placeholder",
    )
    with pytest.raises(ApplicationServiceError) as exc:
        _apply(
            projects,
            bindings,
            context,
            {"type": "resolve_placeholder", "clip_id": "pending-audio"},
            "missing-media-id",
        )
    assert exc.value.code == "vme.invalid_request"
    assert "command.media_id" in exc.value.message


@pytest.mark.parametrize(
    "media_type",
    ["application/x-subrip; charset=utf-8", "text/srt", "text/x-srt", "TEXT/SRT; charset=UTF-8"],
)
def test_import_subtitles_accepts_standard_srt_mime_variants(tmp_path: Path, media_type: str):
    projects, artifacts, authority, bindings, context = _runtime(tmp_path)
    srt_artifact = authority.artifacts.put_bytes(
        b"1\n00:00:00,000 --> 00:00:01,500\nStandard SRT caption\n",
        media_type=media_type,
        producer="test",
    )
    current = projects.load_current()
    result = bindings["vme.timeline"].handler(
        context,
        {
            "action": "import_subtitles",
            "project": {"kind": "current"},
            "expected_change_token": current["change_token"],
            "command_id": "sub-mime",
            "idempotency_key": "sub-mime-key",
            "srt_artifact_id": srt_artifact.artifact_id,
        },
    )
    assert result["subtitle_import"]["cue_count"] == 1
    assert projects.load_current()["project"]["timeline"]["clips"][0]["text"] == "Standard SRT caption"


def test_comfy_manage_does_not_swallow_keyboard_interrupt():
    from types import SimpleNamespace
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
    from agent_rocko.comfy_application_services import build_comfy_application_service_bindings
    from agent_rocko.comfy_private_supervisor import ComfySupervisorDirectory
    from agent_rocko.comfy_workflow_runtime import ComfyWorkflowRuntime

    class InterruptingSupervisors(ComfySupervisorDirectory):
        def start(self, _config):
            raise KeyboardInterrupt("stop now")

    bindings = {
        b.capability_id: b
        for b in build_comfy_application_service_bindings(
            ComfyWorkflowRuntime.__new__(ComfyWorkflowRuntime),
            supervisors=InterruptingSupervisors.__new__(InterruptingSupervisors),
        )
    }
    ctx = ApplicationServiceContext(
        "req-kb-1",
        ApplicationPrincipal.internal("tester", ("comfy:manage",)),
    )
    with pytest.raises(KeyboardInterrupt):
        bindings["comfy.manage"].handler(
            ctx,
            {
                "action": "start",
                "dry_run": False,
                "configuration": {
                    "instance_id": "kb-test",
                    "port": 18388,
                    "vram_mode": "cpu",
                    "cpu_memory_mb": 1024,
                    "preview_method": "none",
                },
            },
        )


def test_comfy_failed_start_releases_optional_runtime_and_cleans_new_config(tmp_path: Path):
    from agent_rocko.comfy_private_supervisor import (
        ComfyLaunchConfiguration,
        ComfySupervisorDirectory,
        ComfySupervisorError,
    )
    from .test_comfy_private_supervisor import _authorities, _managed_port

    containment, lifecycle = _authorities(tmp_path)
    source = tmp_path / "comfy-src"
    source.mkdir()
    (source / "main.py").write_text("print('fake')\n", encoding="utf-8")
    directory = ComfySupervisorDirectory(
        source_root=source,
        state_root=tmp_path / "state" / "comfy",
        cache_root=tmp_path / "cache" / "comfy",
        log_root=tmp_path / "logs" / "comfy",
        containment=containment,
        lifecycle=lifecycle,
        require_linux=False,
    )

    events: list[str] = []

    class FakeOptionalRuntime:
        def acquire(self):
            events.append("acquire")

        def release(self):
            events.append("release")

    class FailingSupervisor:
        def __init__(self, configuration):
            self.configuration = configuration
            self.optional_runtime = FakeOptionalRuntime()

        def start(self):
            raise ComfySupervisorError("simulated start refusal")

    directory._new_supervisor = lambda cfg: FailingSupervisor(cfg)
    cfg = ComfyLaunchConfiguration(
        instance_id="ephemeral-fail",
        port=_managed_port(),
        gpu_uuids=(),
        vram_budget_mb_by_gpu={},
        vram_mode="cpu",
        cpu_memory_mb=1024,
        preview_method="none",
    )
    with pytest.raises(ComfySupervisorError, match="simulated start refusal"):
        directory.start(cfg)
    assert events == ["acquire", "release"]
    assert not directory._configuration_path("comfyui.ephemeral-fail").exists()
    assert "comfyui.ephemeral-fail" not in directory._supervisors


def test_browser_navigate_rolls_back_policy_on_goto_failure():
    from types import SimpleNamespace
    from agent_rocko.browser_control import (
        BrowserControlDriverFailure,
        _PlaywrightSessionDriver,
    )

    session = _PlaywrightSessionDriver.__new__(_PlaywrightSessionDriver)
    proxy_policies: list[str] = []
    session._active_policy = "public"
    session._last_blocked = None
    session._policy = SimpleNamespace(validate=lambda url, policy: SimpleNamespace(origin="http://127.0.0.1:8188"))
    session._connection_proxy = SimpleNamespace(set_policy=lambda p: proxy_policies.append(p))
    session._page = SimpleNamespace(
        goto=lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("timeout")),
    )

    with pytest.raises(BrowserControlDriverFailure):
        session.navigate("http://127.0.0.1:8188/", policy="private_exact", timeout_ms=1000)
    assert session._active_policy == "public"
    assert proxy_policies == ["private_exact", "public"]


def test_omni_startup_rechecks_shutdown_after_health(tmp_path: Path):
    from types import SimpleNamespace
    import agent_rocko.omni_runtime_supervisor as mod
    from agent_rocko.omni_runtime_supervisor import MiniMaxMusic3Supervisor

    source_root = tmp_path / "omni-src"
    worker_dir = source_root / "engines" / "omni" / "server"
    worker_dir.mkdir(parents=True)
    (worker_dir / "minimax_music3_worker.py").write_text("import time\n", encoding="utf-8")
    sup = MiniMaxMusic3Supervisor(
        source_root=source_root,
        placement_plan={"device": "cpu", "gpu_uuid": None, "precision": "fp32"},
        model_path=tmp_path / "models",
        state_root=tmp_path / "state",
        cache_root=tmp_path / "cache",
        run_root=tmp_path / "run",
        log_root=tmp_path / "logs",
        startup_timeout=5.0,
    )
    stopped = []
    sup._stop_locked = lambda **kw: stopped.append(kw)
    sup._validate = lambda: "GPU-fake-0"
    sup._admit_resources = lambda _gpu: None
    sup._port_available = lambda: True
    sup._environment = lambda _gpu: {}
    sup._write_record = lambda _gpu: None
    sup._renew_resources = lambda: None

    def health_and_shutdown():
        sup._shutdown_requested.set()
        return {"ok": True}

    sup.health = health_and_shutdown
    orig_popen = mod.subprocess.Popen
    orig_exit = mod.observe_unreaped_child_exit
    orig_launch = mod.bounded_native_cpu_launch
    orig_cgroup = mod.place_process_in_workload_cgroup
    try:
        mod.subprocess.Popen = lambda *a, **kw: SimpleNamespace(pid=99999, poll=lambda: None)
        mod.observe_unreaped_child_exit = lambda _p: None
        mod.bounded_native_cpu_launch = lambda cmd, env, **kw: (cmd, env)
        mod.place_process_in_workload_cgroup = lambda _pid: None
        with pytest.raises(RuntimeError, match="shutting down"):
            sup._start_locked()
    finally:
        mod.subprocess.Popen = orig_popen
        mod.observe_unreaped_child_exit = orig_exit
        mod.bounded_native_cpu_launch = orig_launch
        mod.place_process_in_workload_cgroup = orig_cgroup
    assert stopped, "_stop_locked must clean up when shutdown arrives during health()"

