"""Donor numeric effect animation through compile, pixels and reviewed edits."""

from __future__ import annotations

import copy
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal, ApplicationServiceContext, ApplicationServiceRegistry,
    declare_application_service_catalog, load_application_service_catalog,
)
from agent_rocko.product_artifacts import ProductArtifactStore
from agent_rocko.vme_application_services import VmeApplicationAuthority, build_vme_application_service_bindings
from agent_rocko.vme_ffmpeg_compiler import (
    VmeFfmpegCompileError, VmeMediaProbe, compile_vme_ffmpeg_plan,
    vme_ffmpeg_compiler_capabilities,
)
from agent_rocko.vme_project_store import AgentRockoVmeProjectStore, empty_vme_project
from .test_vme_ffmpeg_compiler import _manual_project


def _group(effect_type="light_flash", identity="flash", points=None):
    return {"property": f"{effect_type}.strength", "effect_id": identity, "points": points or [
        {"time": 0, "value": 0, "ease": "hold"},
        {"time": 0.25, "value": 1, "ease": "hold"},
        {"time": 0.5, "value": 0},
    ]}


def _fixture(tmp_path):
    store = ProductArtifactStore(tmp_path / "artifacts")
    picture = store.put_bytes(b"P6\n32 32\n255\n" + bytes([96]) * 32 * 32 * 3,
                              media_type="image/x-portable-pixmap", producer="effect-animation-test")
    project = empty_vme_project()
    project["output"].update(width=32, height=32, fps=20, threads=1)
    project["media_bin"] = [{"media_id": "gray", "artifact_id": picture.artifact_id,
        "sha256": picture.sha256, "size_bytes": picture.size_bytes, "media_type": picture.media_type}]
    project["timeline"]["clips"] = [{"id": "visual", "type": "image", "track": 0,
        "media_id": "gray", "timeline_start": 0, "duration": 1,
        "effects": [{"type": "light_flash", "effect_id": "flash", "strength": 1}],
        "keyframes": [_group()]}]
    paths = {"gray": store.root / picture.relative_path}
    probes = {"gray": VmeMediaProbe(picture.artifact_id, True, False, 32, 32, None, None)}
    return store, project, paths, probes


def _compile(project, paths, probes, tmp_path, **kwargs):
    return compile_vme_ffmpeg_plan(project, source_paths=paths, probes=probes,
                                   output_path=tmp_path / "animation.mp4", **kwargs)


def test_effect_curves_isolate_repeated_track_and_clip_instances_and_preserve_input(tmp_path):
    _, project, paths, probes = _fixture(tmp_path)
    clip = project["timeline"]["clips"][0]
    clip["track_effects"] = [{"type": "light_flash", "effect_id": "other", "brightness": 0.2}]
    clip["keyframes"].append(_group(identity="other", points=[{"time": 0, "value": 0.4}]))
    before = copy.deepcopy(project)
    first = _compile(project, paths, probes, tmp_path)
    second = _compile(project, paths, probes, tmp_path)
    assert first.plan_sha256 == second.plan_sha256
    assert "if(gt(0.4\\,0.025)\\,0.200*(0.4)\\,0)" in first.filter_complex
    assert "0.450*(if(" in first.filter_complex
    assert "mod(t*" not in first.filter_complex
    assert project == before
    capabilities = vme_ffmpeg_compiler_capabilities()
    assert capabilities["effect_keyframes"]["maximum_points_per_curve"] == 64
    # Source534 binds every rendered donor keyframe name; registry-only
    # declarations stay intentionally unsupported.
    assert set(capabilities["effect_keyframes"]["properties"]) == {
        "light_flash.strength", "vignette.strength", "strobe.rate", "strobe.strength",
        "zoom_blur.zoom", "zoom_blur.strength", "glow.glow_intensity", "glow.strength",
        "brightness_contrast.strength", "exposure.strength", "saturate.strength", "hue_shift.strength",
        "blur.strength", "grain.strength", "pixelate.strength", "glitch.strength", "rgb_jitter.strength",
        "vhs_damage.strength", "echo_trails.strength", "camera_shake.strength",
        "camera_push_in.strength", "camera_push_out.strength",
        "chromatic_aberration.strength", "chromatic_aberration.angle", "chromatic_aberration.offset",
    }
    assert capabilities["effect_keyframes"]["parameter_ranges"]["strobe.rate"] == [0.5, 30.0]
    assert capabilities["effect_keyframes"]["parameter_ranges"]["zoom_blur.zoom"] == [0.0, 0.5]


@pytest.mark.parametrize("case", ["missing", "ambiguous", "duplicate_id", "duplicate_curve", "injected",
    "boolean", "range", "time", "duplicate_time", "points", "groups", "easing"])
def test_effect_keyframes_reject_ambiguous_or_unbounded_input_before_render(tmp_path, case):
    _, project, paths, probes = _fixture(tmp_path)
    clip = project["timeline"]["clips"][0]
    group = clip["keyframes"][0]
    if case == "missing":
        group["effect_id"] = "unknown"
    elif case in {"ambiguous", "duplicate_id"}:
        clip["effects"].append(copy.deepcopy(clip["effects"][0]))
        if case == "ambiguous":
            group.pop("effect_id")
    elif case == "duplicate_curve":
        clip["keyframes"].append(copy.deepcopy(group))
    elif case in {"injected", "boolean", "range"}:
        group["points"][0]["value"] = {"injected": "random(0)", "boolean": True, "range": 2.01}[case]
    elif case == "time":
        group["points"][0]["time"] = 1.01
    elif case == "duplicate_time":
        group["points"][1]["time"] = 0.0001
    elif case == "points":
        group["points"] = [{"time": index / 100, "value": 1} for index in range(65)]
    elif case == "groups":
        clip["keyframes"].extend({"property": "opacity", "points": []} for _ in range(64))
    elif case == "easing":
        group["points"][0]["ease"] = "random(0)"
    with pytest.raises(VmeFfmpegCompileError):
        _compile(project, paths, probes, tmp_path)


def test_legacy_single_effect_curve_and_disabled_effect_remain_supported(tmp_path):
    _, project, paths, probes = _fixture(tmp_path)
    clip = project["timeline"]["clips"][0]
    clip["keyframes"][0].pop("effect_id")
    assert "0.450*(if(" in _compile(project, paths, probes, tmp_path).filter_complex
    clip["effects"][0]["enabled"] = False
    assert "eq=brightness=" not in _compile(project, paths, probes, tmp_path).filter_complex


def test_transition_preroll_freezes_effect_value_without_restarting_flash_cycle(tmp_path):
    project, paths, probes = _manual_project(tmp_path, transition="smoothleft")
    incoming = [clip for clip in project["timeline"]["clips"] if clip["type"] in {"image", "video"}][1]
    incoming["effects"] = [{"type": "light_flash", "effect_id": "flash", "strength": 0}]
    incoming["keyframes"] = [_group(points=[{"time": 0, "value": 0.2}, {"time": 1, "value": 1}])]
    plan = _compile(project, paths, probes, tmp_path)
    assert "if(gt(0.2\\,0.025)\\,0.450*(0.2)\\,0)" in plan.filter_complex
    assert "mod(t*" not in plan.filter_complex


def test_unanimated_flash_transition_preroll_remains_rejected(tmp_path):
    project, paths, probes = _manual_project(tmp_path, transition="smoothleft")
    incoming = [clip for clip in project["timeline"]["clips"] if clip["type"] in {"image", "video"}][1]
    incoming["effects"] = [{"type": "light_flash", "effect_id": "flash"}]
    incoming["keyframes"] = []
    with pytest.raises(VmeFfmpegCompileError, match="incoming temporal effect 'light_flash'"):
        _compile(project, paths, probes, tmp_path)


def test_animated_effects_render_all_flash_modes_vignette_and_repeated_identity(tmp_path):
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("FFmpeg is not installed")
    _, project, paths, probes = _fixture(tmp_path)
    template = project["timeline"]["clips"][0]
    clips = []
    for index, mode in enumerate(("white", "black", "color", "invert", "vignette", "repeated")):
        clip = copy.deepcopy(template)
        clip.update(id=f"visual-{index}", timeline_start=index)
        if mode == "vignette":
            clip["effects"] = [{"type": "vignette", "effect_id": "vignette"}]
            clip["keyframes"] = [_group("vignette", "vignette")]
        else:
            clip["effects"][0].update(flash_mode="white" if mode == "repeated" else mode,
                brightness=0.3, flash_color="#ff0000", color_mix=0.7)
        if mode == "repeated":
            clip["effects"].append({"type": "light_flash", "effect_id": "black", "flash_mode": "black", "brightness": 0.3})
            clip["keyframes"].append(_group(identity="black", points=[{"time": 0, "value": 0, "ease": "hold"},
                {"time": 0.65, "value": 1, "ease": "hold"}, {"time": 0.85, "value": 0}]))
        clips.append(clip)
    project["timeline"]["clips"] = clips
    plan = _compile(project, paths, probes, tmp_path, ffmpeg_executable=ffmpeg)
    rendered = subprocess.run(plan.arguments, capture_output=True, timeout=20)
    assert rendered.returncode == 0, rendered.stderr.decode(errors="replace")[-2000:]
    decoded = subprocess.run([ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-threads", "1",
        "-i", str(tmp_path / "animation.mp4"), "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"],
        capture_output=True, timeout=20)
    assert decoded.returncode == 0, decoded.stderr.decode(errors="replace")[-2000:]
    assert len(decoded.stdout) == 120 * 32 * 32 * 3

    def pixel(clip, frame, x=3, y=3):
        start = ((clip * 20 + frame) * 32 * 32 + y * 32 + x) * 3
        return tuple(decoded.stdout[start:start + 3])

    for index in range(6):
        assert all(abs(channel - 96) <= 6 for channel in pixel(index, 1)), (index, pixel(index, 1))
        assert all(abs(channel - 96) <= 6 for channel in pixel(index, 18)), (index, pixel(index, 18))
    assert min(pixel(0, 6)) > 150
    assert max(pixel(1, 6)) < 40
    assert pixel(2, 6)[0] > pixel(2, 6)[1] + 40
    assert min(pixel(3, 6)) > 145
    assert max(pixel(4, 6)) < 85 and min(pixel(4, 6, 16, 16)) > max(pixel(4, 6)) + 10
    assert min(pixel(5, 6)) > 150 and max(pixel(5, 14)) < 40


def test_actual_animation_inspector_registry_apply_compiles_and_undo_restores_absence(tmp_path):
    artifacts, project, paths, probes = _fixture(tmp_path)
    clip = project["timeline"]["clips"][0]
    clip.pop("effects")
    clip.pop("keyframes")
    projects = AgentRockoVmeProjectStore(tmp_path / "state")
    projects.save_current(project, expected_change_token=projects.load_current()["change_token"])
    authority = VmeApplicationAuthority(projects, artifacts, tmp_path / "authority.sqlite3")
    registry = ApplicationServiceRegistry()
    declare_application_service_catalog(registry, load_application_service_catalog())
    for binding in build_vme_application_service_bindings(authority):
        registry.bind(binding.capability_id, binding.handler, binding.status_provider, binding.stream_handler)
    registry.freeze()
    context = ApplicationServiceContext("animation", ApplicationPrincipal.internal("animation-owner", ("vme:projects", "vme:timeline")))
    fixture = tmp_path / "animation-fixture.json"
    fixture.write_text(json.dumps(project), encoding="utf8")
    root = Path(__file__).resolve().parents[2]
    generated = subprocess.run(["node", str(root / "tests/ui/fixtures/vme-effect-animation-payload.mjs"), str(fixture)],
        cwd=root, capture_output=True, text=True, check=True)
    command = json.loads(generated.stdout)
    base = {"project": {"kind": "current"}, "expected_change_token": projects.load_current()["change_token"], "command": command}
    preview = registry.invoke("vme.timeline", context, {"action": "preview", **base})
    assert preview.ok, preview.as_dict()
    applied = registry.invoke("vme.timeline", context, {"action": "apply", **base,
        "command_id": "animate", "idempotency_key": "animate"})
    assert applied.ok, applied.as_dict()
    assert "0.450*(if(" in _compile(projects.load_current()["project"], paths, probes, tmp_path).filter_complex
    inverse = applied.as_dict()["result"]["inverse"]
    assert set(inverse["remove_fields"]) == {"effects", "keyframes"}
    undone = registry.invoke("vme.timeline", context, {"action": "apply", "project": {"kind": "current"},
        "expected_change_token": projects.load_current()["change_token"], "command": inverse,
        "command_id": "undo-animation", "idempotency_key": "undo-animation"})
    assert undone.ok, undone.as_dict()
    assert projects.load_current()["project"]["timeline"] == project["timeline"]
    assert "eq=brightness=" not in _compile(projects.load_current()["project"], paths, probes, tmp_path).filter_complex


@pytest.mark.parametrize('kind,property_name,values', [
    ('strobe', 'strobe.rate', (2, 4)), ('zoom_blur', 'zoom_blur.zoom', (0, .5))])
def test_numeric_rate_and_zoom_curves_render_real_changed_frames(tmp_path, kind, property_name, values):
    ffmpeg = shutil.which('ffmpeg')
    if ffmpeg is None:
        pytest.skip('FFmpeg is not installed')
    store, project, paths, probes = _fixture(tmp_path)
    gradient = store.put_bytes(b'P6\n32 32\n255\n' + bytes(c for y in range(32) for x in range(32)
                               for c in (40+x*4, 80, 80)), media_type='image/x-portable-pixmap', producer='numeric-curve-test')
    item=project['media_bin'][0]
    mid=item['media_id']
    item.update(artifact_id=gradient.artifact_id,sha256=gradient.sha256,size_bytes=gradient.size_bytes)
    paths[mid]=store.root/gradient.relative_path
    probes[mid]=VmeMediaProbe(gradient.artifact_id,True,False,32,32,None,None)
    clip=project['timeline']['clips'][0]
    clip['effects']=[{'type':kind,'effect_id':'selected','radius':0,'pulse':0,'duty':.2}]
    clip['keyframes']=[{'property':property_name,'effect_id':'selected','points':[
        {'time':0,'value':values[0],'ease':'hold'},{'time':.5,'value':values[1],'ease':'hold'}]}]
    plan=_compile(project,paths,probes,tmp_path,ffmpeg_executable=ffmpeg)
    subprocess.run(plan.arguments,capture_output=True,check=True,timeout=20)
    decoded=subprocess.run([ffmpeg,'-v','error','-i',str(tmp_path/'animation.mp4'),
       '-pix_fmt','rgb24','-f','rawvideo','pipe:1'],capture_output=True,check=True,timeout=20).stdout
    assert len(decoded)==20*32*32*3
    def red(frame):return decoded[(frame*32*32+16*32+4)*3]
    if kind=='strobe':
        assert red(15)>red(5)+80
    else:
        assert red(15)>red(5)+8


@pytest.mark.parametrize('kind,property_name,value',[
    ('strobe','strobe.rate',.49),('strobe','strobe.rate',30.01),
    ('zoom_blur','zoom_blur.zoom',-.01),('zoom_blur','zoom_blur.zoom',.51)])
def test_new_effect_curves_reject_their_own_out_of_range_values(tmp_path,kind,property_name,value):
    _,project,paths,probes=_fixture(tmp_path)
    clip=project['timeline']['clips'][0]
    clip['effects']=[{'type':kind,'effect_id':'selected'}]
    clip['keyframes']=[{'property':property_name,'effect_id':'selected','points':[{'time':0,'value':value}]}]
    with pytest.raises(VmeFfmpegCompileError,match='effect keyframe value'):
        _compile(project,paths,probes,tmp_path)


def test_zoom_curve_is_frozen_at_local_zero_for_incoming_transition():
    from agent_rocko.vme_ffmpeg_compiler import _freeze_at_zero, _effect_filters
    clip={'type':'image','duration':1,'effects':[{'type':'zoom_blur','effect_id':'zoom','radius':0}],
        'keyframes':[{'property':'zoom_blur.zoom','effect_id':'zoom','points':[
            {'time':0,'value':.2},{'time':1,'value':.5}]}]}
    frozen=_freeze_at_zero(clip)
    static={**clip,'effects':[{**clip['effects'][0],'zoom':.2}],'keyframes':[]}
    ffmpeg=shutil.which('ffmpeg')
    if ffmpeg is None:
        pytest.skip('FFmpeg is not installed')
    picture=bytes(c for y in range(16) for x in range(16) for c in (x*12,y*12,80,137))*20
    def pixels(candidate):
        return subprocess.run([ffmpeg,'-v','error','-filter_threads','1','-f','rawvideo','-pix_fmt','rgba',
          '-s','16x16','-r','20','-i','pipe:0','-vf',','.join(_effect_filters(candidate)),
          '-pix_fmt','rgba','-f','rawvideo','pipe:1'],input=picture,capture_output=True,check=True,timeout=15).stdout
    assert pixels(frozen)==pixels(static)


def test_glow_intensity_curve_changes_real_frames_and_freezes_at_transition_start(tmp_path):
    from agent_rocko.vme_ffmpeg_compiler import _freeze_at_zero

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("FFmpeg is not installed")
    _, project, paths, probes = _fixture(tmp_path)
    clip = project["timeline"]["clips"][0]
    clip["effects"] = [{"type": "glow", "effect_id": "selected", "glow_radius": 0,
                        "glow_intensity": 0.5}]
    clip["keyframes"] = [{"property": "glow.glow_intensity", "effect_id": "selected",
                          "points": [{"time": 0, "value": 0, "ease": "hold"},
                                     {"time": 0.5, "value": 2, "ease": "hold"}]}]
    plan = _compile(project, paths, probes, tmp_path, ffmpeg_executable=ffmpeg)
    rendered = subprocess.run(plan.arguments, capture_output=True, timeout=20)
    assert rendered.returncode == 0, rendered.stderr.decode(errors="replace")[-2000:]
    decoded = subprocess.run([ffmpeg, "-v", "error", "-i", str(tmp_path / "animation.mp4"),
                              "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"],
                             capture_output=True, check=True, timeout=20).stdout
    assert len(decoded) == 20 * 32 * 32 * 3
    def red(frame):
        return decoded[(frame * 32 * 32 + 16 * 32 + 16) * 3]
    assert red(5) in range(90, 104)
    assert red(15) > red(5) + 60

    frozen = _freeze_at_zero(clip)
    frozen_curve = next(group for group in frozen["keyframes"]
                        if group["property"] == "glow.glow_intensity")
    assert frozen_curve["points"] == [{"time": 0.0, "value": 0}]
    bad = copy.deepcopy(project)
    bad["timeline"]["clips"][0]["keyframes"][0]["points"][0]["value"] = 2.01
    with pytest.raises(VmeFfmpegCompileError, match="effect keyframe value"):
        _compile(bad, paths, probes, tmp_path)


def test_grade_curves_override_static_settings_and_freeze_transition_pixels(tmp_path):
    from agent_rocko.vme_ffmpeg_compiler import _freeze_at_zero

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("FFmpeg is not installed")
    store, project, paths, probes = _fixture(tmp_path)
    picture = store.put_bytes(b"P6\n32 32\n255\n" + bytes([150, 100, 70]) * 32 * 32,
                              media_type="image/x-portable-pixmap", producer="grade-animation-test")
    item = project["media_bin"][0]
    item.update(artifact_id=picture.artifact_id, sha256=picture.sha256, size_bytes=picture.size_bytes)
    paths["gray"] = store.root / picture.relative_path
    probes["gray"] = VmeMediaProbe(picture.artifact_id, True, False, 32, 32, None, None)
    template = project["timeline"]["clips"][0]
    clips, frozen_clips = [], []
    for index, kind in enumerate(("brightness_contrast", "exposure", "saturate", "hue_shift")):
        clip = copy.deepcopy(template)
        initial = 0 if kind == "saturate" else 1
        clip.update(id=f"grade-{index}", timeline_start=index,
            effects=[{"type": kind, "effect_id": "grade", "brightness": -.5, "contrast": .1,
                      "saturation": 0, "degrees": 180}],
            keyframes=[{"property": f"{kind}.strength", "effect_id": "grade", "points": [
                {"time": 0, "value": initial, "ease": "hold"},
                {"time": .5, "value": 1.5, "ease": "hold"}]}])
        frozen = _freeze_at_zero(clip)
        frozen.update(id=f"frozen-{index}", timeline_start=index + 4)
        clips.append(clip)
        frozen_clips.append(frozen)
    project["timeline"]["clips"] = clips + frozen_clips
    original = copy.deepcopy(project)
    plan = _compile(project, paths, probes, tmp_path, ffmpeg_executable=ffmpeg)
    assert project == original
    rendered = subprocess.run(plan.arguments, capture_output=True, timeout=25)
    assert rendered.returncode == 0, rendered.stderr.decode(errors="replace")[-2000:]
    decoded = subprocess.run([ffmpeg, "-v", "error", "-threads", "1", "-i", str(tmp_path / "animation.mp4"),
        "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"], capture_output=True, check=True, timeout=20).stdout
    assert len(decoded) == 160 * 32 * 32 * 3

    def pixel(clip_index, frame):
        start = ((clip_index * 20 + frame) * 32 * 32 + 16 * 32 + 16) * 3
        return tuple(decoded[start:start + 3])

    for index in range(4):
        neutral = pixel(index, 2)
        assert all(abs(a - b) <= 8 for a, b in zip(neutral, (150, 100, 70))), (index, neutral)
        changed = pixel(index, 15)
        assert sum(abs(a - b) for a, b in zip(neutral, changed)) > 25, (index, neutral, changed)
        for frame in (2, 15):
            assert all(abs(a - b) <= 6 for a, b in zip(neutral, pixel(index + 4, frame)))


def test_animated_grade_precedes_color_key_and_recomputes_its_mask(tmp_path):
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("FFmpeg is not installed")
    store, project, paths, probes = _fixture(tmp_path)
    picture = store.put_bytes(b"P6\n32 32\n255\n" + bytes(
        channel for y in range(32) for x in range(32) for channel in ((0, 255, 0) if x < 16 else (255, 0, 0))),
        media_type="image/x-portable-pixmap", producer="grade-key-test")
    item = project["media_bin"][0]
    item.update(artifact_id=picture.artifact_id, sha256=picture.sha256, size_bytes=picture.size_bytes)
    paths["gray"] = store.root / picture.relative_path
    probes["gray"] = VmeMediaProbe(picture.artifact_id, True, False, 32, 32, None, None)
    clip = project["timeline"]["clips"][0]
    clip["effects"] = [{"type": "hue_shift", "effect_id": "hue"},
                       {"type": "key_color", "color": "#00ff00", "similarity": .15, "blend": .05}]
    clip["keyframes"] = [{"property": "hue_shift.strength", "effect_id": "hue", "points": [
        {"time": 0, "value": 1, "ease": "hold"}, {"time": .5, "value": 1.5, "ease": "hold"},
        {"time": .8, "value": 1}]}]
    plan = _compile(project, paths, probes, tmp_path, ffmpeg_executable=ffmpeg)
    rendered = subprocess.run(plan.arguments, capture_output=True, timeout=20)
    assert rendered.returncode == 0, rendered.stderr.decode(errors="replace")[-2000:]
    pixels = subprocess.run([ffmpeg, "-v", "error", "-threads", "1", "-i", str(tmp_path / "animation.mp4"),
        "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"], capture_output=True, check=True, timeout=20).stdout
    assert len(pixels) == 20 * 32 * 32 * 3

    def pixel(frame, x):
        start = (frame * 32 * 32 + 16 * 32 + x) * 3
        return tuple(pixels[start:start + 3])

    assert max(pixel(2, 4)) < 12 and max(pixel(18, 4)) < 12
    assert max(pixel(13, 4)) > 100
    assert pixel(2, 24)[0] > 200

    clip["keyframes"][0]["property"] = "transform.scale"
    clip["keyframes"][0].pop("effect_id")
    with pytest.raises(VmeFfmpegCompileError, match="key_color supports only"):
        _compile(project, paths, probes, tmp_path)
