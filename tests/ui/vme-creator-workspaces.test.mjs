import assert from "node:assert/strict";
import test from "node:test";

import {
  normalizeVMEAudioRequest,
  normalizeVMEBeatRequest,
  normalizeVMETranscriptionRequest
} from "../../src/agent_rocko/ui/vme-creator-workspaces.js";

const ARTIFACT = `sha256:${"a".repeat(64)}`;

test("recipe dials create a repeatable request and key guidance matches validation", () => {
  const raw = { randomMode: true, duration: 30, family: "electronic", mood: .2, energy: .7, brightness: .3,
    seed: 91, key: "Cm", bassPresence: .5, leadFocus: .5, drumPunch: .5, padSpace: .5, masterGain: -1 };
  const value = normalizeVMEAudioRequest(raw);
  assert.equal(value.style_id, "__random__"); assert.equal(value.seed, 91);
  assert.deepEqual(value.random, { family: "electronic", mood: .2, energy: .7, brightness: .3 });
  assert.deepEqual(normalizeVMEAudioRequest(raw), value);
  assert.throws(() => normalizeVMEAudioRequest({ ...raw, key: "C minor" }), /Cm/);
  assert.throws(() => normalizeVMEAudioRequest({ ...raw, energy: 1.1 }), /energy/);
});

test("VME audio controls retain every native request and mix-finishing field", () => {
  assert.deepEqual(normalizeVMEAudioRequest({
    styleId: "solo_piano_sad", duration: "42.5", key: "Cm", tempo: "92", seed: "7",
    finishProfile: "melody_forward", bassPresence: "0.5", leadFocus: "0.72",
    drumPunch: "0.5", padSpace: "0.46", masterGain: "-1.3"
  }), {
    style_id: "solo_piano_sad", duration_s: 42.5,
    finish: {
      profile: "melody_forward", bass_presence: 0.5, lead_focus: 0.72,
      drum_punch: 0.5, pad_space: 0.46, master_gain_db: -1.3
    },
    key: "Cm", tempo: 92, seed: 7
  });
});

test("VME beat controls produce the complete bounded analysis request", () => {
  assert.deepEqual(normalizeVMEBeatRequest({
    sourceArtifactId: ARTIFACT, frequencyFocus: "low", sensitivity: "0.65",
    minInterval: "0.18", maxBeats: "128", maxDuration: "30"
  }), {
    sourceArtifactId: ARTIFACT,
    settings: {
      algorithm: "onset_energy_v1", frequency_focus: "low", sensitivity: 0.65,
      min_interval: 0.18, max_beats: 128
    },
    maxDurationSeconds: 30
  });
});

test("VME transcription keeps exact project concurrency and subtitle controls", () => {
  assert.deepEqual(normalizeVMETranscriptionRequest({
    inputArtifactId: ARTIFACT, whisperSize: "small", language: "es", task: "translate",
    projectKind: "named", projectName: "episode-01", expectedRevision: "4", track: "3",
    startOffset: "1.25", replaceExisting: true, textStyleText: '{"font_size":42}'
  }), {
    input_artifact_id: ARTIFACT, whisper_size: "small", task: "translate",
    project: { kind: "named", name: "episode-01" }, track: 3,
    start_offset_seconds: 1.25, replace_existing: true, language: "es",
    text_style: { font_size: 42 }, expected_revision: 4
  });
  assert.throws(() => normalizeVMETranscriptionRequest({
    inputArtifactId: ARTIFACT, projectKind: "current", expectedChangeToken: "wrong",
    track: 2, startOffset: 0, textStyleText: "{}"
  }), /current:/u);
});
