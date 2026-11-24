import assert from "node:assert/strict";
import test from "node:test";
import {
  createCreativeWorkspaceRenderers, loadSpeechWorkspaceData, speechManageAvailability, speechModelStatus
} from "../../src/agent_rocko/ui/creative-workspaces.js";

const reason = "The versioned synthesis contract catalog is locally ready; runtime-backed management actions validate the private TTS gateway separately when invoked";
const runtimeControl = { managed_start_on_load: true, state: "stopped" };
const discovery = (state = "idle", authorized = true) => ({ capabilities: [{
  capability_id: "tts.manage", authorized,
  status: { availability: "degraded", lifecycle_state: state === "idle" ? "stopped" : state,
    accepts_requests: true, reason }
}] });
const catalog = { upstream: { models: { speecht5: {
  accepted_fields: [], required_fields: [], model_parameter_names: []
} }, auxiliaries: { whisper: { kind: "transcription_auxiliary" } }, field_contracts: {} } };

class Node {
  constructor(tag) { this.tagName = tag; this.children = []; this.listeners = new Map(); this.attributes = new Map(); this.dataset = {}; this.disabled = false; this._text = ""; }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map(child => child.textContent).join(""); }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this._text = ""; this.children = children; }
  setAttribute(name, value) { this.attributes.set(name, value); }
  addEventListener(name, listener) { this.listeners.set(name, listener); }
  click() { assert.equal(this.disabled, false, `Cannot click disabled ${this.textContent}`); this.listeners.get("click")?.(); }
}
const settle = () => new Promise(resolve => setImmediate(resolve));
function fixture(t, { state = "idle", apply, modelStatus, transcribe, devices = {}, refreshCatalog,
  readStatus, importOutput, dryRun, submit, readTranscriptionStatus, recoverTranscription, storage, speechCatalog = catalog } = {}) {
  const previous = { document: globalThis.document, Option: globalThis.Option };
  globalThis.document = {
    createElement: tag => new Node(tag),
    createTextNode: text => Object.assign(new Node("text"), { textContent: text })
  };
  globalThis.Option = class extends Node {
    constructor(text, value) { super("option"); this.textContent = text; this.value = value; }
  };
  const panel = new Node("main"), calls = [], notifications = [], errors = [], navigation = [];
  let currentState = state;
  let catalogReads = 0;
  const read = (name, value) => async () => { calls.push(name); return value; };
  const mount = createCreativeWorkspaceRenderers({
    panel: () => panel, storage, apiClient: { discover: async () => discovery(currentState) },
    ttsClient: {
      readCatalog: async () => {
        calls.push("catalog");
        if (++catalogReads > 1 && refreshCatalog) return refreshCatalog();
        return state === "idle" ? { ...speechCatalog, runtime_control: runtimeControl } : speechCatalog;
      }, readVoices: read("voices", { upstream: { voices: [] } }),
      readJobs: read("jobs", {}), readProjects: read("projects", {}),
      readModelVoices: read("modelVoices", { upstream: { voices: [] } }),
      connectGateway: async options => {
        calls.push({ connect: options });
        currentState = "running";
        return { upstream: { status: "ready", loads_weights: false } };
      },
      dryRun: async options => { calls.push({ dryRun: options }); return dryRun(options); },
      submit: async options => { calls.push({ submit: options }); return submit(options); },
      readDevices: read("devices", devices), readWorkers: read("workers", {}),
      transcribeArtifact: async options => { calls.push({ transcribe: options }); return transcribe(options); },
      readTranscriptionStatus: async (target, options) => { calls.push({ transcriptionStatus: target }); return readTranscriptionStatus(target, options); },
      recoverTranscription: async options => { calls.push({ recoverTranscription: options }); return recoverTranscription(options); },
      readSynthesisStatus: async operation => { calls.push({ status: operation }); return readStatus(); },
      importSynthesisArtifact: async (operation, kind) => { calls.push({ import: operation, kind }); return importOutput(); },
      readModelStatus: async options => {
        calls.push("status");
        return typeof modelStatus === "function" ? modelStatus(options) : modelStatus ?? { upstream: { models: {} } };
      },
      planModelLifecycle: async options => { calls.push({ plan: options }); return { status: "planned", plan: options }; },
      applyModelLifecycle: async options => {
        calls.push({ apply: options });
        const result = await (apply?.(options) ?? { upstream: { status: "loading", model: "speecht5" } });
        currentState = "running";
        return result;
      }
    },
    ttsLimits: { whisperSizes: ["base"], transcriptionTasks: ["transcribe", "translate"] }, omniClient: {}, comfyClient: {}, vmeClient: {},
    makeIdentity: prefix => `${prefix}-test`, notify: message => notifications.push(message),
    navigate: (...args) => navigation.push(args),
    reportError: (context, error) => errors.push({ context, error })
  }).speech();
  t.after(() => { mount.dispose(); Object.assign(globalThis, previous); });
  const find = predicate => { const visit = node => predicate(node) ? node : node.children.map(visit).find(Boolean); return visit(panel); };
  const button = label => { const result = find(node => node.tagName === "button" && node.textContent === label); assert.ok(result, `Missing button: ${label}`); return result; };
  return { panel, calls, notifications, errors, navigation, button, find, mount };
}

test("saved transcription hint survives refresh and recovery never resubmits inference", async t => {
  const source = `sha256:${"d".repeat(64)}`;
  const storage = { getItem: key => key.endsWith("last-transcription.v1") ? JSON.stringify({
    schema_version: 1, operation_id: "original-transcription", input_artifact_id: source
  }) : null, setItem() {} };
  const f = fixture(t, { state: "running", storage,
    transcribe: () => { throw new Error("Recovery must not transcribe"); },
    readTranscriptionStatus: async () => ({ private_state: "completed", result_retained: true }),
    recoverTranscription: async () => ({ transcription: { text: "Recovered words.", words: [] } }) });
  await settle();
  f.button("Jobs & transcription").click();
  assert.ok(f.find(node => node.value === "original-transcription"));
  f.button("Check transcription").click();
  await settle();
  assert.match(f.panel.textContent, /saved result is available/);
  f.button("Recover saved transcript").click();
  await settle();
  const recovered = f.calls.find(call => call.recoverTranscription).recoverTranscription;
  assert.equal(recovered.targetOperationId, "original-transcription");
  assert.equal(recovered.inputArtifactId, source);
  assert.equal(f.calls.filter(call => call.transcribe).length, 0);
  assert.match(f.panel.textContent, /Transcript readyRecovered words/);
});

test("managed idle discovery reads only catalog and rejects unauthorized access", async () => {
  const renamed = discovery();
  renamed.capabilities[0].status.reason = "Updated descriptive text";
  assert.equal(speechManageAvailability(renamed, runtimeControl).state, "idle");
  assert.equal(speechManageAvailability(renamed, runtimeControl).available, false);
  assert.throws(() => speechManageAvailability(discovery("idle", false), runtimeControl));
  const calls = [];
  const client = new Proxy({}, {
    get: (_, name) => async () => { calls.push(name); assert.equal(name, "readCatalog"); return { ...catalog, runtime_control: runtimeControl }; }
  });
  const result = await loadSpeechWorkspaceData({ discover: async () => renamed }, client);
  assert.deepEqual(calls, ["readCatalog"]);
  assert.equal(result.availability.state, "idle");
  assert.equal(result.voices, null);
  calls.length = 0;
  await assert.rejects(loadSpeechWorkspaceData({ discover: async () => discovery("idle", false) }, client));
  const denied = discovery();
  denied.capabilities[0].status.accepts_requests = false;
  await assert.rejects(loadSpeechWorkspaceData({ discover: async () => denied }, client));
  assert.deepEqual(calls, []);
});

test("idle device discovery can connect explicitly without loading weights", async t => {
  const f = fixture(t);
  await settle();
  f.button("Load a model").click();
  assert.deepEqual(f.calls, ["catalog"]);
  f.button("Connect to find devices").click();
  await settle();
  assert.equal(f.calls.filter(call => call.connect).length, 1);
  assert.equal(f.calls.filter(call => call.apply).length, 0);
  f.button("Refresh status").click();
  await settle();
  assert.ok(f.calls.includes("devices"));
});

test("absent or non-startable catalog controls preserve disabled behavior", async () => {
  for (const control of [undefined, { managed_start_on_load: false, state: "stopped" },
    { managed_start_on_load: true, state: "unknown" }, { managed_start_on_load: true, state: "running" }]) {
    const result = await loadSpeechWorkspaceData({ discover: async () => discovery() }, {
      readCatalog: async () => ({ ...catalog, ...(control ? { runtime_control: control } : {}) })
    });
    assert.equal(result.availability.state, "disabled");
    assert.equal(result.voices, null);
  }
  assert.throws(() => speechManageAvailability({ capabilities: [{
    capability_id: "tts.manage", authorized: true,
    status: { availability: "unavailable", lifecycle_state: "stopped", accepts_requests: true, reason }
  }] }, runtimeControl));
});

test("idle speech exposes reviewed manual load, shows progress and never starts on mount", async t => {
  let resolveLoad;
  const f = fixture(t, {
    apply: () => new Promise(resolve => { resolveLoad = resolve; }),
    modelStatus: { upstream: { models: { speecht5: { loaded: false, loads: [{ status: "error", error: "GPU memory exhausted", device: "cuda:0" }] } } } }
  });
  await settle();
  assert.deepEqual(f.calls, ["catalog"]);
  assert.match(f.panel.textContent, /Speech is idle/);
  f.button("Load a model").click();
  assert.deepEqual(f.calls, ["catalog"]);
  assert.equal(f.button("Load model").disabled, true);
  f.button("Review action").click();
  await settle();
  assert.equal(f.calls.filter(call => call.apply).length, 0);
  assert.equal(f.calls.find(call => call.plan).plan.model, "speecht5");
  f.button("Load model").click();
  await settle();
  assert.match(f.panel.textContent, /Starting the gateway and loading Speecht5/);
  assert.doesNotMatch(f.panel.textContent, /Speech is idle\./);
  assert.equal(f.button("Load model").disabled, true);
  const request = f.calls.find(call => call.apply).apply;
  assert.equal(request.model, "speecht5");
  assert.equal(request.wait, false);
  assert.equal(request.action, "load");
  resolveLoad({ upstream: { status: "loading", model: "speecht5" } });
  await settle();
  assert.match(f.panel.textContent, /Load requested for Speecht5/);
  assert.doesNotMatch(f.panel.textContent, /Speecht5 is ready/);
  assert.equal(f.button("Load model").disabled, true, "A new effect requires a new review");
  f.button("Refresh status").click();
  await settle();
  assert.match(f.panel.textContent, /Speecht5 failed to load: GPU memory exhausted/);
  assert.deepEqual(f.notifications, []);
  assert.deepEqual(f.errors, []);
});

test("precision selection is model-aware and invalidates a reviewed load", async t => {
  const f = fixture(t, { speechCatalog: {
    ...catalog, upstream: { ...catalog.upstream, models: {
      bark: catalog.upstream.models.speecht5, speecht5: catalog.upstream.models.speecht5
    } }, precision_options: { bark: ["auto", "fp16", "bf16", "fp32"], speecht5: ["auto"] }
  } });
  await settle();
  f.button("Load a model").click();
  const precision = f.find(node => node.tagName === "select" && node.children.some(c => c.value === "fp32"));
  assert.ok(precision);
  precision.value = "fp32"; precision.listeners.get("change")();
  f.button("Review action").click();
  await settle();
  assert.equal(f.calls.find(call => call.plan).plan.precision, "fp32");
  assert.equal(f.button("Load model").disabled, false);
  precision.value = "fp16"; precision.listeners.get("change")();
  assert.equal(f.button("Load model").disabled, true);
  const model = f.find(node => node.tagName === "select" && node.children.some(c => c.value === "bark"));
  model.value = "speecht5"; model.listeners.get("change")();
  f.button("Review action").click();
  await settle();
  assert.equal(f.calls.filter(call => call.plan).at(-1).plan.precision, "auto");
  assert.equal(f.calls.filter(call => call.apply).length, 0);
});

test("ready feedback matches the selected precision", () => {
  const status = { upstream: { models: { bark: { loaded: true,
    workers: [{ device: "cpu", status: "ready", precision: "fp16" }],
    loads: [{ device: "cpu", status: "error", precision: "fp32", error: "No memory" }]
  } } } };
  assert.match(speechModelStatus(status, "bark", "cpu", "fp32"), /failed.*No memory/);
  assert.match(speechModelStatus(status, "bark", "cpu", "fp16"), /is ready/);
  assert.match(speechModelStatus(status, "bark", "", "bf16"), /not loaded/);
});

test("idle Speech keeps an exact operation visible without issuing a status request", async t => {
  const f = fixture(t);
  await settle();
  f.button("Jobs & transcription").click();
  assert.match(f.panel.textContent, /Connect the gateway to inspect saved work without loading a model/);
  assert.equal(f.find(node => node.tagName === "button" && node.textContent === "Status"), undefined);
  const operation = f.find(node => node.tagName === "input" && node.maxLength === 160);
  operation.value = "tts-ui-operation-known";
  operation.listeners.get("input")();
  f.button("Synthesize").click();
  assert.match(f.panel.textContent, /tts-ui-operation-known/);
  assert.match(f.panel.textContent, /connect the speech service to check its status without loading a model/);
  assert.equal(f.button("Check status").disabled, true);
  f.button("Open operation").click();
  assert.equal(f.find(node => node.tagName === "input" && node.maxLength === 160).value,
    "tts-ui-operation-known");
  assert.deepEqual(f.calls, ["catalog"]);
});

test("idle Speech connects for saved status without loading a model", async t => {
  const f = fixture(t, { readStatus: () => ({ upstream: { status: "completed" } }) });
  await settle();
  f.button("Jobs & transcription").click();
  assert.equal(f.find(node => node.tagName === "button" && node.textContent === "Status"), undefined);
  f.button("Connect for status").click();
  await settle();
  await settle();
  assert.equal(f.calls.filter(call => call.connect).length, 1);
  assert.equal(f.calls.filter(call => call.apply).length, 0);
  assert.equal(f.button("Status").disabled, false);
  const operation = f.find(node => node.tagName === "input" && node.maxLength === 160);
  operation.value = "tts-ui-operation-known";
  operation.listeners.get("input")();
  f.button("Status").click();
  await settle();
  assert.deepEqual(f.calls.find(call => call.status), { status: "tts-ui-operation-known" });
  assert.deepEqual(f.errors, []);
});

test("failed gateway start remains inline and requires a new review before retry", async t => {
  const f = fixture(t, { apply: async () => { throw new Error("Private gateway failed to start"); } });
  await settle();
  f.button("Models & engine").click();
  f.button("Review action").click();
  await settle();
  f.button("Load model").click();
  await settle();
  assert.match(f.panel.textContent, /Private gateway failed to start/);
  assert.doesNotMatch(f.panel.textContent, /Starting the gateway/);
  assert.equal(f.button("Load model").disabled, true);
  assert.equal(f.errors.length, 1);
  assert.deepEqual(f.notifications, []);
});

test("Whisper has reviewed manual load and unload without becoming a synthesis engine", async t => {
  const f = fixture(t, { apply: async options => ({ upstream: {
    status: options.action === "load" ? "loaded" : "unloaded", model: options.model
  } }) });
  await settle();
  f.button("Models & engine").click();
  const runtimeSelect = () => f.find(node => node.tagName === "select" && node.children.some(child => child.value === "whisper"));
  const model = runtimeSelect();
  assert.ok(model);
  model.value = "whisper";
  model.listeners.get("change")();
  f.button("Review action").click();
  await settle();
  f.button("Load model").click();
  await settle();
  await settle();
  assert.equal(runtimeSelect().value, "whisper", "Reload retains the selected auxiliary");
  assert.match(f.panel.textContent, /Whisper is ready/);
  const action = f.find(node => node.tagName === "select" && node.children.some(child => child.value === "unload"));
  action.value = "unload";
  action.listeners.get("change")();
  const confirmation = f.find(node => node.tagName === "input");
  confirmation.value = "unload:whisper";
  confirmation.listeners.get("input")();
  f.button("Review action").click();
  await settle();
  f.button("Unload model").click();
  await settle();
  await settle();
  assert.deepEqual(f.calls.filter(call => call.apply).map(({ apply }) => [apply.action, apply.model]),
    [["load", "whisper"], ["unload", "whisper"]]);
  f.button("Synthesize").click();
  assert.equal(runtimeSelect(), undefined, "Whisper must not appear in synthesis choices");
  assert.deepEqual(f.errors, []);
});

test("speech status works during a pending load without aborting it or replacing its later result", async t => {
  let resolveLoad, resolveStatus, rejectStatus, loadSignal;
  const f = fixture(t, {
    apply: ({ signal }) => { loadSignal = signal; return new Promise(resolve => { resolveLoad = resolve; }); },
    modelStatus: () => new Promise((resolve, reject) => { resolveStatus = resolve; rejectStatus = reject; }),
  });
  await settle();
  f.button("Load a model").click();
  f.button("Review action").click();
  await settle();
  f.button("Load model").click();
  await settle();
  const pendingPanel = f.panel.children[0];
  f.mount.onProductState({ status: "ready", snapshot: { revision: 2 } });
  assert.equal(f.panel.children[0], pendingPanel, "Product status must retain the runtime tab and pending load");
  f.button("Refresh status").click();
  await settle();
  assert.equal(f.button("Refresh status").disabled, true);
  assert.equal(loadSignal.aborted, false);
  rejectStatus(new Error("The private TTS runtime is not ready"));
  await settle();
  assert.match(f.panel.textContent, /The private TTS runtime is not ready/);
  assert.equal(loadSignal.aborted, false);
  f.button("Refresh status").click();
  await settle();
  resolveLoad({ upstream: { status: "loaded", model: "speecht5" } });
  await settle();
  resolveStatus({ upstream: { models: { speecht5: { loads: [{ status: "error", error: "stale observation" }] } } } });
  await settle();
  assert.match(f.panel.textContent, /Speecht5 is ready/);
  assert.doesNotMatch(f.panel.textContent, /The private TTS runtime is not ready/);
  assert.doesNotMatch(f.panel.textContent, /stale observation/);
  assert.equal(f.calls.filter(call => call.apply).length, 1);
  assert.equal(f.button("Refresh status").disabled, false);
  assert.equal(f.errors.length, 1);
  assert.match(f.errors[0].error.message, /The private TTS runtime is not ready/);
});

test("unmanaged disabled gateway does not claim manual startup support", async t => {
  const f = fixture(t, { state: "stopped" });
  await settle();
  f.button("Models & engine").click();
  assert.equal(f.find(node => node.tagName === "button" && node.textContent === "Load model"), undefined);
  assert.deepEqual(f.calls, ["catalog"]);
});

test("Speech keeps exact failed operation status visible after a separate check", async t => {
  const f = fixture(t, {
    state: "running",
    dryRun: async () => ({ upstream: { planning_authority: true, chunk_count: 1, text_chars: 12 } }),
    submit: async () => ({ upstream: { status: "submitted" } }),
    readStatus: async () => ({ upstream: {
      status: "failed", failure_reason: "Chunk 0 failed after 3 retries",
      progress: { message: "Chunk 0 failed after 3 retries" }
    } })
  });
  await settle();
  f.button("Check request").click();
  await settle();
  f.button("Generate speech").click();
  await settle();
  assert.match(f.panel.textContent, /Latest speech operation/);
  assert.match(f.panel.textContent, /tts-ui-operation-test/);
  // The UI may already have auto-watched once on its timer; an explicit
  // check must add exactly one read of the same operation.
  const before = f.calls.filter(call => call.status).length;
  assert.ok(before <= 1);
  f.button("Check status").click();
  await settle();
  const statuses = f.calls.filter(call => call.status).map(call => call.status);
  assert.equal(statuses.length, before + 1);
  assert.ok(statuses.every(status => status === "tts-ui-operation-test"));
  assert.match(f.panel.textContent, /Chunk 0 failed after 3 retries/);
  assert.equal(f.notifications.at(-1), "Speech failed. Open the operation for details.");
  f.button("Open operation").click();
  assert.match(f.panel.textContent, /Operation ID/);
  assert.equal(f.errors.length, 0);
});

test("Speech shows active operation feedback and replaces a stale submission with observed completion", async t => {
  const f = fixture(t, {
    state: "running",
    dryRun: async () => ({ upstream: { chunk_count: 1, text_chars: 12 } }),
    submit: async () => ({ upstream: { status: "submitted" } }),
    readStatus: async () => ({ upstream: { status: "completed", progress: { message: "Job completed", current: 1, total: 1 } } })
  });
  await settle();
  f.button("Check request").click();
  assert.ok(f.find(node => node.className === "creator-runtime-status" && node.attributes.get("aria-busy") === "true"));
  await settle();
  f.button("Generate speech").click();
  await settle();
  f.button("Check status").click();
  await settle();
  f.button("Open operation").click();
  assert.doesNotMatch(f.panel.textContent, /Submitted/);
  assert.match(f.panel.textContent, /Operation statusCompletedJob completed1 of 1 completed/);
  assert.equal(f.find(node => node.className === "creator-runtime-status" && node.attributes.get("aria-busy") === "true"), undefined);
  assert.equal(f.errors.length, 0);
});

test("Speech watches one submitted operation and keeps its failure visible on Runtime", async t => {
  const f = fixture(t, {
    state: "running",
    dryRun: async () => ({ upstream: { planning_authority: true, chunk_count: 1, text_chars: 12 } }),
    submit: async () => ({ upstream: { status: "submitted" } }),
    readStatus: async () => ({ upstream: {
      status: "failed", failure_reason: "Chunk 0 failed after 3 retries",
      progress: { message: "Chunk 0 failed after 3 retries" }
    } })
  });
  await settle();
  f.button("Check request").click();
  await settle();
  f.button("Generate speech").click();
  await settle();
  await new Promise(resolve => setTimeout(resolve, 20));
  assert.deepEqual(f.calls.filter(call => call.status).map(call => call.status), ["tts-ui-operation-test"]);
  f.button("Models & engine").click();
  const banner = f.find(node => node.className?.includes("speech-operation-banner"));
  assert.match(banner.textContent, /Failed.*Chunk 0 failed after 3 retries/);
  assert.equal(banner.textContent.match(/Chunk 0 failed after 3 retries/g)?.length, 1);
  assert.equal(f.notifications.at(-1), "Speech failed. Open the operation for details.");
  await new Promise(resolve => setTimeout(resolve, 20));
  assert.equal(f.calls.filter(call => call.status).length, 1, "Terminal failure stops polling");
  assert.equal(f.errors.length, 0);
});

test("status feedback honors exact device and reports loading, ready and cancelled", () => {
  const status = { upstream: { models: { speecht5: {
    loaded: true, workers: [{ device: "cuda:0", status: "ready" }],
    loads: [{ device: "cuda:1", status: "loading" }]
  } } } };
  assert.match(speechModelStatus(status, "speecht5", "cuda:0"), /is ready/);
  assert.match(speechModelStatus(status, "speecht5", "cuda:1"), /is loading/);
  assert.match(speechModelStatus(status, "speecht5", "cpu"), /not loaded on cpu/);
  status.upstream.models.speecht5.loads[0].status = "cancelled";
  assert.match(speechModelStatus(status, "speecht5", "cuda:1"), /was cancelled/);
});

test("transcription shows progress and readable literal text while retaining expandable details", async t => {
  let complete;
  const f = fixture(t, { state: "running", transcribe: () => new Promise(resolve => { complete = resolve; }) });
  await settle();
  f.button("Jobs & transcription").click();
  const source = f.find(node => node.tagName === "input" && node.placeholder?.startsWith("sha256:"));
  source.value = `sha256:${"a".repeat(64)}`;
  source.listeners.get("input")();
  f.button("Start transcription").click();
  await settle();
  assert.match(f.panel.textContent, /Transcribing audio/);
  assert.doesNotMatch(f.panel.textContent, /Transcript ready/);
  const text = "Hello <script>alert('literal')</script>\nSecond line.";
  complete({ transcription: { text, language: "en", words: [] }, transcript_artifact: { artifact_id: `sha256:${"b".repeat(64)}` } });
  await settle();
  const transcript = f.find(node => node.className === "creator-transcript");
  assert.equal(transcript.textContent, text);
  assert.deepEqual(transcript.children, [], "Transcript markup stays literal text");
  assert.match(f.panel.textContent, /Transcript ready/);
  assert.doesNotMatch(f.panel.textContent, /Transcribing audio/);
  const details = f.find(node => node.tagName === "details" && node.children[0]?.textContent === "Operation details");
  assert.equal(details.open, false);
  assert.match(details.textContent, /transcript_artifact/);
  details.open = true;
  details.isConnected = true;
  details.listeners.get("toggle")();
  f.button("Models & engine").click();
  f.button("Jobs & transcription").click();
  assert.equal(f.find(node => node.tagName === "details" && node.children[0]?.textContent === "Operation details").open, true);
  assert.equal(f.calls.filter(call => call.transcribe).length, 1);
  assert.deepEqual(f.notifications, ["Transcription complete."]);
  assert.deepEqual(f.errors, []);
});

test("a failed new transcription never displays the previous result as its success or retries it", async t => {
  let fail, attempts = 0;
  const f = fixture(t, { state: "running", transcribe: () => ++attempts === 1
    ? { transcription: { text: "", language: "en" } }
    : new Promise((_resolve, reject) => { fail = reject; }) });
  await settle();
  f.button("Jobs & transcription").click();
  f.button("Start transcription").click();
  await settle();
  assert.match(f.panel.textContent, /No speech detected/);
  f.button("Start transcription").click();
  await settle();
  assert.doesNotMatch(f.panel.textContent, /Transcript ready|No speech detected/);
  fail(new Error("Transcription worker stopped"));
  await settle();
  assert.match(f.panel.textContent, /Transcription worker stopped/);
  assert.doesNotMatch(f.panel.textContent, /Transcript ready|Transcribing audio/);
  assert.equal(f.button("Start transcription").disabled, false);
  assert.equal(attempts, 2);
  assert.equal(f.errors.length, 1);
});

test("speech device suggestions retain explicit placement and only add observed GPU identities", async t => {
  const f = fixture(t, { devices: { upstream: { devices: [{ id: "cuda:1", name: "Observed GPU" }] } } });
  await settle();
  f.button("Models & engine").click();
  const device = () => f.find(node => node.tagName === "input" && node.attributes.has("list"));
  const suggestions = () => f.find(node => node.tagName === "datalist");
  assert.deepEqual(suggestions().children.map(node => node.value), ["cpu"]);
  device().value = "cpu";
  device().listeners.get("input")();
  f.button("Refresh status").click();
  await settle();
  assert.deepEqual(suggestions().children.map(node => node.value), ["cpu", "cuda:1"]);
  assert.equal(device().value, "cpu");
  f.button("Review action").click();
  await settle();
  assert.equal(f.calls.find(call => call.plan).plan.device, "cpu");
  assert.equal(f.calls.filter(call => call.apply).length, 0);
  assert.deepEqual(f.errors, []);
});

test("confirmed model readiness stays visible during a slow or failed catalog refresh", async t => {
  let failRefresh;
  const f = fixture(t, { apply: async () => ({ upstream: { status: "loaded", model: "speecht5" } }),
    refreshCatalog: () => new Promise((_resolve, reject) => { failRefresh = reject; }) });
  await settle();
  f.button("Models & engine").click();
  f.button("Review action").click();
  await settle();
  f.button("Load model").click();
  await settle();
  assert.match(f.panel.textContent, /Speecht5 is ready/);
  assert.doesNotMatch(f.panel.textContent, /Reading the TTS catalog|Speech is idle\./);
  assert.equal(f.button("Refresh status").disabled, false);
  assert.equal(f.button("Load model").disabled, true);
  failRefresh(new Error("Catalog refresh timed out"));
  await settle();
  assert.match(f.panel.textContent, /Speecht5 is ready/);
  assert.match(f.panel.textContent, /Catalog refresh timed out/);
  assert.equal(f.button("Review action").disabled, false);
  assert.equal(f.calls.filter(call => call.apply).length, 1);
});

test("speech operation status and failure remain readable with collapsed details and audio opens in Media", async t => {
  let result = { upstream: { status: "running", progress: { message: "Synthesizing audio", current: 1, total: 3 } } };
  const artifact = { artifact_id: `sha256:${"c".repeat(64)}`, media_type: "audio/wav" };
  const f = fixture(t, { state: "running", readStatus: () => result, importOutput: () => ({ artifact }) });
  await settle();
  f.button("Jobs & transcription").click();
  const operation = f.find(node => node.tagName === "input" && node.maxLength === 160);
  operation.value = "tts-saved-operation";
  operation.listeners.get("input")();
  f.button("Status").click();
  await settle();
  const summary = () => f.find(node => node.className === "panel creator-result-panel");
  assert.match(summary().textContent, /Running.*Synthesizing audio.*1 of 3 completed/);
  assert.equal(f.find(node => node.tagName === "details" && node.children[0]?.textContent === "Operation details").open, false);
  result = { upstream: { status: "failed", failure_reason: "Worker exited before producing audio" } };
  f.button("Status").click();
  await settle();
  assert.match(summary().textContent, /Failed.*Worker exited before producing audio/);
  const completed = f.find(node => node.tagName === "input" && node.maxLength === 160);
  completed.value = "tts-completed-operation";
  completed.listeners.get("input")();
  result = { upstream: { status: "completed" } };
  f.button("Status").click();
  await settle();
  f.button("Import output").click();
  await settle();
  assert.match(f.panel.textContent, /Audio ready in Media/);
  f.button("Open audio").click();
  assert.deepEqual(f.navigation, [["media", "player", { artifactId: artifact.artifact_id }]]);
  assert.equal(f.calls.filter(call => call.status).length, 3);
  assert.deepEqual(f.calls.find(call => call.import), { import: "tts-completed-operation", kind: "output" });
  assert.deepEqual(f.errors, []);
});
