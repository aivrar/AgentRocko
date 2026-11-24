import assert from "node:assert/strict";
import test from "node:test";

import {
  defaultFinishPlan,
  effectDraft,
  selectionAudioEdit,
  setFinishMode
} from "../../src/agent_rocko/ui/finish-workspace.js";
import {
  MEDIA_AUDIO_EFFECTS,
  normalizeFinishedMediaPlan
} from "../../src/agent_rocko/ui/media-process-client.js";

const SOURCE = `sha256:${"a".repeat(64)}`;

test("inspection modes remove transforms and enforce read-only measurement / one JPEG controls", () => {
  const existing = defaultFinishPlan(SOURCE); existing.audio = { gain_db: -6 }; existing.trim = { duration_seconds: 5 };
  const report = normalizeFinishedMediaPlan(setFinishMode(existing, "measure_loudness"));
  assert.deepEqual(report.audio, {}); assert.equal(report.output.container, "json");
  assert.equal(report.output.audio_codec, null);
  assert.doesNotThrow(() => normalizeFinishedMediaPlan(setFinishMode(setFinishMode(existing, "extract_frame"), "video_finish")));
  assert.throws(() => normalizeFinishedMediaPlan({ ...report, audio: { gain_db: -1 } }), /unchanged audio/);
  const frame = normalizeFinishedMediaPlan(setFinishMode(existing, "extract_frame"));
  assert.deepEqual(frame.trim, { start_seconds: 0 }); assert.equal(frame.output.video_codec, "mjpeg");
  assert.throws(() => normalizeFinishedMediaPlan({ ...frame, trim: { duration_seconds: 1 } }), /timestamp/);
  assert.throws(() => normalizeFinishedMediaPlan({ ...frame, video: { width: 8192 } }), /Frame width/);
  assert.throws(() => normalizeFinishedMediaPlan({ ...frame, video: {}, mode: "video_finish" }), /inspection/);
});

test("finished-media mode changes create explicit compatible starting plans", () => {
  const audio = defaultFinishPlan(SOURCE);
  assert.equal(audio.mode, "audio_finish");
  assert.equal(audio.output.audio_codec, "pcm_s16le");
  assert.equal(audio.output.video_codec, null);

  const video = setFinishMode(audio, "video_finish");
  assert.equal(video.output.container, "mp4");
  assert.equal(video.output.audio_codec, "aac");
  assert.equal(video.output.video_codec, "libx264");

  const remux = setFinishMode(video, "remux");
  assert.deepEqual(remux.trim, {});
  assert.deepEqual(remux.audio, {});
  assert.deepEqual(remux.video, {});
  assert.equal(remux.output.audio_codec, "copy");
  assert.equal(remux.output.video_codec, "copy");
});

test("composition mode preserves ordered repeated segments and removes composition when changing modes", () => {
  const plan = setFinishMode(defaultFinishPlan(SOURCE), "audio_compose");
  plan.composition.segments[1].artifact_id = SOURCE;
  plan.composition.crossfade_seconds = 0;
  const normalized = normalizeFinishedMediaPlan(plan);
  assert.equal(normalized.composition.segments.length, 2);
  assert.equal(normalized.composition.segments[0].artifact_id, SOURCE);
  assert.equal(normalized.composition.crossfade_seconds, 0);
  const original = setFinishMode(plan, "audio_finish");
  assert.equal(Object.hasOwn(original, "composition"), false);
  assert.doesNotThrow(() => normalizeFinishedMediaPlan(original));
  plan.composition.segments[1].end_seconds = 0;
  assert.throws(() => normalizeFinishedMediaPlan(plan), /exceed its crossfade/);
});

test("all audio effect drafts expose every exact parameter with bounded defaults", () => {
  for (const [name, contract] of Object.entries(MEDIA_AUDIO_EFFECTS)) {
    const draft = effectDraft(name, MEDIA_AUDIO_EFFECTS);
    assert.equal(draft.type, name);
    assert.deepEqual(Object.keys(draft.params).sort(), Object.keys(contract.params).sort());
    for (const [parameter, value] of Object.entries(draft.params)) {
      const [minimum, maximum] = contract.params[parameter];
      assert.ok(Number.isFinite(value));
      assert.ok(value >= minimum && value <= maximum);
    }
  }
});

test("waveform selections create exact bounded range effects", () => {
  for (const effect of ["cut", "trim", "silence", "fade_in", "fade_out"]) {
    assert.deepEqual(selectionAudioEdit(effect, 1.25, 4.75, MEDIA_AUDIO_EFFECTS), {
      type: effect,
      params: { start_sec: 1.25, end_sec: 4.75 }
    });
  }
  assert.throws(() => selectionAudioEdit("gain", 1, 2, MEDIA_AUDIO_EFFECTS), /not a range audio effect/i);
  assert.throws(() => selectionAudioEdit("cut", 2, 2, MEDIA_AUDIO_EFFECTS), /non-empty audio range/i);
  assert.throws(() => selectionAudioEdit("trim", -1, 2, MEDIA_AUDIO_EFFECTS), /outside the effect contract/i);
  assert.throws(() => selectionAudioEdit("fade_out", 1, 14_401, MEDIA_AUDIO_EFFECTS), /outside the effect contract/i);
});

test("typed finish controls cover every ordinary trim, audio, and video contract field", () => {
  const plan = setFinishMode(defaultFinishPlan(SOURCE), "video_finish");
  plan.trim = { start_seconds: 1.25, duration_seconds: 42.5 };
  plan.audio = {
    fade_in_seconds: 0.5,
    fade_out_seconds: 0.75,
    gain_db: -2.5,
    target_lufs: -16,
    true_peak_db: -1.2,
    loudness_range_lu: 9,
    limiter_db: -1,
    highpass_hz: 80,
    lowpass_hz: 18_000,
    denoise_db: -45,
    tempo: 1.1,
    pitch_policy: "preserve_pitch",
    compressor: {
      threshold_db: -20,
      ratio: 4,
      attack_ms: 10,
      release_ms: 150,
      makeup_db: 1
    },
    equalizer: [
      { frequency_hz: 120, width_q: 0.8, gain_db: -1.5 },
      { frequency_hz: 4_000, width_q: 1.2, gain_db: 2 }
    ]
  };
  plan.video = {
    width: 1920,
    height: 1080,
    fit: "contain",
    fps: 30,
    sharpen: 0.25,
    denoise: 1.5,
    brightness: 0.05,
    contrast: 1.1,
    saturation: 0.9
  };

  const normalized = normalizeFinishedMediaPlan(plan);
  assert.deepEqual(normalized.trim, plan.trim);
  assert.deepEqual(normalized.audio, plan.audio);
  assert.deepEqual(normalized.video, plan.video);
});
