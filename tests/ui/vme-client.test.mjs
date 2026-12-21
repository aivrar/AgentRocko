import assert from "node:assert/strict";
import test from "node:test";

import {
  validateVMEProject,
  VMEClient,
  VMEClientError
} from "../../src/agent_rocko/ui/vme-client.js";

const SHA_A = "a".repeat(64);
const SHA_B = "b".repeat(64);
const ARTIFACT_A = `sha256:${SHA_A}`;
const ARTIFACT_B = `sha256:${SHA_B}`;
const CURRENT_TOKEN = "current:sha256:" + "c".repeat(24);
const NAMED_TOKEN = "named:sha256:" + "d".repeat(24);
const GENERATION = "vme-gen-0123456789abcdef0123456789abcdef";

function project({ revision = 0, name = null, clips = [], media = [] } = {}) {
  return {
    schema: "vme.project",
    version: 1,
    revision,
    ...(name === null ? {} : { name }),
    updated_at: "2026-08-31T12:00:00+00:00",
    output: { width: 1920, height: 1080, fps: 30, filename: "video.mp4" },
    media_bin: media,
    timeline: {
      render_contract: "vme.render-contract/2",
      tracks: [
        { track: 0, type: "video", name: "Video" },
        { track: 1, type: "audio", name: "Audio" },
        { track: 2, type: "text", name: "Text" }
      ],
      clips,
      transitions: [],
      transition_pairs: []
    }
  };
}

function recovery() {
  return { recovered: false, source: "primary" };
}

function commandReceipt({
  commandId = "command-1",
  selector = { kind: "current" },
  revision = selector.kind === "current" ? 0 : 2,
  changeToken = selector.kind === "current" ? CURRENT_TOKEN : NAMED_TOKEN,
  extras = {}
} = {}) {
  return {
    command_id: commandId,
    project: selector,
    revision,
    generation: GENERATION,
    event_sequence: 1,
    affected_entity_ids: ["clip-1"],
    inverse: { type: "remove_clip", clip_id: "clip-1" },
    replayed: false,
    change_token: changeToken,
    ...extras
  };
}

function publicArtifact({
  artifactId = ARTIFACT_A,
  mediaType = "audio/wav",
  producer = "agent-rocko.vme.audiogen",
  operationId = "audio-operation-1",
  parents = []
} = {}) {
  const sha256 = artifactId.slice("sha256:".length);
  return {
    schema_version: 1,
    artifact_id: artifactId,
    sha256,
    size_bytes: 4096,
    media_type: mediaType,
    created_at_ns: 10,
    producer,
    operation_id: operationId,
    job_id: `vme-audio:${operationId}`,
    parent_artifact_ids: parents,
    provenance: {},
    metadata: {}
  };
}

function audioPlan() {
  return {
    style_id: "riser",
    duration_s: 5,
    key: "C",
    key_pc: 0,
    mode: "major",
    tempo: 120,
    seed: 17,
    finish: { preset: "balanced" },
    kind: "sfx",
    backend: "numpy",
    sample_rate: 44100,
    estimated_working_bytes: 1024
  };
}

function audioGeneration(
  operationId = "audio-operation-1",
  artifactOperationId = operationId
) {
  const artifact = publicArtifact({ operationId: artifactOperationId });
  return {
    operation_id: operationId,
    artifact,
    artifact_reference: {
      reference_id: `vme-audio:${operationId}:output`,
      artifact_id: artifact.artifact_id,
      owner_kind: "operation",
      owner_id: operationId,
      purpose: "vme-audio-output",
      created_at_ns: 10,
      retain_until_ns: null
    },
    plan: audioPlan(),
    technical_validation: {
      valid: true,
      media_signature: "riff_wave_passed",
      sha256: artifact.sha256,
      size_bytes: artifact.size_bytes
    },
    perceptual_review: { status: "not_run" }
  };
}

function beatPlan() {
  return {
    source_artifact_id: ARTIFACT_A,
    source_media_type: "audio/wav",
    source_size_bytes: 4096,
    settings: {
      algorithm: "onset_energy_v1",
      frequency_focus: "mid",
      sensitivity: 0.65,
      min_interval: 0.18,
      max_beats: 20000
    },
    max_duration_seconds: 1800,
    duration_policy: "reject_source_over_limit",
    decode_probe_seconds: 1800.25,
    sample_rate: 11025,
    channels: 1,
    sample_format: "f32le",
    max_samples: 19845000,
    max_pcm_bytes: 79380000,
    max_decode_pcm_bytes: 79391024,
    estimated_working_bytes: 112945456,
    engine_version: "onset_energy_streaming_v2-ar2",
    analysis_backend: "rolling_mapmul_rms_v1",
    executes_ffmpeg: true,
    resource_governance: "required_at_execution",
    whole_operation_wall_timeout_seconds: 360,
    analysis_window_truncation: false,
    accepts_paths: false,
    accepts_commands: false,
    uses_gpu: false
  };
}

function beatOperation(operationId = "beat-operation-1") {
  return {
    schema_version: 1,
    operation_id: operationId,
    capability_id: "vme.beats",
    action: "analyze",
    source_artifact_id: ARTIFACT_A,
    plan: beatPlan(),
    resource_evidence: null,
    process_evidence: null,
    state: "reserved",
    attempt: 1,
    recovery_attempt: 0,
    artifact_ids: [],
    result: null,
    failure_code: null,
    revision: 1,
    created_at_ns: 10,
    updated_at_ns: 10
  };
}

function renderOperation(operationId = "render-operation-1") {
  return {
    schema_version: 1,
    operation_id: operationId,
    capability_id: "vme.render",
    action: "render",
    selector: { kind: "current" },
    project_sha256: SHA_A,
    project_revision: 0,
    project_change_token: CURRENT_TOKEN,
    input_artifact_ids: [],
    dependency_artifact_ids: [],
    plan_descriptor: null,
    state: "reserved",
    execution_phase: "queued",
    attempt: 1,
    recovery_attempt: 0,
    artifact_ids: [],
    result: null,
    failure_code: null,
    revision: 1,
    created_at_ns: 10,
    updated_at_ns: 10
  };
}

function mockClient(handler) {
  const calls = [];
  return {
    calls,
    client: new VMEClient({
      async invoke(path, options) {
        calls.push({ path, options });
        return handler(path, options, calls.length);
      }
    })
  };
}

test("donor review validates portable project output and import binds reviewed source", async()=>{
  const review={schema_version:1,source_sha256:SHA_A,project:project(),sources:[],missing_count:0,warnings:[],reads_source_paths:false};
  const {client,calls}=mockClient(()=>review);
  assert.equal((await client.inspectDonorProject("{}")).source_sha256,SHA_A);
  assert.equal((await client.inspectDonorProject("{\r\n\t\"schema\": \"vme.project\"\n}\n")).source_sha256,SHA_A);
  await assert.rejects(client.inspectDonorProject("{\u0000}"),/control-free text/);
  assert.equal(calls[0].options.body.action,"import_preview");
  review.reads_source_paths=true;
  await assert.rejects(client.inspectDonorProject("{}"),/review is invalid/);
  const target={kind:"named",name:"Film"};
  const mutation=mockClient(()=>commandReceipt({selector:target,commandId:"import-donor",revision:1}));
  await mutation.client.projectAction({action:"import_donor",project:target,source_text:"{\n  \"schema\": \"vme.project\"\n}\n",expected_source_sha256:SHA_A,command_id:"import-donor",idempotency_key:"import-donor"});
  assert.equal(mutation.calls[0].options.body.expected_source_sha256,SHA_A);
});

test("encoder check is an explicit cancellable operation and rejects malformed GPU identities", async () => {
  const cpu = {encoder:"libx264", device_uuid:null, name:"CPU", available:true};
  const response = {schema_version:1,ffmpeg_sha256:SHA_A,cpu,devices:[{encoder:"h264_nvenc",device_uuid:"GPU-12345678-abcd",name:"NVIDIA",available:true}],unavailable_families:[]};
  const {client,calls} = mockClient(() => response);
  const signal = new AbortController().signal;
  assert.equal((await client.probeEncoders({signal})).devices.length,1);
  assert.equal(calls[0].options.body.action,"probe_encoders");
  assert.equal(calls[0].options.signal,signal);
  response.devices[0].device_uuid="0 -args";
  await assert.rejects(client.probeEncoders(), /encoder-check response/i);
});

test("saved SRT import uses a CAS identity and rejects mixed subtitle sources", async () => {
  const receipt = commandReceipt({ commandId: "saved-srt-1", extras: {
    subtitle_import: {
      input_format: "srt_artifact_id", cue_count: 1, clip_count: 1,
      track: 2, start_offset_seconds: 0, replace_existing: false,
      filesystem_paths_accepted: false, urls_accepted: false,
      stored_as: "typed_text_clips"
    }
  } });
  const { client, calls } = mockClient(() => receipt);
  const request = {
    action: "import_subtitles", project: { kind: "current" },
    expected_change_token: CURRENT_TOKEN, command_id: "saved-srt-1",
    idempotency_key: "saved-srt-key-1", srt_artifact_id: ARTIFACT_A
  };
  assert.equal((await client.timelineAction(request)).subtitle_import.input_format, "srt_artifact_id");
  assert.equal(calls.length, 1);
  await assert.rejects(client.timelineAction({ ...request, srt_text: "caption" }), /exactly one source/);
  assert.equal(calls.length, 1);
});

test("audio clip sidecars accept only typed artifact identities", () => {
  const media = [{ media_id: "voice", artifact_id: ARTIFACT_A, sha256: SHA_A,
    size_bytes: 64, media_type: "audio/wav" }];
  const clips = [{ id: "voice-clip", type: "audio", track: 1, media_id: "voice",
    timeline_start: 0, duration: 1, sidecars: { srt: ARTIFACT_B } }];
  const value = project({ media, clips });
  assert.equal(validateVMEProject(value), value);
  clips[0].sidecars.srt = "/private/captions.srt";
  assert.throws(() => validateVMEProject(value), /sidecars.srt/);
});

test("combined track event schema distinguishes exact clip coverage, empty tracks and invalid attachments", () => {
  const value = project({ media: [{ media_id: "music", artifact_id: ARTIFACT_A, sha256: SHA_A, size_bytes: 64, media_type: "audio/wav" }],
    clips: [1, 2].map(index => ({ id: `clip-${index}`, type: "audio", track: 1, media_id: "music", timeline_start: index, duration: 1 })) });
  value.timeline.beat_sources = [{ id: "events", mode: "audio_track", audio_track: 1,
    attachments: value.timeline.clips.map(clip => ({ audio_clip_id: clip.id, beat_map_artifact_id: ARTIFACT_A, processing_receipt_artifact_id: ARTIFACT_B })) }];
  assert.equal(validateVMEProject(value), value);
  for (const mutate of [
    p => p.timeline.beat_sources[0].attachments.pop(),
    p => p.timeline.beat_sources[0].attachments.push(p.timeline.beat_sources[0].attachments[0]),
    p => { p.timeline.beat_sources[0].attachments[0].audio_clip_id = "unknown"; },
    p => { delete p.timeline.beat_sources[0].attachments[0].processing_receipt_artifact_id; },
    p => { p.timeline.beat_sources[0].audio_track = 0; },
    p => { p.timeline.clips[0].placeholder = { state: "pending" }; },
  ]) { const invalid = structuredClone(value); mutate(invalid); assert.throws(() => validateVMEProject(invalid), { name: "VMEProjectionError" }); }
  const empty = project(); empty.timeline.beat_sources = [{ id: "empty", mode: "audio_track", audio_track: 1, attachments: [] }];
  assert.equal(validateVMEProject(empty), empty);
  empty.timeline.beat_sources.push({ id: "donor", mode: "generated", attachments: { unbound: true } });
  assert.equal(validateVMEProject(empty), empty);
  empty.timeline.beat_sources[0].audio_track = 77;
  assert.throws(() => validateVMEProject(empty), { name: "VMEProjectionError" });
});

test("project reads use the shared POST route, preserve selectors, and propagate AbortSignal", async () => {
  const controller = new AbortController();
  const { client, calls } = mockClient((_path, options) => {
    if (options.body.action === "list") {
      return {
        projects: [{
          name: "current",
          kind: "current",
          size: 512,
          modified: "2026-08-31T12:00:00+00:00",
          // CPython's time_ns values are valid JSON integers but exceed
          // Number.MAX_SAFE_INTEGER once decoded in a browser.
          modified_ns: 1_800_000_000_000_000_000,
          change_token: CURRENT_TOKEN,
          revision: 0,
          recovery: recovery()
        }],
        truncated: false
      };
    }
    return {
      selector: { kind: "named", name: "My Film" },
      name: "My Film",
      revision: 2,
      change_token: NAMED_TOKEN,
      project: project({ revision: 2, name: "My Film" }),
      recovery: recovery()
    };
  });

  const listed = await client.listProjects({ signal: controller.signal });
  const loaded = await client.loadProject(
    { kind: "named", name: "My Film" },
    { signal: controller.signal }
  );

  assert.equal(listed.projects[0].kind, "current");
  assert.equal(loaded.project.name, "My Film");
  assert.deepEqual(calls.map((call) => call.path), ["/vme/projects", "/vme/projects"]);
  assert.deepEqual(calls.map((call) => call.options.method), ["POST", "POST"]);
  assert.deepEqual(calls.map((call) => call.options.readOnly), [true, true]);
  assert.equal(calls[0].options.signal, controller.signal);
  assert.deepEqual(calls[1].options.body, {
    action: "load",
    project: { kind: "named", name: "My Film" }
  });
});

test("bounded VME capability and timeline projections opt into semantic-read admission", async () => {
  const { client, calls } = mockClient(() => ({}));
  const reads = [
    () => client.projectCapabilities(),
    () => client.timelineCapabilities(),
    () => client.renderContract(),
    () => client.timelineEvents(),
    () => client.renderCapabilities(),
    () => client.audioCapabilities(),
    () => client.beatCapabilities()
  ];
  for (const read of reads) {
    await assert.rejects(read, (error) => error instanceof VMEClientError);
  }
  assert.equal(calls.length, reads.length);
  assert.ok(calls.every((call) => call.options.method === "POST"));
  assert.ok(calls.every((call) => call.options.readOnly === true));
  assert.deepEqual(calls.map((call) => call.options.body.action), [
    "capabilities",
    "capabilities",
    "render_contract",
    "events",
    "capabilities",
    "capabilities",
    "capabilities"
  ]);
});

test("project and timeline projections reject private source fields and cross-project truth", async () => {
  const unsafe = project();
  unsafe.timeline.preview = { relative_path: "private/render.mp4" };
  assert.throws(
    () => validateVMEProject(unsafe),
    (error) => error.name === "VMEProjectionError"
  );

  const { client } = mockClient(() => ({
    selector: { kind: "current" },
    project: project(),
    change_token: "named:sha256:" + "e".repeat(24),
    recovery: recovery(),
    revision: 0
  }));
  await assert.rejects(
    client.loadProject({ kind: "current" }),
    (error) => error instanceof VMEClientError && error.code === "vme.client_invalid_response"
  );
});

test("timeline preview and apply carry the exact current/named concurrency proof", async () => {
  const controller = new AbortController();
  const { client, calls } = mockClient((_path, options) => {
    if (options.body.action === "preview") {
      return {
        dry_run: true,
        project: { kind: "current" },
        base_revision: 0,
        base_change_token: CURRENT_TOKEN,
        project_sha256: SHA_A,
        affected_entity_ids: ["clip-1"],
        inverse: { type: "remove_clip", clip_id: "clip-1" },
        artifact_references_added: 0,
        artifact_references_removed: 0
      };
    }
    return commandReceipt({
      commandId: "move-1",
      selector: { kind: "named", name: "My Film" },
      revision: 2,
      changeToken: NAMED_TOKEN
    });
  });

  await client.previewTimeline({
    project: { kind: "current" },
    expectedChangeToken: CURRENT_TOKEN,
    command: { type: "move_clip", clip_id: "clip-1", track: 0, timeline_start: 2 },
    signal: controller.signal
  });
  await client.applyTimeline({
    project: { kind: "named", name: "My Film" },
    expectedRevision: 1,
    commandId: "move-1",
    idempotencyKey: "move-idempotency-1",
    command: { type: "move_clip", clip_id: "clip-1", track: 0, timeline_start: 2 },
    signal: controller.signal
  });

  assert.equal(calls[0].path, "/vme/timeline");
  assert.equal(calls[0].options.body.expected_change_token, CURRENT_TOKEN);
  assert.equal(Object.hasOwn(calls[0].options.body, "expected_revision"), false);
  assert.equal(calls[1].options.body.expected_revision, 1);
  assert.equal(Object.hasOwn(calls[1].options.body, "expected_change_token"), false);
  assert.equal(calls[1].options.signal, controller.signal);
  assert.equal(Object.hasOwn(calls[0].options, "readOnly"), false);
  assert.equal(Object.hasOwn(calls[1].options, "readOnly"), false);

  await assert.rejects(
    client.previewTimeline({
      project: { kind: "current" },
      command: { type: "remove_clip", clip_id: "clip-1" }
    }),
    /expected_change_token/
  );
});

test("render actions and event reads stay on vme.render and validate operation identity", async () => {
  const controller = new AbortController();
  const { client, calls } = mockClient((_path, options) => {
    if (options.body.action === "analyze") {
      return {
        schema_version: 1,
        project: {
          selector: { kind: "current" },
          revision: 0,
          change_token: CURRENT_TOKEN,
          project_sha256: SHA_A
        },
        inputs: [{
          media_id: "media-1",
          artifact_id: ARTIFACT_A,
          media_type: "video/mp4",
          size_bytes: 512
        }],
        input_artifact_ids: [ARTIFACT_A],
        dependency_artifact_ids: [ARTIFACT_A],
        analyzed_beat_attachments: { count: 0 },
        estimated_working_bytes: 1024,
        temporary_space: {
          estimated_bytes: 1024,
          available_bytes: 4096,
          reserved_headroom_bytes: 512
        },
        availability: { available: true, blockers: [] },
        execution_ready: true,
        starts_process: false,
        loads_weights: false,
        accepts_paths: false,
        accepts_ffmpeg_arguments: false
      };
    }
    if (options.body.action === "events") {
      if (options.body.generation === "operation-generation-1") {
        return {
          event_page: {
            generation: "operation-generation-2",
            operation_id: "render-operation-1",
            after_cursor: 0,
            next_cursor: 0,
            has_more: true,
            events: [],
            replacement_snapshot: {
              schema_version: 1,
              generation: "operation-generation-2",
              operation_id: "render-operation-1",
              owner_id: "owner-1",
              source_authority: "vme.render_operation",
              source_revision: 1,
              mode: "job",
              state: "queued",
              phase: "submit",
              lifecycle: [
                "validate", "dry_run", "submit", "admit", "start", "progress", "persist", "verify",
                "review", "complete", "cancel", "fail", "recover", "drain", "unload", "cleanup"
              ].map((phase) => ({
                phase,
                state: "pending",
                observed_at_ns: null,
                reason_code: null
              })),
              jobs: [],
              idempotency_key: null,
              donor_provenance: {},
              final_receipt: null,
              failure: null,
              created_at_ns: 1_800_000_000_000_000_000,
              updated_at_ns: 1_800_000_000_000_000_000,
              event_cursor: 0
            }
          }
        };
      }
      return {
        event_page: {
          generation: "operation-generation-1",
          operation_id: "render-operation-1",
          after_cursor: 0,
          next_cursor: 0,
          has_more: false,
          events: [],
          replacement_snapshot: null
        }
      };
    }
    return { operation: renderOperation() };
  });

  const analysis = await client.analyzeRender({
    project: { kind: "current" },
    expectedChangeToken: CURRENT_TOKEN,
    signal: controller.signal
  });
  const submitted = await client.renderAction({
    action: "submit",
    project: { kind: "current" },
    expected_change_token: CURRENT_TOKEN,
    operation_id: "render-operation-1",
    idempotency_key: "render-operation-key-1"
  }, { signal: controller.signal });
  await client.renderEvents("render-operation-1", { signal: controller.signal });
  const replacement = await client.renderEvents("render-operation-1", {
    afterCursor: 8,
    generation: "operation-generation-1",
    signal: controller.signal
  });

  assert.equal(analysis.project.project_sha256, SHA_A);
  assert.equal(submitted.operation.execution_phase, "queued");
  assert.equal(replacement.event_page.replacement_snapshot.generation, "operation-generation-2");
  assert.deepEqual(calls.map((call) => call.path), [
    "/vme/render", "/vme/render", "/vme/render", "/vme/render"
  ]);
  assert.equal(calls[0].options.signal, controller.signal);

  const crossed = new VMEClient({
    invoke: async () => ({ operation: renderOperation("another-operation") })
  });
  await assert.rejects(
    crossed.renderAction({ action: "operation", operation_id: "render-operation-1" }),
    (error) => error instanceof VMEClientError
  );
});

test("completed renders reuse immutable content but retain exact current operation and project linkage", async () => {
  const operation = renderOperation("render-operation-2");
  Object.assign(operation, { state: "completed", execution_phase: "completed", artifact_ids: [ARTIFACT_A, ARTIFACT_B],
    result: { operation_id: operation.operation_id,
      project: { selector: operation.selector, revision: operation.project_revision,
        change_token: operation.project_change_token, sha256: operation.project_sha256 },
      output_artifact: publicArtifact({ mediaType: "video/mp4", producer: "agent-rocko.vme.render", operationId: "render-operation-1" }),
      processing_receipt_artifact_id: ARTIFACT_B } });
  const { client } = mockClient(() => ({ operation }));
  const read = () => client.renderAction({ action: "operation", operation_id: operation.operation_id });
  assert.equal((await read()).operation.result.output_artifact.operation_id, "render-operation-1");
  for (const change of [
    value => { value.result.operation_id = "wrong"; },
    value => { value.result.project.selector = { kind: "named", name: "Another" }; },
    value => { value.result.project.change_token = "current:sha256:" + "e".repeat(24); },
    value => { value.result.project.revision += 1; },
    value => { value.result.project.sha256 = SHA_B; },
    value => { value.artifact_ids = [ARTIFACT_B]; },
    value => { value.artifact_ids = [ARTIFACT_A]; },
    value => { value.result.output_artifact.media_type = "audio/wav"; }
  ]) {
    const invalid = structuredClone(operation); change(invalid);
    const rejected = mockClient(() => ({ operation: invalid })).client;
    await assert.rejects(rejected.renderAction({ action: "operation", operation_id: operation.operation_id }), VMEClientError);
  }
});

test("audio and beat previews are no-effect calls while actions validate durable outputs", async () => {
  const controller = new AbortController();
  const { client, calls } = mockClient((path, options) => {
    if (path === "/vme/audio" && options.body.action === "dry_run") {
      return {
        status: "planned",
        plan: audioPlan(),
        runtime: { available: true },
        renders_audio: false,
        downloads_dependencies: false
      };
    }
    if (path === "/vme/audio") return audioGeneration();
    if (options.body.action === "dry_run") return { plan: beatPlan(), executes: false };
    return { operation: beatOperation() };
  });

  await client.previewAudio({ style_id: "riser", duration_s: 5, seed: 17 }, { signal: controller.signal });
  const audio = await client.audioAction({
    action: "generate",
    request: { style_id: "riser", duration_s: 5, seed: 17 },
    operation_id: "audio-operation-1",
    idempotency_key: "audio-operation-key-1"
  }, { signal: controller.signal });
  const recoveredAudio = await client.audioAction({
    action: "recover",
    operation_id: "audio-operation-1"
  }, { signal: controller.signal });
  await client.previewBeats({
    sourceArtifactId: ARTIFACT_A,
    settings: { frequency_focus: "mid" },
    signal: controller.signal
  });
  const beat = await client.beatAction({
    action: "analyze",
    source_artifact_id: ARTIFACT_A,
    operation_id: "beat-operation-1",
    idempotency_key: "beat-operation-key-1",
    settings: { frequency_focus: "mid" },
    max_duration_seconds: 1800
  }, { signal: controller.signal });

  assert.equal(audio.artifact.artifact_id, ARTIFACT_A);
  assert.equal(recoveredAudio.operation_id, "audio-operation-1");
  assert.equal(beat.operation.source_artifact_id, ARTIFACT_A);
  assert.deepEqual(calls.map((call) => call.path), [
    "/vme/audio", "/vme/audio", "/vme/audio", "/vme/beats", "/vme/beats"
  ]);
  assert.ok(calls.every((call) => call.options.signal === controller.signal));

  await assert.rejects(
    client.previewBeats({
      sourceArtifactId: ARTIFACT_A,
      settings: {},
      maxDurationSeconds: 1801
    }),
    /max_duration_seconds/
  );
});

test("random preview validates selection provenance against the request", async () => {
  const selection = { algorithm: "donor_weighted_top3_v1", master_seed: 17, family: "electronic", mood: .2, energy: .7,
    brightness: .3, match_score: 4, wanted_tags: ["dark"], matched_tags: ["dark"], recipe_tags: ["dark", "electronic"] };
  const plan = { ...audioPlan(), style_id: "synthwave", kind: "music", seed: 325, selection };
  const { client } = mockClient(() => ({ status: "planned", plan, runtime: { available: true }, renders_audio: false, downloads_dependencies: false }));
  const request = { style_id: "__random__", duration_s: 5, seed: 17, random: { family: "electronic", mood: .2, energy: .7, brightness: .3 } };
  assert.equal((await client.previewAudio(request)).plan.seed, 325);
  await assert.rejects(client.previewAudio({ ...request, seed: 18 }), error => /selection/i.test(error.cause?.message));
  await assert.rejects(client.previewAudio({ ...request, random: { ...request.random, mood: .9 } }), error => /selection/i.test(error.cause?.message));
});

test("audio previews accept qualified FluidSynth plans and reject unknown backends", async () => {
  for (const backend of ["fluidsynth", "unreviewed-native"] ) {
    const { client } = mockClient(() => ({
      status: "planned", plan: { ...audioPlan(), style_id: "solo_piano_sad", kind: "music", backend },
      runtime: { available: true }, renders_audio: false, downloads_dependencies: false
    }));
    const request = { style_id: "solo_piano_sad", duration_s: 5, seed: 17 };
    if (backend === "fluidsynth") {
      assert.equal((await client.previewAudio(request)).plan.backend, backend);
    } else {
      await assert.rejects(client.previewAudio(request), (error) => error instanceof VMEClientError);
    }
  }
});

test("audio generation accepts a content-addressed artifact from an earlier operation", async () => {
  const { client } = mockClient(() => audioGeneration(
    "audio-operation-2",
    "audio-operation-1"
  ));

  const result = await client.audioAction({
    action: "generate",
    request: { style_id: "riser", duration_s: 5, seed: 17 },
    operation_id: "audio-operation-2",
    idempotency_key: "audio-operation-key-2"
  });

  assert.equal(result.operation_id, "audio-operation-2");
  assert.equal(result.artifact.operation_id, "audio-operation-1");
  assert.equal(result.artifact_reference.owner_id, "audio-operation-2");
});

test("transcription composes one shared TTS result into an exact timeline receipt", async () => {
  const timeline = commandReceipt({
    commandId: "vme-transcription:timeline:" + SHA_A,
    extras: {
      subtitle_import: {
        input_format: "cues",
        cue_count: 2,
        clip_count: 2,
        track: 2,
        start_offset_seconds: 0,
        replace_existing: true,
        filesystem_paths_accepted: false,
        urls_accepted: false,
        stored_as: "typed_text_clips"
      }
    }
  });
  const response = {
    schema_version: 1,
    operation_id: "transcription-operation-1",
    request_sha256: SHA_A,
    input_artifact_id: ARTIFACT_A,
    transcription: {
      operation_id: "vme-transcription:tts:" + SHA_A,
      artifact_id: ARTIFACT_B,
      sha256: SHA_B,
      size_bytes: 2048,
      whisper_size: "base",
      language: "en",
      task: "transcribe",
      word_timestamps: true
    },
    subtitle_timing: {
      source: "segments",
      cue_count: 2,
      word_group_max_chars: 84,
      word_group_max_seconds: 6,
      word_group_pause_seconds: 0.75
    },
    timeline_command_id: timeline.command_id,
    timeline,
    composition: {
      shared_tts_capability: "tts.transcribe",
      shared_optional_component: "tts.whisper",
      timeline_capability: "vme.timeline",
      adds_runtime: false,
      adds_worker: false,
      adds_listener: false,
      adds_python_environment: false,
      executes_ffmpeg: false
    }
  };
  const controller = new AbortController();
  const { client, calls } = mockClient(() => response);
  const result = await client.transcriptionAction({
    action: "transcribe_to_subtitles",
    input_artifact_id: ARTIFACT_A,
    operation_id: "transcription-operation-1",
    idempotency_key: "transcription-key-1",
    whisper_size: "base",
    language: "en",
    task: "transcribe",
    project: { kind: "current" },
    expected_change_token: CURRENT_TOKEN,
    track: 2,
    replace_existing: true
  }, { signal: controller.signal });

  assert.equal(result.timeline.subtitle_import.clip_count, 2);
  assert.equal(calls[0].path, "/vme/transcription");
  assert.equal(calls[0].options.method, "POST");
  assert.equal(calls[0].options.signal, controller.signal);
});


test("analyzed editing markers bind source, project revision and bounded ordered events", async () => {
  const response = { schema_version: 1, selector: { kind: "current" }, revision: 0, change_token: CURRENT_TOKEN,
    source_id: "audio-beats", source_mode: "audio_clip", events: [{ time: 0.3, strength: 0.8, kind: "strong" }],
    total_events: 1, truncated: false, qualified: true, paths_exposed: false, executes: false };
  const { client, calls } = mockClient(() => structuredClone(response));
  const request = { project: { kind: "current" }, sourceId: "audio-beats", expectedChangeToken: CURRENT_TOKEN, limit: 20000 };
  assert.equal((await client.beatMarkers(request)).events[0].time, 0.3);
  assert.equal(calls[0].path, "/vme/timeline");
  assert.deepEqual(calls[0].options.body, { action: "beat_markers", project: { kind: "current" },
    source_id: "audio-beats", expected_change_token: CURRENT_TOKEN, limit: 20000 });
  for (const patch of [{ change_token: "current:sha256:" + "e".repeat(24) }, { source_id: "another" },
    { total_events: 2 }, { qualified: false }, { events: [response.events[0], response.events[0]], total_events: 2 }]) {
    const bad = mockClient(() => ({ ...response, ...patch })).client;
    await assert.rejects(bad.beatMarkers(request), VMEClientError);
  }
  const named = mockClient(() => ({ ...response, selector: { kind: "named", name: "Saved" },
    revision: 3, change_token: NAMED_TOKEN })).client;
  assert.equal((await named.beatMarkers({ project: { kind: "named", name: "Saved" }, sourceId: "audio-beats", expectedRevision: 3 })).revision, 3);
  await assert.rejects(client.beatMarkers({ ...request, limit: 20001 }), RangeError);
});


test("quarantine requires exact unavailable identity and verifies preservation receipt", async () => {
  const request = { action: "quarantine", project: { kind: "named", name: "Damaged" },
    expected_change_token: "vme-project-metadata:hmac-sha256:" + SHA_A,
    confirm: true, command_id: "quarantine-one", idempotency_key: "quarantine-key" };
  const receipt = { command_id: request.command_id, project: request.project,
    quarantined: true, quarantine_id: SHA_B, generation: GENERATION,
    event_sequence: 1, preserved: true };
  const { client, calls } = mockClient(() => receipt);
  await assert.rejects(client.projectAction({ ...request, confirm: false }), /confirm=true/);
  await assert.rejects(client.projectAction({ ...request, expected_change_token: NAMED_TOKEN }), /expected_change_token/);
  assert.equal(calls.length, 0);
  assert.deepEqual(await client.projectAction(request), receipt);
  receipt.preserved = false;
  await assert.rejects(client.projectAction(request), error => error.cause?.message === "VME quarantine receipt differs");
});
