import assert from "node:assert/strict";
import test from "node:test";

import {
  MEDIA_PROCESS_CLIENT_LIMITS,
  MediaProcessClient,
  MediaProcessClientError,
  normalizeFinishedMediaPlan
} from "../../src/agent_rocko/ui/media-process-client.js";

const PHASES = [
  "validate", "dry_run", "submit", "admit", "start", "progress", "persist",
  "verify", "review", "complete", "cancel", "fail", "recover", "drain",
  "unload", "cleanup"
];
const SOURCE = `sha256:${"a".repeat(64)}`;
const OUTPUT = `sha256:${"b".repeat(64)}`;
const RECEIPT = `sha256:${"c".repeat(64)}`;
const GENERATION = "media-generation-one";

function audioPlan(request = {}) {
  return {
    source_artifact_id: request.source_artifact_id ?? SOURCE,
    source_media_type: "audio/wav",
    source_size_bytes: 6400,
    source_duration_s: 0.2,
    sample_rate: 16_000,
    channels: 1,
    edits: request.edits ?? [{ type: "gain", params: { db: -3 } }],
    output_format: request.output_format ?? "wav",
    output_media_type: "audio/wav",
    estimated_working_bytes: 102_400,
    loads_models: false,
    downloads_implicitly: false
  };
}

function audioRender(operationId, request = {}) {
  const plan = audioPlan(request);
  return {
    operation_id: operationId,
    artifact: {
      schema_version: 1,
      artifact_id: OUTPUT,
      sha256: OUTPUT.slice(7),
      size_bytes: 6200,
      media_type: "audio/wav",
      created_at_ns: 1_700_000_000_000_000_000,
      producer: "agent-rocko.tts.audio-editor",
      operation_id: operationId,
      job_id: `media-audio:${operationId}`,
      parent_artifact_ids: [plan.source_artifact_id],
      provenance: { donor_sha256: "d".repeat(64), request_sha256: "e".repeat(64) },
      metadata: { artifact_kind: "edited_audio", edit_types: plan.edits.map((item) => item.type) }
    },
    artifact_reference: {
      reference_id: `media-audio:${operationId}:output`,
      artifact_id: OUTPUT,
      owner_kind: "operation",
      owner_id: operationId,
      purpose: "media-audio-output",
      created_at_ns: 1_700_000_000_000_000_000,
      retain_until_ns: null
    },
    plan,
    render: { duration_sec: 0.2, sample_rate: 16_000, size_bytes: 6200, samples: 3200 },
    technical_validation: { valid: true, sha256: OUTPUT.slice(7), size_bytes: 6200, strict_effect_application: true },
    perceptual_review: { status: "not_run" },
    private_fields_redacted: true
  };
}

function audioOperation(operationId, request = {}) {
  const result = audioRender(operationId, request);
  return {
    operation: {
      schema_version: 1,
      operation_id: operationId,
      capability_id: "media.audio",
      action: "render",
      plan: result.plan,
      state: "completed",
      attempt: 1,
      artifact_ids: [OUTPUT],
      result,
      failure_code: null,
      revision: 2,
      created_at_ns: 1_700_000_000_000_000_000,
      updated_at_ns: 1_700_000_001_000_000_000
    }
  };
}

function finishPlan() {
  return {
    schema_version: 1,
    mode: "audio_finish",
    input_artifact_id: SOURCE,
    secondary_audio_artifact_id: null,
    trim: { start_seconds: 0.05, duration_seconds: 0.5 },
    audio: { gain_db: -1, target_lufs: -16 },
    video: {},
    output: { container: "wav", audio_codec: "pcm_s16le", video_codec: null, sample_rate_hz: 16_000, channels: 1 },
    execution: { threads: 1, timeout_seconds: 30 }
  };
}

function capabilityMatrix() {
  return {
    schema_version: 1,
    modes: ["audio_compose", "measure_loudness", "extract_frame", "audio_finish", "video_finish", "extract_audio", "replace_audio", "add_audio", "remux"],
    containers: ["json", "jpg", "flac", "m4a", "mkv", "mov", "mp3", "mp4", "ogg", "wav", "webm"],
    audio_codecs: ["aac", "copy", "flac", "libmp3lame", "libopus", "pcm_s16le", "pcm_s24le"],
    video_codecs: ["mjpeg", "copy", "libaom-av1", "libvpx-vp9", "libx264", "libx265"],
    audio_operations: ["trim", "gain"],
    video_operations: ["extract_audio", "remux"],
    deferred_operations: [],
    accepts_filesystem_paths: false,
    accepts_ffmpeg_arguments: false,
    accepts_filter_expressions: false,
    gpu_required: false
  };
}

function availability() {
  return {
    available: true,
    blockers: [],
    ffmpeg: { name: "ffmpeg", sha256: "d".repeat(64) },
    ffprobe: { name: "ffprobe", sha256: "e".repeat(64) },
    resource_governed: true
  };
}

function resourceVector() {
  return {
    cpu_millicores: 1000,
    ram_bytes: 268_435_456,
    process_slots: 1,
    io_read_bytes_per_second: 0,
    io_write_bytes_per_second: 0,
    vram_bytes_by_device: {},
    network_receive_bytes_per_second: 0,
    network_send_bytes_per_second: 0,
    provider_slots_by_provider: {}
  };
}

function finishAnalysis(plan) {
  return {
    schema_version: 1,
    plan,
    plan_sha256: "f".repeat(64),
    inputs: [{ artifact_id: SOURCE, media_type: "audio/wav", size_bytes: 6400, sha256: SOURCE.slice(7) }],
    capability_matrix: capabilityMatrix(),
    estimated_resources: resourceVector(),
    temporary_space: { estimated_bytes: 268_435_456, available_bytes: 4_000_000_000, reserved_headroom_bytes: 268_435_456 },
    availability: availability(),
    execution_ready: true,
    loads_weights: false,
    starts_process: false
  };
}

test("composition analysis validates unique inputs while retaining repeated segment order", async () => {
  const plan = normalizeFinishedMediaPlan({...finishPlan(), mode:"audio_compose", trim:{},audio:{},video:{}, composition:{crossfade_seconds:0.1,
    segments:[{artifact_id:SOURCE},{artifact_id:OUTPUT},{artifact_id:SOURCE}]}});
  const response = finishAnalysis(plan);
  response.inputs.push({artifact_id:OUTPUT,media_type:"audio/wav",size_bytes:6400,sha256:OUTPUT.slice(7)});
  const client = new MediaProcessClient({invoke:async()=>response, stream:async()=>{throw new Error("Unexpected stream");}});
  assert.equal((await client.analyzeFinish(plan)).plan.composition.segments.length, 3);
  response.inputs.reverse();
  await assert.rejects(client.analyzeFinish(plan), /identity/);
});

function finishOperation(operationId, idempotency = "finish-key") {
  const lifecycle = PHASES.map((phase) => ({
    phase,
    state: ["validate", "dry_run", "submit", "admit", "start", "progress", "persist", "verify", "complete", "cleanup"].includes(phase) ? "completed" : phase === "review" ? "not_applicable" : "pending",
    observed_at_ns: ["cancel", "fail", "recover", "drain", "unload"].includes(phase) ? null : 1_700_000_001_000_000_000,
    reason_code: phase === "review" ? "perceptual_review_not_run" : null
  }));
  return {
    schema_version: 1,
    generation: GENERATION,
    operation_id: operationId,
    owner_id: "media-owner",
    source_authority: "media.finish",
    source_revision: 8,
    mode: "job",
    state: "completed",
    phase: "complete",
    lifecycle,
    jobs: [{
      schema_version: 1,
      job_id: `media:${operationId}`,
      operation_id: operationId,
      owner_id: "media-owner",
      source_authority: "media.finish",
      source_revision: 8,
      state: "completed",
      phase: "complete",
      attempt: 1,
      progress: { truth: "known", fraction: 1 },
      timeout_truth: "known",
      cancellation_truth: "known",
      cleanup_truth: "known",
      resource_request: resourceVector(),
      output_artifact_ids: [OUTPUT, RECEIPT],
      donor_provenance: { shared_service: "agent-rocko" },
      failure: null,
      updated_at_ns: 1_700_000_002_000_000_000
    }],
    idempotency_key: idempotency,
    donor_provenance: { shared_service: "agent-rocko" },
    final_receipt: {
      output_artifact_id: OUTPUT,
      processing_manifest_artifact_id: RECEIPT,
      technical_validation: "native_probe_passed",
      perceptual_review: "not_run",
      warnings: [],
      native_process: { returncode: 0 },
      temporary_output_removed: true,
      resource_released: true
    },
    failure: null,
    created_at_ns: 1_700_000_000_000_000_000,
    updated_at_ns: 1_700_000_002_000_000_000,
    event_cursor: 1
  };
}

function finishEvent(operationId) {
  return {
    schema_version: 1,
    generation: GENERATION,
    event_id: `media-${operationId}-1`,
    operation_id: operationId,
    job_id: `media:${operationId}`,
    cursor: 1,
    event_type: "media.finish.create",
    phase: "complete",
    occurred_at_ns: 1_700_000_001_000_000_000,
    causation_id: `media-reserve-${operationId}`,
    correlation_id: operationId,
    payload: { revision: 1, action: "create", change_token: "f".repeat(64) },
    source_authority: "media.finish",
    source_event_hash: "f".repeat(64)
  };
}

class FakeApplicationClient {
  constructor(invoke, stream = null) {
    this.calls = [];
    this.streamCalls = [];
    this._invoke = invoke;
    this._stream = stream;
  }

  invoke(path, options) {
    this.calls.push({ path, options });
    return this._invoke(path, options);
  }

  stream(path, options) {
    this.streamCalls.push({ path, options });
    if (!this._stream) throw new Error("unexpected stream");
    return this._stream(path, options);
  }
}

test("media.audio calls use the one POST route, normalized effects, caller signals, and durable identities", async () => {
  const signal = new AbortController().signal;
  const operationId = "audio-edit-one";
  const fake = new FakeApplicationClient((_path, { body }) => {
    if (body.action === "capabilities") return {
      available: false,
      missing: ["python:soundfile"],
      effects: {},
      output_formats: { wav: true, flac: true, ogg: true, mp3: false },
      max_source_bytes: MEDIA_PROCESS_CLIENT_LIMITS.maximumAudioSourceBytes,
      max_working_bytes: MEDIA_PROCESS_CLIENT_LIMITS.maximumAudioWorkingBytes,
      max_duration_s: MEDIA_PROCESS_CLIENT_LIMITS.maximumAudioDurationSeconds,
      max_edits: MEDIA_PROCESS_CLIENT_LIMITS.maximumAudioEdits,
      one_python: true,
      venv: false,
      downloads_implicitly: false,
      loads_models: false,
      donor_sha256: "f".repeat(64)
    };
    if (body.action === "peaks") return {
      source_artifact_id: SOURCE,
      waveform: { duration_sec: 0.2, sample_rate: 16_000, buckets: 2, peaks: [[-0.5, 0.4], [-0.2, 0.3]], rms: [0.2, 0.1] }
    };
    if (body.action === "dry_run") return { plan: audioPlan(body), executes: false };
    if (body.action === "render" || body.action === "recover") return audioRender(operationId, body.action === "render" ? body : {});
    if (body.action === "operation") return audioOperation(operationId);
    throw new Error(`unexpected ${body.action}`);
  });
  const client = new MediaProcessClient(fake);

  await client.audioCapabilities({ signal });
  await client.readAudioPeaks(SOURCE, { buckets: 64, signal });
  const edit = [{ type: "compressor", params: { threshold_db: -18 } }];
  await client.dryRunAudio({ sourceArtifactId: SOURCE, edits: edit, signal });
  await client.renderAudio({ sourceArtifactId: SOURCE, edits: [{ type: "gain", params: { db: -3 } }], operationId, idempotencyKey: "audio-key", signal });
  await client.readAudioOperation(operationId, { signal });
  await client.recoverAudio(operationId, { signal });

  assert.equal(fake.calls.length, 6);
  assert.ok(fake.calls.every(({ path, options }) => path === "/media/audio" && options.method === "POST" && options.signal === signal));
  assert.deepEqual(fake.calls[2].options.body.edits[0].params, {
    threshold_db: -18, ratio: 4, attack_ms: 10, release_ms: 150, makeup_db: 0
  });
  assert.deepEqual(fake.calls.map(({ options }) => options.body.action), ["capabilities", "peaks", "dry_run", "render", "operation", "recover"]);
});

test("media.finish normalizes the exact plan and exposes bounded explicit actions without polling", async () => {
  const signal = new AbortController().signal;
  const operationId = "finish-one";
  const fake = new FakeApplicationClient((_path, { body }) => {
    if (body.action === "capabilities") return { capability_matrix: capabilityMatrix(), availability: availability() };
    if (body.action === "analyze") return finishAnalysis(body.plan);
    if (["submit", "status", "recover", "cancel"].includes(body.action)) return { operation: finishOperation(operationId) };
    if (body.action === "events") return {
      event_page: {
        generation: GENERATION,
        operation_id: operationId,
        after_cursor: 0,
        next_cursor: 1,
        has_more: false,
        events: [finishEvent(operationId)],
        replacement_snapshot: null
      }
    };
    throw new Error(`unexpected ${body.action}`);
  });
  const client = new MediaProcessClient(fake);
  const plan = finishPlan();

  await client.finishCapabilities({ signal });
  const analysis = await client.analyzeFinish(plan, { signal });
  await client.submitFinish({ plan, operationId, idempotencyKey: "finish-key", signal });
  await client.readFinishStatus(operationId, { signal });
  await client.recoverFinish(operationId, { signal });
  await client.cancelFinish(operationId, { signal });
  await client.readFinishEvents(operationId, { afterCursor: 0, limit: 10, generation: GENERATION, signal });

  assert.deepEqual(analysis.plan, normalizeFinishedMediaPlan(plan));
  assert.ok(fake.calls.every(({ path, options }) => path === "/media/finish" && options.method === "POST" && options.signal === signal));
  assert.deepEqual(fake.calls.map(({ options }) => options.body.action), ["capabilities", "analyze", "submit", "status", "recover", "cancel", "events"]);
  assert.equal(fake.calls[2].options.body.idempotency_key, "finish-key");
});

test("media.finish streaming owns no scheduler and validates event, generation, cursor, terminal, and AbortSignal", async () => {
  const signal = new AbortController().signal;
  const operationId = "finish-stream";
  const fake = new FakeApplicationClient(
    () => { throw new Error("unexpected invoke"); },
    (_path, options) => {
      options.onEvent({ sequence: 1, eventType: "media.finish.event", data: finishEvent(operationId) });
      return {
        result: { generation: GENERATION, next_cursor: 1, has_more: false, delivered_events: 1 },
        eventCount: 1
      };
    }
  );
  const client = new MediaProcessClient(fake);
  const events = [];
  const result = await client.streamFinishEvents(operationId, {
    afterCursor: 0,
    limit: 10,
    generation: GENERATION,
    signal,
    onEvent: (event) => events.push(event)
  });

  assert.equal(events.length, 1);
  assert.equal(result.result.next_cursor, 1);
  assert.equal(fake.streamCalls.length, 1);
  assert.equal(fake.streamCalls[0].path, "/media/finish");
  assert.equal(fake.streamCalls[0].options.method, "POST");
  assert.equal(fake.streamCalls[0].options.signal, signal);
  assert.deepEqual(fake.streamCalls[0].options.body, {
    operation_id: operationId, after_cursor: 0, limit: 10, generation: GENERATION
  });
});

test("strict request bounds and safety combinations fail before transport", async () => {
  const fake = new FakeApplicationClient(() => { throw new Error("transport must not run"); });
  const client = new MediaProcessClient(fake);

  await assert.rejects(client.readAudioPeaks(SOURCE, { buckets: 63 }), /buckets/);
  await assert.rejects(client.dryRunAudio({
    sourceArtifactId: SOURCE,
    edits: [{ type: "gain", params: { db: -3, shell: "no" } }]
  }), /unsupported fields/);
  await assert.rejects(client.renderAudio({ sourceArtifactId: SOURCE, operationId: "bad id", idempotencyKey: "x" }), /operationId/);
  const unsafe = finishPlan();
  unsafe.output.container = "mp4";
  unsafe.output.audio_codec = "aac";
  unsafe.output.video_codec = "libx264";
  await assert.rejects(client.analyzeFinish(unsafe), /audio_finish/);
  await assert.rejects(client.readFinishEvents("finish-one", { limit: MEDIA_PROCESS_CLIENT_LIMITS.maximumFinishEvents + 1 }), /limit/);
  assert.equal(fake.calls.length, 0);
});

test("crossed identities and private response fields fail closed while transport failures are not retried", async () => {
  let attempts = 0;
  const transport = new Error("offline");
  const failing = new MediaProcessClient(new FakeApplicationClient(() => {
    attempts += 1;
    throw transport;
  }));
  await assert.rejects(failing.readFinishStatus("finish-one"), (error) => error === transport);
  assert.equal(attempts, 1);

  const crossed = new MediaProcessClient(new FakeApplicationClient((_path, { body }) => {
    const result = audioRender(body.operation_id, body);
    result.artifact.relative_path = "private/output.wav";
    return result;
  }));
  await assert.rejects(crossed.renderAudio({
    sourceArtifactId: SOURCE,
    operationId: "audio-private",
    idempotencyKey: "audio-private-key"
  }), (error) => error instanceof MediaProcessClientError && /private field|fields differ/u.test(error.message));
});


test("media.finish accepts current loudness metadata and rejects misleading or unknown fields", async () => {
  const matrix = capabilityMatrix();
  matrix.loudness_normalization = {
    calibration_passes_per_audio_stream: 2,
    encoded_verification: "EBU R128 per selected audio stream",
    public_measurement_mode: "measure_loudness",
    perceptual_review: false
  };
  const client = new MediaProcessClient({invoke:async()=>({capability_matrix:matrix,availability:availability()}),
    stream:async()=>{throw new Error("Unexpected stream");}});
  assert.deepEqual((await client.finishCapabilities()).capability_matrix, matrix);
  matrix.loudness_normalization.perceptual_review = true;
  await assert.rejects(client.finishCapabilities(), /normalization truth/);
  matrix.loudness_normalization.perceptual_review = false;
  matrix.loudness_normalization.extra = "unexpected";
  await assert.rejects(client.finishCapabilities(), /fields differ/);
  delete matrix.loudness_normalization;
  assert.deepEqual((await client.finishCapabilities()).capability_matrix, matrix);
});

test("media.audio plans and media.finish inputs accept a media type with parameters and refuse a malformed one", async () => {
  const dryRun = (sourceType) => new MediaProcessClient({
    invoke: async () => ({ plan: { ...audioPlan(), source_media_type: sourceType }, executes: false }),
    stream: async () => { throw new Error("Unexpected stream"); }
  }).dryRunAudio({ sourceArtifactId: SOURCE, edits: [{ type: "gain", params: { db: -3 } }] });
  for (const type of ["audio/wav; codecs=pcm", "Audio/WAV ;codecs=pcm", "audio/x-wav; rate=16000; channels=1", "audio/wav"]) {
    assert.equal((await dryRun(type)).plan.source_media_type, type, type);
  }
  for (const type of ["video/mp4; codecs=avc1", "audio wav", "audio/wav\n", "audio/wav; codecs=é", " audio/wav", "audio/", "/wav", "audio/wav/x", "audio", 5, null]) {
    await assert.rejects(dryRun(type), /source media type/, String(JSON.stringify(type)));
  }

  const plan = normalizeFinishedMediaPlan(finishPlan());
  const analyze = (inputType) => {
    const response = finishAnalysis(plan);
    response.inputs[0].media_type = inputType;
    return new MediaProcessClient({ invoke: async () => response, stream: async () => { throw new Error("Unexpected stream"); } }).analyzeFinish(plan);
  };
  for (const type of ["audio/wav; codecs=pcm", "video/mp4; codecs=\"avc1.42E01E, mp4a.40.2\"", "Audio/WAV", "audio/wav"]) {
    assert.equal((await analyze(type)).inputs[0].media_type, type, type);
  }
  for (const type of ["audio wav", "audio/wav\n", "audio/wav; codecs=é", "audio", "", "audio/wav/x", 5, null]) {
    await assert.rejects(analyze(type), /identity/, String(JSON.stringify(type)));
  }
});

test("media.finish stream rejects null or non-opaque event generation when request generation is null", async () => {
  const operationId = "finish-stream-null-gen";
  for (const badGen of [null, "", 123]) {
    const fake = new FakeApplicationClient(
      () => { throw new Error("unexpected invoke"); },
      (_path, options) => {
        options.onEvent({ sequence: 1, eventType: "media.finish.event", data: { ...finishEvent(operationId), generation: badGen } });
        return {
          result: { generation: GENERATION, next_cursor: 1, has_more: false, delivered_events: 1 },
          eventCount: 1
        };
      }
    );
    const client = new MediaProcessClient(fake);
    await assert.rejects(
      client.streamFinishEvents(operationId, { onEvent: () => {} }),
      /generation/
    );
  }
});
