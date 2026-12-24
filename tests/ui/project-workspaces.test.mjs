import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  canonicalProjectDifference,
  createLightFlashInspector,
  createTextureEffectInspector,
  createKeyColorInspector,
  createClipFadeInspector,
  createClipTransformInspector,
  createEffectAnimationInspector,
  createManualBeatInspector,
  createBackgroundBeatInspector,
  createBackgroundInspector,
  createTrackBeatInspector,
  createSubtitleTranscriptionInspector,
  prepareSubtitleTranscription,
  readSavedSubtitleTranscription,
  saveSubtitleTranscription,
  readSavedMediaUpload,
  saveMediaUpload,
  clampTimelinePosition,
  clipMoveCommand,
  defaultTimelineCommand,
  isVmeImportableMediaType,
  projectTransitionCount,
  readOptionalRenderCapabilities,
  renderGuidedTimelineCommand,
  renderFailureMessage,
  renderRecoveryRefusalMessage,
  renderedVideoPreview,
  timelineExtent,
  timelineCommandTemplate,
  VME_TRANSITION_OPTIONS
} from "../../src/agent_rocko/ui/project-workspaces.js";

const BROKER_UNAVAILABLE_REASON =
  "VME project rendering is blocked: vme.render.global_resource_broker_unavailable";

test("failed render status separates preparation, execution, and encoding without exposing raw codes", () => {
  const failed = { state: "failed", failure_code: "vme.render.execution_failed" };
  assert.match(renderFailureMessage({ ...failed, plan_descriptor: null }), /before encoding/);
  assert.match(renderFailureMessage({ ...failed, plan_descriptor: { executes_ffmpeg: true } }), /execution failed/);
  assert.match(renderFailureMessage({ ...failed, failure_code: "vme.render.preparation_failed" }), /before encoding/);
  assert.match(renderFailureMessage({ ...failed, failure_code: "vme.render.encoding_failed" }), /Encoding could not complete/);
  assert.match(renderFailureMessage({ ...failed, failure_code: "vme.render.ffmpeg_failed" }), /Encoding stopped/);
  assert.equal(renderFailureMessage({ ...failed, state: "completed" }), null);
});

test("a refused Recover says why in words and what the person can do", () => {
  const refused = { state: "indeterminate", execution_phase: "recovery_required",
    failure_code: "vme.render.output_not_recoverable" };
  const unfinished = renderRecoveryRefusalMessage({ ...refused, result: { diagnostic: {
    code: "vme.render.output_not_recoverable", reason_code: "encode_completion_not_recorded", guidance: "server words" } } });
  assert.match(unfinished, /no record that its encode finished/);
  assert.match(unfinished, /Render the project again/);
  assert.match(unfinished, /If the kept file is still on disk, it can be removed in Settings > System > Storage \(Kept files of ended video renders\)\./);
  assert.doesNotMatch(unfinished, /stays until/); // the page cannot know whether it was cleaned since
  assert.doesNotMatch(unfinished, /vme\.render|reason_code|server words|[{}]/);
  const short = renderRecoveryRefusalMessage({ ...refused, result: { diagnostic: {
    code: "vme.render.output_not_recoverable", reason_code: "output_shorter_than_plan",
    planned_duration_seconds: 3, measured_duration_seconds: 1, tolerance_seconds: 0.5 } } });
  assert.match(short, /shorter than planned/);
  assert.match(short, /It is 1\.0 s long; the render planned 3\.0 s\./);
  assert.match(short, /If the kept file is still on disk, it can be removed in Settings > System > Storage/);
  const unknown = renderRecoveryRefusalMessage({ ...refused, result: { diagnostic: {
    reason_code: "something_new", guidance: "The kept video was not imported for a new reason." } } });
  assert.match(unknown, /^The kept video was not imported for a new reason\. If the kept file is still on disk, it can be removed/);
  // Recover after the kept file was removed: the record has no diagnostic.
  assert.equal(renderRecoveryRefusalMessage({ ...refused, result: null }),
    "There is no kept video file to import. Render the project again for a complete video.");
  assert.equal(renderRecoveryRefusalMessage({ ...refused, failure_code: "vme.render.restart_recovery_required" }), null);
  assert.equal(renderRecoveryRefusalMessage({ ...refused, state: "failed" }), null);
  assert.equal(renderRecoveryRefusalMessage(null), null);
});

test("unfinished media upload survives UI recreation without carrying a File or registration command", () => {
  const values = new Map();
  const storage = {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
    removeItem: (key) => values.delete(key)
  };
  const pending = {
    uploadId: `vme-upload-${"a".repeat(32)}`, projectKey: "named:Film",
    fileName: "scene.mp4", fileSize: 6 * 1048576, mediaType: "video/mp4",
    lastModifiedMs: 1780000000000, sampleSha256: "b".repeat(64),
    file: { notSerializable: true },
    registration: { command_id: "uncertain-command" }
  };
  saveMediaUpload(storage, pending);
  assert.deepEqual(readSavedMediaUpload(storage), {
    ...pending, file: null, registration: null
  });
  const key = [...values.keys()][0];
  const corrupt = JSON.parse(values.get(key));
  corrupt.sample_sha256 = "invalid";
  values.set(key, JSON.stringify(corrupt));
  assert.throws(() => readSavedMediaUpload(storage), /malformed/);
  corrupt.sample_sha256 = pending.sampleSha256;
  corrupt.last_modified_ms = -1;
  values.set(key, JSON.stringify(corrupt));
  assert.throws(() => readSavedMediaUpload(storage), /malformed/);
  saveMediaUpload(storage, null);
  assert.equal(readSavedMediaUpload(storage), null);
});

test("rendered preview keeps exact project identity and marks stale revisions", () => {
  const loaded = { selector: { kind: "named", name: "Film" }, revision: 8, change_token: "named:sha256:aaa" };
  const operation = { selector: loaded.selector, project_revision: 8, project_change_token: loaded.change_token,
    state: "completed", result: { output_artifact: { artifact_id: `sha256:${"a".repeat(64)}`, media_type: "video/mp4" } } };
  const before = structuredClone(operation);
  assert.equal(renderedVideoPreview(loaded, operation).stale, false);
  assert.equal(renderedVideoPreview({ ...loaded, revision: 9 }, operation).stale, true);
  assert.equal(renderedVideoPreview({ ...loaded, change_token: "named:sha256:bbb" }, operation).stale, true);
  assert.equal(renderedVideoPreview({ ...loaded, selector: { kind: "named", name: "Other film" } }, operation), null);
  assert.equal(renderedVideoPreview({ ...loaded, selector: { kind: "current" } }, operation), null);
  assert.deepEqual(operation, before);
});

test("rendered preview uses current-project tokens and rejects incomplete or non-video output", () => {
  const loaded = { selector: { kind: "current" }, revision: 0, change_token: "current:sha256:aaa" };
  const operation = { selector: loaded.selector, project_revision: 0, project_change_token: loaded.change_token,
    state: "completed", result: { output_artifact: { artifact_id: `sha256:${"a".repeat(64)}`, media_type: "video/mp4" } } };
  assert.equal(renderedVideoPreview(loaded, operation).stale, false);
  assert.equal(renderedVideoPreview({ ...loaded, change_token: "current:sha256:bbb" }, operation).stale, true);
  for (const state of ["running", "failed", "cancelled", "indeterminate"]) {
    assert.equal(renderedVideoPreview(loaded, { ...operation, state }), null);
  }
  for (const output_artifact of [null, { artifact_id: "not-an-artifact", media_type: "video/mp4" },
    { artifact_id: `sha256:${"a".repeat(64)}`, media_type: "audio/wav" }]) {
    assert.equal(renderedVideoPreview(loaded, { ...operation, result: { output_artifact } }), null);
  }
  assert.equal(renderedVideoPreview(loaded, null), null);
});

test("optional VME render readiness gates the known broker outage and rejects other failures", async () => {
  let renderReads = 0;
  const client = {
    async renderCapabilities() {
      renderReads += 1;
      return { capability_matrix: { render: true } };
    }
  };
  const apiClient = {
    async discover() {
      return {
        capabilities: [{
          capability_id: "vme.render",
          authorized: true,
          status: {
            availability: "degraded",
            lifecycle_state: "blocked",
            accepts_requests: false,
            reason: BROKER_UNAVAILABLE_REASON
          }
        }]
      };
    }
  };
  assert.deepEqual(await readOptionalRenderCapabilities(apiClient, client), {
    available: false,
    capabilities: null,
    reason: BROKER_UNAVAILABLE_REASON
  });
  assert.equal(renderReads, 0, "known discovery truth must avoid the unavailable endpoint");

  const availableApiClient = {
    async discover() {
      return {
        capabilities: [{
          capability_id: "vme.render",
          authorized: true,
          status: {
            availability: "available",
            lifecycle_state: "ready",
            accepts_requests: true,
            reason: null
          }
        }]
      };
    }
  };
  const brokerError = Object.assign(new Error(BROKER_UNAVAILABLE_REASON), {
    status: 503,
    code: "capability.unavailable"
  });
  assert.deepEqual(await readOptionalRenderCapabilities(availableApiClient, {
    async renderCapabilities() { throw brokerError; }
  }), {
    available: false,
    capabilities: null,
    reason: BROKER_UNAVAILABLE_REASON
  });

  const unexpectedApiClient = {
    async discover() {
      return {
        capabilities: [{
          capability_id: "vme.render",
          authorized: true,
          status: {
            availability: "degraded",
            lifecycle_state: "blocked",
            accepts_requests: false,
            reason: "VME project rendering is blocked: vme.render.worker_unavailable"
          }
        }]
      };
    }
  };
  await assert.rejects(
    readOptionalRenderCapabilities(unexpectedApiClient, client),
    /vme\.render\.worker_unavailable/
  );
  assert.equal(renderReads, 0);
});

test("the video editor starts with a complete set_output command", () => {
  const project = {
    output: { width: 3840, height: 2160, fps: 60, filename: "master.mp4" }
  };
  const command = defaultTimelineCommand(project);
  assert.deepEqual(command, {
    type: "set_output",
    output: { width: 3840, height: 2160, fps: 60, filename: "master.mp4" }
  });
  command.output.width = 1920;
  assert.equal(project.output.width, 3840);
});

test("JSON Studio reports a bounded local before/apply difference", () => {
  const current = { schema: "vme.project", revision: 1, output: { width: 1920 } };
  assert.equal(canonicalProjectDifference(current, structuredClone(current)).changed, false);
  const candidate = structuredClone(current);
  candidate.output.width = 1280;
  const result = canonicalProjectDifference(current, candidate);
  assert.equal(result.changed, true);
  assert.ok(result.current_bytes > 0);
  assert.ok(result.candidate_bytes > 0);
});

test("guided VME templates cover every exact timeline command with current project identities", () => {
  const project = {
    output: { width: 1920, height: 1080, fps: 30, filename: "video.mp4" },
    media_bin: [{
      media_id: "media-one",
      artifact_id: `sha256:${"a".repeat(64)}`,
      media_type: "video/mp4",
      display_name: "Opening"
    }],
    timeline: {
      tracks: [
        { track: 0, type: "video", name: "Video" },
        { track: 1, type: "audio", name: "Audio" },
        { track: 2, type: "text", name: "Text" }
      ],
      clips: [
        { id: "clip-one", type: "video", track: 0, media_id: "media-one", timeline_start: 1, in_time: 0, duration: 5 },
        { id: "clip-two", type: "video", track: 0, media_id: "media-one", timeline_start: 6, in_time: 0, duration: 5 }
      ],
      transitions: [{ id: "transition-one", type: "fade", duration: 0.5, from_clip_id: "clip-one", to_clip_id: "clip-two" }],
      transition_pairs: [],
      render_contract: "vme.ffmpeg.render-contract/2"
    }
  };
  const types = [
    "register_artifact", "remove_media", "insert_artifact_clip", "add_track",
    "update_track", "remove_track", "add_clip", "update_clip", "move_clip",
    "remove_clip", "resolve_placeholder", "add_transition", "update_transition",
    "remove_transition", "replace_timeline", "set_output", "set_subtitle_clips", "compound"
  ];

  const commands = types.map((type) => timelineCommandTemplate(type, project, {
    selectedMediaId: "media-one",
    selectedClipId: "clip-one"
  }));

  assert.deepEqual(commands.map((command) => command.type), types);
  assert.ok(commands.every((command) => Object.keys(command).length > 1));
  assert.equal(commands[8].clip_id, "clip-one");
  assert.equal(commands[11].transition.id, "transition-1");
  assert.equal(commands[11].transition.type, "fade");
  const textFirst = structuredClone(project);
  textFirst.timeline.clips.unshift({ id: "title", type: "text", track: 2, timeline_start: 0, duration: 3 });
  const visualPair = timelineCommandTemplate("add_transition", textFirst);
  assert.equal(visualPair.transition.from_clip_id, "clip-one");
  assert.equal(visualPair.transition.to_clip_id, "clip-two");
  textFirst.timeline.clips.pop();
  assert.equal(timelineCommandTemplate("add_transition", textFirst).transition.to_clip_id, null);
  assert.equal(commands[15].output.width, 1920);
  commands[15].output.width = 1280;
  assert.equal(project.output.width, 1920);

  const externalArtifactId = `sha256:${"b".repeat(64)}`;
  const handoff = timelineCommandTemplate("register_artifact", project, {
    selectedArtifactId: externalArtifactId,
    selectedArtifact:{artifact_id:externalArtifactId,metadata:{display_name:"Lighthouse background"}}
  });
  assert.equal(handoff.artifact_id, externalArtifactId);
  assert.equal(handoff.media_id, `media-${"b".repeat(20)}`);
  assert.equal(handoff.display_name,"Lighthouse background");
  const unnamed=timelineCommandTemplate("register_artifact",project,{selectedArtifactId:externalArtifactId,
    selectedArtifact:{artifact_id:externalArtifactId,media_type:"audio/wav",created_at_ns:1700000000000000000}});
  assert.equal(unnamed.display_name,"Audio","unnamed imports do not persist a locale/timezone formatted date as their name");
});

test("timeline geometry stays finite and drag edits prepare exact move commands", () => {
  const project = {
    timeline: {
      clips: [
        { id: "clip-a", track: 0, timeline_start: 2.5, in_time: 1, duration: 4 },
        { id: "clip-b", track: 1, start_at: 9, start: 0, out_time: 3 }
      ]
    }
  };
  assert.equal(timelineExtent(project), 12);
  assert.equal(clampTimelinePosition(-5, 12), 0);
  assert.equal(clampTimelinePosition(18, 12), 12);
  assert.deepEqual(clipMoveCommand(project.timeline.clips[0], 7.25, 1), {
    type: "move_clip",
    clip_id: "clip-a",
    timeline_start: 7.25,
    track: 1
  });
  assert.throws(() => clipMoveCommand(project.timeline.clips[0], 1, 201), /track/);
});


class FlashNode {
  constructor(tag) { this.tagName = tag; this.children = []; this.listeners = new Map(); this.attributes = new Map(); this._text = ""; this.value = ""; this.open = false; }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map(child => child.textContent).join(""); }
  append(...children) { this.children.push(...children); }
  prepend(...children) { this.children.unshift(...children); }
  replaceChildren(...children) { this._text = ""; this.children = children; }
  setAttribute(key, value) { this.attributes.set(key, value); }
  addEventListener(type, callback) { this.listeners.set(type, callback); }
  dispatch(type) { this.listeners.get(type)?.(); }
}

test("output controls preserve explicit GPU selection and CPU fallback in the project command", t => {
  const previous=globalThis.document;
  globalThis.document={createElement:tag=>new FlashNode(tag)};
  t.after(()=>{globalThis.document=previous;});
  const project={media_bin:[],timeline:{tracks:[],clips:[],transitions:[],transition_pairs:[]}};
  const command={type:"set_output",output:{width:640,height:480,fps:30,filename:"test.mp4"}};
  const gpu="GPU-12345678-abcd";let updates=0;
  const root=renderGuidedTimelineCommand(command,project,()=>updates++,{devices:[{available:true,name:"NVIDIA",physical_index:1,device_uuid:gpu}]});
  const walk=node=>[node,...node.children.flatMap(walk)];
  const choose=(label,value)=>{const node=walk(root).find(n=>n.attributes.get("aria-label")===label);assert.ok(node,label);node.value=value;node.dispatch("change");};
  choose("Acceleration","gpu");choose("Video encoder","h264_nvenc");choose("Encoding GPU",gpu);
  const fallback=walk(root).find(n=>n.attributes.get("aria-label")==="Allow CPU fallback");
  fallback.checked=false;fallback.dispatch("change");
  assert.deepEqual([command.output.acceleration,command.output.video_encoder,command.output.gpu_device,command.output.gpu_index,command.output.cpu_fallback],["gpu","h264_nvenc",gpu,"auto",false]);
  assert.equal(updates,4);
});

test("subtitle transcription captures exact audio, placement and project concurrency before issuing identities", () => {
  const artifact = `sha256:${"b".repeat(64)}`;
  const loaded = { selector: { kind: "named", name: "Film" }, revision: 9, change_token: "named:sha256:abc",
    project: { media_bin: [{ artifact_id: artifact, media_id: "voice", media_type: "audio/wav" }] } };
  const settings = { inputArtifactId: artifact, whisperSize: "base", language: " es ", task: "translate" };
  const placement = { subtitleTrack: 3, subtitleOffsetSeconds: 0, subtitleReplace: false };
  let identities = 0;
  const identify = prefix => `${prefix}-${++identities}`;
  const request = prepareSubtitleTranscription(loaded, settings, placement, identify);
  assert.equal(identities, 2);
  assert.deepEqual(request, { action: "transcribe_to_subtitles", input_artifact_id: artifact,
    operation_id: "vme-transcription-1", idempotency_key: "vme-transcription-idempotency-2",
    project: { kind: "named", name: "Film" }, expected_revision: 9, whisper_size: "base",
    language: "es", task: "translate", track: 3, start_offset_seconds: 0, replace_existing: false });
  loaded.selector.name = "Another film";
  placement.subtitleOffsetSeconds = 12;
  settings.task = "transcribe";
  assert.equal(request.project.name, "Film");
  assert.equal(request.start_offset_seconds, 0);
  assert.equal(request.task, "translate");
  assert.ok(Object.isFrozen(request) && Object.isFrozen(request.project));
  const current = prepareSubtitleTranscription({ ...loaded, selector: { kind: "current" },
    revision: 0, change_token: "current:sha256:abc" }, { ...settings, language: "" }, placement, identify);
  assert.equal(current.expected_change_token, "current:sha256:abc");
  assert.equal(current.expected_revision, undefined);
  assert.equal(current.language, null);
  const count = identities;
  for (const [options, where] of [
    [{ ...settings, inputArtifactId: `sha256:${"a".repeat(64)}` }, placement],
    [{ ...settings, whisperSize: "not-a-model" }, placement],
    [{ ...settings, language: "en\nBAD" }, placement],
    [settings, { ...placement, subtitleOffsetSeconds: Number.NaN }],
    [settings, { ...placement, subtitleTrack: 201 }]
  ]) assert.throws(() => prepareSubtitleTranscription(loaded, options, where, identify));
  assert.equal(identities, count, "invalid controls must not allocate an operation");
});

test("subtitle inspector preserves pending request and keeps retry distinct from editing settings", t => {
  const previous = globalThis.document;
  globalThis.document = { createElement: tag => new FlashNode(tag) };
  t.after(() => { globalThis.document = previous; });
  const artifact = `sha256:${"b".repeat(64)}`;
  const loaded = { selector: { kind: "named", name: "Film" }, project: { media_bin: [
    { media_id: "voice", artifact_id: artifact, media_type: "audio/wav", display_name: "Narration" },
    { media_id: "picture", artifact_id: `sha256:${"a".repeat(64)}`, media_type: "image/png", display_name: "Picture" }
  ] } };
  const state = { inputArtifactId: "", whisperSize: "base", language: "", task: "transcribe", pending: null, open: true };
  let calls = 0, edits = 0, stops = 0;
  const render = (options = {}) => createSubtitleTranscriptionInspector({ loaded, state,
    onSubmit: () => { calls++; }, onEdit: () => { edits++; }, ...options });
  const nodes = node => [node, ...node.children.flatMap(nodes)];
  let panel = render();
  let all = nodes(panel);
  const audio = all.find(node => node.attributes.get("aria-label") === "Transcription audio source");
  assert.equal(audio.children.length, 2, "only project audio may be transcribed");
  const submit = all.find(node => node.tagName === "button" && node.textContent === "Create subtitles");
  assert.equal(submit.disabled, true);
  audio.value = artifact; audio.dispatch("change");
  assert.equal(submit.disabled, false);
  submit.dispatch("click");
  assert.equal(calls, 1);
  const pending = Object.freeze({ project: { kind: "named", name: "Film" }, operation_id: "saved-request" });
  state.pending = pending;
  all = nodes(render());
  assert.equal(all.find(node => node.attributes.get("aria-label") === "Subtitle Whisper size").disabled, true);
  all.find(node => node.tagName === "button" && node.textContent === "Retry saved request").dispatch("click");
  assert.equal(calls, 2);
  assert.equal(state.pending, pending);
  all.find(node => node.tagName === "button" && node.textContent === "Edit settings").dispatch("click");
  assert.equal(edits, 1);
  assert.equal(state.pending, pending, "the form delegates explicit editing; it must not silently discard the request");
  all = nodes(render({ loaded: { ...loaded, selector: { kind: "named", name: "Other film" } } }));
  assert.equal(all.find(node => node.tagName === "button" && node.textContent === "Retry saved request").disabled, true);
  all = nodes(render({ busy: true, onCancel: () => { stops++; } }));
  assert.equal(all.find(node => node.tagName === "button" && node.textContent === "Edit settings").disabled, true);
  all.find(node => node.tagName === "button" && node.textContent === "Stop waiting").dispatch("click");
  assert.equal(stops, 1);
  assert.equal(state.pending, pending, "stopping the wait must retain exact retry identity");
  state.pending = null;
  state.lastResult = { cueCount: 1, track: 2, revision: 35 };
  all = nodes(render());
  assert.equal(all.find(node => node.attributes.get("role") === "status").textContent,
    "1 subtitle clip added to text track 2. Project revision 35.");
});

test("guided transition choices and default match the installed render contract", () => {
  const contract = JSON.parse(readFileSync(new URL("../../src/vme_core/contracts/render_contract.v2.json", import.meta.url), "utf8"));
  const choices = VME_TRANSITION_OPTIONS.map(([value]) => value);
  assert.equal(new Set(choices).size, choices.length);
  assert.deepEqual(new Set(choices), new Set(Object.keys(contract.transitions.types)));
  assert.ok(VME_TRANSITION_OPTIONS.every(([, label]) => typeof label === "string" && label.length > 0));
  assert.ok(choices.includes("fade"));
  assert.ok(!choices.includes("crossfade"));
});

test("saved subtitle request survives UI recreation with exact identities and rejects corrupt recovery data", () => {
  const values = new Map();
  const storage = { getItem: key => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value), removeItem: key => values.delete(key) };
  assert.equal(readSavedSubtitleTranscription(storage), null);
  const artifact = `sha256:${"c".repeat(64)}`;
  const request = prepareSubtitleTranscription({ selector: { kind: "current" }, revision: 0,
    change_token: "current:sha256:abc", project: { media_bin: [{ artifact_id: artifact, media_type: "audio/wav" }] } },
  { inputArtifactId: artifact, whisperSize: "tiny", language: "en", task: "transcribe" },
  { subtitleTrack: 2, subtitleOffsetSeconds: 0, subtitleReplace: false }, prefix => `${prefix}-saved`);
  saveSubtitleTranscription(storage, request);
  const recovered = readSavedSubtitleTranscription(storage);
  assert.deepEqual(recovered, request);
  assert.notEqual(recovered, request);
  assert.ok(Object.isFrozen(recovered) && Object.isFrozen(recovered.project));
  const [key, valid] = [...values][0];
  for (const corrupt of ["{", "x".repeat(8193), JSON.stringify({ version: 2, request }),
    JSON.stringify({ version: 1, request: { ...request, shell: "extra" } }),
    JSON.stringify({ version: 1, request: { ...request, project: { kind: "other" } } }),
    JSON.stringify({ version: 1, request: { ...request, input_artifact_id: "file:///bad" } }),
    JSON.stringify({ version: 1, request: { ...request, expected_change_token: null } })]) {
    values.set(key, corrupt);
    assert.throws(() => readSavedSubtitleTranscription(storage));
    assert.equal(values.get(key), corrupt, "invalid recovery data is retained until explicit editing");
  }
  values.set(key, valid);
  saveSubtitleTranscription(storage, null);
  assert.equal(readSavedSubtitleTranscription(storage), null);
  assert.throws(() => saveSubtitleTranscription({ setItem() { throw new Error("storage unavailable"); } }, request), /storage unavailable/);
});

function animationFixture(t, clip, state = {}) {
  const previous = globalThis.document; globalThis.document = { createElement: tag => new FlashNode(tag) };
  t.after(() => { globalThis.document = previous; });
  const commands = [];
  let panel = createEffectAnimationInspector({ clip, state, onPrepare: command => commands.push(command) });
  const find = predicate => { const visit = node => predicate(node) ? node : node.children.map(visit).find(Boolean); return visit(panel.element); };
  return { commands, state, get panel() { return panel; }, find,
    field: label => find(node => node.attributes.get("aria-label") === label),
    click: label => find(node => node.tagName === "button" && node.textContent === label).dispatch("click"),
    redraw(nextClip = clip) { panel.capture(); panel = createEffectAnimationInspector({ clip: nextClip, state, onPrepare: command => commands.push(command) }); }
  };
}

test("effect animation edits one repeated instance and preserves unrelated saved content", t => {
  const clip = { id: "visual", type: "image", duration: 2, effects: [
    { type: "light_flash", effect_id: "first", strength: 0.2, extra: { keep: true } },
    { type: "light_flash", effect_id: "second", strength: 1, flash_mode: "color" }
  ], keyframes: [
    { property: "transform.x", points: [{ time: 0, value: 0.1 }], extra: [1] },
    { property: "light_flash.strength", effect_id: "first", points: [{ time: 0, value: 0.1 }] },
    { property: "light_flash.strength", effect_id: "second", extra: "keep", points: [{ time: 0, value: 0.2, extra: "point" }] }
  ] };
  const before = structuredClone(clip), f = animationFixture(t, clip);
  assert.equal(f.panel.element.open, false);
  f.field("Animated effect").value = "effects:1"; f.field("Animated effect").dispatch("change");
  f.field("Strength 1").value = "0.7"; f.field("Strength 1").dispatch("input");
  f.field("Easing 1").value = "ease_in_out"; f.field("Easing 1").dispatch("change");
  f.click("Prepare animation");
  assert.equal(f.commands.length, 1);
  const patch = f.commands[0].patch;
  assert.deepEqual(patch.effects, before.effects);
  assert.deepEqual(patch.keyframes.slice(0, 2), before.keyframes.slice(0, 2));
  assert.deepEqual(patch.keyframes[2].points, [{ time: 0, value: 0.7, ease: "ease_in_out", extra: "point" }]);
  assert.equal(patch.keyframes[2].extra, "keep"); assert.deepEqual(clip, before);
});

test("effect animation allocates a distinct ID, validates numeric points and retains dirty drafts", t => {
  const clip = { id: "visual", type: "image", duration: 2, effects: [{ type: "vignette", effect_id: "animated-light_flash-1" }] };
  const f = animationFixture(t, clip);
  f.field("Animated effect").value = "new:light_flash"; f.field("Animated effect").dispatch("change");
  f.field("Strength 2").value = "3"; f.field("Strength 2").dispatch("input");
  f.click("Prepare animation"); assert.equal(f.commands.length, 0);
  assert.equal(f.find(node => node.attributes.get("role") === "alert").hidden, false);
  f.field("Strength 2").value = "1.5"; f.field("Strength 2").dispatch("input");
  assert.equal(f.find(node => node.attributes.get("role") === "alert").hidden, true);
  f.redraw(); assert.equal(f.field("Strength 2").value, "1.5");
  f.click("Add point"); assert.ok(f.field("Time 3"));
  f.click("Prepare animation");
  assert.equal(f.commands.length, 1);
  assert.equal(f.commands[0].patch.effects[1].effect_id, "animated-light_flash-2");
  assert.equal(f.commands[0].patch.keyframes[0].effect_id, "animated-light_flash-2");
  f.redraw({ ...clip, duration: 1 });
  assert.match(f.panel.element.textContent, /draft is retained/);
  assert.equal(f.field("Strength 2"), undefined);
});

test("effect animation removes only the selected curve and supports track-effect identity", t => {
  const clip = { id: "visual", type: "image", duration: 2, track_effects: [{ type: "vignette", effect_id: "track-vignette" }],
    keyframes: [{ property: "vignette.strength", effect_id: "track-vignette", points: [{ time: 0, value: 1 }] },
      { property: "opacity", points: [{ time: 0, value: 0.5 }] }] };
  const f = animationFixture(t, clip);
  f.click("Prepare remove animation");
  assert.deepEqual(f.commands[0].patch, { keyframes: [clip.keyframes[1]] });
  f.field("Strength 1").value = "0.8"; f.field("Strength 1").dispatch("input"); f.click("Prepare animation");
  assert.deepEqual(f.commands[1].patch.track_effects, clip.track_effects);
  assert.equal(f.commands[1].patch.keyframes[0].points[0].value, 0.8);
});

test("effect animation preserves unsupported or ambiguous saved curves without editing them", t => {
  const clip = { id: "visual", type: "image", duration: 2, effects: [{ type: "light_flash" }, { type: "light_flash" }],
    keyframes: [{ property: "light_flash.strength", points: [{ time: 0, value: 1 }] }] };
  const before = structuredClone(clip), f = animationFixture(t, clip);
  assert.match(f.panel.element.textContent, /ambiguous or unsupported/);
  assert.equal(f.find(node => node.textContent === "Prepare animation"), undefined);
  assert.deepEqual(clip, before);
});

test("effect animation qualifies all five easings and rejects duplicate millisecond times", t => {
  const clip = { id: "visual", type: "image", duration: 2 };
  const f = animationFixture(t, clip);
  assert.deepEqual(f.field("Easing 1").children.map(option => option.value), ["linear", "hold", "ease_in", "ease_out", "ease_in_out"]);
  f.field("Time 2").value = "0.0001"; f.field("Time 2").dispatch("input"); f.click("Prepare animation");
  assert.equal(f.commands.length, 0); assert.match(f.panel.element.textContent, /distinct to the millisecond/);
  f.field("Time 2").value = "0.5"; f.field("Time 2").dispatch("input"); f.click("Prepare animation");
  assert.equal(f.commands.length, 1);
});
function flashFixture(t, clip, state = {}) {
  const previous = globalThis.document;
  globalThis.document = { createElement: tag => new FlashNode(tag) };
  t.after(() => { globalThis.document = previous; });
  const commands = [];
  let panel = createLightFlashInspector({ clip, state, onPrepare: command => commands.push(command) });
  const find = predicate => { const visit = node => predicate(node) ? node : node.children.map(visit).find(Boolean); return visit(panel.element); };
  return { state, commands, get panel() { return panel; }, find,
    field: label => find(node => node.attributes.get("aria-label") === label),
    prepare: () => find(node => node.tagName === "button" && node.textContent === "Prepare flash").dispatch("click"),
    redraw(nextClip = clip, nextState = state) {
      panel.capture(); panel = createLightFlashInspector({ clip: nextClip, state: nextState, onPrepare: command => commands.push(command) });
    }
  };
}
const visualClip = () => ({ id: "clip-one", type: "video", effects: [
  { type: "vignette", strength: 0.4, future_field: [1, 2] },
  { type: "light_flash", strength: 0.2, rate: 3, flash_mode: "black", animation: { untouched: true } },
  { type: "light_flash", strength: 0.8, rate: 6, flash_mode: "white", enabled: false }
] });

test("light flash controls edit the explicit repeated instance and preserve all other effect data", t => {
  const clip = visualClip(), original = structuredClone(clip), f = flashFixture(t, clip);
  assert.equal(f.panel.element.open, false, "effects controls start collapsed");
  f.field("Flash instance").value = "2"; f.field("Flash instance").dispatch("change");
  f.field("Flash mode").value = "color"; f.field("Flash mode").dispatch("change");
  f.field("Flash color").value = "#123abc"; f.field("Flash color").dispatch("input");
  f.field("Strength").value = "1.2"; f.field("Strength").dispatch("input");
  f.prepare();
  assert.equal(f.commands.length, 1);
  const command = f.commands[0];
  assert.equal(command.type, "update_clip"); assert.equal(command.clip_id, clip.id);
  assert.deepEqual(Object.keys(command.patch), ["effects"]);
  assert.deepEqual(command.patch.effects.slice(0, 2), original.effects.slice(0, 2));
  assert.deepEqual(command.patch.effects[2], { type: "light_flash", strength: 1.2, rate: 6, flash_mode: "color", enabled: false,
    flash_color: "#123abc", duty: 0.18, phase: 0, decay: 0.4, brightness: 0.45, color_mix: 0.35 });
  assert.deepEqual(clip, original, "preparation cannot mutate the loaded project");
});

test("light flash drafts and disclosure survive redraw and switching between clips and instances", t => {
  const clip = visualClip(), f = flashFixture(t, clip);
  f.panel.element.open = true;
  f.field("Flashes / second").value = "12.75"; f.field("Flashes / second").dispatch("input");
  f.field("Flash instance").value = "2"; f.field("Flash instance").dispatch("change");
  f.field("Brightness").value = "-0.3"; f.field("Brightness").dispatch("input");
  f.redraw({ id: "clip-two", type: "image", effects: [] }, {});
  f.redraw(clip);
  assert.equal(f.panel.element.open, true);
  assert.equal(f.field("Flash instance").value, "2");
  assert.equal(f.field("Brightness").value, "-0.3");
  f.field("Flash instance").value = "1"; f.field("Flash instance").dispatch("change");
  assert.equal(f.field("Flashes / second").value, "12.75");
  f.prepare(); assert.equal(f.commands[0].patch.effects[1].rate, 12.75);
});

test("new flashes append, invalid values never prepare a command, and changed effects require explicit reload", t => {
  const clip = visualClip(), f = flashFixture(t, clip);
  f.field("Flash instance").value = "new"; f.field("Flash instance").dispatch("change");
  for (const [label, invalid] of [["Strength", ""], ["Flashes / second", "31"], ["Pulse width", "0.01"],
    ["Phase", "2"], ["Decay", "-1"], ["Brightness", "0.9"], ["Color mix", "2"]]) {
    const control = f.field(label), previous = control.value;
    control.value = invalid; control.dispatch("input"); f.prepare();
    assert.equal(f.commands.length, 0);
    control.value = previous; control.dispatch("input");
  }
  f.prepare();
  assert.equal(f.commands[0].patch.effects.length, 4);
  assert.deepEqual(f.commands[0].patch.effects.slice(0, 3), clip.effects);
  const changed = { ...clip, effects: [...clip.effects, { type: "blur", strength: 0.2 }] };
  f.redraw(changed);
  assert.match(f.panel.element.textContent, /effects changed/);
  assert.equal(f.find(node => node.textContent === "Prepare flash"), undefined);
  f.find(node => node.tagName === "button" && node.textContent === "Reload effects").dispatch("click");
  assert.ok(f.field("Flash instance"));
  assert.equal(f.state.dirty, false);
});

function beatFixture(t, clip, project = { timeline: { tracks: [], clips: [clip] } }, state = {}, builder = createManualBeatInspector) {
  const previous = globalThis.document;
  globalThis.document = { createElement: tag => new FlashNode(tag) };
  t.after(() => { globalThis.document = previous; });
  const commands = [];
  let panel = builder({ clip, project, state, onPrepare: command => commands.push(command) });
  const find = predicate => { const visit = node => predicate(node) ? node : node.children.map(visit).find(Boolean); return visit(panel.element); };
  const field = label => { const node = find(node => node.attributes.get("aria-label") === label); assert.ok(node, label); return node; };
  const click = label => { const node = find(node => node.tagName === "button" && node.textContent === label); assert.ok(node, label); node.dispatch("click"); };
  return { state, commands, get panel() { return panel; }, find, field, click,
    set(label, value, event = "input") { const node = field(label); node.value = value; node.dispatch(event); },
    prepare: () => click("Prepare beat effect"),
    redraw(nextClip = clip, nextState = state, nextProject = project) {
      panel.capture(); panel = builder({ clip: nextClip, project: nextProject, state: nextState, onPrepare: command => commands.push(command) });
    }
  };
}
const beatClip = () => ({ id: "visual", type: "video", beat_sources: [
  { id: "manual-beat-1", mode: "manual_bpm", bpm: 120, offset: 0, time_signature: [3, 4], duration: 8, preserved: "source metadata" },
  { id: "future-source", mode: "future", payload: [1, 2] }
], beat_reactors: [
  { id: "beat-effect-1", scope: "clip", source_id: "manual-beat-1", mix_mode: "override_track", enabled: false,
    targets: [{ property: "light_flash.strength", base: 0.1, amount: 1.3, min: 0, max: 1.7, mix_mode: "override" }],
    response: { attack: 0.02, release: 0.3, smooth: 0.2, randomness: 0, intensity: 0.7 },
    triggers: { beat_filter: "downbeat", division: "bar", phase_offset: 0.5, min_strength: 0 }, preserved: "reactor metadata" },
  { id: "saved-preset", scope: "clip", source_id: "future-source", preset: "future-preset", targets: [], future: { keep: true } }
] });

test("beat timing disclosure preserves settings and stays open across target redraws", t => {
  const f = beatFixture(t, beatClip());
  const disclosure = () => f.find(node => node.tagName === "details" && node.className === "vme-beat-advanced");
  assert.equal(disclosure().open, false);
  disclosure().open = true; disclosure().dispatch("toggle");
  f.set("Attack (s)", "0.12"); f.set("Beat phase offset", "-0.25");
  f.set("Beat effect", "vignette.radius", "change");
  assert.equal(disclosure().open, true);
  f.redraw();
  assert.equal(disclosure().open, true);
  f.prepare();
  assert.equal(f.commands[0].patch.beat_reactors[0].response.attack, 0.12);
  assert.equal(f.commands[0].patch.beat_reactors[0].triggers.phase_offset, -0.25);
});

test("color-key controls prepare all supported modes and preserve unrelated effects", t => {
  const clip = { id: "visual", type: "image", blend_mode: "screen", effects: [{ type: "sepia", strength: 0.3 }] };
  const before = structuredClone(clip), f = beatFixture(t, clip, undefined, {}, createKeyColorInspector);
  assert.equal(f.panel.element.open, false);
  assert.deepEqual(f.field("Key mode").children.map(option => option.value), ["transparent", "invert", "matte", "inverse_matte"]);
  f.set("Key color", "#1144aa"); f.set("Color tolerance", "0.4"); f.set("Edge softness", "0.12"); f.set("Spill suppression", "0.6");
  for (const mode of ["transparent", "invert", "matte", "inverse_matte"]) {
    f.set("Key mode", mode, "change"); f.click("Prepare color key");
    assert.deepEqual(f.commands.at(-1).patch.effects, [before.effects[0], { type: "key_color", enabled: true,
      strength: 1, key_mode: mode, color: "#1144aa", similarity: 0.4, blend: 0.12, spill_suppression: 0.6 }]);
  }
  f.set("Color tolerance", "0"); f.click("Prepare color key"); assert.equal(f.commands.length, 4);
  assert.match(f.panel.element.textContent, /between 0.01 and 1/);
  assert.deepEqual(clip, before);
});

test("color-key drafts survive redraw and exact removal preserves advanced or repeated effects", t => {
  const clip = { id: "visual", type: "video", effects: [
    { type: "key_color", enabled: false, color: "#ff0000" },
    { type: "key_color", keyframes: [{ retain: true }] }] };
  const f = beatFixture(t, clip, undefined, {}, createKeyColorInspector);
  f.panel.element.open = true; f.set("Edge softness", "0.21");
  f.set("Color-key instance", "1", "change"); f.click("Prepare color key");
  assert.equal(f.commands.length, 0); assert.match(f.panel.element.textContent, /advanced fields/);
  f.set("Color-key instance", "0", "change"); f.redraw();
  assert.equal(f.field("Edge softness").value, "0.21"); assert.equal(f.panel.element.open, true);
  f.click("Prepare key removal"); assert.deepEqual(f.commands[0].patch.effects, [clip.effects[1]]);
  const changed = { ...clip, effects: [...clip.effects, { type: "blur" }] };
  f.redraw(changed); assert.match(f.panel.element.textContent, /draft is retained/);
  assert.equal(f.find(node => node.tagName === "button" && node.textContent === "Prepare color key"), undefined);
  f.click("Reload color keys"); assert.equal(f.state.dirty, false);
});

test("color-key preparation reports unsupported effect ordering and clip animation", t => {
  const clip = { id: "visual", type: "image", effects: [{ type: "key_color" }, { type: "blur" }] };
  const f = beatFixture(t, clip, undefined, {}, createKeyColorInspector);
  f.click("Prepare color key"); assert.equal(f.commands.length, 0);
  assert.match(f.panel.element.textContent, /final effect/);
  f.redraw({ id: "animated", type: "image", keyframes: [{ property: "transform.scale" }] }, {});
  f.click("Prepare color key"); assert.equal(f.commands.length, 0);
  assert.match(f.panel.element.textContent, /opacity, position and grade animation only/);
  const keyframes = ["opacity", "transform.opacity", "transform.x", "transform.y",
    "brightness_contrast.strength", "exposure.strength", "saturate.strength",
    "hue_shift.strength"].map(property => ({ property, points: [{ time: 0, value: 0.5 }] }));
  f.redraw({ id: "animated", type: "image", keyframes }, {});
  f.click("Prepare color key");
  assert.equal(f.commands.length, 1);
  assert.deepEqual(keyframes.map(group => group.points[0].value), Array(8).fill(0.5));
});

test("clip fade controls prepare keyed alpha and color fades and guard stale or invalid drafts", t => {
  const clip = { id: "keyed", type: "image", duration: 2,
    effects: [{ type: "key_color", color: "#20e040" }],
    intro: { type: "cut" }, outro: { type: "cut" } };
  const f = beatFixture(t, clip, undefined, {}, createClipFadeInspector);
  assert.equal(f.panel.element.open, false);
  assert.equal(f.field("In fade").children.find(option => option.value === "fadeblack").disabled, false);
  f.set("In fade", "fadeblack", "change"); f.set("In duration (seconds)", "1");
  f.set("Out fade", "fadewhite", "change"); f.set("Out duration (seconds)", "1");
  f.click("Prepare fades");
  assert.deepEqual(f.commands[0], { type: "update_clip", clip_id: "keyed", patch: {
    intro: { type: "fadeblack", duration: 1 }, outro: { type: "fadewhite", duration: 1 }
  } });
  f.set("In duration (seconds)", "6"); f.click("Prepare fades");
  assert.equal(f.commands.length, 1);
  assert.match(f.panel.element.textContent, /between 0.04 and 5/);
  f.redraw(); assert.equal(f.field("In duration (seconds)").value, "6");
  f.redraw({ ...clip, duration: 3 });
  assert.match(f.panel.element.textContent, /draft is retained/);
  assert.equal(f.find(node => node.tagName === "button" && node.textContent === "Prepare fades"), undefined);
});

test("ordinary clip fade controls retain color-fade choices", t => {
  const clip = { id: "plain", type: "video", duration: 2, intro: { type: "fadeblack", duration: 0.5 } };
  const f = beatFixture(t, clip, undefined, {}, createClipFadeInspector);
  assert.equal(f.field("In fade").value, "fadeblack");
  assert.equal(f.field("In fade").children.find(option => option.value === "fadeblack").disabled, false);
  f.set("Out fade", "fadewhite", "change"); f.set("Out duration (seconds)", "0.25");
  f.click("Prepare fades");
  assert.deepEqual(f.commands[0].patch, {
    intro: { type: "fadeblack", duration: 0.5 },
    outro: { type: "fadewhite", duration: 0.25 }
  });
});

test("clip transform exposes donor fit and numeric controls without losing saved metadata", t => {
  const clip = { id: "visual", type: "image", duration: 2,
    transform: { fit: "manual", position_x: 0.25, scaleX: 1.2, retained: { source: "donor" } } };
  const before = structuredClone(clip);
  const f = beatFixture(t, clip, undefined, {}, createClipTransformInspector);
  assert.equal(f.panel.element.open, false);
  assert.equal(f.field("Clip fit").value, "manual");
  assert.equal(f.field("Horizontal position").value, "0.25");
  assert.equal(f.field("Width scale").value, "1.2");
  f.panel.element.open = true;
  f.set("Clip fit", "original", "change");
  f.set("Width scale", "1.5");
  f.set("Crop left", "0.6"); f.set("Crop right", "0.4");
  f.click("Prepare transform"); assert.equal(f.commands.length, 0);
  assert.match(f.panel.element.textContent, /leave at least 2%/);
  f.set("Crop right", "0.2"); f.click("Prepare transform");
  assert.equal(f.commands.length, 1);
  assert.equal(f.commands[0].patch.transform.fit, "original");
  assert.equal(f.commands[0].patch.transform.x, 0.25);
  assert.equal(f.commands[0].patch.transform.scale_x, 1.5);
  assert.deepEqual(f.commands[0].patch.transform.retained, { source: "donor" });
  assert.deepEqual(clip, before);
  f.redraw(); assert.equal(f.panel.element.open, true);
  assert.equal(f.field("Crop right").value, "0.2");
  f.redraw({ ...clip, transform: { ...clip.transform, x: 0.3 } });
  assert.match(f.panel.element.textContent, /draft is retained/);
  assert.equal(f.find(node => node.tagName === "button" && node.textContent === "Prepare transform"), undefined);
});

test("manual beat controls append independent numeric bindings with globally unique source and reactor IDs", t => {
  const clip = beatClip(), before = structuredClone(clip);
  const project = { timeline: { beat_sources: [{ id: "manual-beat-2" }], beat_reactors: [{ id: "beat-effect-2" }], tracks: [], clips: [clip] } };
  const f = beatFixture(t, clip, project);
  assert.equal(f.panel.element.open, false);
  f.set("Beat binding", "new", "change"); f.set("Manual source", "new", "change");
  f.set("Beat effect", "vignette.radius", "change");
  for (const [label, value] of [["Tempo (BPM)", "150"], ["Beat offset (s)", "-0.15"], ["Base value", "0.4"],
    ["Beat amount", "-0.3"], ["Minimum value", "0.1"], ["Maximum value", "1.8"], ["Response intensity", "1.4"], ["Attack (s)", "0.15"]]) f.set(label, value);
  f.prepare();
  assert.equal(f.commands.length, 1);
  const patch = f.commands[0].patch;
  assert.deepEqual(patch.beat_sources.slice(0, 2), before.beat_sources);
  assert.deepEqual(patch.beat_reactors.slice(0, 2), before.beat_reactors);
  assert.equal(patch.beat_sources[2].id, "manual-beat-3");
  assert.equal(patch.beat_sources[2].offset, -0.15);
  assert.deepEqual(patch.beat_reactors[2].targets, [{ property: "vignette.radius", base: 0.4, amount: -0.3, min: 0.1, max: 1.8, mix_mode: "override" }]);
  assert.equal(patch.beat_reactors[2].id, "beat-effect-3");
  assert.equal(patch.beat_reactors[2].source_id, "manual-beat-3");
  assert.equal(patch.beat_reactors[2].response.intensity, 1.4);
  assert.equal(patch.beat_reactors[2].mix_mode, "stack");
  assert.deepEqual(clip, before, "preparation must not mutate loaded source");
});

test("keyed clips offer only beat opacity and position controls", t => {
  const clip = { id: "keyed", type: "image", track_effects: [{ type: "KEY_COLOR" }], beat_sources: [], beat_reactors: [] };
  const f = beatFixture(t, clip);
  assert.deepEqual(f.field("Beat effect").children.map(option => option.value),
    ["opacity", "transform.opacity", "transform.x", "transform.y"]);
  assert.deepEqual(f.field("Beat pattern").children.map(option => option.value), [""]);
  assert.match(f.panel.element.textContent, /keyed clip can pulse its opacity or position/);
  f.set("Beat effect", "transform.x", "change");
  f.prepare();
  assert.equal(f.commands.length, 1);
  assert.equal(f.commands[0].patch.beat_reactors[0].targets[0].property, "transform.x");
});

test("beat presets retain numeric drafts, timing and unrelated bindings", t => {
  const clip = beatClip(), before = structuredClone(clip), f = beatFixture(t, clip);
  f.set("Base value", "0.3"); f.set("Response intensity", "0.8");
  f.set("Beat pattern", "focus_blur", "change"); f.set("Attack (s)", "0.1"); f.redraw();
  assert.equal(f.field("Beat pattern").value, "focus_blur");
  assert.equal(f.find(node => node.attributes.get("aria-label") === "Base value"), undefined);
  f.prepare();
  const patch = f.commands[0].patch;
  assert.equal(patch.beat_reactors[0].preset, "focus_blur");
  assert.deepEqual(patch.beat_reactors[0].targets, []);
  assert.equal(patch.beat_reactors[0].response.attack, 0.1);
  assert.deepEqual(patch.beat_reactors[1], before.beat_reactors[1]);
  f.set("Beat pattern", "", "change");
  assert.equal(f.field("Base value").value, "0.3");
  assert.equal(f.field("Response intensity").value, "0.8");
  f.prepare();
  assert.equal(Object.hasOwn(f.commands[1].patch.beat_reactors[0], "preset"), false);
  assert.deepEqual(clip, before);
});

test("saved beat presets can change timing, switch to a single effect and be removed exactly", t => {
  const clip = beatClip();
  clip.beat_reactors[0] = { ...clip.beat_reactors[0], preset: "grain_kick", targets: [] };
  const before = structuredClone(clip), f = beatFixture(t, clip);
  assert.equal(f.field("Beat pattern").value, "grain_kick");
  f.set("Release (s)", "0.5"); f.prepare();
  assert.equal(f.commands[0].patch.beat_reactors[0].preset, "grain_kick");
  assert.equal(f.commands[0].patch.beat_reactors[0].response.release, 0.5);
  f.set("Beat pattern", "", "change"); f.prepare();
  assert.equal(Object.hasOwn(f.commands[1].patch.beat_reactors[0], "preset"), false);
  assert.equal(f.commands[1].patch.beat_reactors[0].targets.length, 1);
  f.click("Prepare binding removal");
  assert.deepEqual(f.commands[2].patch.beat_reactors, [before.beat_reactors[1]]);
  assert.deepEqual(clip, before);
});

test("club strobe presets enforce fixed jitter while retaining other pattern intensities", t => {
  const f = beatFixture(t, beatClip());
  f.set("Beat pattern", "grain_kick", "change"); f.set("Response intensity", "0.7");
  f.set("Beat pattern", "club_strobe", "change");
  assert.equal(f.field("Response intensity").disabled, true);
  f.prepare(); assert.equal(f.commands[0].patch.beat_reactors[0].response.intensity, 1);
  f.set("Response intensity", "0.4"); f.prepare(); assert.equal(f.commands.length, 1);
  f.set("Beat pattern", "grain_kick", "change");
  assert.equal(f.field("Response intensity").value, "0.7");
});

test("text and background beat preset choices exclude visual-only effects", t => {
  const clip = { id: "text", type: "text" }, f = beatFixture(t, clip);
  assert.deepEqual(f.field("Beat pattern").children.map(node => node.value), ["", "text_bounce"]);
  f.set("Beat pattern", "text_bounce", "change"); f.prepare();
  assert.equal(f.commands[0].patch.beat_reactors[0].preset, "text_bounce");
  const project = { timeline: { clips: [], tracks: [] } };
  const b = beatFixture(t, undefined, project, {}, createBackgroundBeatInspector);
  assert.deepEqual(b.field("Beat pattern").children.map(node => node.value), ["", "background_pulse"]);
  b.set("Beat pattern", "background_pulse", "change"); b.click("Prepare background pulse");
  assert.equal(b.commands[0].timeline.beat_reactors[0].preset, "background_pulse");
});

test("manual source meter and cutoff are editable with bounded integer meter", t => {
  const clip = beatClip(), before = structuredClone(clip), f = beatFixture(t, clip);
  assert.equal(f.field("Beats per bar").value, "3");
  assert.equal(f.field("Source cutoff (s)").value, "8");
  assert.equal(f.field("Track bindings").value, "override_track");
  f.set("Track bindings", "stack", "change");
  f.set("Beats per bar", "5.5"); f.prepare(); assert.equal(f.commands.length, 0);
  f.set("Beats per bar", "5"); f.set("Source cutoff (s)", "12.5"); f.prepare();
  assert.deepEqual(f.commands[0].patch.beat_sources[0], {
    ...before.beat_sources[0], time_signature: [5, 4], duration: 12.5 });
  assert.deepEqual(f.commands[0].patch.beat_sources[1], before.beat_sources[1]);
  assert.equal(f.commands[0].patch.beat_reactors[0].mix_mode, "stack");
  f.set("Manual source", "new", "change");
  assert.equal(f.field("Beats per bar").value, "4");
  assert.equal(f.field("Source cutoff (s)").value, "0");
  f.set("Beats per bar", "7"); f.set("Source cutoff (s)", "2"); f.prepare();
  assert.deepEqual(f.commands[1].patch.beat_sources.at(-1).time_signature, [7, 4]);
  assert.equal(f.commands[1].patch.beat_sources.at(-1).duration, 2);
  assert.deepEqual(clip, before);
});

test("gated beat controls preserve individual peaks and enforce the scanline opacity bound", t => {
  const clip = beatClip(), f = beatFixture(t, clip), original = structuredClone(clip);
  f.set("Beat binding", "new", "change"); f.set("Manual source", "new", "change");
  for (const property of ["blur.strength", "grain.strength", "scanlines.line_opacity", "pixelate.strength", "glow.strength"]) {
    f.set("Beat effect", property, "change"); f.set("Maximum value", "0.6"); f.prepare();
    assert.equal(f.commands.at(-1).patch.beat_reactors.at(-1).targets[0].property, property);
    assert.equal(f.commands.at(-1).patch.beat_reactors.at(-1).targets[0].max, 0.6);
    assert.equal(f.commands.at(-1).patch.beat_reactors.at(-1).targets[0].mix_mode, "override");
  }
  assert.equal(f.commands.length, 5);
  f.set("Beat effect", "scanlines.line_opacity", "change"); f.set("Maximum value", "0.81"); f.prepare();
  assert.equal(f.commands.length, 5);
  assert.match(f.panel.element.textContent, /Maximum sets the pulse amount/);
  assert.deepEqual(clip, original);
});

test("editing and removing an exact manual binding preserves unsupported entries and shared source settings", t => {
  const clip = beatClip(), before = structuredClone(clip), f = beatFixture(t, clip);
  f.set("Tempo (BPM)", "95"); f.set("Response intensity", "0"); f.prepare();
  const patch = f.commands[0].patch;
  assert.deepEqual(patch.beat_sources[0], { ...before.beat_sources[0], bpm: 95 });
  assert.deepEqual(patch.beat_sources[1], before.beat_sources[1]);
  assert.deepEqual(patch.beat_reactors[1], before.beat_reactors[1]);
  assert.equal(patch.beat_reactors[0].enabled, false);
  assert.equal(patch.beat_reactors[0].preserved, "reactor metadata");
  assert.equal(patch.beat_reactors[0].mix_mode, "override_track");
  assert.deepEqual(patch.beat_reactors[0].triggers, before.beat_reactors[0].triggers);
  assert.deepEqual(patch.beat_reactors[0].response, { ...before.beat_reactors[0].response, intensity: 0 });
  f.click("Prepare binding removal");
  assert.deepEqual(f.commands[1], { type: "update_clip", clip_id: "visual", patch: { beat_reactors: [before.beat_reactors[1]] } });
  assert.deepEqual(clip, before);
});

test("beat controls expose every qualified color target and preserve each target's draft", t => {
  const clip = beatClip(), before = structuredClone(clip), f = beatFixture(t, clip);
  assert.deepEqual(f.field("Beat effect").children.map(option => option.value), [
    "light_flash.strength", "highlight_pop.strength", "vignette.radius", "brightness_contrast.strength", "exposure.strength",
    "saturate.strength", "hue_shift.strength", "strobe.strength", "vignette.strength", "rgb_jitter.strength",
    "blur.strength", "grain.strength", "scanlines.line_opacity", "pixelate.strength", "glow.strength",
    "glitch.strength", "vhs_damage.strength",
    "camera_shake.strength", "camera_shake.amount", "camera_push_in.strength", "camera_push_in.amount",
    "camera_push_out.strength", "chromatic_aberration.strength", "chromatic_aberration.offset", "zoom_blur.strength",
    "echo_trails.strength",
    "opacity", "transform.opacity", "transform.scale", "transform.x", "transform.y", "transform.rotation"
  ]);
  f.set("Beat binding", "new", "change");
  f.set("Beat effect", "exposure.strength", "change");
  assert.equal(f.field("Base value").value, "1");
  assert.deepEqual(f.field("Combine").children.map(option => option.value), ["override", "add", "multiply"]);
  f.set("Base value", "1.2"); f.set("Combine", "add", "change");
  f.set("Beat effect", "vignette.radius", "change");
  assert.deepEqual(f.field("Combine").children.map(option => option.value), ["override"]);
  f.set("Beat effect", "exposure.strength", "change"); f.redraw();
  assert.equal(f.field("Base value").value, "1.2"); assert.equal(f.field("Combine").value, "add");
  f.prepare();
  assert.equal(f.commands[0].patch.beat_reactors.at(-1).targets[0].mix_mode, "add");
  assert.equal(f.commands[0].patch.beat_reactors.at(-1).targets[0].base, 1.2);
  assert.deepEqual(clip, before);
});

test("movement beat controls use signed renderer bounds and retain per-target defaults and drafts", t => {
  const clip = { id: "visual", type: "image" }, f = beatFixture(t, clip);
  f.set("Beat effect", "transform.x", "change");
  assert.equal(f.field("Combine").value, "add");
  assert.match(f.panel.element.textContent, /0.5 the center/);
  assert.equal(f.field("Minimum value").min, "-2");
  f.set("Base value", "-0.4"); f.set("Beat amount", "-1.2"); f.prepare();
  assert.equal(f.commands[0].patch.beat_reactors[0].targets[0].base, -0.4);
  f.set("Beat effect", "transform.rotation", "change");
  assert.equal(f.field("Minimum value").min, "-720");
  assert.equal(f.field("Maximum value").max, "720");
  f.set("Beat amount", "-721"); f.prepare(); assert.equal(f.commands.length, 1);
  f.set("Beat effect", "transform.scale", "change");
  assert.equal(f.field("Combine").value, "multiply");
  assert.equal(f.field("Base value").min, "0.01");
  f.set("Beat effect", "transform.x", "change"); f.redraw();
  assert.equal(f.field("Base value").value, "-0.4");
  assert.equal(f.field("Beat amount").value, "-1.2");
  f.set("Beat effect", "opacity", "change"); f.set("Maximum value", "1.1");
  f.prepare(); assert.equal(f.commands.length, 1);
  assert.deepEqual(clip, { id: "visual", type: "image" });
});

test("text beat controls expose only applicable targets and preserve an implicit saved mix", t => {
  const clip = { id: "title", type: "text", text: "Keep this title" }, f = beatFixture(t, clip);
  assert.deepEqual(f.field("Beat effect").children.map(option => option.value), ["text.opacity", "text.scale"]);
  f.set("Beat effect", "text.scale", "change");
  assert.equal(f.field("Base value").min, "0.25"); assert.equal(f.field("Base value").max, "3");
  f.prepare(); assert.equal(f.commands[0].clip_id, "title");
  assert.equal(f.commands[0].patch.beat_reactors[0].targets[0].property, "text.scale");
  const visual = { id: "visual", type: "image", beat_sources: [{ id: "tempo", mode: "manual_bpm", bpm: 100 }],
    beat_reactors: [{ id: "zoom", scope: "clip", source_id: "tempo", targets: [{ property: "transform.scale" }] }] };
  f.redraw(visual, {}, { timeline: { clips: [visual] } });
  assert.equal(f.field("Combine").value, "multiply"); f.prepare();
  assert.equal(f.commands[1].patch.beat_reactors[0].targets[0].mix_mode, "multiply");
  assert.equal(clip.text, "Keep this title");
});

test("RGB jitter exposes its supported fixed pulse with editable timing and rejects tampering", t => {
  const clip = beatClip(), f = beatFixture(t, clip);
  f.set("Beat binding", "new", "change"); f.set("Response intensity", "1.4");
  f.set("Beat effect", "rgb_jitter.strength", "change");
  for (const label of ["Base value", "Beat amount", "Minimum value", "Maximum value"]) assert.equal(f.field(label).disabled, true);
  assert.equal(f.field("Response intensity").disabled, true);
  assert.equal(f.field("Response intensity").value, "1");
  assert.equal(f.field("Attack (s)").disabled, false);
  assert.match(f.panel.element.textContent, /fixed 20 px horizontal/);
  f.set("Attack (s)", "0.1"); f.prepare();
  assert.deepEqual(f.commands[0].patch.beat_reactors.at(-1).targets[0],
    { property: "rgb_jitter.strength", base: 0, amount: 1.1, min: 0, max: 1.7, mix_mode: "override" });
  f.set("Maximum value", "1.8"); f.prepare();
  assert.equal(f.commands.length, 1); assert.match(f.panel.element.textContent, /fixed donor pulse/);
  f.set("Maximum value", "1.7"); f.set("Response intensity", "0.5"); f.prepare();
  assert.equal(f.commands.length, 1); assert.match(f.panel.element.textContent, /intensity 1/);
  f.set("Beat effect", "light_flash.strength", "change");
  assert.equal(f.field("Response intensity").value, "1.4"); assert.equal(f.field("Response intensity").disabled, false);
  f.set("Beat effect", "strobe.strength", "change");
  assert.equal(f.field("Maximum value").disabled, false);
});

test("manual beat drafts retain invalid values and reject unsupported numeric combinations before preparing", t => {
  const f = beatFixture(t, { id: "clip", type: "image" });
  for (const [label, value] of [["Tempo (BPM)", ""], ["Tempo (BPM)", "321"], ["Response intensity", "2.1"],
    ["Beat amount", "-2.1"], ["Attack (s)", "0"], ["Beat offset (s)", "Infinity"]]) {
    const previous = f.field(label).value; f.set(label, value); f.prepare();
    assert.equal(f.commands.length, 0); assert.equal(f.field(label).value, value);
    f.set(label, previous);
  }
  f.set("Minimum value", "1.8"); f.set("Maximum value", "1.2"); f.prepare();
  assert.equal(f.commands.length, 0); assert.match(f.panel.element.textContent, /must not exceed/);
  f.set("Minimum value", "0"); f.prepare(); assert.equal(f.commands.length, 1);
});

test("manual beat drafts survive clip switches and block stale array overwrite until explicit reload", t => {
  const clip = beatClip(), f = beatFixture(t, clip);
  f.panel.element.open = true; f.set("Beat amount", "0.55");
  f.redraw({ id: "other", type: "image" }, {}); f.redraw();
  assert.equal(f.panel.element.open, true); assert.equal(f.field("Beat amount").value, "0.55");
  const changed = { ...clip, beat_sources: [...clip.beat_sources, { id: "added", mode: "manual_bpm", bpm: 80 }] };
  f.redraw(changed); assert.match(f.panel.element.textContent, /Beat data changed/);
  assert.equal(f.find(node => node.tagName === "button" && node.textContent === "Prepare beat effect"), undefined);
  f.click("Reload beat data"); assert.equal(f.state.dirty, false); assert.equal(f.field("Beat amount").value, "1.3");
});

test("manual beat controls preserve legacy containers and reject source exhaustion without effects", t => {
  const clip = { id: "clip", type: "image" }, f = beatFixture(t, clip, { timeline: {
    beat_sources: Array.from({ length: 16 }, (_, index) => ({ id: `occupied-${index}` })), tracks: [], clips: [clip]
  } });
  f.prepare(); assert.equal(f.commands.length, 0); assert.match(f.panel.element.textContent, /maximum 16 beat sources/);
  f.redraw({ id: "legacy", type: "image", beat_sources: null }, {});
  assert.match(f.panel.element.textContent, /legacy beat data/);
  assert.equal(f.find(node => node.tagName === "button" && node.textContent === "Prepare beat effect"), undefined);
});

test("manual beat controls leave analyzed-only filters and animated saved targets unchanged", t => {
  const clip = beatClip();
  const strong = structuredClone(clip.beat_reactors[0]); strong.id = "strong"; strong.triggers.beat_filter = "strong";
  const threshold = structuredClone(clip.beat_reactors[0]); threshold.id = "threshold"; threshold.triggers.min_strength = 0.1;
  const animated = structuredClone(clip.beat_reactors[0]); animated.id = "animated"; animated.targets[0].base = { expression: "t" };
  clip.beat_reactors.push(strong, threshold, animated);
  const before = structuredClone(clip), f = beatFixture(t, clip);
  assert.deepEqual(f.field("Beat binding").children.map(option => option.value), ["0", "new"]);
  assert.deepEqual(f.field("Beat filter").children.map(option => option.value), ["all", "downbeat", "bar"]);
  assert.equal(f.find(node => node.attributes.get("aria-label") === "Minimum beat strength"), undefined);
  assert.match(f.panel.element.textContent, /Strength filtering needs analyzed audio/);
  f.set("Beat binding", "new", "change"); f.prepare();
  assert.equal(f.commands.length, 1);
  assert.deepEqual(f.commands[0].patch.beat_reactors.slice(0, 5), before.beat_reactors);
  assert.equal(f.commands[0].patch.beat_reactors[5].triggers.min_strength, 0);
  assert.deepEqual(clip, before);
});

const trackProject = () => ({ timeline: { tracks: [{ track: 0, type: "video" }, { track: 1, type: "audio", name: "Music" }],
  clips: [{ id: "visual", type: "image", track: 0 },
    { id: "music-a", type: "audio", track: 1, media_id: "audio-a", timeline_start: 2, in_time: 0.5, duration: 2 },
    { id: "music-b", type: "audio", track: 1, media_id: "audio-b", timeline_start: 6, in_time: 1, duration: 2 }],
  beat_sources: [{ id: "keep", mode: "manual_bpm", bpm: 100 }], beat_reactors: [], transitions: [], preserved: { keep: true }
} });

test("track events editor prepares exact reviewed source arrays and preserves other timeline content", t => {
  const project = trackProject(), before = structuredClone(project);
  const f = beatFixture(t, project.timeline.clips[0], project, {}, createTrackBeatInspector);
  f.prepare = () => f.click("Prepare track events");
  f.prepare(); assert.equal(f.commands.length, 0);
  const alert = f.find(node => node.attributes.get("role") === "alert"); assert.equal(alert.hidden, false);
  for (const [index, clip] of project.timeline.clips.slice(1).entries()) {
    f.set(`Beat map for ${clip.id}`, `sha256:${String(index + 1).repeat(64)}`);
    f.set(`Analysis receipt for ${clip.id}`, `sha256:${String(index + 3).repeat(64)}`);
  }
  assert.equal(alert.hidden, true, "correcting input clears the prior validation error");
  f.set("Track beat offset (s)", "-0.15"); f.prepare();
  assert.equal(f.commands.length, 1);
  const command = f.commands[0]; assert.equal(command.type, "replace_timeline");
  assert.deepEqual(command.timeline.clips, before.timeline.clips);
  assert.deepEqual(command.timeline.preserved, before.timeline.preserved);
  assert.deepEqual(command.timeline.beat_sources[0], before.timeline.beat_sources[0]);
  assert.deepEqual(command.timeline.beat_sources[1], { id: "track-events-1", mode: "audio_track", audio_track: 1, offset: -0.15,
    attachments: [{ audio_clip_id: "music-a", beat_map_artifact_id: `sha256:${"1".repeat(64)}`, processing_receipt_artifact_id: `sha256:${"3".repeat(64)}` },
      { audio_clip_id: "music-b", beat_map_artifact_id: `sha256:${"2".repeat(64)}`, processing_receipt_artifact_id: `sha256:${"4".repeat(64)}` }] });
  assert.deepEqual(project, before);
  const saved = { timeline: command.timeline };
  f.redraw(project.timeline.clips[0], {}, saved);
  assert.equal(f.field("Source ID").disabled, true);
  assert.equal(f.field("Beat map for music-b").value, `sha256:${"2".repeat(64)}`);
});

test("track event drafts survive redraw, reject stale coverage, and make empty track behavior explicit", t => {
  const project = trackProject(), state = {}, clip = project.timeline.clips[0];
  const f = beatFixture(t, clip, project, state, createTrackBeatInspector);
  f.panel.element.open = true; f.set("Track beat offset (s)", "0.3"); f.redraw();
  assert.equal(f.field("Track beat offset (s)").value, "0.3"); assert.equal(f.panel.element.open, true);
  const changed = structuredClone(project); changed.timeline.clips.pop();
  f.redraw(clip, state, changed); assert.match(f.panel.element.textContent, /Track or beat data changed/);
  assert.equal(f.find(node => node.textContent === "Prepare track events"), undefined);
  f.click("Reload track events");
  const empty = structuredClone(project); empty.timeline.clips = [clip];
  f.redraw(clip, {}, empty); assert.match(f.panel.element.textContent, /valid empty track/);
  f.click("Prepare track events"); assert.deepEqual(f.commands.at(-1).timeline.beat_sources[1].attachments, []);
  const pending = structuredClone(project); pending.timeline.clips[1].placeholder = { state: "pending" };
  f.redraw(clip, {}, pending);
  assert.equal(f.find(node => node.tagName === "button" && node.textContent === "Prepare track events").disabled, true);
});

test("beat effects use saved track events with analyzed-only controls and preserve manual sources", t => {
  const project = trackProject(), clip = project.timeline.clips[0];
  project.timeline.beat_sources.push({ id: "track-events", mode: "audio_track", audio_track: 1, attachments: [] });
  const f = beatFixture(t, clip, project);
  f.set("Beat source", "track:track-events", "change");
  assert.equal(f.find(node => node.attributes.get("aria-label") === "Tempo (BPM)"), undefined);
  assert.deepEqual(f.field("Beat division").children.map(option => option.value), ["beat", "two_beats", "bar"]);
  f.set("Beat filter", "strong", "change"); f.set("Minimum beat strength", "0.4"); f.prepare();
  assert.equal(f.commands.length, 1);
  assert.deepEqual(f.commands[0].patch.beat_sources, []);
  assert.equal(f.commands[0].patch.beat_reactors[0].source_id, "track-events");
  assert.equal(f.commands[0].patch.beat_reactors[0].triggers.min_strength, 0.4);
  assert.equal(f.field("Enable beat binding").className, "");
});


test("background pulse controls preserve the timeline and prepare reviewed numeric edits", t => {
  const clip = { id: "visual", type: "image", effects: [{ type: "glow", strength: 0.3 }] };
  const project = { timeline: { tracks: [{ track: 0 }], clips: [clip], transitions: [],
    background: { color: "#203040", opacity: 0.6 }, beat_sources: [], beat_reactors: [] } };
  const before = structuredClone(project);
  const f = beatFixture(t, clip, project, {}, createBackgroundBeatInspector);
  assert.equal(f.panel.element.open, false);
  assert.match(f.panel.element.textContent, /do not change transparency/);
  assert.match(f.panel.element.textContent, /first enabled binding/);
  f.set("Background pulse", "background.pattern_opacity", "change");
  f.set("Beat offset (s)", "0.4"); f.set("Beat amount", "0.8");
  f.click("Prepare background pulse");
  assert.equal(f.commands.length, 1);
  const command = f.commands[0];
  assert.equal(command.type, "replace_timeline");
  assert.deepEqual(command.timeline.clips, before.timeline.clips);
  assert.deepEqual(command.timeline.background, before.timeline.background);
  assert.deepEqual(project, before, "preparing a command cannot mutate the saved project");
  assert.equal(command.timeline.beat_sources[0].offset, 0.4);
  assert.equal(command.timeline.beat_reactors[0].scope, "background");
  assert.equal(command.timeline.beat_reactors[0].targets[0].property, "background.pattern_opacity");
  assert.equal(command.timeline.beat_reactors[0].targets[0].amount, 0.8);
  f.set("Maximum value", "1.1"); f.click("Prepare background pulse");
  assert.equal(f.commands.length, 1); assert.match(f.panel.element.textContent, /between 0 and 1/);
});

test("background pulse drafts survive redraw and refuse changed source data", t => {
  const clip = { id: "visual", type: "image" };
  const project = { timeline: { tracks: [], clips: [clip], beat_sources: [], beat_reactors: [] } };
  const f = beatFixture(t, clip, project, {}, createBackgroundBeatInspector);
  f.panel.element.open = true; f.set("Beat amount", "0.4"); f.redraw();
  assert.equal(f.panel.element.open, true); assert.equal(f.field("Beat amount").value, "0.4");
  const changed = structuredClone(project);
  changed.timeline.beat_sources.push({ id: "elsewhere", mode: "manual_bpm", bpm: 90 });
  f.redraw(clip, f.state, changed);
  assert.match(f.panel.element.textContent, /Your draft is retained/);
  assert.equal(f.find(node => node.tagName === "button" && node.textContent === "Prepare background pulse"), undefined);
});

test("background pulse selects verified timeline audio and preserves repeated order on removal", t => {
  const clip = { id: "visual", type: "image" };
  const binding = index => ({ id: `background-${index}`, scope: "background", source_id: "track-events",
    targets: [{ property: "background.opacity", base: 0, amount: 0.5, min: 0, max: 1 }] });
  const project = { timeline: { tracks: [], clips: [clip],
    beat_sources: [{ id: "track-events", mode: "audio_track", audio_track: 1, attachments: [] }],
    beat_reactors: [binding(0), binding(1)] } };
  const f = beatFixture(t, clip, project, {}, createBackgroundBeatInspector);
  f.set("Beat binding", "1", "change"); f.set("Beat amount", "0.7");
  f.click("Prepare background pulse");
  assert.deepEqual(f.commands[0].timeline.beat_sources, project.timeline.beat_sources);
  assert.deepEqual(f.commands[0].timeline.beat_reactors[0], project.timeline.beat_reactors[0]);
  assert.equal(f.commands[0].timeline.beat_reactors[1].targets[0].amount, 0.7);
  f.click("Prepare binding removal");
  assert.deepEqual(f.commands[1].timeline.beat_reactors, [project.timeline.beat_reactors[0]]);
});

test("background inspector preserves timeline data, drafts and reviewed numeric curves", t => {
  const project = { timeline: { clips: [{ id: "image", type: "image", duration: 2 }], tracks: [{ track: 0 }],
    background: { color: "#123456", opacity: 0.5, grain: 0.1, preserved: "metadata" }, beat_sources: [{ id: "keep" }] } };
  const before = structuredClone(project);
  const f = beatFixture(t, undefined, project, {}, createBackgroundInspector);
  f.set("Pattern", "dots", "change"); f.set("Motion", "slow_drift", "change"); f.set("Motion speed", "0.8");
  const enabled = f.field("Animate pattern opacity"); enabled.checked = true; enabled.dispatch("change");
  f.set("Pattern point 1 value", "0"); f.set("Pattern point 2 value", "0.5");
  f.redraw(); assert.equal(f.field("Motion speed").value, "0.8");
  f.click("Prepare background");
  assert.equal(f.commands.length, 1);
  const command = f.commands[0];
  assert.equal(command.type, "replace_timeline");
  assert.equal(command.timeline.background.pattern, "dots");
  assert.equal(command.timeline.background.speed, .8);
  assert.equal(command.timeline.background.preserved, "metadata");
  assert.deepEqual(command.timeline.background.keyframes, [{ property: "background.pattern_opacity", points: [
    { time: 0, value: 0, ease: "linear" }, { time: 2, value: .5, ease: "linear" }] }]);
  assert.deepEqual(command.timeline.clips, before.timeline.clips);
  assert.deepEqual(command.timeline.beat_sources, before.timeline.beat_sources);
  assert.deepEqual(project, before);
  f.set("Motion speed", ""); f.click("Prepare background"); assert.equal(f.commands.length, 1);
  f.set("Motion speed", "0.4"); f.set("Pattern point 2 time", "0.0001");
  f.click("Prepare background"); assert.equal(f.commands.length, 1);
  f.redraw(undefined, f.state, { timeline: { ...project.timeline, background: { color: "#abcdef" } } });
  assert.equal(f.find(node => node.tagName === "button" && node.textContent === "Prepare background"), undefined);
  f.click("Reload background"); assert.equal(f.field("Background color").value, "#abcdef");
});

test("background curves follow subsecond timeline duration and preserve unsupported saved data", t => {
  const project = { timeline: { clips: [{ type: "image", duration: .25 }], background: {} } };
  const f = beatFixture(t, undefined, project, {}, createBackgroundInspector);
  const enabled = f.field("Animate background opacity"); enabled.checked = true; enabled.dispatch("change");
  assert.equal(f.field("Background point 2 time").value, "0.25");
  f.click("Prepare background"); assert.equal(f.commands[0].timeline.background.keyframes[0].points[1].time, .25);
  const unsupported = { timeline: { ...project.timeline, background: { keyframes: [{ property: "future", points: [] }] } } };
  f.redraw(undefined, {}, unsupported);
  assert.equal(f.find(node => node.tagName === "button" && node.textContent === "Prepare background"), undefined);
});


test("texture controls edit exact instances, preserve drafts and keep the key last", t => {
  const clip = { id: "visual", type: "video", effects: [
    { type: "scanlines", strength: 2, metadata: { keep: true } },
    { type: "SCANLINES", line_opacity: 0.4 }, { type: "key_color", color: "#00ff00" }
  ] };
  const original = structuredClone(clip);
  const f = beatFixture(t, clip, undefined, {}, createTextureEffectInspector);
  assert.equal(f.panel.element.open, false);
  assert.equal(f.field("Line opacity").value, "0.32");
  f.set("Visual effect", "1", "change");
  f.set("Scroll speed", "-12"); f.redraw();
  assert.equal(f.field("Scroll speed").value, "-12");
  f.click("Prepare effect");
  assert.deepEqual(f.commands[0].patch.effects[0], original.effects[0]);
  assert.equal(f.commands[0].patch.effects[1].scroll_speed, -12);
  assert.deepEqual(f.commands[0].patch.effects[2], original.effects[2]);
  f.set("Visual effect", "new:echo_trails", "change");
  f.set("Trail style", "ghost", "change"); f.set("Trail frames", "7"); f.click("Prepare effect");
  assert.equal(f.commands[1].patch.effects[2].type, "echo_trails");
  assert.equal(f.commands[1].patch.effects[2].trail_mode, "ghost");
  assert.equal(f.commands[1].patch.effects[2].frames, 7);
  assert.deepEqual(f.commands[1].patch.effects[3], original.effects[2]);
  assert.deepEqual(clip, original);
});

test("texture controls reject invalid ranges and stale saved effects", t => {
  const clip = { id: "visual", type: "image", effects: [] };
  const f = beatFixture(t, clip, undefined, {}, createTextureEffectInspector);
  f.set("Visual effect", "new:rgb_jitter", "change");
  f.set("Pulse fraction", ""); f.click("Prepare effect"); assert.equal(f.commands.length, 0);
  assert.equal(f.find(node => node.attributes.get("role") === "alert").hidden, false);
  f.set("Pulse fraction", "0.4"); f.set("Edges", "1", "change"); f.click("Prepare effect");
  assert.equal(f.commands[0].patch.effects[0].edge_wrap, 1);
  f.redraw({ ...clip, effects: [{ type: "grain", strength: 0.4 }] });
  assert.match(f.panel.element.textContent, /effects changed/);
  assert.equal(f.find(node => node.attributes.get("aria-label") === "Visual effect"), undefined);
  f.click("Reload effects");
  assert.equal(f.state.dirty, false);
  assert.equal(f.field("Visual effect").value, "0");
});


test("strobe controls retain automatic peak and allow restoring it on saved effects", t => {
  const clip = { id: "visual", type: "image", effects: [] };
  const f = beatFixture(t, clip, undefined, {}, createTextureEffectInspector);
  f.set("Visual effect", "new:strobe", "change");
  f.set("Flash style", "black", "change"); f.click("Prepare effect");
  assert.equal(f.commands[0].patch.effects[0].flash_mode, "black");
  assert.equal(Object.hasOwn(f.commands[0].patch.effects[0], "high_brightness"), false);
  f.redraw({ ...clip, effects: [{ type: "strobe", high_brightness: 0.6, note: "keep" }] }, {});
  f.set("Peak brightness", ""); f.set("Flash color", "#123456"); f.click("Prepare effect");
  assert.equal(Object.hasOwn(f.commands[1].patch.effects[0], "high_brightness"), false);
  assert.equal(f.commands[1].patch.effects[0].flash_color, "#123456");
  assert.equal(f.commands[1].patch.effects[0].note, "keep");
  f.set("Peak brightness", "1"); f.click("Prepare effect"); assert.equal(f.commands.length, 2);
});


test("camera controls derive omitted zoom and preserve manual easing and trail drafts", t => {
  const clip = { id: "visual", type: "image", effects: [{ type: "camera_pan_right", strength: 2, marker: "keep" }] };
  const f = beatFixture(t, clip, undefined, {}, createTextureEffectInspector);
  assert.ok(Math.abs(Number(f.field("Zoom amount").value) - .24) < 1e-10);
  f.set("Zoom amount", "0.3"); f.set("Easing", "ease_out", "change"); f.set("Motion trails", "0.6");
  f.redraw(); f.click("Prepare effect");
  assert.deepEqual(f.commands[0].patch.effects[0], { ...clip.effects[0], enabled: true,
    zoom: .3, center_x: .5, center_y: .5, smear: .6, easing: "ease_out" });
});

test("grade controls preserve strength-derived adjustments and exact saved instances", t => {
  const clip = { id: "visual", type: "video", effects: [
    { type: "cinematic", strength: 1.7, marker: "keep" },
    { type: "cinematic", strength: 0.4, brightness: 0.1, metadata: { id: 2 } },
    { type: "key_color", color: "#00ff00" }
  ] };
  const original = structuredClone(clip);
  const f = beatFixture(t, clip, undefined, {}, createTextureEffectInspector);
  assert.equal(f.field("Brightness").value, "");
  assert.equal(f.field("Contrast").value, "");
  f.click("Prepare effect");
  assert.deepEqual(f.commands[0].patch.effects[0], { ...original.effects[0], enabled: true });
  f.set("Visual effect", "1", "change"); f.set("Brightness", ""); f.set("Saturation", "0.3");
  f.redraw(); assert.equal(f.field("Saturation").value, "0.3"); f.click("Prepare effect");
  assert.deepEqual(f.commands[1].patch.effects[1], { type: "cinematic", strength: .4,
    saturation: .3, enabled: true, metadata: { id: 2 } });
  assert.deepEqual(f.commands[1].patch.effects[0], original.effects[0]);
  assert.deepEqual(f.commands[1].patch.effects[2], original.effects[2]);
  f.set("Saturation", "4.1"); f.click("Prepare effect"); assert.equal(f.commands.length, 2);
  assert.deepEqual(clip, original);
});

test("visual controls retain blur modes and independently edit grain switches", t => {
  const clip = { id: "visual", type: "image", effects: [
    { type: "grain", strength: 1.5, uniform: 0, temporal: 1, marker: "retained" },
    { type: "key_color", color: "#00ff00" }
  ] };
  const f = beatFixture(t, clip, undefined, {}, createTextureEffectInspector);
  assert.equal(f.field("Noise amount").value, "");
  assert.equal(f.field("Uniform noise").checked, false);
  f.field("Change each frame").checked = false; f.field("Change each frame").dispatch("change");
  f.set("Seed", "42"); f.redraw(); f.click("Prepare effect");
  assert.equal(f.commands[0].patch.effects[0].temporal, 0);
  assert.equal(f.commands[0].patch.effects[0].uniform, 0);
  assert.equal(f.commands[0].patch.effects[0].seed, 42);
  assert.equal(Object.hasOwn(f.commands[0].patch.effects[0], "noise"), false);
  assert.equal(f.commands[0].patch.effects[0].marker, "retained");
  f.set("Visual effect", "new:blur", "change"); f.set("Blur style", "radial", "change");
  f.set("Horizontal center", "0.2"); f.set("Radius", "33");
  f.click("Prepare effect"); assert.equal(f.commands.length, 1);
  f.set("Radius", "6"); f.redraw(); f.click("Prepare effect");
  assert.equal(f.commands[1].patch.effects[1].blur_mode, "radial");
  assert.equal(f.commands[1].patch.effects[1].center_x, .2);
  assert.equal(f.commands[1].patch.effects[2].type, "key_color");
  f.set("Visual effect", "new:grayscale", "change"); f.click("Prepare effect");
  assert.deepEqual(f.commands[2].patch.effects[1], { type: "grayscale", enabled: true });
});


test("effect animation uses rate and zoom limits with exact identity", t => {
  const clip = { id: "visual", type: "image", duration: 1, effects: [
    { type: "strobe", effect_id: "first" }, { type: "strobe", effect_id: "second" }] };
  const f = beatFixture(t, clip, undefined, {}, createEffectAnimationInspector);
  f.set("Animated effect", "effects:1", "change"); f.set("Flash rate 1", "0.4");
  f.click("Prepare animation"); assert.equal(f.commands.length, 0);
  f.set("Flash rate 1", "2"); f.set("Flash rate 2", "12"); f.click("Prepare animation");
  assert.equal(f.commands[0].patch.keyframes[0].property, "strobe.rate");
  assert.equal(f.commands[0].patch.keyframes[0].effect_id, "second");
  assert.equal(f.commands[0].patch.keyframes[0].points[1].value, 12);
  f.set("Animated effect", "new:zoom_blur", "change"); f.set("Zoom 2", "0.6");
  f.click("Prepare animation"); assert.equal(f.commands.length, 1);
  f.set("Zoom 2", "0.4"); f.click("Prepare animation");
  assert.equal(f.commands[1].patch.keyframes[0].property, "zoom_blur.zoom");
  assert.equal(f.commands[1].patch.keyframes[0].points[1].value, .4);
  f.set("Animated effect", "new:glow", "change"); f.set("Intensity 2", "2.1");
  f.click("Prepare animation"); assert.equal(f.commands.length, 2);
  f.set("Intensity 2", "1.4"); f.click("Prepare animation");
  assert.equal(f.commands[2].patch.keyframes[0].property, "glow.glow_intensity");
  assert.equal(f.commands[2].patch.keyframes[0].points[1].value, 1.4);
});

test("chromatic animation preserves a saved curve while adding angle and strength", t => {
  const saved = { property: "chromatic_aberration.offset", effect_id: "split",
    points: [{ time: 0, value: 0, ease: "hold" }, { time: 1, value: 8, ease: "hold" }] };
  const clip = { id: "visual", type: "image", duration: 1,
    effects: [{ type: "chromatic_aberration", effect_id: "split", offset: 8 }], keyframes: [saved] };
  const f = beatFixture(t, clip, undefined, {}, createEffectAnimationInspector);
  f.set("Animation parameter", "angle", "change");
  f.set("Angle 2", "180"); f.click("Prepare animation");
  assert.equal(f.commands.length, 1);
  assert.deepEqual(f.commands[0].patch.keyframes[0], saved);
  assert.equal(f.commands[0].patch.keyframes[1].property, "chromatic_aberration.angle");
  assert.equal(f.commands[0].patch.keyframes[1].effect_id, "split");
  const updated = { ...clip, keyframes: f.commands[0].patch.keyframes };
  f.redraw(updated, {}); f.set("Animation parameter", "strength", "change");
  f.click("Prepare animation");
  assert.equal(f.commands.length, 2);
  assert.deepEqual(f.commands[1].patch.keyframes.slice(0, 2), updated.keyframes);
  assert.equal(f.commands[1].patch.keyframes[2].property, "chromatic_aberration.strength");
  assert.deepEqual(clip.keyframes, [saved]);
});

test("donor effect strength curves use exact saved effect identity", t => {
  for (const type of ["strobe", "zoom_blur", "glow", "camera_push_in", "camera_push_out", "camera_shake",
    "blur", "grain", "pixelate", "glitch", "vhs_damage", "rgb_jitter", "echo_trails"]) {
    const clip = { id: `visual-${type}`, type: "image", duration: 1,
      effects: [{ type, effect_id: `${type}-1`, strength: 1 }], keyframes: [] };
    const f = beatFixture(t, clip, undefined, {}, createEffectAnimationInspector);
    if (["strobe", "zoom_blur", "glow"].includes(type)) f.set("Animation parameter", "strength", "change");
    f.set("Strength 2", "2.1"); f.click("Prepare animation");
    assert.equal(f.commands.length, 0);
    f.set("Strength 2", "1.5"); f.click("Prepare animation");
    assert.equal(f.commands.length, 1);
    assert.equal(f.commands[0].patch.keyframes[0].property, `${type}.strength`);
    assert.equal(f.commands[0].patch.keyframes[0].effect_id, `${type}-1`);
    assert.deepEqual(f.commands[0].patch.effects, clip.effects);
  }
});

test("grade animation exposes bounded curves and inserts before an active color key", t => {
  for (const type of ["brightness_contrast", "exposure", "saturate", "hue_shift"]) {
    const clip = { id: `visual-${type}`, type: "image", duration: 1,
      effects: [{ type: "key_color", color: "#00ff00", note: "preserve" }] };
    const before = structuredClone(clip);
    const f = beatFixture(t, clip, undefined, {}, createEffectAnimationInspector);
    f.set("Animated effect", `new:${type}`, "change");
    f.set("Strength 2", "2.01"); f.click("Prepare animation");
    assert.equal(f.commands.length, 0);
    f.set("Strength 2", "1.5"); f.click("Prepare animation");
    assert.equal(f.commands.length, 1);
    const patch = f.commands[0].patch;
    assert.equal(patch.effects[0].type, type);
    assert.deepEqual(patch.effects[1], before.effects[0]);
    assert.equal(patch.keyframes[0].property, `${type}.strength`);
    assert.equal(patch.keyframes[0].effect_id, patch.effects[0].effect_id);
    assert.equal(patch.keyframes[0].points[0].value, type === "saturate" ? 0 : 1);
    assert.deepEqual(clip, before);
  }
});

test("effect animation explains unsupported color-key combinations before preparation", t => {
  const keyed = { id: "keyed", type: "image", duration: 1, effects: [{ type: "key_color" }] };
  const f = beatFixture(t, keyed, undefined, {}, createEffectAnimationInspector);
  f.set("Animated effect", "new:light_flash", "change");
  f.click("Prepare animation"); assert.equal(f.commands.length, 0);
  const inherited = { id: "inherited", type: "image", duration: 1, track_effects: [{ type: "key_color" }] };
  const g = beatFixture(t, inherited, undefined, {}, createEffectAnimationInspector);
  g.set("Animated effect", "new:exposure", "change");
  g.click("Prepare animation"); assert.equal(g.commands.length, 0);
});

test("optional VME render readiness gates unreadable saved renders as a known outage", async () => {
  const reason = "VME project rendering is blocked: vme.render.saved_operations_unreadable";
  const apiClient = {
    async discover() {
      return {
        capabilities: [{
          capability_id: "vme.render",
          authorized: true,
          status: { availability: "degraded", lifecycle_state: "blocked", accepts_requests: false, reason }
        }]
      };
    }
  };
  const client = { async renderCapabilities() { throw new Error("must not be read"); } };
  assert.deepEqual(await readOptionalRenderCapabilities(apiClient, client), {
    available: false,
    capabilities: null,
    reason
  });
});

test("VME transition count includes both legacy transitions and transition_pairs", () => {
  assert.equal(projectTransitionCount({ transitions: [], transition_pairs: [] }), 0);
  assert.equal(
    projectTransitionCount({
      transitions: [],
      transition_pairs: [
        { from_clip_id: "shot-1", to_clip_id: "shot-2", type: "dissolve", duration: 0.9 },
        { from_clip_id: "shot-2", to_clip_id: "shot-3", type: "dissolve", duration: 0.9 },
        { from_clip_id: "shot-3", to_clip_id: "shot-4", type: "dissolve", duration: 1.0 }
      ]
    }),
    3
  );
  assert.equal(
    projectTransitionCount({
      transitions: [{ id: "t-1", type: "fade", duration: 0.5 }],
      transition_pairs: [{ from_clip_id: "shot-1", to_clip_id: "shot-2", type: "dissolve", duration: 0.9 }]
    }),
    2
  );
});

test("VME media handoff filters out non-media artifacts such as JSON render reports", () => {
  assert.equal(isVmeImportableMediaType("video/mp4"), true);
  assert.equal(isVmeImportableMediaType("audio/mpeg"), true);
  assert.equal(isVmeImportableMediaType("image/png"), true);
  assert.equal(isVmeImportableMediaType("IMAGE/WEBP"), true);
  assert.equal(isVmeImportableMediaType("application/json"), false);
  assert.equal(isVmeImportableMediaType("text/plain"), false);
  assert.equal(isVmeImportableMediaType(""), false);
  assert.equal(isVmeImportableMediaType(null), false);
});

test("timelineExtent prefers trimmed out_time over stale duration matching clipTiming", () => {
  const project = {
    timeline: {
      clips: [
        { id: "trimmed-video", track: 0, timeline_start: 2, in_time: 1, out_time: 4, duration: 10 },
        { id: "still-image", track: 0, timeline_start: 5, duration: 2.5 }
      ]
    }
  };
  assert.equal(timelineExtent(project), 7.5);
  assert.equal(timelineExtent({ timeline: { clips: [{ timeline_start: 1, in_time: 0.5, out_time: 2.5, duration: 9 }] } }), 3);
});
