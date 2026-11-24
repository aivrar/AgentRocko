"""VME layers (donor timeline parity): reorder, duplicate, settings and render mix."""

from __future__ import annotations

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.vme_track_mix import apply_track_mix, remap_track_references, validate_track_mix

from .test_vme_application_services import _insert_audio_clip, _runtime


def _apply(projects, bindings, context, command, name):
    current = projects.load_current()
    return bindings["vme.timeline"].handler(context, {
        "action": "apply", "project": {"kind": "current"},
        "expected_change_token": current["change_token"],
        "command_id": name, "idempotency_key": name + "-key", "command": command,
    })


def _timeline(projects):
    return projects.load_current()["project"]["timeline"]


def _image(artifacts, projects, bindings, context, clip_id, track, start=0.0):
    visual = artifacts.put_bytes(b"image-" + clip_id.encode(), media_type="image/png", producer="test")
    _apply(projects, bindings, context, {
        "type": "insert_artifact_clip", "artifact_id": visual.artifact_id, "media_id": "m-" + clip_id,
        "clip": {"id": clip_id, "type": "image", "track": track, "timeline_start": start, "duration": 2},
    }, "insert-" + clip_id)


def test_add_settings_reorder_and_exact_undo(tmp_path):
    projects, artifacts, _authority, bindings, context = _runtime(tmp_path)
    _insert_audio_clip(projects, artifacts, bindings, context)
    _apply(projects, bindings, context, {"type": "add_track", "track": {
        "track": 3, "type": "video", "name": "Overlay"}}, "add-overlay")
    _image(artifacts, projects, bindings, context, "logo", 3)
    before = _timeline(projects)

    settings = _apply(projects, bindings, context, {"type": "update_track", "track": 3, "patch": {
        "opacity": 0.5, "blend_mode": "screen", "muted": True, "collapsed": True}}, "settings")
    assert _timeline(projects)["tracks"][-1]["blend_mode"] == "screen"
    with pytest.raises(ApplicationServiceError):
        _apply(projects, bindings, context, {"type": "update_track", "track": 3,
                                             "patch": {"blend_mode": "dissolve"}}, "bad-blend")
    _apply(projects, bindings, context, settings["inverse"], "undo-settings")

    # Move the overlay above the base video: clips follow their layer.
    moved = _apply(projects, bindings, context, {"type": "renumber_tracks", "mapping": [
        {"from": 3, "to": 0}, {"from": 0, "to": 3}]}, "move-up")
    timeline = _timeline(projects)
    assert [(t["track"], t.get("name")) for t in timeline["tracks"]][:1] == [(0, "Overlay")]
    assert next(c for c in timeline["clips"] if c["id"] == "logo")["track"] == 0
    _apply(projects, bindings, context, moved["inverse"], "undo-move")
    assert _timeline(projects) == before

    for bad, name in (([{"from": 3, "to": 1}], "merge"), ([{"from": 9, "to": 10}], "missing"),
                      ([{"from": 3, "to": 3}], "noop")):
        with pytest.raises(ApplicationServiceError):
            _apply(projects, bindings, context, {"type": "renumber_tracks", "mapping": bad}, "bad-" + name)


def test_duplicate_layer_copies_clips_and_undo_redo_round_trip(tmp_path):
    projects, artifacts, _authority, bindings, context = _runtime(tmp_path)
    _image(artifacts, projects, bindings, context, "shot-a", 0, 0.0)
    _image(artifacts, projects, bindings, context, "shot-b", 0, 2.0)
    _apply(projects, bindings, context, {"type": "update_track", "track": 0,
                                         "patch": {"solo": True, "locked": True, "opacity": 0.8}}, "mix")
    before = _timeline(projects)
    # Insert below the source: shift later layers, then duplicate into the gap.
    duplicate = _apply(projects, bindings, context, {"type": "compound", "commands": [
        {"type": "renumber_tracks", "mapping": [{"from": 1, "to": 3}, {"from": 2, "to": 4}]},
        {"type": "duplicate_track", "track": 0, "to_track": 1, "clip_ids": ["shot-a-2", "shot-b-2"]},
    ]}, "duplicate")
    timeline = _timeline(projects)
    copy = next(t for t in timeline["tracks"] if t["track"] == 1)
    assert copy["name"] == "Video copy" and copy["solo"] is False and copy["locked"] is False
    assert copy["opacity"] == 0.8
    assert sorted(c["id"] for c in timeline["clips"] if c["track"] == 1) == ["shot-a-2", "shot-b-2"]
    with pytest.raises(ApplicationServiceError):
        _apply(projects, bindings, context, {"type": "duplicate_track", "track": 0, "to_track": 5,
                                             "clip_ids": ["shot-a"]}, "bad-ids")

    undo = duplicate["inverse"]
    undone = _apply(projects, bindings, context, undo, "undo-duplicate")
    assert _timeline(projects) == before
    # Redo applies the inverse of the undo, which contains a flattened cascade.
    _apply(projects, bindings, context, undone["inverse"], "redo-duplicate")
    assert _timeline(projects) == timeline


def test_delete_layer_cascade_undo_and_redo(tmp_path):
    projects, artifacts, _authority, bindings, context = _runtime(tmp_path)
    _insert_audio_clip(projects, artifacts, bindings, context)
    before = _timeline(projects)
    deleted = _apply(projects, bindings, context, {"type": "remove_track", "track": 1, "cascade": True}, "delete")
    after = _timeline(projects)
    assert all(c["track"] != 1 for c in after["clips"])
    undone = _apply(projects, bindings, context, deleted["inverse"], "undo-delete")
    assert _timeline(projects) == before
    _apply(projects, bindings, context, {"type": "compound", "commands": [undone["inverse"]]}, "redo-delete")
    assert _timeline(projects) == after


def test_track_references_follow_renumbering():
    timeline = {"beat_sources": [{"id": "s", "mode": "audio_track", "audio_track": 1,
                                  "attachments": [{"audio_track": 1}]}],
                "tracks": [{"track": 1, "beat_sources": [{"mode": "audio_track", "audio_track": 1}]}],
                "clips": [{"id": "c", "beat_sources": [{"mode": "audio_clip", "audio_clip_id": "c"}]}]}
    remap_track_references(timeline, {1: 4})
    assert timeline["beat_sources"][0]["audio_track"] == 4
    assert timeline["beat_sources"][0]["attachments"][0]["audio_track"] == 4
    assert timeline["tracks"][0]["beat_sources"][0]["audio_track"] == 4
    assert timeline["clips"][0]["beat_sources"][0] == {"mode": "audio_clip", "audio_clip_id": "c"}


@pytest.mark.parametrize("patch", [{"volume": 3}, {"opacity": -0.1}, {"quality": "loud"},
                                   {"normalize_target": -4}, {"solo": "yes"}, {"name": "x" * 121},
                                   {"effects": [1]}])
def test_invalid_layer_settings_are_rejected(patch):
    with pytest.raises(ValueError):
        validate_track_mix({"track": 0, "type": "video", **patch}, "track")


def test_render_mix_follows_donor_mute_solo_and_opacity_rules():
    timeline = {"tracks": [
        {"track": 0, "type": "video", "opacity": 0.4, "blend_mode": "screen", "effects": [{"type": "blur"}]},
        {"track": 1, "type": "video"},
        {"track": 2, "type": "audio", "volume": 1.5, "normalize": True, "normalize_target": -14,
         "quality": "voice"},
        {"track": 3, "type": "audio", "muted": True},
    ]}
    clips = [{"id": "a", "type": "video", "track": 0}, {"id": "b", "type": "video", "track": 1},
             {"id": "c", "type": "audio", "track": 2}, {"id": "d", "type": "audio", "track": 3},
             {"id": "legacy", "type": "video", "track": 9, "track_opacity": 0.3}]
    apply_track_mix(timeline, clips)
    a, b, c, d, legacy = clips
    assert (a["track_opacity"], a["blend_mode"], a["track_effects"]) == (0.4, "screen", [{"type": "blur"}])
    assert "track_opacity" not in b and "track_muted" not in b, "unset layer fields keep clip defaults"
    assert (c["track_volume"], c["normalize_audio"], c["normalize_target"], c["audio_quality"]) == (
        1.5, True, -14.0, "voice")
    assert d["track_muted"] is True and legacy["track_opacity"] == 0.3

    timeline["tracks"][1]["solo"] = True  # visual solo hides other visual layers
    clips = [{"id": "a", "type": "video", "track": 0}, {"id": "b", "type": "video", "track": 1},
             {"id": "c", "type": "audio", "track": 2}]
    apply_track_mix(timeline, clips)
    assert clips[0]["track_opacity"] == 0.0 and clips[0]["track_muted"] is True
    assert clips[1].get("track_opacity", 1.0) == 1.0 and clips[1]["track_muted"] is False
    assert clips[2]["track_muted"] is False

    timeline["tracks"][1]["solo"] = False
    timeline["tracks"][2]["solo"] = True  # audio solo silences everything else
    clips = [{"id": "b", "type": "video", "track": 1}, {"id": "c", "type": "audio", "track": 2}]
    apply_track_mix(timeline, clips)
    assert clips[0]["track_muted"] is True and clips[1]["track_muted"] is False


def test_layer_settings_reach_the_compiled_render(tmp_path):
    from agent_rocko.vme_ffmpeg_compiler import VmeMediaProbe, compile_vme_ffmpeg_plan

    projects, artifacts, _authority, bindings, context = _runtime(tmp_path)
    source = _insert_audio_clip(projects, artifacts, bindings, context)
    _image(artifacts, projects, bindings, context, "still", 0)
    still = next(m for m in projects.load_current()["project"]["media_bin"] if m["media_id"] == "m-still")
    still_manifest = artifacts.get(still["artifact_id"])
    probes = {"beat-audio-media": VmeMediaProbe(source.artifact_id, False, True, 0, 0, 4.0, None),
              "m-still": VmeMediaProbe(still_manifest.artifact_id, True, False, 32, 32, None, None)}
    paths = {"beat-audio-media": artifacts.root / source.relative_path,
             "m-still": artifacts.root / still_manifest.relative_path}

    def plan():
        return compile_vme_ffmpeg_plan(projects.load_current()["project"], source_paths=paths,
                                       probes=probes, output_path=tmp_path / "out.mp4")

    _apply(projects, bindings, context, {"type": "update_track", "track": 1,
                                         "patch": {"volume": 1.5, "quality": "voice"}}, "loud")
    compiled = plan().filter_complex
    assert "volume=1.500000" in compiled and "highpass=f=80" in compiled
    _apply(projects, bindings, context, {"type": "update_track", "track": 1, "patch": {"muted": True}}, "mute")
    assert "volume=0.000000" in plan().filter_complex


def test_text_clip_commands_from_the_editor_apply_and_render(tmp_path):
    from agent_rocko.vme_ffmpeg_compiler import VmeMediaProbe, compile_vme_ffmpeg_plan

    projects, artifacts, _authority, bindings, context = _runtime(tmp_path)
    _image(artifacts, projects, bindings, context, "still", 0)
    style = {"font_family": "DejaVu Sans", "font_size": 72, "color": "#ffffff", "box": True,
             "box_color": "#000000", "box_opacity": 0.35, "align": "center", "valign": "middle",
             "stroke": False, "stroke_color": "#000000", "stroke_width": 2, "shadow": False}
    # "+ Text clip" on a project whose text layer was removed: add the layer and the clip together.
    _apply(projects, bindings, context, {"type": "remove_track", "track": 2}, "drop-text-layer")
    added = _apply(projects, bindings, context, {"type": "compound", "commands": [
        {"type": "add_track", "track": {"track": 3, "type": "text", "name": "Text"}},
        {"type": "add_clip", "clip": {"id": "title", "type": "text", "track": 3, "timeline_start": 0,
                                      "duration": 3, "text": "Text", "text_style": style}},
    ]}, "add-text")
    edited = _apply(projects, bindings, context, {"type": "update_clip", "clip_id": "title", "patch": {
        "text": "Hello AR", "text_style": {**style, "color": "#ffcc00", "stroke": True, "stroke_width": 4}}},
        "edit-text")
    title = next(c for c in _timeline(projects)["clips"] if c["id"] == "title")
    assert title["text"] == "Hello AR" and title["text_style"]["color"] == "#ffcc00"

    still = next(m for m in projects.load_current()["project"]["media_bin"] if m["media_id"] == "m-still")
    manifest = artifacts.get(still["artifact_id"])
    plan = compile_vme_ffmpeg_plan(
        projects.load_current()["project"],
        source_paths={"m-still": artifacts.root / manifest.relative_path},
        probes={"m-still": VmeMediaProbe(manifest.artifact_id, True, False, 32, 32, None, None)},
        output_path=tmp_path / "out.mp4")
    assert "fontcolor=0xffcc00" in plan.filter_complex and "borderw=" in plan.filter_complex
    _apply(projects, bindings, context, edited["inverse"], "undo-edit")
    _apply(projects, bindings, context, added["inverse"], "undo-add")
    assert all(c["id"] != "title" for c in _timeline(projects)["clips"])


def test_media_placement_commands_from_the_editor_apply_and_undo(tmp_path):
    projects, artifacts, _authority, bindings, context = _runtime(tmp_path)
    _image(artifacts, projects, bindings, context, "still", 0)
    sound = artifacts.put_bytes(b"RIFF\x00\x00\x00\x00WAVEplace", media_type="audio/wav", producer="test")
    _apply(projects, bindings, context, {"type": "register_artifact", "artifact_id": sound.artifact_id,
                                         "media_id": "m-sound", "display_name": "Sound"}, "register-sound")
    _apply(projects, bindings, context, {"type": "update_track", "track": 0, "patch": {"locked": True}}, "lock")
    # "Add to timeline" with the still and the sound selected while the video layer is locked.
    placed = _apply(projects, bindings, context, {"type": "compound", "commands": [
        {"type": "add_track", "track": {"track": 3, "type": "video", "name": "Video 2"}},
        {"type": "add_clip", "clip": {"id": "c-still", "type": "image", "track": 3, "media_id": "m-still",
                                      "timeline_start": 2, "in_time": 0, "duration": 4}},
        {"type": "add_clip", "clip": {"id": "c-sound", "type": "audio", "track": 1, "media_id": "m-sound",
                                      "timeline_start": 2, "in_time": 0, "out_time": 7.5}},
    ]}, "place")
    clips = {c["id"]: c for c in _timeline(projects)["clips"]}
    assert clips["c-still"]["track"] == 3 and clips["c-sound"]["out_time"] == 7.5
    _apply(projects, bindings, context, placed["inverse"], "undo-place")
    timeline = _timeline(projects)
    assert not {"c-still", "c-sound"} & {c["id"] for c in timeline["clips"]}
    assert all(t["track"] != 3 for t in timeline["tracks"])


def test_beat_tool_commands_from_the_editor_apply_and_undo(tmp_path):
    projects, artifacts, _authority, bindings, context = _runtime(tmp_path)
    _image(artifacts, projects, bindings, context, "long", 0)
    _apply(projects, bindings, context, {"type": "update_clip", "clip_id": "long", "patch": {"duration": 2.2}}, "len")
    # "Split on beats" at a 120 BPM grid: later pieces are split inside the same compound.
    pieces = [("long", 0.0), ("piece-1", 0.5), ("piece-2", 1.0), ("piece-3", 1.5)]
    commands = []
    for (clip_id, start), (new_id, cut) in zip(pieces, pieces[1:] + [("piece-4", 2.0)]):
        commands.append({"type": "update_clip", "clip_id": clip_id, "patch": {"duration": round(cut - start, 3)}})
        commands.append({"type": "add_clip", "clip": {"id": new_id, "type": "image", "track": 0, "media_id": "m-long",
                                                      "timeline_start": cut, "in_time": 0,
                                                      "duration": round(2.2 - cut, 3)}})
    split = _apply(projects, bindings, context, {"type": "compound", "commands": commands}, "split-beats")
    clips = {c["id"]: c for c in _timeline(projects)["clips"]}
    assert [clips[k]["duration"] for k in ("long", "piece-1", "piece-2", "piece-3", "piece-4")] == [0.5] * 4 + [0.2]
    # "Snap clip starts" and "Beat montage" shapes.
    snapped = _apply(projects, bindings, context, {"type": "compound", "commands": [
        {"type": "move_clip", "clip_id": "piece-4", "timeline_start": 2.5, "track": 0},
        {"type": "move_clip", "clip_id": "piece-3", "timeline_start": 2.0, "track": 0},
    ]}, "snap")
    montage = _apply(projects, bindings, context, {"type": "compound", "commands": [
        {"type": "add_clip", "clip": {"id": "beat-1", "type": "image", "track": 0, "media_id": "m-long",
                                      "timeline_start": 3.0, "in_time": 0, "duration": 0.5}},
        {"type": "add_clip", "clip": {"id": "beat-2", "type": "image", "track": 0, "media_id": "m-long",
                                      "timeline_start": 3.5, "in_time": 0, "duration": 0.5}},
    ]}, "montage")
    for receipt, name in ((montage, "undo-montage"), (snapped, "undo-snap"), (split, "undo-split")):
        _apply(projects, bindings, context, receipt["inverse"], name)
    timeline = _timeline(projects)
    assert [c["id"] for c in timeline["clips"]] == ["long"] and timeline["clips"][0]["duration"] == 2.2


def test_layer_effects_from_the_editor_reach_every_clip_on_the_layer(tmp_path):
    from agent_rocko.vme_ffmpeg_compiler import VmeMediaProbe, compile_vme_ffmpeg_plan

    projects, artifacts, _authority, bindings, context = _runtime(tmp_path)
    _image(artifacts, projects, bindings, context, "still", 0)
    scanlines = {"type": "scanlines", "spacing": 6, "thickness": 2, "line_opacity": 0.3,
                 "scroll_speed": 0, "flicker": 0, "rgb_split": 0}
    # The Visual effects editor on a layer prepares update_track with the whole effect list.
    applied = _apply(projects, bindings, context, {"type": "update_track", "track": 0,
                                                   "patch": {"effects": [scanlines]}}, "layer-fx")
    track = next(t for t in _timeline(projects)["tracks"] if t["track"] == 0)
    assert track["effects"] == [scanlines]
    still = next(m for m in projects.load_current()["project"]["media_bin"] if m["media_id"] == "m-still")
    manifest = artifacts.get(still["artifact_id"])
    plan = compile_vme_ffmpeg_plan(
        projects.load_current()["project"],
        source_paths={"m-still": artifacts.root / manifest.relative_path},
        probes={"m-still": VmeMediaProbe(manifest.artifact_id, True, False, 32, 32, None, None)},
        output_path=tmp_path / "out.mp4")
    assert "drawgrid=x=0:y=0:width=iw:height=6:thickness=2:color=black@0.300" in plan.filter_complex
    _apply(projects, bindings, context, applied["inverse"], "undo-layer-fx")
    assert "effects" not in next(t for t in _timeline(projects)["tracks"] if t["track"] == 0)


def test_text_animation_presets_from_the_editor_render(tmp_path):
    from agent_rocko.vme_ffmpeg_compiler import VmeMediaProbe, compile_vme_ffmpeg_plan

    projects, artifacts, _authority, bindings, context = _runtime(tmp_path)
    _image(artifacts, projects, bindings, context, "still", 0)
    _apply(projects, bindings, context, {"type": "add_clip", "clip": {
        "id": "title", "type": "text", "track": 2, "timeline_start": 0, "duration": 2, "text": "Hi"}}, "add-title")
    # "Pop in" with the default duration and ease, exactly as the text panel prepares it.
    pop_in = [
        {"property": "text.opacity", "points": [{"time": 0, "value": 0, "ease": "ease_out"},
                                                {"time": 0.6, "value": 1, "ease": "ease_out"}]},
        {"property": "text.scale", "points": [{"time": 0, "value": 0.65, "ease": "ease_out"},
                                              {"time": 0.432, "value": 1.08, "ease": "ease_out"},
                                              {"time": 0.6, "value": 1, "ease": "ease_in_out"}]},
    ]

    def plan():
        project = projects.load_current()["project"]
        still = next(m for m in project["media_bin"] if m["media_id"] == "m-still")
        manifest = artifacts.get(still["artifact_id"])
        return compile_vme_ffmpeg_plan(
            project, source_paths={"m-still": artifacts.root / manifest.relative_path},
            probes={"m-still": VmeMediaProbe(manifest.artifact_id, True, False, 32, 32, None, None)},
            output_path=tmp_path / "out.mp4").filter_complex

    still_text = plan()
    animated = _apply(projects, bindings, context, {"type": "update_clip", "clip_id": "title",
                                                    "patch": {"keyframes": pop_in}}, "animate")
    moving_text = plan()
    assert moving_text != still_text and "1.08" in moving_text
    _apply(projects, bindings, context, animated["inverse"], "undo-animate")
    assert plan() == still_text


def test_motion_presets_from_the_editor_render_and_reset(tmp_path):
    from agent_rocko.vme_ffmpeg_compiler import VmeMediaProbe, compile_vme_ffmpeg_plan

    projects, artifacts, _authority, bindings, context = _runtime(tmp_path)
    _image(artifacts, projects, bindings, context, "still", 0)

    def plan():
        project = projects.load_current()["project"]
        still = next(m for m in project["media_bin"] if m["media_id"] == "m-still")
        manifest = artifacts.get(still["artifact_id"])
        return compile_vme_ffmpeg_plan(
            project, source_paths={"m-still": artifacts.root / manifest.relative_path},
            probes={"m-still": VmeMediaProbe(manifest.artifact_id, True, False, 32, 32, None, None)},
            output_path=tmp_path / "out.mp4").filter_complex

    static = plan()
    # "Rotate in" from the left over 1 s, as the Motion panel prepares it.
    rotate_in = [
        {"property": "transform.rotation", "points": [{"time": 0, "value": -18, "ease": "ease_out"},
                                                      {"time": 1, "value": 0, "ease": "ease_out"}]},
        {"property": "transform.opacity", "points": [{"time": 0, "value": 0, "ease": "ease_out"},
                                                     {"time": 1, "value": 1, "ease": "ease_out"}]},
    ]
    _apply(projects, bindings, context, {"type": "update_clip", "clip_id": "still",
                                         "patch": {"keyframes": rotate_in}}, "motion")
    assert plan() != static
    # "Center reset": the donor default transform and no motion keyframes.
    reset = {"fit": "output", "x": 0.5, "y": 0.5, "scale": 1, "rotation": 0, "opacity": 1, "scale_x": 1,
             "scale_y": 1, "anchor_x": 0.5, "anchor_y": 0.5, "crop_left": 0, "crop_right": 0, "crop_top": 0,
             "crop_bottom": 0}
    _apply(projects, bindings, context, {"type": "update_clip", "clip_id": "still",
                                         "patch": {"transform": reset, "keyframes": []}}, "reset")
    assert plan() == static


def test_effect_paste_and_clear_timeline_from_the_editor_apply_and_undo(tmp_path):
    projects, artifacts, _authority, bindings, context = _runtime(tmp_path)
    _image(artifacts, projects, bindings, context, "a", 0)
    _image(artifacts, projects, bindings, context, "b", 0, start=2.0)
    _apply(projects, bindings, context, {"type": "add_transition", "collection": "transitions", "transition": {
        "id": "fade-ab", "type": "fade", "duration": 0.5, "from_clip_id": "a", "to_clip_id": "b"}}, "fade")
    grain = {"type": "grain", "strength": 0.4}
    _apply(projects, bindings, context, {"type": "update_clip", "clip_id": "a", "patch": {
        "effects": [grain],
        "keyframes": [{"property": "transform.x", "points": [{"time": 0, "value": 0.5, "ease": "linear"}]}]}},
        "fx-a")
    # "Paste effects" onto b, then onto layer 0.
    pasted = _apply(projects, bindings, context, {"type": "update_clip", "clip_id": "b",
                                                  "patch": {"effects": [grain]}}, "paste")
    layer = _apply(projects, bindings, context, {"type": "update_track", "track": 0,
                                                 "patch": {"effects": [grain]}}, "paste-layer")
    clips = {c["id"]: c for c in _timeline(projects)["clips"]}
    assert clips["b"]["effects"] == [grain]
    # "Clear": one compound, last clip first so undo restores the clip order exactly;
    # transitions go with their clips and come back on undo.
    cleared = _apply(projects, bindings, context, {"type": "compound", "commands": [
        {"type": "remove_clip", "clip_id": "b"}, {"type": "remove_clip", "clip_id": "a"}]}, "clear")
    timeline = _timeline(projects)
    assert timeline["clips"] == [] and timeline["transitions"] == []
    _apply(projects, bindings, context, cleared["inverse"], "undo-clear")
    timeline = _timeline(projects)
    assert [c["id"] for c in timeline["clips"]] == ["a", "b"]
    assert [t["id"] for t in timeline["transitions"]] == ["fade-ab"]
    for receipt, name in ((layer, "undo-layer"), (pasted, "undo-paste")):
        _apply(projects, bindings, context, receipt["inverse"], name)
    assert "effects" not in {c["id"]: c for c in _timeline(projects)["clips"]}["b"]


def test_edit_mode_moves_from_the_editor_apply_and_undo(tmp_path):
    projects, artifacts, _authority, bindings, context = _runtime(tmp_path)
    _image(artifacts, projects, bindings, context, "long", 0)
    _apply(projects, bindings, context, {"type": "update_clip", "clip_id": "long", "patch": {"duration": 6}}, "len")
    _image(artifacts, projects, bindings, context, "next", 0, start=6.0)
    _apply(projects, bindings, context, {"type": "add_track", "track": {"track": 3, "type": "video"}}, "layer")
    _image(artifacts, projects, bindings, context, "mover", 3)
    before = _timeline(projects)["clips"]
    # Overwrite: drop the 2 s clip at 2 s on layer 0; "long" keeps 0-2 and 4-6.
    overwrite = _apply(projects, bindings, context, {"type": "compound", "commands": [
        {"type": "move_clip", "clip_id": "mover", "timeline_start": 2, "track": 0},
        {"type": "update_clip", "clip_id": "long", "patch": {"duration": 2}},
        {"type": "add_clip", "clip": {"id": "cut-1", "type": "image", "track": 0, "media_id": "m-long",
                                      "timeline_start": 2, "in_time": 2, "duration": 4}},
        {"type": "update_clip", "clip_id": "cut-1", "patch": {"timeline_start": 4, "in_time": 4, "duration": 2}},
    ]}, "overwrite")
    spans = sorted((c["timeline_start"], c["id"]) for c in _timeline(projects)["clips"] if c["track"] == 0)
    assert spans == [(0, "long"), (2, "mover"), (4, "cut-1"), (6.0, "next")]
    _apply(projects, bindings, context, overwrite["inverse"], "undo-overwrite")
    assert sorted(map(str, _timeline(projects)["clips"])) == sorted(map(str, before))
    # Insert: land at 6 s and ripple "next" right by the clip length.
    insert = _apply(projects, bindings, context, {"type": "compound", "commands": [
        {"type": "move_clip", "clip_id": "mover", "timeline_start": 6, "track": 0},
        {"type": "move_clip", "clip_id": "next", "timeline_start": 8, "track": 0},
    ]}, "insert")
    assert {c["id"]: c["timeline_start"] for c in _timeline(projects)["clips"]}["next"] == 8
    _apply(projects, bindings, context, insert["inverse"], "undo-insert")
    assert sorted(map(str, _timeline(projects)["clips"])) == sorted(map(str, before))


@pytest.mark.parametrize("kind", ["selection", "layer"])
def test_partial_delete_undo_restores_clip_compositing_order(tmp_path, kind):
    projects, artifacts, _authority, bindings, context = _runtime(tmp_path)
    _apply(projects, bindings, context, {"type": "add_track", "track": {"track": 3, "type": "video"}}, "layer")
    for clip_id, track in (("a", 0), ("b", 3), ("c", 0), ("d", 3), ("e", 0)):
        _image(artifacts, projects, bindings, context, clip_id, track)
    before = _timeline(projects)
    command = ({"type": "compound", "commands": [{"type": "remove_clip", "clip_id": "d"},
                {"type": "remove_clip", "clip_id": "b"}]} if kind == "selection" else
               {"type": "remove_track", "track": 3, "cascade": True})
    deleted = _apply(projects, bindings, context, command, "delete")
    after = _timeline(projects)
    undone = _apply(projects, bindings, context, deleted["inverse"], "undo")
    assert _timeline(projects) == before
    _apply(projects, bindings, context, undone["inverse"], "redo")
    assert _timeline(projects) == after


def test_group_overwrite_real_ui_commands_apply_and_undo_exactly(tmp_path):
    import json
    import subprocess
    from pathlib import Path

    projects, artifacts, _authority, bindings, context = _runtime(tmp_path)
    _apply(projects, bindings, context, {"type": "add_track", "track": {"track": 3, "type": "video"}}, "layer")
    _image(artifacts, projects, bindings, context, "long", 0)
    _apply(projects, bindings, context, {"type": "update_clip", "clip_id": "long", "patch": {"duration": 10}}, "length")
    _image(artifacts, projects, bindings, context, "a", 3)
    _image(artifacts, projects, bindings, context, "b", 3, start=4)
    before = _timeline(projects)
    script = """import fs from 'node:fs';
import { editModeGroupMoveCommand } from './src/agent_rocko/ui/vme-edit-modes.js';
const p = JSON.parse(fs.readFileSync(0, 'utf8')); let id = 0;
console.log(JSON.stringify(editModeGroupMoveCommand(p, p.timeline.clips.find(c => c.id === 'a'),
  ['a', 'b'], 2, 0, 'overwrite', () => 'cut-' + (++id))));"""
    result = subprocess.run(["node", "--input-type=module", "-e", script],
                            input=json.dumps(projects.load_current()["project"]), text=True,
                            capture_output=True, cwd=Path(__file__).resolve().parents[2], check=True, timeout=15)
    receipt = _apply(projects, bindings, context, json.loads(result.stdout), "group-move")
    spans = sorted((c["timeline_start"], c["duration"]) for c in _timeline(projects)["clips"])
    assert spans == [(0, 2), (2, 2), (4, 2), (6, 2), (8, 2)]
    _apply(projects, bindings, context, receipt["inverse"], "undo-group")
    assert _timeline(projects) == before
