import assert from "node:assert/strict";
import test from "node:test";

import {
  TTS_CLIENT_LIMITS,
  TTSClient,
  TTSClientError,
  isSpeechWorkerId,
  validateTTSCatalog
} from "../../src/agent_rocko/ui/tts-client.js";

const DIGEST = "a".repeat(64);
const SOURCE_ARTIFACT_ID = `sha256:${"b".repeat(64)}`;

test("part placement survives review, rejects changed maps, and accepts automatic split advice", async () => {
  let changeMap = false;
  const placement = { model: "cuda:1", codec: "cuda:0" };
  const application = new FakeApplicationClient({ invoke: async (_path, { body }) => ({
    status: "planned", starts_process: false, plan: {
      action: "load", model: body.model, device: body.device ?? null,
      loads_weights: true, changes_worker_count: false, stops_workers: false,
      ...(body.placement ? { placement: changeMap ? { ...body.placement, codec: "cpu" } : body.placement } : {})
    }, capacity_preflight: { status: "ready", device: "cuda:1", free_mb: 24576,
      required_mb: 8000, estimate_mb: 6500, reason: "Selected parts fit.", placement }
  }) });
  const client = new TTSClient(application);
  const options = { action: "load", model: "bark", placement };
  await client.planModelLifecycle(options);
  assert.deepEqual(application.calls[0].options.body.placement, placement);
  changeMap = true;
  await assert.rejects(client.planModelLifecycle(options), /identity/);
  await client.planModelLifecycle({ action: "load", model: "bark" });
  assert.throws(() => client.planModelLifecycle({ ...options, placement: { codec: "cuda:0;evil" } }));
  assert.throws(() => client.planModelLifecycle({ action: "scale", model: "bark", placement }));
  assert.equal(application.calls.length, 3);
});

test("Whisper lifecycle binds size, worker and confirmation; unknown stays unknown", async () => {
  const workerId = "whisper-" + "a".repeat(32);
  let changedReply = false;
  const application = new FakeApplicationClient({ invoke: async (_path, { body }) => {
    if (body.action === "whisper_status") return safe({ installed_sizes: ["base"], workers: [
      { worker_id: workerId, observation: "unknown", loaded_sizes: null }
    ] });
    if (body.dry_run) return { status: "planned", starts_process: false, plan: {
      action: body.action, size: body.size, worker_id: workerId, allowed: true, downloads: false
    } };
    return safe({ status: "loaded", size: changedReply ? "small" : "base", worker_id: workerId });
  } });
  const client = new TTSClient(application);
  assert.equal((await client.readWhisperStatus()).upstream.workers[0].loaded_sizes, null);
  const request = { action: "whisper_load", workerId, size: "base" };
  assert.equal((await client.whisperLifecycle(request)).plan.allowed, true);
  assert.throws(() => client.whisperLifecycle({ ...request, operationId: "size-load", idempotencyKey: "size-key", confirmation: "yes" }));
  const effect = { ...request, operationId: "size-load", idempotencyKey: "size-key", confirmation: `whisper_load:${workerId}:base` };
  await client.whisperLifecycle(effect);
  changedReply = true;
  await assert.rejects(client.whisperLifecycle(effect), /differs/);
  assert.throws(() => client.whisperLifecycle({ ...request, workerId: "bark-" + "a".repeat(32) }));
  assert.equal(application.calls.length, 4);
});

for (const model of ["bark", "qwen3tts_custom_small", "chatterbox_mtl"]) {
test(`${model} worker actions and logs bind exact incarnation handles and confirmations`, async () => {
  const workerId = model + "-" + "a".repeat(32);
  assert.equal(isSpeechWorkerId(workerId), true);
  const application = new FakeApplicationClient({ invoke: async (_path, { body }) => {
    if (body.action === "worker_review") return { status: "planned", starts_process: false,
      action: body.worker_action, allowed: true, plans: body.worker_ids.map(worker_id => ({ worker_id, allowed: true })) };
    if (body.action === "worker_logs") return safe({ worker_id: workerId, lines: ["ready"], exists: true, truncated: false });
    return safe({ status: "killed", worker_id: workerId });
  } });
  const client = new TTSClient(application);
  assert.equal((await client.planWorkersLifecycle({ action: "worker_stop", workerIds: [workerId] })).allowed, true);
  assert.deepEqual((await client.readSpeechLogs({ workerId })).upstream.lines, ["ready"]);
  assert.throws(() => client.applyWorkerLifecycle({ action: "worker_stop", workerId,
    operationId: "stop-one", idempotencyKey: "stop-one-key", confirmation: "yes" }));
  await client.applyWorkerLifecycle({ action: "worker_stop", workerId,
    operationId: "stop-one", idempotencyKey: "stop-one-key", confirmation: "worker_stop:" + workerId });
  assert.equal(application.calls.length, 3);
  assert.throws(() => client.readSpeechLogs({ workerId: "bark-1" }));
  assert.throws(() => client.planWorkersLifecycle({ action: "worker_stop", workerIds: [workerId, workerId] }));
  assert.equal(application.calls.length, 3);
});
}

test("Speech worker handles refuse malformed or unbounded model prefixes", () => {
  for (const value of [null, "qwen3tts_custom_small-1", "x".repeat(33) + "-" + "a".repeat(32),
    "qwen3tts-custom-" + "a".repeat(32), "_qwen-" + "a".repeat(32), "qwen-" + "A".repeat(32)]) {
    assert.equal(isSpeechWorkerId(value), false);
  }
});

test("declared preset voices reject saved audio before transport and accept case-insensitive names", async () => {
  const catalog = synthesisCatalog();
  catalog.models.speecht5.field_overrides = { voice: { values: ["ryan"] } };
  const application = new FakeApplicationClient({ invoke: async () => { throw Error("transport reached"); } });
  const client = new TTSClient(application);
  const request = { model: "speecht5", catalog, request: { text: "Hello", voice: "myvoice.wav" } };
  assert.throws(() => client.dryRun(request), /built-in voice/);
  assert.equal(application.calls.length, 0);
  await assert.rejects(client.dryRun({ ...request, request: { text: "Hello", voice: "Ryan" } }), /transport reached/);
  assert.equal(application.calls.length, 1);
});

test("public synthesis enforces exclusive bounds and model-specific language choices before transport", async () => {
  const catalog = synthesisCatalog();
  catalog.field_contracts.speed = { type: "number", exclusive_minimum: 0, maximum: 4 };
  catalog.field_contracts.language = { type: "string", default: "en" };
  catalog.models.xtts = { ...catalog.models.speecht5, component_id: "tts.xtts",
    accepted_fields: [...catalog.models.speecht5.accepted_fields, "language"],
    field_overrides: { language: { values: ["en", "es"], value_labels: { en: "English", es: "Spanish" } } }
  };
  const application = new FakeApplicationClient({ invoke: async () => { throw Error("transport reached"); } });
  const client = new TTSClient(application);
  const request = { model: "xtts", catalog, request: { text: "Hello.", language: "es", speed: 1 } };
  await assert.rejects(client.dryRun(request), /transport reached/);
  assert.throws(() => client.dryRun({ ...request, request: { ...request.request, speed: 0 } }), /exceed/);
  assert.throws(() => client.dryRun({ ...request, request: { ...request.request, language: "unknown" } }), /unsupported/);
  assert.equal(application.calls.length, 1);
});

test("load review must retain the requested precision", async () => {
  let returnedPrecision = "fp32";
  const application = new FakeApplicationClient({ invoke: async (_path, { body }) => ({
    status: "planned", starts_process: false, plan: {
      action: body.action, model: body.model, device: body.device ?? null,
      loads_weights: true, changes_worker_count: false, stops_workers: false,
      precision: returnedPrecision
    }
  }) });
  const client = new TTSClient(application);
  const request = { action: "load", model: "bark", device: "cpu", precision: "fp32" };
  assert.equal((await client.planModelLifecycle(request)).plan.precision, "fp32");
  assert.equal(application.calls[0].options.body.precision, "fp32");
  returnedPrecision = "fp16";
  await assert.rejects(client.planModelLifecycle(request));
  assert.throws(() => client.planModelLifecycle({ ...request, precision: "int8" }));
  assert.equal(application.calls.length, 2);
});

function synthesisCatalog() {
  const fieldContracts = {
    text: { type: "string", required: true, non_empty: true, max_chars: 100_000 },
    voice: {
      type: "string", default: null,
      identifier_policy: "safe_public_voice_identifier",
      dynamic_values_included: false
    },
    reference_artifact_ids: {
      type: "array", default: null, item_type: "string",
      item_format: "product_artifact_id", min_items: 1, max_items: 4,
      ordered: true, unique_items: false
    },
    reference_text: { type: "string", default: null },
    project_name: {
      type: "string", default: null,
      identifier_policy: "safe_portable_project_component",
      max_chars: 64, max_utf8_bytes: 192
    },
    output_stem: {
      type: "string", default: null,
      identifier_policy: "safe_portable_output_component",
      max_chars: 64, max_utf8_bytes: 192, requires: "project_name"
    },
    output_format: {
      type: "string", default: "wav", formats: ["flac", "m4a", "mp3", "ogg", "wav"]
    },
    speed: { type: "number", finite: true, minimum: 0.25, maximum: 4, default: null },
    seed: { type: "integer", minimum: -1, maximum: 2_147_483_647, default: null },
    verify_whisper: { type: "boolean", default: false }
  };
  const acceptedFields = Object.keys(fieldContracts);
  const model = (name) => ({
    component_id: `tts.${name}`,
    kind: "synthesis_engine",
    accepted_fields: acceptedFields,
    required_fields: ["text"],
    required_rules: [{ field: "text", non_empty: true, max_chars: 100_000 }],
    model_parameter_names: ["speed"],
    effective_parameter_defaults: { speed: 1 },
    audio_profile_defaults: { sample_rate: 16_000 },
    text_chunk_limit: 500,
    output_formats: ["flac", "m4a", "mp3", "ogg", "wav"]
  });
  return {
    catalog_id: "agent-rocko.tts-synthesis-contract-catalog",
    catalog_version: "1.5.0",
    schema_version: 1,
    authority: "agent_rocko.tts_static_planning",
    field_contracts: fieldContracts,
    global_limits: {
      max_f5_reference_text_chars: 4_000,
      max_reference_artifact_bytes: 50 * 1024 * 1024,
      max_reference_artifact_total_bytes: 200 * 1024 * 1024,
      max_vibevoice_reference_artifacts: 4,
      max_project_name_chars: 64,
      max_output_stem_chars: 64,
      max_project_component_utf8_bytes: 192,
      max_synthesis_chunks: 500,
      max_synthesis_text_chars: 100_000
    },
    models: { speecht5: model("speecht5"), vibevoice: model("vibevoice") },
    auxiliaries: {
      whisper: {
        component_id: "tts.whisper",
        kind: "transcription_auxiliary",
        accepted_synthesis_fields: ["verify_whisper"],
        required_fields: [],
        sizes: ["base", "large", "medium", "small", "tiny"],
        default_size: "base"
      }
    },
    dynamic_voices_included: false,
    installation_state_included: false,
    load_state_included: false,
    readiness_included: false,
    network_reachability_included: false,
    starts_process: false,
    loads_weights: false,
    mutates_state: false,
    requires_private_runtime: false,
    catalog_sha256: DIGEST
  };
}

function safe(upstream, extra = {}) {
  return { upstream, private_fields_redacted: 0, ...extra };
}

function consentReceipt() {
  return {
    confirmed: true,
    basis: "self",
    policy: "agent-rocko.voice-consent/1",
    sha256: "c".repeat(64)
  };
}

function artifact(operation, {
  digest = DIGEST,
  mediaType = "audio/wav",
  parents = [],
  manifestOperation = "prior-deduplicated-operation"
} = {}) {
  return {
    schema_version: 1,
    artifact_id: `sha256:${digest}`,
    sha256: digest,
    size_bytes: 12,
    media_type: mediaType,
    created_at_ns: 1_700_000_000_000_000_000,
    producer: "agent-rocko.tts",
    operation_id: manifestOperation,
    job_id: `tts:${operation}`,
    parent_artifact_ids: parents,
    provenance: { private_route_sha256: "d".repeat(64) },
    metadata: { artifact_kind: "speech" }
  };
}

function artifactImport(operation, kind, options = {}) {
  const manifest = artifact(operation, options);
  return {
    operation_id: operation,
    artifact_kind: kind,
    artifact: manifest,
    technical_validation: {
      valid: true,
      media_signature: "passed",
      size_bytes: manifest.size_bytes,
      sha256: manifest.sha256,
      deduplicated: true
    },
    perceptual_review: { status: "not_run" }
  };
}

test("Speech audio import accepts the backend retention receipt and pending cleanup without losing the artifact", async () => {
  const values = [
    { upstream: { acknowledged: true, retention_hours: 48 }, private_fields_redacted: 0 },
    { acknowledged: false, message: "Audio is saved. Private cleanup is pending; import again to retry acknowledgment." }
  ];
  let retention;
  const application = new FakeApplicationClient({ invoke: async () => ({
    ...artifactImport("speech-retained", "audio"), private_retention: retention
  }) });
  const client = new TTSClient(application);
  for (retention of values) {
    const result = await client.importSynthesisArtifact("speech-retained", "output");
    assert.equal(result.artifact.artifact_id, `sha256:${DIGEST}`);
    assert.deepEqual(result.private_retention, retention);
  }
  for (retention of [null, { acknowledged: true }, { acknowledged: false, message: 42 },
    { upstream: { acknowledged: "true", retention_hours: 48 }, private_fields_redacted: 0 },
    { upstream: { acknowledged: true, retention_hours: -1 }, private_fields_redacted: 0 }]) {
    await assert.rejects(client.importSynthesisArtifact("speech-retained", "output"), TTSClientError);
  }
});

class FakeApplicationClient {
  constructor({ invoke, stream = null }) {
    this.calls = [];
    this.streamCalls = [];
    this._invoke = invoke;
    this._stream = stream ?? (async () => {
      throw new Error("unexpected stream");
    });
  }

  async invoke(path, options) {
    this.calls.push({ path, options });
    return this._invoke(path, options);
  }

  async stream(path, options) {
    this.streamCalls.push({ path, options });
    return this._stream(path, options);
  }
}

test("catalog accepts optional typed runtime control and rejects malformed lifecycle claims", async () => {
  for (const control of [undefined,
    { managed_start_on_load: true, state: "stopped" },
    { managed_start_on_load: true, state: "running" },
    { managed_start_on_load: false, state: "unknown" }]) {
    const application = new FakeApplicationClient({ invoke: async () => safe(
      synthesisCatalog(), control === undefined ? {} : { runtime_control: control }) });
    const result = await new TTSClient(application).readCatalog();
    assert.deepEqual(result.runtime_control, control);
  }
  for (const control of [null, { managed_start_on_load: "true", state: "stopped" },
    { managed_start_on_load: true, state: "ready" },
    { managed_start_on_load: true },
    { managed_start_on_load: true, state: "stopped", anything: true }]) {
    const application = new FakeApplicationClient({ invoke: async () => safe(
      synthesisCatalog(), { runtime_control: control }) });
    await assert.rejects(() => new TTSClient(application).readCatalog(), /runtime_control/);
  }
});

test("read actions use only bounded POST application services and preserve AbortSignal ownership", async () => {
  const catalog = synthesisCatalog();
  const application = new FakeApplicationClient({
    invoke: async (_path, { body }) => {
      switch (body.action) {
        case "catalog": return safe(catalog);
        case "voices": return safe({ voices: [] });
        case "voice_info": return safe({ filename: body.filename, duration_sec: 1.25 });
        case "model_voices": return safe({ voices: ["awb"] });
        case "model_capabilities": return safe({ capabilities: ["speech"] });
        case "jobs": return safe({
          jobs: [{ job_id: "job-1", status: "completed", future_bounded_field: true }],
          total: 1,
          limit: body.limit,
          offset: body.offset,
          filters: {}
        });
        case "job": return safe({ job_id: body.job_id, status: "completed" });
        case "job_manifest": return safe({ job_id: body.job_id, chunks: [] });
        case "job_verification": return safe({ job_id: body.job_id, verified: true });
        case "job_output_info": return safe({ job_id: body.job_id, media_type: "audio/wav" });
        default: throw new Error(`unexpected action ${body.action}`);
      }
    }
  });
  const controller = new AbortController();
  const client = new TTSClient(application, { requestTimeoutMs: 4321 });

  await client.readCatalog({ signal: controller.signal });
  await client.readVoices({ signal: controller.signal });
  await client.readVoice("voice.wav", { signal: controller.signal });
  await client.readModelVoices("speecht5", { signal: controller.signal });
  await client.readModelCapabilities("speecht5", { signal: controller.signal });
  await client.readJobs({
    model: "speecht5",
    status: "completed",
    since: "2026-08-01",
    until: "2026-09-01",
    limit: 25,
    offset: 50,
    signal: controller.signal
  });
  await client.readJob("job-1", { signal: controller.signal });
  await client.readJobManifest("job-1", { signal: controller.signal });
  await client.readJobVerification("job-1", { signal: controller.signal });
  await client.readJobOutputInfo("job-1", { signal: controller.signal });

  assert.ok(application.calls.every(({ path }) => path === "/tts/actions"));
  assert.ok(application.calls.every(({ options }) => options.method === "POST"));
  assert.ok(application.calls.every(({ options }) => options.timeoutMs === 4321));
  assert.ok(application.calls.every(({ options }) => options.signal === controller.signal));
  assert.deepEqual(application.calls[5].options.body, {
    action: "jobs",
    limit: 25,
    offset: 50,
    model: "speecht5",
    status: "completed",
    since: "2026-08-01",
    until: "2026-09-01"
  });
});

test("Speech, Voices, and Jobs mutations retain explicit durable identities and confirmations", async () => {
  const catalog = synthesisCatalog();
  const application = new FakeApplicationClient({
    invoke: async (path, { body }) => {
      if (path === "/tts/transcription") {
        return {
          transcript_artifact: artifact("transcribe-1", {
            digest: "e".repeat(64),
            mediaType: "application/json",
            parents: [SOURCE_ARTIFACT_ID],
            manifestOperation: "transcribe-1"
          }),
          transcription: { text: "hello", words: [] },
          private_fields_redacted: 1,
          technical_validation: { valid: true, json_persisted: true }
        };
      }
      if (path === "/tts/synthesis") {
        if (body.action === "dry_run") {
          return safe({
            planning_authority: "agent_rocko.tts_static_planning",
            model: body.model,
            text_chars: 5,
            chunk_count: 1,
            chunks: [{ index: 0, chars: 5, text: "hello" }],
            starts_process: false,
            loads_weights: false,
            requires_private_runtime: false
          });
        }
        if (body.action === "submit") {
          return safe({ status: "submitted", job_id: "job-1", model: body.model });
        }
        if (["status", "verification", "cancel"].includes(body.action)) {
          return safe({ job_id: "job-1", status: "completed" }, {
            operation_id: body.operation_id
          });
        }
        if (["edit_chunk", "rerun_chunk", "generate_srt"].includes(body.action)) {
          return safe({ status: "updated", job_id: "job-1" }, {
            operation_id: body.operation_id,
            command_operation_id: body.command_id
          });
        }
        const imports = {
          output_import: ["audio", "audio/wav"],
          srt_import: ["captions", "application/x-subrip"],
          timing_import: ["timing", "application/json"]
        };
        if (imports[body.action]) {
          return artifactImport(body.operation_id, imports[body.action][0], {
            mediaType: imports[body.action][1]
          });
        }
      }
      if (body.action === "voice_import") {
        return safe({ name: "artifact.wav" }, {
          source_artifact_id: body.artifact_id,
          voice_name: "artifact.wav",
          consent_receipt: consentReceipt()
        });
      }
      const importKinds = {
        voice_audio_import: "voice_audio",
        chunk_audio_import: "audio_chunk",
        job_zip_import: "job_archive"
      };
      if (importKinds[body.action]) {
        return artifactImport(body.operation_id, importKinds[body.action], {
          mediaType: body.action === "job_zip_import" ? "application/zip" : "audio/wav"
        });
      }
      return safe({ status: "ok" });
    },
    stream: async (_path, options) => {
      options.onEvent({
        sequence: 1,
        eventType: "tts.synthesis.snapshot",
        data: {
          operation_id: options.body.operation_id,
          cursor: 1,
          job: { job_id: "job-1", status: "completed" },
          private_fields_redacted: 0,
          resource: null
        }
      });
      return {
        result: {
          operation_id: options.body.operation_id,
          next_cursor: 1,
          delivered_events: 1,
          terminal: true,
          resource: null
        },
        eventCount: 1
      };
    }
  });
  const client = new TTSClient(application, { streamTimeoutMs: 654_321, effectTimeoutMs: 123_456 });
  const signal = new AbortController().signal;

  await client.dryRun({ model: "speecht5", request: { text: "hello" }, catalog, signal });
  await client.submit({
    model: "speecht5",
    request: { text: "hello", output_format: "wav" },
    catalog,
    operationId: "speech-1",
    idempotencyKey: "speech-key-1",
    signal
  });
  await client.readSynthesisStatus("speech-1", { signal });
  await client.readSynthesisVerification("speech-1", { signal });
  await client.cancelSynthesis("speech-1", { signal });
  await client.editChunk({
    operationId: "speech-1", commandId: "edit-1", idempotencyKey: "edit-key-1",
    chunkIndex: 0, text: "corrected", signal
  });
  await client.rerunChunk({
    operationId: "speech-1", commandId: "rerun-1", idempotencyKey: "rerun-key-1",
    chunkIndex: 0, signal
  });
  await client.generateSrt({
    operationId: "speech-1", commandId: "srt-1", idempotencyKey: "srt-key-1",
    wordsPerLine: 4, whisperSize: "small", sourceGuided: true, signal
  });
  await client.importSynthesisArtifact("speech-1", "output", { signal });
  await client.importSynthesisArtifact("speech-1", "captions", { signal });
  await client.importSynthesisArtifact("speech-1", "timing", { signal });
  await client.importVoice({
    artifactId: SOURCE_ARTIFACT_ID,
    consent: { confirmed: true, basis: "self" },
    operationId: "voice-import-1",
    idempotencyKey: "voice-import-key-1",
    signal
  });
  await client.renameVoice({
    filename: "voice.wav", newName: "renamed.wav", operationId: "voice-rename-1",
    idempotencyKey: "voice-rename-key-1", signal
  });
  await client.deleteVoice({
    filename: "voice.wav", confirmation: "delete-voice:voice.wav",
    operationId: "voice-delete-1", idempotencyKey: "voice-delete-key-1", signal
  });
  await client.transcribeVoice({
    filename: "voice.wav", operationId: "voice-transcribe-1",
    idempotencyKey: "voice-transcribe-key-1", whisperSize: "small",
    wordTimestamps: true, language: "pt BR", task: "translate", signal
  });
  await client.recoverJob({
    jobId: "job-1", operationId: "job-recover-1",
    idempotencyKey: "job-recover-key-1", signal
  });
  await client.deleteJob({
    jobId: "job-1", confirmation: "delete-job:job-1", operationId: "job-delete-1",
    idempotencyKey: "job-delete-key-1", signal
  });
  await client.importVoiceAudio({ filename: "voice.wav", operationId: "voice-audio-1", signal });
  await client.importChunkAudio({
    jobId: "job-1", chunkIndex: 0, operationId: "chunk-audio-1", signal
  });
  await client.importJobArchive({ jobId: "job-1", operationId: "job-archive-1", signal });
  await client.transcribeArtifact({
    inputArtifactId: SOURCE_ARTIFACT_ID,
    operationId: "transcribe-1",
    idempotencyKey: "transcribe-key-1",
    whisperSize: "base",
    wordTimestamps: true,
    task: "transcribe",
    signal
  });
  const events = [];
  await client.streamSynthesis("speech-1", { signal, onEvent: (event) => events.push(event) });

  const submit = application.calls.find(({ options }) => options.body.action === "submit");
  assert.deepEqual(submit.options.body, {
    action: "submit",
    model: "speecht5",
    request: { text: "hello", output_format: "wav" },
    operation_id: "speech-1",
    idempotency_key: "speech-key-1"
  });
  assert.equal(application.calls.filter(({ path }) => path === "/tts/transcription").length, 1);
  assert.equal(application.calls.find(({ path }) => path === "/tts/transcription").options.timeoutMs, 123_456);
  assert.equal(application.calls.find(({ options }) => options.body.action === "generate_srt").options.timeoutMs, 123_456);
  assert.equal(application.streamCalls[0].path, "/tts/synthesis");
  assert.equal(application.streamCalls[0].options.method, "POST");
  assert.equal(application.streamCalls[0].options.timeoutMs, 654_321);
  assert.equal(application.streamCalls[0].options.signal, signal);
  assert.equal(events[0].data.operation_id, "speech-1");
});

test("TTS compatibility projects expose bounded list, detail, delete, and ZIP import actions", async () => {
  const application = new FakeApplicationClient({
    invoke: async (_path, { body }) => {
      if (body.action === "projects") return safe({ projects: [{ name: "project-1", jobs: 2 }] });
      if (body.action === "project") return safe({ name: body.project_name, jobs: [] });
      if (body.action === "project_delete") return safe({ name: body.project_name, deleted: true });
      if (body.action === "project_zip_import") {
        return artifactImport(body.operation_id, "project_archive", { mediaType: "application/zip" });
      }
      throw new Error(`unexpected action ${body.action}`);
    }
  });
  const client = new TTSClient(application, { requestTimeoutMs: 2100, effectTimeoutMs: 8100 });

  await client.readProjects();
  await client.readProject("project-1");
  await client.deleteProject({
    projectName: "project-1",
    confirmation: "delete-project:project-1",
    operationId: "project-delete-1",
    idempotencyKey: "project-delete-key-1"
  });
  await client.importProjectArchive({ projectName: "project-1", operationId: "project-archive-1" });

  assert.deepEqual(application.calls.map(({ options }) => options.body.action), [
    "projects", "project", "project_delete", "project_zip_import"
  ]);
  assert.deepEqual(application.calls[2].options.body, {
    action: "project_delete",
    project_name: "project-1",
    confirmation: "delete-project:project-1",
    operation_id: "project-delete-1",
    idempotency_key: "project-delete-key-1"
  });
  assert.deepEqual(application.calls[3].options.body, {
    action: "project_zip_import",
    project_name: "project-1",
    operation_id: "project-archive-1"
  });
  assert.equal(application.calls[0].options.timeoutMs, 2100);
  assert.equal(application.calls[2].options.timeoutMs, 8100);

  assert.throws(() => client.deleteProject({
    projectName: "project-1",
    confirmation: "yes",
    operationId: "project-delete-2",
    idempotencyKey: "project-delete-key-2"
  }), TypeError);
  assert.equal(application.calls.length, 4);
});

test("TTSClient exposes exact device, worker, and model lifecycle controls", async () => {
  const application = new FakeApplicationClient({
    invoke: async (_path, { body }) => {
      if (["devices", "status", "workers"].includes(body.action)) {
        return safe({ action: body.action, items: [] });
      }
      if (body.dry_run) {
        return {
          status: "planned",
          plan: {
            action: body.action,
            model: body.model,
            device: body.device ?? null,
            loads_weights: body.action === "load",
            changes_worker_count: body.action === "scale",
            stops_workers: body.action === "unload"
          },
          starts_process: false,
          ...(body.action === "load" ? { capacity_preflight: {
            status: "blocked", device: "cuda:0", free_mb: 4096,
            required_mb: 6144, estimate_mb: 4608,
            reason: "The selected GPU has too little free VRAM."
          } } : {})
        };
      }
      return safe({ status: "applied", action: body.action }, { resource: null });
    }
  });
  const client = new TTSClient(application, { requestTimeoutMs: 7000, effectTimeoutMs: 9000 });

  await client.readDevices();
  await client.readModelStatus();
  await client.readWorkers();
  const loadPlan = await client.planModelLifecycle({
    action: "load", model: "speecht5", device: "cuda:0", wait: true, waitTimeoutSeconds: 120
  });
  assert.equal(loadPlan.capacity_preflight.status, "blocked");
  await client.planModelLifecycle({ action: "scale", model: "speecht5", device: "cuda:0", count: 3 });
  await client.planModelLifecycle({ action: "unload", model: "speecht5", device: "cpu", confirmation: "unload:speecht5" });
  await client.applyModelLifecycle({
    action: "load",
    model: "speecht5",
    device: "cuda:0",
    wait: false,
    waitTimeoutSeconds: 55,
    operationId: "tts-load-1",
    idempotencyKey: "tts-load-key-1"
  });
  await client.applyModelLifecycle({
    action: "scale",
    model: "speecht5",
    device: "cuda:0",
    count: 2,
    operationId: "tts-scale-1",
    idempotencyKey: "tts-scale-key-1"
  });
  await client.applyModelLifecycle({
    action: "unload",
    model: "speecht5",
    confirmation: "unload:speecht5",
    operationId: "tts-unload-1",
    idempotencyKey: "tts-unload-key-1"
  });

  assert.deepEqual(application.calls.map(({ options }) => options.body.action), [
    "devices", "status", "workers", "load", "scale", "unload", "load", "scale", "unload"
  ]);
  assert.equal(Object.hasOwn(application.calls[5].options.body, "device"), false,
    "Unload reviews target all model workers, even after a device-specific load");
  assert.deepEqual(application.calls[3].options.body, {
    action: "load",
    model: "speecht5",
    dry_run: true,
    wait: true,
    wait_timeout_seconds: 120,
    device: "cuda:0"
  });
  assert.deepEqual(application.calls[7].options.body, {
    action: "scale",
    model: "speecht5",
    dry_run: false,
    count: 2,
    device: "cuda:0",
    operation_id: "tts-scale-1",
    idempotency_key: "tts-scale-key-1"
  });
  assert.equal(application.calls[8].options.body.confirmation, "unload:speecht5");
  assert.ok(application.calls.slice(6).every(({ options }) => options.timeoutMs === 9000));
});

test("request bounds and destructive confirmations fail before transport", () => {
  let calls = 0;
  const application = new FakeApplicationClient({
    invoke: async () => { calls += 1; return {}; }
  });
  const client = new TTSClient(application);
  const catalog = synthesisCatalog();

  assert.throws(() => client.readJobs({ limit: TTS_CLIENT_LIMITS.maximumJobPageItems + 1 }), RangeError);
  assert.throws(() => client.readJobs({ status: "queued" }), TypeError);
  assert.throws(() => client.readVoices({ signal: {} }), TypeError);
  assert.throws(() => client.dryRun({
    model: "speecht5", request: { text: "hello", save_path: "/private/out.wav" }, catalog
  }), TypeError);
  assert.throws(() => client.dryRun({
    model: "speecht5", request: { text: "x".repeat(100_001) }, catalog
  }), RangeError);
  assert.throws(() => client.dryRun({
    model: "vibevoice",
    request: { text: "Speaker 1: hello", reference_artifact_ids: [SOURCE_ARTIFACT_ID] },
    catalog
  }), TypeError);
  assert.throws(() => client.deleteVoice({
    filename: "voice.wav", confirmation: "yes", operationId: "delete-1", idempotencyKey: "key-1"
  }), TypeError);
  assert.throws(() => client.editChunk({
    operationId: "speech-1", commandId: "edit-1", idempotencyKey: "key-1",
    chunkIndex: 100_001, text: "hello"
  }), RangeError);
  assert.throws(() => client.transcribeArtifact({
    inputArtifactId: "not-an-artifact", operationId: "transcribe-1", idempotencyKey: "key-1"
  }), TypeError);
  assert.equal(calls, 0);
});

test("response validation binds identity, permits bounded donor extensions, and rejects private data", async () => {
  validateTTSCatalog(synthesisCatalog());

  const privateClient = new TTSClient(new FakeApplicationClient({
    invoke: async () => safe({ voices: [{ filename: "voice.wav", path: "/private/voice.wav" }] })
  }));
  await assert.rejects(
    privateClient.readVoices(),
    (error) => error instanceof TTSClientError && error.code === "tts.client_invalid_response"
  );

  const wrongJobClient = new TTSClient(new FakeApplicationClient({
    invoke: async () => safe({ job_id: "another-job", future_bounded_field: true })
  }));
  await assert.rejects(wrongJobClient.readJob("job-1"), TTSClientError);

  const oversizedPageClient = new TTSClient(new FakeApplicationClient({
    invoke: async () => safe({ jobs: [{}, {}], total: 2 })
  }));
  await assert.rejects(oversizedPageClient.readJobs({ limit: 1 }), TTSClientError);

  const wrongModelClient = new TTSClient(new FakeApplicationClient({
    invoke: async () => safe({ status: "submitted", job_id: "job-1", model: "vibevoice" })
  }));
  await assert.rejects(wrongModelClient.submit({
    model: "speecht5",
    request: { text: "hello" },
    catalog: synthesisCatalog(),
    operationId: "speech-1",
    idempotencyKey: "speech-key-1"
  }), TTSClientError);
});

test("transport failures remain authoritative and are never retried or cached", async () => {
  const failure = new Error("TTS transport unavailable");
  let calls = 0;
  const client = new TTSClient(new FakeApplicationClient({
    invoke: async () => { calls += 1; throw failure; }
  }));

  await assert.rejects(client.readVoices(), (error) => error === failure);
  await assert.rejects(client.readVoices(), (error) => error === failure);
  assert.equal(calls, 2);
});

test("gateway connection is an explicit effect that cannot claim a model load", async () => {
  const application = new FakeApplicationClient({
    invoke: async () => safe({ status: "ready", loads_weights: false })
  });
  const client = new TTSClient(application);
  const result = await client.connectGateway({
    operationId: "connect-saved-work", idempotencyKey: "connect-saved-work-key"
  });
  assert.equal(result.upstream.loads_weights, false);
  assert.deepEqual(application.calls[0].options.body, {
    action: "connect", operation_id: "connect-saved-work",
    idempotency_key: "connect-saved-work-key"
  });
  const falseClaim = new TTSClient(new FakeApplicationClient({
    invoke: async () => safe({ status: "ready", loads_weights: true })
  }));
  await assert.rejects(() => falseClaim.connectGateway({
    operationId: "connect-saved-work", idempotencyKey: "connect-saved-work-key"
  }), TTSClientError);
});


test("Transcription accepts validated retained-result receipts and the old response", async () => {
  const retained = { protocol_version: 1, sha256: "c".repeat(64), size_bytes: 241,
    recovered_after_response_loss: false };
  let response = {
    transcript_artifact: artifact("transcribe-retained", {
      digest: "e".repeat(64), mediaType: "application/json",
      parents: [SOURCE_ARTIFACT_ID], manifestOperation: "transcribe-retained"
    }),
    transcription: { text: "hello", words: [] }, private_fields_redacted: 0,
    technical_validation: { valid: true, json_persisted: true }
  };
  const application = new FakeApplicationClient({ invoke: async () => response });
  const client = new TTSClient(application);
  const request = { inputArtifactId: SOURCE_ARTIFACT_ID, operationId: "transcribe-retained",
    idempotencyKey: "retained-key" };
  assert.equal((await client.transcribeArtifact(request)).transcription.text, "hello");
  response = { ...response, retained_result: retained };
  assert.deepEqual((await client.transcribeArtifact(request)).retained_result, retained);
  for (const patch of [{ protocol_version: 2 }, { sha256: "x" }, { size_bytes: 0 },
    { size_bytes: 2 * 1024 * 1024 + 1 }, { recovered_after_response_loss: "false" }, { path: "/private" }]) {
    response.retained_result = { ...retained, ...patch };
    await assert.rejects(client.transcribeArtifact(request), (error) => error instanceof TTSClientError);
  }
  response.retained_result = retained;
  response.transcript_artifact.parent_artifact_ids = [];
  await assert.rejects(client.transcribeArtifact(request));
});

test("Transcription recovery binds the original audio and never sends a transcribe action", async () => {
  const result = {
    transcript_artifact: artifact("original-transcription", { digest: "e".repeat(64),
      mediaType: "application/json", parents: [SOURCE_ARTIFACT_ID], manifestOperation: "original-transcription" }),
    transcription: { text: "Recovered words", words: [] }, private_fields_redacted: 0,
    technical_validation: { valid: true, json_persisted: true }, recovery_operation_id: "recover-one"
  };
  const application = new FakeApplicationClient({ invoke: async () => result });
  const client = new TTSClient(application);
  const request = { targetOperationId: "original-transcription", inputArtifactId: SOURCE_ARTIFACT_ID,
    operationId: "recover-one", idempotencyKey: "recover-key" };
  assert.equal((await client.recoverTranscription(request)).transcription.text, "Recovered words");
  assert.equal(application.calls.length, 1);
  assert.equal(application.calls[0].options.body.action, "recover_result");
  assert.equal(application.calls[0].options.body.target_operation_id, "original-transcription");
  result.transcript_artifact.parent_artifact_ids = [];
  await assert.rejects(client.recoverTranscription(request));
});
