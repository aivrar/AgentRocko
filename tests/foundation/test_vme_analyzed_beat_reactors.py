from __future__ import annotations

import copy
from dataclasses import replace

import pytest

from vme_core.audio_beat_attachments import (
    AudioBeatEvent,
    QualifiedAudioBeatAttachment,
)
from vme_core.manual_beat_reactors import (
    MAX_ANALYZED_BEAT_EVENTS_PER_CLIP,
    ManualBeatReactorError,
    compile_manual_beat_reactor_plan,
)


MAP_ID = "sha256:" + "b" * 64
RECEIPT_ID = "sha256:" + "c" * 64
SOURCE_ID = "sha256:" + "a" * 64


def _events(count=4, *, spacing=0.5):
    result = []
    for index in range(count):
        beat = index % 4 + 1
        strength = (0.9, 0.5, 0.8, 0.6)[index % 4]
        result.append(
            AudioBeatEvent(
                time=round((index + 1) * spacing, 6),
                strength=strength,
                bar=index // 4 + 1,
                beat=beat,
                kind="downbeat" if beat == 1 else ("strong" if strength >= 0.72 else "beat"),
            )
        )
    return tuple(result)


def _attachment(*, events=None, source_start=1.0, source_in=0.25, source_out=3.25):
    return QualifiedAudioBeatAttachment(
        source_id="analyzed-source",
        mode="audio_clip",
        source_clip_id="music",
        source_track=1,
        source_media_id="music-media",
        source_artifact_id=SOURCE_ID,
        source_size_bytes=4096,
        source_timeline_start=source_start,
        source_in_time=source_in,
        source_out_time=source_out,
        beat_map_artifact_id=MAP_ID,
        processing_receipt_artifact_id=RECEIPT_ID,
        analysis_operation_id="analysis-operation-1",
        analysis_request_sha256="d" * 64,
        map_duration=4.0,
        offset=0.1,
        events=_events() if events is None else tuple(events),
    )


def _source():
    return {
        "id": "analyzed-source",
        "mode": "audio_clip",
        "audio_clip_id": "music",
        "beat_map_artifact_id": MAP_ID,
        "processing_receipt_artifact_id": RECEIPT_ID,
        "offset": 0.1,
    }


def _reactor(*, division="beat", beat_filter="all", min_strength=0.0):
    return {
        "id": "analyzed-reactor",
        "enabled": True,
        "source_id": "analyzed-source",
        "scope": "project",
        "targets": [
            {
                "property": "transform.scale",
                "base": 1.0,
                "amount": 0.2,
                "min": 0.8,
                "max": 1.4,
                "mix_mode": "multiply",
            }
        ],
        "triggers": {
            "division": division,
            "beat_filter": beat_filter,
            "min_strength": min_strength,
            "phase_offset": 0.05,
        },
        "response": {
            "attack": 0.025,
            "release": 0.18,
            "smooth": 0.2,
            "intensity": 1.0,
            "randomness": 0.0,
        },
    }


def _inputs(*, reactor=None, visual_start=0.0, visual_duration=5.0):
    clips = [
        {
            "id": "visual",
            "type": "video",
            "track": 0,
            "media_id": "visual-media",
            "timeline_start": visual_start,
            "duration": visual_duration,
        },
        {
            "id": "music",
            "type": "audio",
            "track": 1,
            "media_id": "music-media",
            "timeline_start": 1.0,
            "in_time": 0.25,
            "out_time": 3.25,
        },
    ]
    timeline = {
        "tracks": [
            {"track": 0, "type": "video"},
            {"track": 1, "type": "audio"},
        ],
        "clips": clips,
        "beat_sources": [_source()],
        "beat_reactors": [_reactor() if reactor is None else reactor],
    }
    return timeline, clips, [visual_start, 1.0], [visual_duration, 3.0]


def _compile(*, attachment=None, reactor=None, visual_start=0.0, visual_duration=5.0):
    timeline, clips, starts, durations = _inputs(
        reactor=reactor,
        visual_start=visual_start,
        visual_duration=visual_duration,
    )
    return compile_manual_beat_reactor_plan(
        timeline,
        clips,
        starts,
        durations,
        analyzed_attachments=(_attachment() if attachment is None else attachment,),
    )


def _combined_inputs(*, visual_start=0.0, visual_duration=8.0):
    timeline, clips, starts, durations = _inputs(visual_start=visual_start, visual_duration=visual_duration)
    second = {**clips[1], "id": "music-second", "timeline_start": 6.0, "in_time": 1.0, "out_time": 2.25}
    clips.append(second)
    starts.append(6.0)
    durations.append(1.25)
    timeline["beat_sources"] = [{"id": "analyzed-source", "mode": "audio_track", "audio_track": 1,
        "offset": 0.1, "attachments": [
            {"audio_clip_id": item["id"], "beat_map_artifact_id": MAP_ID,
             "processing_receipt_artifact_id": RECEIPT_ID} for item in clips[1:]]}]
    timeline["beat_reactors"][0]["targets"] = [{"property": "light_flash.strength", "base": 0.7,
        "amount": 0.3, "min": 0, "max": 2, "mix_mode": "override"}]
    attachments = (replace(_attachment(), mode="audio_track"),
        replace(_attachment(events=_events()[1:], source_start=6.0, source_in=1.0, source_out=2.25),
                mode="audio_track", source_clip_id="music-second"))
    return timeline, clips, starts, durations, attachments


def test_combined_track_events_preserve_trim_placement_order_and_source_isolation():
    timeline, clips, starts, durations, attachments = _combined_inputs()
    plan = compile_manual_beat_reactor_plan(timeline, clips, starts, durations, analyzed_attachments=attachments)
    assert plan.analyzed_source_count == 1
    assert plan.analyzed_selected_event_count == 7
    expression = plan.projection(0).expressions[0].timeline_value_expression
    # Include the reactor phase .05; each clip starts its own trimmed source timeline.
    assert "(t-1.4)" in expression and "(t-6.15)" in expression and "(t-7.15)" in expression
    reordered = copy.deepcopy(timeline)
    reordered["beat_sources"][0]["attachments"].reverse()
    other = compile_manual_beat_reactor_plan(reordered, clips, starts, durations, analyzed_attachments=attachments[::-1])
    assert other.projection(0).expressions == plan.projection(0).expressions
    with pytest.raises(ManualBeatReactorError, match="exact qualified"):
        compile_manual_beat_reactor_plan(timeline, clips, starts, durations, analyzed_attachments=attachments[:1])
    with pytest.raises(ManualBeatReactorError, match="differs"):
        compile_manual_beat_reactor_plan(timeline, clips, starts, durations,
            analyzed_attachments=(attachments[0], replace(attachments[1], source_track=2)))


def test_combined_track_silence_has_no_base_flash_and_empty_valid_track_is_inactive():
    timeline, clips, starts, durations, attachments = _combined_inputs(visual_start=4.5, visual_duration=0.5)
    plan = compile_manual_beat_reactor_plan(timeline, clips, starts, durations, analyzed_attachments=attachments)
    assert plan.projection(0).expressions == ()
    assert plan.analyzed_applied_reactor_count == 0
    empty = copy.deepcopy(timeline)
    empty["clips"] = clips[:1]
    empty["beat_sources"][0]["attachments"] = []
    plan = compile_manual_beat_reactor_plan(empty, clips[:1], starts[:1], durations[:1])
    assert plan.projection(0).expressions == () and plan.analyzed_selected_event_count == 0
    empty["beat_sources"][0]["audio_track"] = 77
    with pytest.raises(ManualBeatReactorError, match="audio track"):
        compile_manual_beat_reactor_plan(empty, clips[:1], starts[:1], durations[:1])


def test_combined_track_event_limit_applies_to_total_not_each_member():
    timeline, clips, starts, durations, attachments = _combined_inputs()
    events = _events(25, spacing=0.025)
    crowded = tuple(replace(item, source_timeline_start=1.0, source_in_time=0, source_out_time=3.25, events=events) for item in attachments)
    with pytest.raises(ManualBeatReactorError, match="per-clip bound"):
        compile_manual_beat_reactor_plan(timeline, clips, starts, durations, analyzed_attachments=crowded)


def test_analyzed_events_compile_at_exact_source_timeline_coordinates():
    plan = _compile()

    assert plan.source_count == 0
    assert plan.reactor_count == 0
    assert plan.target_binding_count == 0
    assert plan.analyzed_source_count == 1
    assert plan.analyzed_reactor_count == 1
    assert plan.analyzed_enabled_reactor_count == 1
    assert plan.analyzed_applied_reactor_count == 1
    assert plan.analyzed_target_binding_count == 1
    assert plan.analyzed_selected_event_count == 4
    expression = plan.projection(0).expressions[0]
    # 1.0 + (0.5 - 0.25) + 0.1 + 0.05
    assert "1.4" in expression.timeline_value_expression
    assert "mod(" not in expression.timeline_value_expression
    assert "120" not in expression.timeline_value_expression
    assert len(expression.timeline_value_expression) <= 4096
    assert plan.projection(1).expressions == ()
    transition_source = plan.transition_clips[0]["beat_sources"][0]
    assert transition_source == _source()
    assert "events" not in transition_source
    assert "path" not in transition_source


@pytest.mark.parametrize(
    ("division", "beat_filter", "minimum_strength", "expected_events"),
    [
        ("beat", "all", 0.0, 4),
        ("two_beats", "all", 0.0, 2),
        ("bar", "all", 0.0, 1),
        ("beat", "strong", 0.0, 2),
        ("beat", "downbeat", 0.0, 1),
        ("beat", "bar", 0.0, 1),
        ("beat", "all", 0.85, 1),
    ],
)
def test_analyzed_divisions_filters_and_strength_are_exact(
    division, beat_filter, minimum_strength, expected_events
):
    plan = _compile(
        reactor=_reactor(
            division=division,
            beat_filter=beat_filter,
            min_strength=minimum_strength,
        )
    )

    assert plan.analyzed_selected_event_count == expected_events
    assert plan.analyzed_target_binding_count == 1


def test_strong_filter_uses_qualified_event_kind_not_a_second_threshold():
    events = (
        AudioBeatEvent(time=0.5, strength=0.9, bar=1, beat=1, kind="downbeat"),
        AudioBeatEvent(time=1.0, strength=0.9, bar=1, beat=2, kind="beat"),
        AudioBeatEvent(time=1.5, strength=0.5, bar=1, beat=3, kind="strong"),
    )
    plan = _compile(
        attachment=replace(_attachment(), events=events),
        reactor=_reactor(beat_filter="strong"),
    )

    assert plan.analyzed_selected_event_count == 2


def test_half_zero_selection_event_and_expression_overflow_fail_closed():
    with pytest.raises(ManualBeatReactorError, match="half division"):
        _compile(reactor=_reactor(division="half"))

    with pytest.raises(ManualBeatReactorError, match="selects no"):
        _compile(reactor=_reactor(min_strength=0.95))

    too_many = _events(MAX_ANALYZED_BEAT_EVENTS_PER_CLIP + 1, spacing=0.05)
    attachment = replace(_attachment(), source_in_time=0.0, source_out_time=4.0, events=too_many)
    with pytest.raises(ManualBeatReactorError, match="per-clip bound"):
        _compile(attachment=attachment)

    expression_heavy = _events(MAX_ANALYZED_BEAT_EVENTS_PER_CLIP, spacing=0.06)
    attachment = replace(
        _attachment(), source_in_time=0.0, source_out_time=4.0, events=expression_heavy
    )
    with pytest.raises(ManualBeatReactorError, match="expression bound"):
        _compile(attachment=attachment)


def test_clip_outside_playback_is_noop_but_reactor_must_apply_somewhere():
    timeline, clips, starts, durations = _inputs(visual_start=10.0, visual_duration=1.0)
    clips.insert(
        1,
        {
            "id": "inside",
            "type": "video",
            "track": 0,
            "media_id": "inside-media",
            "timeline_start": 1.0,
            "duration": 2.0,
        },
    )
    timeline["clips"] = clips
    starts.insert(1, 1.0)
    durations.insert(1, 2.0)
    plan = compile_manual_beat_reactor_plan(
        timeline,
        clips,
        starts,
        durations,
        analyzed_attachments={"analyzed-source": _attachment()},
    )
    assert plan.projection(0).expressions == ()
    assert len(plan.projection(1).expressions) == 1
    assert plan.analyzed_applied_reactor_count == 1

    with pytest.raises(ManualBeatReactorError, match="no qualified target"):
        _compile(visual_start=10.0, visual_duration=1.0)


def test_attachment_set_and_source_descriptors_must_match_exactly():
    timeline, clips, starts, durations = _inputs()
    with pytest.raises(ManualBeatReactorError, match="no exact qualified"):
        compile_manual_beat_reactor_plan(timeline, clips, starts, durations)

    extra = replace(_attachment(), source_id="unused")
    with pytest.raises(ManualBeatReactorError, match="no exact project source"):
        compile_manual_beat_reactor_plan(
            timeline,
            clips,
            starts,
            durations,
            analyzed_attachments=(_attachment(), extra),
        )

    changed = copy.deepcopy(timeline)
    changed["beat_sources"][0]["beat_map_artifact_id"] = "sha256:" + "9" * 64
    with pytest.raises(ManualBeatReactorError, match="differs"):
        compile_manual_beat_reactor_plan(
            changed,
            clips,
            starts,
            durations,
            analyzed_attachments=(_attachment(),),
        )

    nested = copy.deepcopy(timeline)
    nested["beat_sources"] = []
    nested["tracks"][0]["beat_sources"] = [_source()]
    with pytest.raises(ManualBeatReactorError, match="timeline level"):
        compile_manual_beat_reactor_plan(
            nested,
            clips,
            starts,
            durations,
            analyzed_attachments=(_attachment(),),
        )

    with pytest.raises(TypeError, match="tuple, mapping, or null"):
        compile_manual_beat_reactor_plan(
            timeline,
            clips,
            starts,
            durations,
            analyzed_attachments=[_attachment()],  # type: ignore[arg-type]
        )

    with pytest.raises(TypeError, match="invalid value"):
        compile_manual_beat_reactor_plan(
            timeline,
            clips,
            starts,
            durations,
            analyzed_attachments=(object(),),  # type: ignore[arg-type]
        )


def test_manual_only_results_remain_identical_and_manual_rules_stay_closed():
    timeline, clips, starts, durations = _inputs()
    timeline["beat_sources"] = [
        {"id": "manual", "mode": "manual_bpm", "bpm": 120.0, "offset": 0.0}
    ]
    timeline["beat_reactors"] = [_reactor()]
    timeline["beat_reactors"][0]["source_id"] = "manual"
    baseline = compile_manual_beat_reactor_plan(timeline, clips, starts, durations)
    explicit = compile_manual_beat_reactor_plan(
        timeline, clips, starts, durations, analyzed_attachments=()
    )
    assert explicit == baseline
    assert baseline.source_count == 1
    assert baseline.reactor_count == 1
    assert baseline.target_binding_count == 1
    assert baseline.analyzed_source_count == 0

    timeline["beat_reactors"][0]["triggers"]["beat_filter"] = "strong"
    with pytest.raises(ManualBeatReactorError, match="manual_bpm"):
        compile_manual_beat_reactor_plan(timeline, clips, starts, durations)


def test_background_audio_pulses_use_trimmed_source_timeline_not_visual_start():
    timeline, clips, starts, durations = _inputs(visual_start=2.0)
    reactor = timeline["beat_reactors"][0]
    reactor["scope"] = "background"
    reactor["targets"] = [{"property": "background.opacity", "base": 0, "amount": 1, "min": 0, "max": 1}]
    result = compile_manual_beat_reactor_plan(timeline, clips, starts, durations, analyzed_attachments=(_attachment(),))
    assert all(not projection.expressions for projection in result.projections)
    value = result.background_expressions[0]
    # 1s timeline placement + (0.5s event -0.25s trim) +0.1s source offset +0.05s phase.
    assert "(t-1.4)" in value.timeline_value_expression
    assert "(t+2)" not in value.timeline_value_expression
    assert value.local_value_expression == value.timeline_value_expression
    assert result.analyzed_target_binding_count == 1
    assert result.analyzed_selected_event_count == 4
    assert all("timeline_beat_reactors" not in clip for clip in result.transition_clips)


def test_background_reactors_share_existing_event_and_scope_bounds():
    timeline, clips, starts, durations = _inputs()
    reactor = timeline["beat_reactors"][0]
    reactor["scope"] = "background"
    reactor["targets"] = [{"property": "background.pattern_opacity"}]
    excessive = _attachment(events=_events(MAX_ANALYZED_BEAT_EVENTS_PER_CLIP + 1, spacing=0.04))
    with pytest.raises(ManualBeatReactorError, match="event count exceeds"):
        compile_manual_beat_reactor_plan(timeline, clips, starts, durations, analyzed_attachments=(excessive,))
    reactor["scope"] = "clip"
    reactor["target_clip_id"] = "visual"
    with pytest.raises(ManualBeatReactorError, match="background targets require timeline"):
        compile_manual_beat_reactor_plan(timeline, clips, starts, durations, analyzed_attachments=(_attachment(),))


def test_background_project_binding_resolves_only_timeline_sources_with_clip_local_sources_present():
    timeline, clips, starts, durations = _inputs()
    timeline["beat_sources"] = [{"id": "timeline-grid", "mode": "manual_bpm", "bpm": 120}]
    timeline["beat_reactors"] = [{"id": "background-project", "scope": "project", "preset": "background_pulse"}]
    clips[0]["beat_sources"] = [{"id": "clip-grid", "mode": "manual_bpm", "bpm": 90}]
    result = compile_manual_beat_reactor_plan(timeline, clips, starts, durations)
    assert len(result.background_expressions) == 2
    assert {expression.source_id for expression in result.background_expressions} == {"timeline-grid"}
    assert all(not projection.expressions for projection in result.projections)
