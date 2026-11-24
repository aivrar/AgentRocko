import assert from "node:assert/strict";
import test from "node:test";

import {
  OmniClient,
  OmniClientError
} from "../../src/agent_rocko/ui/omni-client.js";

const ARTIFACT_ID = `sha256:${"a".repeat(64)}`;
const ENGINE_ID = "audio_lab";
const WORKER_ID = "omni.audio_lab.test";
const OPERATION_ID = "omni-ui-operation-1";

function engineDefinition() {
  return {
    schema_version: 1,
    engine_id: ENGINE_ID,
    display_name: "Audio Lab",
    donor_family: "omni",
    optional_component_id: "omni.audio_lab",
    runtime_capability_id: "omni.generate",
    transfer_state: "source_transferred",
    confidence: "qualified_with_limits",
    placement_family: "dedicated_single_device",
    placement_modes: ["single"],
    modalities: ["audio"],
    operation_modes: ["audio_to_audio"],
    dependency_policy: "shared_python",
    supports_cancellation: true,
    supports_streaming: false,
    supports_replicas: false,
    supports_cpu_offload: true,
    variants: [{
      variant_id: "base",
      display_name: "Base",
      estimated_vram_mb: 4096,
      confidence: "qualified_with_limits",
      default: true
    }]
  };
}

function engineRecord() {
  return {
    definition: engineDefinition(),
    component_status: "installed",
    workers: [],
    runtime_ready: true,
    generic_worker_supervision_available: true,
    weighted_runtime_qualified: false
  };
}

test('YuE2 native dependency and model presence survive strict catalog parsing', async () => {
  const current = engineRecord();
  Object.assign(current.definition, {engine_id:'yue2',display_name:'YuE2',donor_family:'yue2',
    optional_component_id:'omni.yue2',runtime_capability_id:'omni.yue2',dependency_policy:'shared_native',
    operation_modes:['generate','plan']});
  current.variant_content = [{variant_id:'base',content_present:true,loader_format:'native',validation:'loader_files_present'}];
  const client = new OmniClient({ async invoke() { return {schema_version:1,engines:[current]}; } });
  assert.deepEqual((await client.catalog()).engines[0], current);
});

function schema() {
  return {
    schema_version: 1,
    engine_id: ENGINE_ID,
    mode: "audio_to_audio",
    streaming_supported: false,
    type: "object",
    additionalProperties: false,
    required: ["prompt"],
    properties: { prompt: { type: "string" } },
    private_base64_accepted: false,
    private_paths_accepted: false
  };
}

function miniMaxSchema() {
  return {
    schema_version: 1,
    engine_id: "minimax_music3",
    mode: "generate",
    streaming_supported: false,
    type: "object",
    additionalProperties: false,
    required: ["lyrics", "prompt"],
    properties: {
      prompt: { type: "string", minLength: 1, maxLength: 32000 },
      lyrics: { type: "string", minLength: 1, maxLength: 32000 },
      duration_s: { type: "number", minimum: 1, maximum: 360, default: 60 },
      seed: { type: "integer", minimum: 0, maximum: 9223372036854775807, default: 0 }
    },
    private_base64_accepted: false,
    private_paths_accepted: false
  };
}

function dryRun() {
  return {
    status: "planned",
    engine_id: ENGINE_ID,
    worker_id: WORKER_ID,
    mode: "audio_to_audio",
    streaming: false,
    timeout_seconds: 7200,
    input_artifact_ids: [],
    worker_loaded: true,
    loads_weights: false,
    starts_process: false,
    executes_generation: false,
    private_base64_exposed: false,
    weighted_runtime_qualified: false
  };
}

function genericResult() {
  return {
    schema_version: 1,
    operation_id: OPERATION_ID,
    engine_id: ENGINE_ID,
    worker_id: WORKER_ID,
    mode: "audio_to_audio",
    job_id: "omni-job-1",
    artifacts: [{ artifact_id: ARTIFACT_ID }],
    artifact_references: [{ reference_id: "omni-output-1" }],
    output: { audio_artifact_id: ARTIFACT_ID },
    private_fields_redacted: true,
    weighted_runtime_qualified: false
  };
}

test("ACE ranked responses preserve the separately selected scoring worker", async () => {
  const options = { engineId: "ace_step", workerId: "omni.ace_step.test", mode: "generate_ranked",
    request: { prompt: "piano", score_worker_id: WORKER_ID }, operationId: OPERATION_ID, idempotencyKey: "ranked-key" };
  let reply = { ...dryRun(), engine_id: options.engineId, worker_id: options.workerId,
    mode: options.mode, n_requested: 3, score_worker_id: WORKER_ID, scorer_loaded: true };
  const client = new OmniClient({ async invoke() { return reply; } });
  assert.equal((await client.dryRun(options)).score_worker_id, WORKER_ID);
  reply = { ...reply, score_worker_id: "omni.audio_lab.different" };
  await assert.rejects(client.dryRun(options), OmniClientError);
  reply = { schema_version: 1, operation_id: OPERATION_ID, engine_id: options.engineId,
    worker_id: options.workerId, score_worker_id: WORKER_ID, mode: options.mode,
    job_id: "ranked-job", stage: "completed", n_requested: 3, n_completed: 3,
    requested_seed: 1, seed_strategy: "increment", cancelled: false, scoring_failed: false,
    generation_failure_count: 0, candidates: [], private_fields_redacted: true, weighted_runtime_qualified: false };
  assert.equal((await client.generate(options)).score_worker_id, WORKER_ID);
  reply = { ...reply, score_worker_id: "omni.audio_lab.different" };
  await assert.rejects(client.generate(options), OmniClientError);
});

function operation({ state = "completed" } = {}) {
  return {
    schema_version: 1,
    operation_id: OPERATION_ID,
    capability_id: "omni.generate",
    action: "generate",
    engine_id: ENGINE_ID,
    state,
    job_id: "omni-job-1",
    result: {},
    failure_code: null,
    attempt: 1,
    artifact_ids: [ARTIFACT_ID],
    revision: 2,
    created_at_ns: 1_788_512_937_585_615_400,
    updated_at_ns: 1_788_512_937_585_615_700,
    worker_id: WORKER_ID,
    mode: "audio_to_audio",
    streaming: false
  };
}

function workerStatus({ state = "loaded" } = {}) {
  return {
    schema_version: 1,
    worker_id: WORKER_ID,
    instance_id: "audio-lab-test",
    engine_id: ENGINE_ID,
    variant_id: "base",
    port: 18132,
    loopback_only: true,
    state,
    generation: 1,
    process: {
      pid: 1234,
      process_start_token: "process-token-1",
      contained: true,
      live: true
    },
    process_integrity_error: null,
    placement: {
      family: "dedicated_single_device",
      mode: "single",
      primary_device: "cuda:0",
      gpu_uuids: ["GPU-test"]
    },
    loaded: state === "loaded",
    health_status: "ok",
    health_error_type: null,
    active_invocation: null,
    operations: [],
    resource_lease: {
      admitted: true,
      status: "active",
      lease_id: "lease-1",
      expires_at_ns: 1_788_512_937_585_615_700,
      process_bound: true,
      release_error: null,
      status_error_type: null
    },
    weighted_runtime_qualified: false
  };
}

function workerStartAnalysis() {
  return {
    engine: engineDefinition(),
    variant: engineDefinition().variants[0],
    component_status: "installed",
    placement_plan: {
      placement_family: "dedicated_single_device",
      mode: "single",
      primary_device: "cuda:0",
      gpu_uuids: ["GPU-test"]
    },
    generic_worker_start_supported: true,
    worker_start_blockers: [],
    worker_start_ready: true,
    weighted_runtime_qualified: false,
    execution_blockers: ["weighted_runtime_not_qualified"],
    execution_ready: false,
    observed_at_ns: 1_788_512_937_585_615_400,
    loads_weights: false
  };
}

function miniMaxStatus({ schemaVersion = false } = {}) {
  return {
    ...(schemaVersion ? { schema_version: 1 } : {}),
    engine: "minimax_music3",
    content_installed: true,
    license: "MiniMax-Music3 Community License",
    license_must_be_presented_before_use: true,
    running: false,
    model_loaded: false
  };
}

test("OmniClient exposes bounded discovery, schema, status, and dry-run contracts", async () => {
  const calls = [];
  const abort = new AbortController();
  const applicationClient = {
    async invoke(path, options) {
      calls.push({ path, options });
      switch (options.body.action) {
        case "catalog": return { schema_version: 1, engines: [engineRecord()] };
        case "engine": return engineRecord();
        case "schema": return schema();
        case "status": return {
          schema_version: 1,
          engine_id: ENGINE_ID,
          worker: { worker_id: WORKER_ID, engine_id: ENGINE_ID },
          weighted_runtime_qualified: false
        };
        case "dry_run": return dryRun();
        default: throw new Error(`unexpected action ${options.body.action}`);
      }
    }
  };
  const client = new OmniClient(applicationClient, { requestTimeoutMs: 4321 });

  await client.catalog({ signal: abort.signal });
  await client.engine(ENGINE_ID, { signal: abort.signal });
  await client.schema(ENGINE_ID, "audio_to_audio", { signal: abort.signal });
  await client.status(ENGINE_ID, { workerId: WORKER_ID, signal: abort.signal });
  await client.dryRun({
    engineId: ENGINE_ID,
    workerId: WORKER_ID,
    mode: "audio_to_audio",
    request: { prompt: "restrained percussion" },
    timeoutSeconds: 3600,
    signal: abort.signal
  });

  assert.deepEqual(calls.map(({ path }) => path), [
    "/omni/actions", "/omni/actions", "/omni/actions", "/omni/generate", "/omni/generate"
  ]);
  assert.ok(calls.every(({ options }) => options.method === "POST"));
  assert.ok(calls.every(({ options }) => options.timeoutMs === 4321));
  assert.ok(calls.every(({ options }) => options.signal === abort.signal));
  assert.deepEqual(calls.at(-1).options.body, {
    action: "dry_run",
    engine_id: ENGINE_ID,
    worker_id: WORKER_ID,
    mode: "audio_to_audio",
    request: { prompt: "restrained percussion" },
    streaming: false,
    timeout_seconds: 3600
  });
});

test("OmniClient preserves per-variant availability for each standalone family", async () => {
  for (const engine of ["anygpt", "qwen_omni_7b", "qwen3_omni", "nemotron_nano_omni"]) {
    const record = engineRecord();
    record.definition.engine_id = engine;
    record.variant_content = [{ variant_id: "base", content_present: false, loader_format: "native", validation: "loader_files_present" }];
    const client = new OmniClient({ async invoke() { return record; } });
    assert.equal((await client.engine(engine)).variant_content[0].content_present, false);
    record.variant_content[0].variant_id = "not-in-catalog";
    await assert.rejects(client.engine(engine), OmniClientError);
  }
});

test("OmniClient reads the MiniMax public schema through effect-free management", async () => {
  const calls = [];
  const expected = miniMaxSchema();
  const client = new OmniClient({
    async invoke(path, options) {
      calls.push({ path, options });
      return expected;
    }
  });

  const result = await client.schema("minimax_music3", "generate");

  assert.equal(result, expected);
  assert.deepEqual(calls, [{
    path: "/omni/actions",
    options: {
      method: "POST",
      body: {
        action: "schema",
        engine_id: "minimax_music3",
        mode: "generate"
      },
      timeoutMs: 5000,
      signal: null
    }
  }]);
});

test("OmniClient generation, recovery, observation, and cancellation preserve operation identity", async () => {
  const calls = [];
  const applicationClient = {
    async invoke(path, options) {
      calls.push({ path, options });
      if (options.body.action === "generate") return genericResult();
      if (options.body.action === "cancel") return { operation: operation({ state: "cancelled" }), runtime: {} };
      return operation();
    }
  };
  const client = new OmniClient(applicationClient, { requestTimeoutMs: 2500, effectTimeoutMs: 9000 });

  assert.equal((await client.generate({
    engineId: ENGINE_ID,
    workerId: WORKER_ID,
    mode: "audio_to_audio",
    operationId: OPERATION_ID,
    idempotencyKey: "omni-ui-idempotency-1",
    request: { prompt: "restrained percussion" }
  })).operation_id, OPERATION_ID);
  await client.operation(OPERATION_ID);
  await client.recover(OPERATION_ID);
  await client.cancel(OPERATION_ID, ENGINE_ID);

  assert.deepEqual(calls.map(({ options }) => options.body.action), ["generate", "operation", "recover", "cancel"]);
  assert.equal(calls[0].options.timeoutMs, 9000);
  assert.equal(calls[1].options.timeoutMs, 2500);
  assert.equal(calls[2].options.timeoutMs, 9000);
  assert.equal(calls[3].options.timeoutMs, 2500);
});

test("OmniClient exposes exact generic-worker and MiniMax lifecycle contracts", async () => {
  const calls = [];
  const applicationClient = {
    async invoke(path, options) {
      calls.push({ path, options });
      switch (options.body.action) {
        case "worker_list": return {
          schema_version: 1,
          workers: [workerStatus()],
          maximum_workers: 32,
          private_port_range: [18400, 18463]
        };
        case "worker_status": return workerStatus();
        case "analyze": return workerStartAnalysis();
        case "worker_start": return {
          schema_version: 1,
          action: "worker_start",
          worker: workerStatus({ state: "ready" }),
          worker_start_analysis: workerStartAnalysis()
        };
        case "worker_load": return {
          worker_id: WORKER_ID,
          engine_id: ENGINE_ID,
          variant_id: "base",
          loaded: true,
          stage_count: 1,
          weighted_runtime_qualified: false
        };
        case "worker_unload": return { worker_id: WORKER_ID, unloaded: true, replayed: false };
        case "worker_stop": return {
          worker_id: WORKER_ID,
          clean: true,
          survivor_pids: [],
          process_clean: true,
          lifecycle_clean: true,
          lifecycle_error: null,
          resource_released: true,
          replayed: false
        };
        case "runtime_status": return miniMaxStatus({ schemaVersion: true });
        case "load": return {
          schema_version: 1,
          engine_id: "minimax_music3",
          action: "load",
          runtime: {},
          status: miniMaxStatus()
        };
        case "unload": return {
          schema_version: 1,
          engine_id: "minimax_music3",
          action: "unload",
          runtime: {},
          status: miniMaxStatus()
        };
        default: throw new Error(`unexpected action ${options.body.action}`);
      }
    }
  };
  const client = new OmniClient(applicationClient, { requestTimeoutMs: 2000, effectTimeoutMs: 8000 });

  await client.workers();
  await client.workerStatus(WORKER_ID);
  await client.analyzeWorkerStart({ engineId: ENGINE_ID, variantId: "base", placement: { mode: "single" } });
  await client.startWorker({
    engineId: ENGINE_ID,
    instanceId: "audio-lab-test",
    variantId: "base",
    precision: "fp16",
    placement: { mode: "single" }
  });
  await client.loadWorker(WORKER_ID, { request: { checkpoint: "base" }, confirmation: `load:${WORKER_ID}` });
  await client.unloadWorker(WORKER_ID, { confirmation: `unload:${WORKER_ID}` });
  await client.stopWorker(WORKER_ID, { confirmation: `stop:${WORKER_ID}` });
  await client.miniMaxRuntimeStatus();
  await client.loadMiniMax({ request: { variant: "music-3" } });
  await client.unloadMiniMax({ confirmation: "unload:minimax_music3" });

  assert.deepEqual(calls.map(({ options }) => options.body.action), [
    "worker_list", "worker_status", "analyze", "worker_start", "worker_load",
    "worker_unload", "worker_stop", "runtime_status", "load", "unload"
  ]);
  assert.deepEqual(calls[4].options.body, {
    action: "worker_load",
    worker_id: WORKER_ID,
    request: { checkpoint: "base" },
    confirmation: `load:${WORKER_ID}`
  });
  assert.ok(calls.slice(3, 7).every(({ options }) => options.timeoutMs === 8000));
});

test("MiniMax loaded status accepts native CUDA metadata through status and load", async () => {
  for (const device of [
    { available: true, logical_device: "cuda:0", uuid: "GPU-test", name: "Test GPU", free_mb: 22000, total_mb: 24576 },
    { available: false }, null, true, "cuda:0"
  ]) {
    const status = { ...miniMaxStatus(), running: true, model_loaded: true, status: "ready", device, placement: {} };
    const client = new OmniClient({ async invoke(path, options) {
      return options.body.action === "load"
        ? { schema_version: 1, engine_id: "minimax_music3", action: "load", runtime: {}, status }
        : { schema_version: 1, ...status };
    } });
    assert.deepEqual((await client.miniMaxRuntimeStatus()).device, device);
    assert.deepEqual((await client.loadMiniMax({ request: { variant: "music-3" } })).status.device, device);
  }
});

test("MiniMax CUDA metadata rejects malformed health instead of hiding the mismatch", async () => {
  const good = { available: true, logical_device: "cuda:0", uuid: "GPU-test", name: "Test GPU", free_mb: 22000, total_mb: 24576 };
  for (const device of [
    [], {}, { available: "true" }, { available: false, name: "unexpected" },
    { ...good, logical_device: "cuda:1" }, { ...good, free_mb: 25000 },
    { ...good, total_mb: 0 }, { ...good, free_mb: 0.5 }, { ...good, name: "" },
    { ...good, uuid: "x".repeat(129) }, { ...good, extra: true }
  ]) {
    const client = new OmniClient({ async invoke() {
      return { schema_version: 1, ...miniMaxStatus(), running: true, model_loaded: true, status: "ready", device, placement: {} };
    } });
    await assert.rejects(client.miniMaxRuntimeStatus(), (error) => error.code === "omni.client_invalid_response");
  }
});

test("OmniClient exposes exact ACE-Step LoRA and active-invocation abort contracts", async () => {
  const calls = [];
  const loras = [{
    name: "lyric2vocal",
    multiplier: 0.75,
    adapter_file: "adapter_model.safetensors",
    tier: "official",
    enables_mode: null
  }];
  const applicationClient = {
    async invoke(path, options) {
      calls.push({ path, options });
      if (options.body.action === "worker_lora_detach") return { worker_id: WORKER_ID, loras: [] };
      if (options.body.action === "worker_abort") return {
        worker_id: WORKER_ID,
        invocation_id: "invocation-one",
        abort_requested: true,
        worker_response: { accepted: true }
      };
      return { worker_id: WORKER_ID, loras };
    }
  };
  const client = new OmniClient(applicationClient, { requestTimeoutMs: 2000, effectTimeoutMs: 8000 });

  await client.workerLoras(WORKER_ID);
  await client.attachWorkerLora(WORKER_ID, {
    name: "lyric2vocal",
    multiplier: 0.75,
    adapterFile: "adapter_model.safetensors",
    confirmation: `attach-lora:${WORKER_ID}:lyric2vocal`
  });
  await client.detachWorkerLora(WORKER_ID, {
    name: "lyric2vocal",
    confirmation: `detach-lora:${WORKER_ID}:lyric2vocal`
  });
  await client.abortWorker(WORKER_ID, "invocation-one");

  assert.deepEqual(calls.map(({ options }) => options.body.action), [
    "worker_lora_list", "worker_lora_attach", "worker_lora_detach", "worker_abort"
  ]);
  assert.deepEqual(calls[1].options.body, {
    action: "worker_lora_attach",
    worker_id: WORKER_ID,
    name: "lyric2vocal",
    multiplier: 0.75,
    adapter_file: "adapter_model.safetensors",
    confirmation: `attach-lora:${WORKER_ID}:lyric2vocal`
  });
  assert.equal(calls[0].options.timeoutMs, 2000);
  assert.equal(calls[1].options.timeoutMs, 8000);
  assert.equal(calls[2].options.timeoutMs, 8000);
  assert.equal(calls[3].options.timeoutMs, 8000);

  await assert.rejects(client.attachWorkerLora(WORKER_ID, {
    name: "lyric2vocal", adapterFile: "../adapter.safetensors", confirmation: `attach-lora:${WORKER_ID}:lyric2vocal`
  }), TypeError);
  await assert.rejects(client.abortWorker(WORKER_ID, "not an invocation"), TypeError);
  assert.equal(calls.length, 4);
});

test("MiniMax generation accepts its qualified result projection without a generic schema_version", async () => {
  const result = {
    operation_id: OPERATION_ID,
    engine_id: "minimax_music3",
    job_id: "minimax-job-1",
    artifact: { artifact_id: ARTIFACT_ID },
    artifact_reference: { reference_id: "minimax-output-1" },
    generation: { seed: 7 },
    private_fields_redacted: true,
    technical_validation: { valid: true },
    perceptual_review: { status: "not_run" }
  };
  const client = new OmniClient({ async invoke() { return result; } });

  assert.equal((await client.generate({
    engineId: "minimax_music3",
    operationId: OPERATION_ID,
    idempotencyKey: "minimax-ui-idempotency-1",
    request: { prompt: "instrumental", lyrics: "bounded line" }
  })).artifact.artifact_id, ARTIFACT_ID);
});

test("OmniClient rejects invalid input and fail-closes on response field drift", async () => {
  let invoked = 0;
  const client = new OmniClient({
    async invoke() {
      invoked += 1;
      return { schema_version: 1, engines: [engineRecord()], unexpected: true };
    }
  });

  await assert.rejects(client.catalog(), OmniClientError);
  await assert.rejects(
    client.dryRun({ engineId: ENGINE_ID, workerId: WORKER_ID, mode: "audio_to_audio", request: {}, timeoutSeconds: 7201 }),
    RangeError
  );
  await assert.rejects(
    client.dryRun({ engineId: ENGINE_ID, workerId: WORKER_ID, mode: "audio_to_audio", request: { seed: Number.NaN } }),
    TypeError
  );
  await assert.rejects(client.catalog({ signal: {} }), TypeError);
  assert.equal(invoked, 1);
});


test("Generic generation accepts verified reuse facts while rejecting malformed additions", async () => {
  let reply = { ...genericResult(), input_artifact_references: [{ artifact_id: ARTIFACT_ID,
    reference_id: `omni:${OPERATION_ID}:input:1`, owner_kind: "operation", owner_id: OPERATION_ID,
    purpose: "omni-input", created_at_ns: 1, retain_until_ns: null }],
    artifact_technical_facts: { [ARTIFACT_ID]: { artifact_kind: "generated_audio",
      technical_validation: "wave_header_parsed", duration_seconds: 5, sample_rate_hz: 44100,
      channels: 2, sample_width_bytes: 2 } } };
  const client = new OmniClient({ async invoke() { return reply; } });
  const options = {engineId: ENGINE_ID, workerId: WORKER_ID, mode: "audio_to_audio",
    operationId: OPERATION_ID, idempotencyKey: "reused-ui-result", request: {prompt: "chime"}};
  assert.deepEqual(await client.generate(options), reply);
  const valid = structuredClone(reply);
  for (const change of [
    r => { r.input_artifact_references = {}; },
    r => { r.input_artifact_references[0].owner_id = "someone-else"; },
    r => { r.input_artifact_references[0].purpose = "omni-generated_audio"; },
    r => { r.artifact_technical_facts = []; },
    r => { r.artifact_technical_facts["sha256:" + "f".repeat(64)] = {}; },
    r => { r.unexpected_field = true; }
  ]) {
    reply = structuredClone(valid); change(reply);
    await assert.rejects(client.generate(options), OmniClientError);
  }
});
