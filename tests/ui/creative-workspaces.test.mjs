import assert from "node:assert/strict";
import test from "node:test";

import {
  applyTtsStyleCue,
  comfyLaunchConfigurationFromDraft,
  contractInitialValue,
  contractInputValue,
  filterOmniEngines,
  loadOmniWorkspaceData,
  loadSpeechWorkspaceData,
  normalizeOmniPlacementControls,
  normalizeOmniWorkerLoadOptions,
  omniCatalogWorkers,
  omniGenerationAvailability,
  projectComfyGraph,
  schemaInitialValue,
  schemaInputValue,
  speechCaptionReviewNotice,
  speechFailureMessage,
  speechImportedArtifactPresentation,
  speechManageAvailability,
  speechModelStatus,
  ttsStyleCues
} from "../../src/agent_rocko/ui/creative-workspaces.js";

test("Speech capacity refusal explains existing safe idle-worker cleanup", () => {
  const detail = 'Worker /load returned 500: insufficient_resources\\nTraceback';
  const message = speechFailureMessage(detail);
  assert.match(message, /Models & engine/);
  assert.match(message, /review the idle workers/);
  assert.match(message, /Busy workers must finish/);
  assert.doesNotMatch(message, /Traceback/);
  assert.equal(speechFailureMessage('Reference audio is missing'), 'Reference audio is missing');
});

test("Speech surfaces weak caption alignment without declaring the audio failed", () => {
  assert.match(speechCaptionReviewNotice({ status: "completed", srt: { alignment: {
    mode: "source_guided", similarity: 0.520231, timing_available: true
  } } }), /52% script match.*Review the audio and timing/);
  assert.equal(speechCaptionReviewNotice({ srt: { alignment: { mode: "source_guided", similarity: 0.95 } } }), null);
  assert.equal(speechCaptionReviewNotice({ srt: { alignment: { similarity: "0.2" } } }), null);
  assert.equal(speechCaptionReviewNotice({ status: "completed" }), null);
  assert.match(speechCaptionReviewNotice({ srt: { error: "private failure detail" } }), /captions could not be generated/);
});

test("Speech gives imported captions and timing files a visible Media action", () => {
  const result = { artifact: { artifact_id: "sha256:fixture", media_type: "application/x-subrip" }, artifact_kind: "captions" };
  assert.deepEqual(speechImportedArtifactPresentation(result), { heading: "Captions ready in Media", button: "Open captions" });
  assert.equal(speechImportedArtifactPresentation({ ...result, artifact_kind: "timing" }).button, "Open timing file");
  assert.equal(speechImportedArtifactPresentation({ artifact: { ...result.artifact, media_type: "audio/flac" } }).button, "Open audio");
  assert.equal(speechImportedArtifactPresentation({ transcript_artifact: { ...result.artifact, media_type: "application/json" },
    transcription: { text: "The whole recording." } }).button, "Open transcript");
  assert.equal(speechImportedArtifactPresentation({ upstream: { status: "completed" } }), null);
});

test("custom Speech status ignores ready workers with a different map", () => {
  const placement = { model: "cuda:1", codec: "cuda:0" };
  const status = { upstream: { models: { lux: { loaded: true, workers: [
    { device: "cuda:1", status: "ready", precision: "auto", placement: { model: "cuda:1", codec: "cuda:1" } }
  ], loads: [{ device: "cuda:1", status: "loading", precision: "auto", placement }] } } } };
  assert.match(speechModelStatus(status, "lux", "cuda:1", "auto", placement), /is loading/);
  assert.match(speechModelStatus(status, "lux", "cuda:1", "auto"), /is ready/);
});

test("VoxCPM2 replaces a leading design independently of cursor position", () => {
  const cue = ttsStyleCues("voxcpm2")[0][1];
  const first = applyTtsStyleCue("voxcpm2", "  (old description) Hello (spoken aside).", cue, 30, 35);
  assert.deepEqual(first, { text: cue + "Hello (spoken aside).", cursor: cue.length });
  assert.deepEqual(applyTtsStyleCue("voxcpm2", first.text, cue, 40), first);
  assert.equal(applyTtsStyleCue("voxcpm2", "Hello (aside)", cue, 6).text, cue + "Hello (aside)");
  assert.deepEqual(applyTtsStyleCue("bark", "Hello world", "[laughs] ", 6, 11),
    { text: "Hello [laughs] ", cursor: 15 });
});

test("typed Comfy launch controls produce the exact supervisor start contract", () => {
  const cpu = comfyLaunchConfigurationFromDraft({
    instanceId: "comfyui.cpu",
    port: 18388,
    cpuMemoryMb: 4096,
    vramMode: "cpu",
    precision: "auto",
    previewMethod: "auto",
    disablePinnedMemory: false,
    gpus: []
  });
  assert.deepEqual(cpu.gpu_uuids, []);
  assert.deepEqual(cpu.vram_budget_mb_by_gpu, {});
  assert.equal(cpu.vram_mode, "cpu");

  assert.deepEqual(comfyLaunchConfigurationFromDraft({
    instanceId: "comfyui.typed",
    port: 18389,
    cpuMemoryMb: 8192,
    vramMode: "lowvram",
    precision: "fp16",
    previewMethod: "taesd",
    disablePinnedMemory: true,
    gpus: [
      { uuid: "GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", vramBudgetMb: 6144 },
      { uuid: "MIG-11111111-2222-3333-4444-555555555555", vramBudgetMb: 4096 }
    ]
  }), {
    instance_id: "comfyui.typed",
    port: 18389,
    gpu_uuids: [
      "GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
      "MIG-11111111-2222-3333-4444-555555555555"
    ],
    vram_budget_mb_by_gpu: {
      "GPU-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee": 6144,
      "MIG-11111111-2222-3333-4444-555555555555": 4096
    },
    cpu_memory_mb: 8192,
    vram_mode: "lowvram",
    precision: "fp16",
    preview_method: "taesd",
    disable_pinned_memory: true
  });

  assert.throws(() => comfyLaunchConfigurationFromDraft({
    instanceId: "comfyui.cpu",
    port: 18388,
    cpuMemoryMb: 4096,
    vramMode: "normal",
    precision: "auto",
    previewMethod: "auto",
    disablePinnedMemory: false,
    gpus: []
  }), /CPU-free|GPU-free|cpu VRAM mode/i);
});

test("TTS contract controls preserve catalog defaults and typed values", () => {
  assert.equal(contractInitialValue({ type: "number", default: 1.25 }), 1.25);
  assert.equal(contractInitialValue({ type: "boolean" }), false);
  assert.deepEqual(contractInputValue({ type: "array" }, "a\n\n b \n"), ["a", "b"]);
  assert.equal(contractInputValue({ type: "integer" }, "7"), 7);
  assert.equal(contractInputValue({ type: "number" }, "0.75"), 0.75);
  assert.throws(() => contractInputValue({ type: "integer" }, "1.5"), TypeError);
});

test("TTS style helpers preserve engine-specific incompatible cue dialects", () => {
  assert.deepEqual(ttsStyleCues("bark")[0], ["Laugh", "[laughs] "]);
  assert.deepEqual(ttsStyleCues("orpheus")[0], ["Laugh", "<laugh> "]);
  assert.deepEqual(ttsStyleCues("voxcpm2")[0], ["Warm calm woman", "(young woman, warm and calm) "]);
  assert.deepEqual(ttsStyleCues("speecht5"), []);
});

test("Comfy graph projection preserves exact nodes and visible connections", () => {
  const result = projectComfyGraph({
    "1": { class_type: "LoadImage", inputs: { image: "input.png" } },
    "2": { class_type: "SaveImage", inputs: { images: ["1", 0] }, _meta: { title: "Final output" } }
  });
  assert.deepEqual(result.nodes.map((node) => [node.nodeId, node.classType, node.title]), [
    ["1", "LoadImage", null], ["2", "SaveImage", "Final output"]
  ]);
  assert.deepEqual(result.edges, [{ from: "1", output: 0, to: "2", input: "images" }]);
  assert.equal(result.omittedNodes, 0);
});

test("Omni controls preserve JSON Schema types without inventing fields", () => {
  assert.deepEqual(schemaInitialValue({ type: "object" }), {});
  assert.deepEqual(schemaInitialValue({ type: "array", default: ["x"] }), ["x"]);
  assert.deepEqual(schemaInputValue({ type: "object" }, '{"seed":7}'), { seed: 7 });
  assert.deepEqual(schemaInputValue({ type: "array" }, '["a","b"]'), ["a", "b"]);
  assert.equal(schemaInputValue({ type: "integer" }, "5"), 5);
  assert.throws(() => schemaInputValue({ type: "array" }, "{}"), TypeError);
});

test("Omni ordinary worker controls compile exact bounded load and placement objects", () => {
  assert.deepEqual(normalizeOmniWorkerLoadOptions("ace_step", {
    vaeVariant: "vae-base", bf16: true, cpuOffload: false, int8: false,
    torchCompile: true, loadLm: true, lmVariant: "lm-base", lmDevice: "cuda-0", lmBackend: "pt"
  }), {
    vae_variant: "vae-base", bf16: true, cpu_offload: false, int8: false,
    torch_compile: true, load_lm: true, lm_variant: "lm-base", lm_device: "cuda-0", lm_backend: "pt"
  });
  assert.deepEqual(normalizeOmniWorkerLoadOptions("audio_lab", {
    vaeVariant: "vae-base", loadClap: true, clapVariant: "clap-base"
  }), { vae_variant: "vae-base", load_clap: true, clap_variant: "clap-base" });
  assert.deepEqual(normalizeOmniWorkerLoadOptions("ace_step", {}), {
    bf16: false, cpu_offload: false, int8: false, torch_compile: false, load_lm: false
  });
  assert.deepEqual(normalizeOmniWorkerLoadOptions("qwen3_omni", {}), {});
  assert.deepEqual(normalizeOmniWorkerLoadOptions("yue2", { arAdapter: "instrumental", narAdapter: "real-audio-v9", arScale: .8 }), {
    ar_adapter: "instrumental", nar_adapter: "real-audio-v9", ar_scale: .8, nar_scale: 1, cache_stages: true
  });
  assert.throws(() => normalizeOmniWorkerLoadOptions("yue2", { arAdapter: "unknown" }), TypeError);
  assert.deepEqual(normalizeOmniPlacementControls({
    enabled: true,
    expert: false,
    mode: "auto",
    primaryDevice: "GPU-primary",
    eligibleDevices: "GPU-primary, GPU-secondary",
    reserveMb: 1024,
    allowCpu: true,
    cpuMemoryMb: 8192,
    requireAll: false
  }), {
    mode: "auto",
    reserve_mb: 1024,
    allow_cpu: true,
    cpu_memory_mb: 8192,
    require_all: false,
    primary_device: "GPU-primary",
    eligible_devices: ["GPU-primary", "GPU-secondary"]
  });
  assert.equal(normalizeOmniPlacementControls({ enabled: false }), null);
  assert.throws(() => normalizeOmniPlacementControls({ enabled: true, expert: false, mode: "manual" }), TypeError);
  assert.throws(() => normalizeOmniWorkerLoadOptions("ace_step", { loadLm: true, lmVariant: "", lmBackend: "pt" }), TypeError);
});

test("creator modality filters keep the exact catalog records", () => {
  const records = [
    { definition: { engine_id: "image", modalities: ["image", "text"] } },
    { definition: { engine_id: "audio", modalities: ["audio", "text"] } },
    { definition: { engine_id: "video", modalities: ["video"] } },
    { definition: { engine_id: "text", modalities: ["text"], operation_modes: ["chat"] } },
    { definition: { engine_id: "text-generation", modalities: ["text"], operation_modes: ["generate"] } }
  ];
  assert.deepEqual(filterOmniEngines(records, "visual").map((item) => item.definition.engine_id), ["image", "video"]);
  assert.deepEqual(filterOmniEngines(records, "audio").map((item) => item.definition.engine_id), ["audio"]);
  assert.deepEqual(filterOmniEngines(records, "text").map((item) => item.definition.engine_id), ["text"]);
});

test("Omni worker selection preserves exact catalog identities and lifecycle support", () => {
  const record = {
    definition: { runtime_capability_id: "omni.generate" },
    workers: [
      {
        definition: {
          worker_id: "worker.z",
          capability_id: "omni.generate",
          supports_load: true,
          supports_unload: true,
          supports_hard_release: true
        },
        state: "loaded"
      },
      {
        definition: {
          worker_id: "worker.a",
          capability_id: "omni.generate",
          supports_load: false,
          supports_unload: true,
          supports_hard_release: false
        },
        state: "ready"
      },
      {
        definition: {
          worker_id: "unrelated",
          capability_id: "another.capability",
          supports_load: true,
          supports_unload: true,
          supports_hard_release: true
        },
        state: "loaded"
      }
    ]
  };

  assert.deepEqual(omniCatalogWorkers(record), [
    { workerId: "worker.a", state: "ready", supportsLoad: false, supportsUnload: true, supportsStop: false },
    { workerId: "worker.z", state: "loaded", supportsLoad: true, supportsUnload: true, supportsStop: true }
  ]);
});

function omniCapabilityCatalog(status = {}) {
  return {
    capabilities: [{
      capability_id: "omni.generate",
      authorized: true,
      status: {
        availability: "degraded",
        lifecycle_state: "not_installed",
        accepts_requests: false,
        reason: "Omni generation runtimes are disabled",
        ...status
      }
    }]
  };
}

test("Omni discovery recognizes only the exact disabled-runtime state", () => {
  const availability = omniGenerationAvailability(omniCapabilityCatalog());
  assert.equal(availability.available, false);
  assert.equal(availability.state, "disabled");
  assert.match(availability.reason, /generation runtimes are disabled/);
  assert.throws(
    () => omniGenerationAvailability(omniCapabilityCatalog({ reason: "unexpected disabled state" })),
    /unexpected disabled state/
  );
  assert.throws(
    () => omniGenerationAvailability({ capabilities: [{ capability_id: "omni.generate" }] }),
    /unavailable or invalid/
  );
  assert.equal(omniGenerationAvailability(omniCapabilityCatalog({
    lifecycle_state: "not_installed",
    accepts_requests: false,
    reason: "No Omni generation worker is loaded"
  })).available, true);
});

test("Omni disabled-runtime gating makes zero catalog or generation-service calls", async () => {
  const calls = [];
  const omniClient = new Proxy({}, {
    get: (_target, name) => (...args) => {
      calls.push({ name, args });
      throw new Error("Omni transport must remain untouched");
    }
  });
  const result = await loadOmniWorkspaceData({
    discover: async () => omniCapabilityCatalog()
  }, omniClient);
  assert.equal(result.availability.available, false);
  assert.equal(result.catalog, null);
  assert.deepEqual(calls, []);
});

test("Omni available discovery performs the one bounded catalog read", async () => {
  const signal = new AbortController().signal;
  const calls = [];
  const catalog = { engines: [] };
  const statuses = [{
    availability: "degraded",
    lifecycle_state: "installed",
    accepts_requests: false,
    reason: "MiniMax Music 3 content is installed but not loaded"
  }, {
    availability: "degraded",
    lifecycle_state: "not_installed",
    accepts_requests: false,
    reason: "No Omni generation worker is loaded"
  }];
  const apiClient = {
    discover: async (options) => {
      calls.push({ name: "discover", options });
      return omniCapabilityCatalog(statuses.shift());
    }
  };
  const omniClient = {
    catalog: async (options) => {
      calls.push({ name: "catalog", options });
      return catalog;
    }
  };
  const installed = await loadOmniWorkspaceData(apiClient, omniClient, signal);
  const generic = await loadOmniWorkspaceData(apiClient, omniClient, signal);
  assert.equal(installed.availability.available, true);
  assert.equal(installed.catalog, catalog);
  assert.equal(generic.availability.available, true);
  assert.equal(generic.catalog, catalog);
  assert.deepEqual(calls.map((item) => item.name), [
    "discover", "catalog", "discover", "catalog"
  ]);
  assert.ok(calls.every((item) => item.options.signal === signal));
  assert.equal(calls[0].options.includeUnavailable, true);
  assert.equal(calls[2].options.includeUnavailable, true);
});

function speechCapabilityCatalog(status = {}) {
  return {
    capabilities: [{
      capability_id: "tts.manage",
      authorized: true,
      status: {
        availability: "degraded",
        lifecycle_state: "stopped",
        accepts_requests: true,
        reason: "The versioned synthesis contract catalog is locally ready; runtime-backed management actions validate the private TTS gateway separately when invoked",
        ...status
      }
    }]
  };
}

test("Speech discovery recognizes only the exact disabled-runtime state", () => {
  const availability = speechManageAvailability(speechCapabilityCatalog());
  assert.equal(availability.available, false);
  assert.equal(availability.state, "disabled");
  assert.match(availability.reason, /private TTS runtime is disabled/);
  assert.throws(
    () => speechManageAvailability(speechCapabilityCatalog({ reason: "unexpected stopped state" })),
    /unexpected stopped state/
  );
});

test("Speech disabled-runtime allows browsing local contracts without runtime calls", async () => {
  const calls = [];
  const ac = new AbortController();
  const catalogEnvelope = { sentinel: true };
  const ttsClient = new Proxy({}, {
    get: (_target, name) => (...args) => {
      calls.push({ name, args });
      if (name === "readCatalog") {
        // Expect exactly one argument: { signal }
        if (!args[0] || args[0].signal !== ac.signal) throw new Error("readCatalog must be called with correct signal");
        return catalogEnvelope;
      }
      throw new Error("TTS transport must remain untouched");
    }
  });
  const result = await loadSpeechWorkspaceData(
    { discover: async () => speechCapabilityCatalog() },
    ttsClient,
    ac.signal
  );
  assert.equal(result.availability.available, false);
  assert.strictEqual(result.catalogEnvelope, catalogEnvelope);
  assert.equal(result.voices, null);
  assert.equal(result.jobs, null);
  assert.equal(result.projects, null);
  assert.deepEqual(calls, [
    { name: "readCatalog", args: [{ signal: ac.signal }] }
  ]);
});

test("Speech available discovery performs the four bounded workspace reads", async () => {
  const calls = [];
  const ttsClient = Object.fromEntries([
    ["readCatalog", "catalogEnvelope"],
    ["readVoices", "voices"],
    ["readJobs", "jobs"],
    ["readProjects", "projects"]
  ].map(([name, result]) => [name, async (options) => {
    calls.push({ name, options });
    return result;
  }]));
  const signal = new AbortController().signal;
  const result = await loadSpeechWorkspaceData({
    discover: async () => speechCapabilityCatalog({ lifecycle_state: "unknown" })
  }, ttsClient, signal);
  assert.equal(result.availability.available, true);
  assert.deepEqual(calls.map((item) => item.name), [
    "readCatalog", "readVoices", "readJobs", "readProjects"
  ]);
  assert.equal(calls[2].options.limit, 50);
  assert.equal(calls[2].options.offset, 0);
  assert.ok(calls.every((item) => item.options.signal === signal));
});
