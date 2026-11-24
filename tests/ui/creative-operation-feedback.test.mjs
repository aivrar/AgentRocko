import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { createCreativeWorkspaceRenderers } from "../../src/agent_rocko/ui/creative-workspaces.js";
import { createVMECreatorWorkspaceRenderers } from "../../src/agent_rocko/ui/vme-creator-workspaces.js";
import { ComfyClient } from "../../src/agent_rocko/ui/comfy-client.js";

class Node {
  constructor(tag) {
    this.tagName = tag; this.children = []; this.listeners = new Map();
    this.attributes = new Map(); this.dataset = {}; this.style = {}; this._text = ""; this.disabled = false;
  }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map(child => child.textContent).join(""); }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this._text = ""; this.children = children; }
  setAttribute(key, value) { this.attributes.set(key, value); }
  addEventListener(type, callback) {
    this.eventCallbacks ??= new Map();
    if (!this.eventCallbacks.has(type)) this.eventCallbacks.set(type,new Set());
    const callbacks=this.eventCallbacks.get(type);callbacks.add(callback);
    this.listeners.set(type,(...args)=>{for(const listener of [...callbacks])listener(...args);});
  }
  removeEventListener(type, callback) {
    this.eventCallbacks?.get(type)?.delete(callback);
    if (!this.eventCallbacks?.get(type)?.size) this.listeners.delete(type);
  }
  removeAttribute(key) { this.attributes.delete(key); }
  hasAttribute(key) { return this.attributes.has(key); }
  getAttribute(key) { return this.attributes.get(key) ?? null; }
  querySelectorAll(selectors) {
    const names = new Set(selectors.split(",").map(name => name.trim()));
    const matches = [];
    const visit = node => { for (const child of node.children) { if (names.has(child.tagName)) matches.push(child); visit(child); } };
    visit(this); return matches;
  }
  querySelector(selectors) {
    const names = new Set(selectors.split(",").map(name => name.trim()));
    const visit = node => {
      for (const child of node.children) {
        if (names.has(child.tagName)) return child;
        const nested = visit(child);
        if (nested) return nested;
      }
      return null;
    };
    return visit(this);
  }
}
function fakeDocument() {
  const page = new Node("document");
  page.createElement = tag => new Node(tag);
  page.hidden = false;
  return page;
}
const flush = () => new Promise(resolve => setImmediate(resolve));

test("Speech restores a failed request across workspace mounts without starting a gateway", async t => {
  const prior = { document: globalThis.document, Option: globalThis.Option };
  globalThis.document = fakeDocument();
  globalThis.Option = class extends Node { constructor(label, value) { super("option"); this.textContent = label; this.value = value; } };
  t.after(() => { Object.assign(globalThis, prior); });
  const stored = new Map([["agent-rocko.speech.last-operation.v1", JSON.stringify({
    schema_version: 1, operation_id: "tts-ui-operation-qa", status: "failed"
  })]]);
  const storage = { getItem: key => stored.get(key) ?? null, setItem: (key, value) => stored.set(key, value) };
  const reads = [], errors = [];
  const mount = () => {
    const panel = new Node("main");
    const workspace = createCreativeWorkspaceRenderers({
      panel: () => panel, storage,
      apiClient: { discover: async () => ({ capabilities: [{
        capability_id: "tts.manage", authorized: true,
        status: { availability: "degraded", lifecycle_state: "stopped", accepts_requests: true,
          reason: "The versioned synthesis contract catalog is locally ready; runtime-backed management actions validate the private TTS gateway separately when invoked" }
      }] }) },
      ttsClient: { readCatalog: async () => ({ upstream: { models: {}, auxiliaries: {} },
        runtime_control: { managed_start_on_load: true, state: "stopped" } }),
        readSynthesisStatus: async id => { reads.push(id); throw new Error("Gateway must remain stopped"); } },
      ttsLimits: {}, omniClient: {}, comfyClient: {}, vmeClient: {},
      makeIdentity: prefix => `${prefix}-qa`, notify: () => {}, reportError: (_context, error) => errors.push(error)
    }).speech();
    return { panel, workspace };
  };
  const first = mount();
  await flush();
  assert.match(first.panel.textContent, /Last known: Failed/);
  first.workspace.dispose();
  const second = mount();
  t.after(() => second.workspace.dispose());
  await flush();
  const runtime = second.panel.children.flatMap(node => node.children)
    .flatMap(node => node.children).find(node => node.tagName === "button" && node.textContent === "Models & engine");
  assert.ok(runtime);
  runtime.listeners.get("click")();
  assert.match(second.panel.textContent, /Last known: Failed/);
  assert.match(second.panel.textContent, /Open operation/);
  assert.equal(reads.length, 0, "Restoring terminal feedback must not start or poll the stopped gateway");
  assert.deepEqual(errors, []);
});

async function workflowFixture(t, overrides = {}) {
  const prior = { document: globalThis.document, Option: globalThis.Option };
  globalThis.document = fakeDocument();
  globalThis.Option = class extends Node { constructor(label, value) { super("option"); this.textContent = label; this.value = value; } };
  const panel = new Node("main"), errors = [], navigation = [];
  const mounted = createCreativeWorkspaceRenderers({
    panel: () => panel,
    comfyClient: {
      instances: async () => ({ instances: [] }),
      catalogList: async () => ({ workflows: [], has_more: false, next_cursor: null }),
      ...overrides,
    },
    apiClient: { discover: async () => ({ capabilities: [] }) },
    omniClient: {}, ttsClient: {}, ttsLimits: {}, vmeClient: {}, notify: () => {},
    navigate: (...args) => navigation.push(args),
    makeIdentity: prefix => `${prefix}-test`, reportError: (_context, error) => errors.push(error),
  }).workflows();
  t.after(() => { mounted.dispose(); Object.assign(globalThis, prior); });
  const find = (predicate, node = panel) => predicate(node) ? node : node.children.map(child => find(predicate, child)).find(Boolean);
  const control = label => find(node => node.tagName === "button" && node.textContent === label);
  const field = label => find(node => node.tagName === "label" && node.children[0]?.textContent === label)
    ?.children.find(node => ["input", "textarea", "select"].includes(node.tagName));
  const input = (label, value, event = "input") => {
    const node = field(label); assert.ok(node, label); assert.equal(Boolean(node.disabled), false, label);
    node.value = value; node.listeners.get(event)(); return node;
  };
  const click = async label => {
    const node = control(label); assert.ok(node, label); assert.equal(node.disabled, false, label);
    node.listeners.get("click")(); await flush();
  };
  await flush();
  return { panel, find, control, field, input, click, errors, navigation };
}

for (const state of ["completed", "failed"]) {
  test(`workflow ${state} feedback survives event reads and disables cancellation`, async t => {
    const artifactId = `sha256:${"b".repeat(64)}`;
    const operation = { operation_id: "comfy-ui-operation-test", generation: "test", state,
      phase: state === "completed" ? "complete" : "fail", jobs: [{ output_artifact_ids: state === "completed" ? [artifactId] : [] }],
      failure: state === "failed" ? { message: "ComfyUI failed at node 2 (OmniStageVAEDecode): AttributeError." } : null };
    const f = await workflowFixture(t, {
      analyze: async () => ({ analysis: { valid: true }, execution_ready: true }),
      submit: async () => ({ operation: { ...operation, state: "active", phase: "progress", jobs: [], failure: null } }),
      status: async () => ({ operation }),
      events: async () => ({ event_page: { events: [] } }),
    });
    await f.click("Analyze graph"); await f.click("Run workflow");
    assert.equal(f.control("Cancel").disabled, false);
    await f.click("Refresh status");
    assert.equal(f.control("Cancel").disabled, true);
    await f.click("Read events");
    assert.equal(f.control("Cancel").disabled, true);
    if (state === "completed") {
      assert.match(f.panel.textContent, /1 output saved in Media/);
      await f.click("Open output");
      assert.deepEqual(f.navigation, [["media", "player", { artifactId }]]);
    } else {
      assert.match(f.panel.textContent, /failed at node 2/);
      assert.equal(f.control("Open output"), undefined);
    }
    assert.deepEqual(f.errors, []);
  });
}

test("model binding review is revoked by edits and exact add/remove retain the shared download", async t => {
  const source = { kind: "huggingface_file", repository_id: "owner/vae", revision: "c".repeat(40), filename: "weights.safetensors", sha256: "a".repeat(64) };
  const calls = [];
  const binding = { binding_id: "b".repeat(64), category: "vae", name: "ar-hub/exact/weights.safetensors", source, size_bytes: 123 };
  const f = await workflowFixture(t, {
    modelAssets: async () => { calls.push("list"); return { categories: ["checkpoints", "vae"], available: [{ source, size_bytes: 123 }], bindings: [], has_more: false }; },
    bindModel: async (category, file, options) => { calls.push({ category, file, dryRun: options.dryRun ?? true }); return { binding: { ...binding, category } }; },
    unbindModel: async id => { calls.push({ remove: id }); return { removed: true }; },
  });
  assert.deepEqual(calls, [], "Opening Workflows must not scan model files automatically");
  const details = f.find(node => node.tagName === "details" && node.children[0]?.textContent === "Model files");
  details.open = true; details.listeners.get("toggle")();
  await f.click("Refresh model files");
  assert.equal(f.control("Check model file").disabled, true);
  f.input("Downloaded file", "0", "change");
  await f.click("Check model file");
  assert.equal(f.control("Add to Comfy").disabled, false);
  f.input("Model category", "vae", "change");
  assert.equal(f.control("Add to Comfy").disabled, true);
  assert.doesNotMatch(f.panel.textContent, /Ready to add/);
  await f.click("Check model file");
  await f.click("Add to Comfy");
  assert.deepEqual(calls.at(-1), { category: "vae", file: source, dryRun: false });
  assert.equal(f.field("Workflow model name").value, binding.name);
  assert.equal(f.field("Workflow model name").readOnly, true);
  assert.equal(f.control("Add to Comfy").disabled, true);
  assert.equal(f.control("Run workflow").disabled, true);
  await f.click("Remove binding");
  assert.deepEqual(calls.at(-1), { remove: binding.binding_id });
  assert.match(f.panel.textContent, /shared model download is retained/);
  assert.equal(f.control("Remove binding"), undefined);
  assert.equal(f.find(node => node.tagName === "details" && node.children[0]?.textContent === "Model files").open, true);
  assert.deepEqual(f.errors, []);
});

test("workflow catalog typing enables Save and preserves the open editor with exact revisions", async t => {
  const saves = [];
  const f = await workflowFixture(t, {
    catalogSave: async request => {
      saves.push(request);
      return { workflow_id: request.workflowId, name: request.name, description: request.description,
        tags: request.tags, revision: request.expectedRevision + 1, analysis: { node_count: 1 } };
    },
  });
  const management = f.find(node => node.tagName === "details" && node.children[0]?.textContent === "Save & manage");
  management.open = true; management.listeners.get("toggle")();
  assert.equal(f.control("Save workflow").disabled, true);
  f.input("Workflow ID", "qa-roundtrip");
  f.input("Name", "QA roundtrip");
  await f.click("Save workflow");
  assert.equal(f.find(node => node.tagName === "details" && node.children[0]?.textContent === "Save & manage").open, true);
  f.input("Name", "QA updated");
  await f.click("Save workflow");
  assert.deepEqual(saves.map(row => [row.workflowId, row.expectedRevision]), [["qa-roundtrip", 0], ["qa-roundtrip", 1]]);
  f.input("Delete confirmation", "delete:qa-roundtrip:2");
  assert.equal(f.control("Delete workflow").disabled, false);
  f.input("Workflow ID", "another-workflow");
  assert.equal(f.control("Delete workflow").disabled, true);
  assert.equal(f.control("History").disabled, true);
  assert.equal(f.field("Delete confirmation").value, "");
  assert.deepEqual(f.errors, []);
});

test("workflow node search preserves server matches and pagination criteria while a new query is typed", async t => {
  const searches = [];
  const entry = id => ({ workflow_id: id, name: "Portrait", description: "", tags: [], revision: 1,
    analysis: { node_count: 1 }, matched_fields: ["node_classes"], node_classes: ["SaveImage"] });
  const f = await workflowFixture(t, {
    catalogSearch: async request => {
      searches.push(request);
      return { workflows: [entry(request.afterWorkflowId ? "second" : "first")],
        has_more: !request.afterWorkflowId, next_cursor: request.afterWorkflowId ? null : "first" };
    },
  });
  const host = f.panel.children[0];
  f.input("Search workflows", "SaveImage");
  f.input("Tags", "portrait");
  assert.equal(f.panel.children[0], host, "Typing must preserve the focused input and other drafts");
  f.find(node => node.tagName === "form").listeners.get("submit")({ preventDefault() {} });
  await flush();
  assert.match(f.panel.textContent, /Portrait/);
  f.input("Search workflows", "another query"); f.input("Tags", "different");
  await f.click("Load more");
  assert.deepEqual(searches.map(row => [row.query, row.tags, row.afterWorkflowId]),
    [["SaveImage", ["portrait"], undefined], ["SaveImage", ["portrait"], "first"]]);
  assert.deepEqual(f.errors, []);
});

test("live workflow node discovery accepts the captured catalog and presents readable results", async t => {
  const saved = JSON.parse(readFileSync(new URL("./fixtures/comfy-node-search-response.json", import.meta.url)));
  const requests = [];
  const client = new ComfyClient({ invoke: async (_path, options) => { requests.push(options.body); return saved; } });
  const f = await workflowFixture(t, {
    instances: async () => ({ instances: [{ instance_id: saved.instance_id }] }),
    nodeSearch: (...args) => client.nodeSearch(...args),
  });
  f.input("Node query", saved.query);
  await f.click("Find nodes");
  assert.deepEqual(f.errors, []);
  assert.equal(requests.length, 1);
  assert.match(f.panel.textContent, /32 of 32 matching nodes\./);
  const matches = f.find(node => node.tagName === "details" && node.children[0]?.textContent === "Matching nodes");
  assert.equal(matches.children[1].children.length, 32);
  assert.match(matches.textContent, /OmniH3SplitAVLatent/);
  assert.equal(f.control("Run workflow").disabled, true, "Discovery must not authorize graph execution");
});

test("workflow Run requires a ready analysis and graph or instance edits revoke it immediately", async t => {
  let ready = false;
  const f = await workflowFixture(t, {
    analyze: async () => ({ analysis: { valid: true, blockers: [], warnings: [] }, execution_ready: ready }),
  });
  assert.equal(f.control("Run workflow").disabled, true);
  await f.click("Analyze graph");
  assert.equal(f.control("Run workflow").disabled, true);
  assert.match(f.panel.textContent, /Start or select a ready runtime/);
  ready = true;
  await f.click("Analyze graph");
  assert.equal(f.control("Run workflow").disabled, false);
  f.input("Workflow JSON", '{"1":{"class_type":"SaveImage","inputs":{"filename_prefix":"changed"}}}');
  assert.equal(f.control("Run workflow").disabled, true);
  assert.match(f.panel.textContent, /Graph changed\. Analyze to refresh the preview\./);
  assert.doesNotMatch(f.panel.textContent, /Complete preview/);
  await f.click("Analyze graph");
  assert.equal(f.control("Run workflow").disabled, false);
  assert.doesNotMatch(f.panel.textContent, /Graph changed/);
  assert.match(f.panel.textContent, /Complete preview/);
  f.input("Comfy instance", "different-instance", "change");
  assert.equal(f.control("Run workflow").disabled, true);
  assert.deepEqual(f.errors, []);
});

test("Comfy ready start selects the runtime and Stop uses its exact launch identity", async t => {
  const prior = { document: globalThis.document, Option: globalThis.Option };
  globalThis.document = fakeDocument();
  globalThis.Option = class extends Node { constructor(label, value) { super("option"); this.textContent = label; this.value = value; } };
  const panel = new Node("main"), calls = [], errors = [];
  let live = null;
  const client = new ComfyClient({ invoke: async (_path, { body }) => {
    calls.push(body);
    if (body.action === "start") {
      live = { instance_id: `comfyui.${body.configuration.instance_id}`,
        worker_id: `comfyui.${body.configuration.instance_id}`, host: "127.0.0.1",
        port: body.configuration.port, generation: 1, dedicated: true };
      return { status: "ready", instance: live };
    }
    assert.equal(body.action, "stop");
    assert.equal(`comfyui.${body.instance_id}`, live.worker_id);
    live = null;
    return { worker_id: `comfyui.${body.instance_id}`, stopped: true, already_absent: true };
  } });
  const mounted = createCreativeWorkspaceRenderers({
    panel: () => panel, comfyClient: {
      instances: async () => ({ instances: live ? [live] : [] }),
      catalogList: async () => ({ workflows: [], has_more: false, next_cursor: null }),
      planStart: async configuration => ({ configuration }),
      start: (...args) => client.start(...args), stop: (...args) => client.stop(...args),
    },
    apiClient: { discover: async () => ({ capabilities: [] }) },
    omniClient: {}, ttsClient: {}, ttsLimits: {}, vmeClient: {}, notify: () => {},
    makeIdentity: () => "comfyui.test", reportError: (_context, error) => errors.push(error),
  }).workflows();
  t.after(() => { mounted.dispose(); Object.assign(globalThis, prior); });
  const find = (label, node = panel) => node.tagName === "button" && node.textContent === label
    ? node : node.children.map(child => find(label, child)).find(Boolean);
  const click = async label => {
    const node = find(label); assert.ok(node, label); assert.equal(node.disabled, false, label);
    node.listeners.get("click")(); await flush(); await flush();
  };
  await flush();
  await click("Check start");
  await click("Start Comfy");
  assert.match(panel.textContent, /comfyui.test: ready/);
  assert.equal(find("Start Comfy").disabled, true, "A consumed review cannot silently start twice");
  await click("Stop selected");
  assert.deepEqual(calls.map(row => [row.action, row.instance_id ?? row.configuration.instance_id]),
    [["start", "comfyui.test"], ["stop", "comfyui.test"]]);
  assert.equal(find("Stop selected").disabled, true);
  assert.deepEqual(errors, []);
});

test("Composer status does not abort generation or replace completed audio with stale status", async t => {
  const prior = { document: globalThis.document, Option: globalThis.Option };
  globalThis.document = fakeDocument();
  globalThis.Option = class extends Node { constructor(label, value) { super("option"); this.textContent = label; this.value = value; } };
  const panel = new Node("div"), pending = deferred(), lateStatus = deferred();
  const calls = [], navigation = [], errors = [];
  let signal, reads = 0;
  const artifact = { artifact_id: `sha256:${"b".repeat(64)}` };
  const mounted = createVMECreatorWorkspaceRenderers({
    panel: () => panel, makeIdentity: prefix => `${prefix}-test`, notify: () => {},
    reportError: (_context, error) => errors.push(error), navigate: (...args) => navigation.push(args),
    client: {
      audioCapabilities: async () => ({ available: true }),
      audioStyles: async () => ({ styles: [{ style_id: "acoustic_folk", name: "Acoustic folk", kind: "music", tempo_range: [80, 100] }] }),
      previewAudio: async () => ({ plan: {}, renders_audio: false }),
      audioAction: (request, options) => {
        calls.push(request);
        if (request.action === "generate") { signal = options.signal; return pending.promise; }
        assert.equal(request.action, "operation");
        if (++reads === 2) return lateStatus.promise;
        return Promise.resolve({ operation: { operation_id: request.operation_id, state: "running", revision: 1 } });
      },
    },
  }).composer();
  t.after(() => { mounted.dispose(); globalThis.document = prior.document; globalThis.Option = prior.Option; });
  const find = (label, node = panel) => node.tagName === "button" && node.textContent === label
    ? node : node.children.map(child => find(label, child)).find(Boolean);
  const click = async label => { const node = find(label); assert.ok(node, label); assert.equal(node.disabled, false); node.listeners.get("click")(); await flush(); };
  await flush();
  await click("Check composition");
  await click("Generate audio");
  await click("Refresh status");
  assert.equal(signal.aborted, false);
  assert.match(panel.textContent, /Running/);
  assert.equal(find("Recover").disabled, true);
  await click("Refresh status");
  pending.resolve({ status: "completed", artifact });
  await flush();
  assert.match(panel.textContent, /Audio ready/);
  lateStatus.resolve({ operation: { operation_id: "vme-audio-operation-test", state: "running", revision: 1 } });
  await flush();
  assert.doesNotMatch(panel.textContent, /Running/);
  await click("Open audio");
  assert.deepEqual(navigation, [["media", "player", { artifactId: artifact.artifact_id }]]);
  assert.equal(calls.filter(row => row.action === "generate").length, 1);
  assert.deepEqual(errors, []);
});

function deferred() {
  let resolve, reject;
  const promise = new Promise((accept, fail) => { resolve = accept; reject = fail; });
  return { promise, resolve, reject };
}

async function fixture(t, { workerLoaded = true, runtimeReady = true, generate = true, check = true,
  engineIds = ["minicpm_o"], family = "visual", genericWorkerSupervision = false, noWorkers = false, clientOverrides = {},
  schema = { properties: {}, required: [], streaming_supported: false },applicationClient=null } = {}) {
  const prior = { document: globalThis.document, Option: globalThis.Option };
  globalThis.document = fakeDocument();
  globalThis.Option = class extends Node {
    constructor(label, value) { super("option"); this.textContent = label; this.value = value; }
  };
  const panel = new Node("main"), errors = [], calls = [], dryRunRequests = [], navigation = [];
  const engines = JSON.parse(readFileSync(new URL("../../config/product/omni-engines.json", import.meta.url)))
    .engines.filter(row => engineIds.includes(row.engine_id))
    .sort((a, b) => engineIds.indexOf(a.engine_id) - engineIds.indexOf(b.engine_id));
  assert.equal(engines.length, engineIds.length);
  const engine = engines[0];
  const pending = deferred();
  let generationSignal, operationSignal, counter = 0;
  let current = null, statusResponse = null;
  const projection = (state, revision) => ({
    capability_id: "omni.generate", operation_id: current, engine_id: engine.engine_id,
    state, revision, failure_code: null,
  });
  let status = () => statusResponse ?? projection("reserved", 1);
  const omniClient = {
    catalog: async () => ({ engines: engines.map(definition => ({ definition, component_status: "installed", runtime_ready: runtimeReady,
      generic_worker_supervision_available: genericWorkerSupervision,
      workers: noWorkers ? [] : [{ definition: { worker_id: "worker-test", capability_id: definition.runtime_capability_id, supports_load: true }, state: "loaded" }] })) }),
    schema: async () => schema,
    dryRun: async options => { dryRunRequests.push(options.request); return { status: "planned", worker_loaded: workerLoaded }; },
    generate: ({ operationId, signal }) => { current = operationId; generationSignal = signal; return pending.promise; },
    operation: async (id, { signal }) => { calls.push(["status", id]); operationSignal = signal; return status(); },
    cancel: async (id, engineId) => { calls.push(["cancel", id, engineId]); statusResponse = projection("cancelled", 2); return { operation: statusResponse }; },
    recover: async id => { calls.push(["recover", id]); statusResponse = projection("completed", 4); return statusResponse; },
    ...clientOverrides,
  };
  const mounted = createCreativeWorkspaceRenderers({
    panel: () => panel, omniClient, ttsClient: {}, ttsLimits: {}, comfyClient: {}, vmeClient: {},
    applicationClient,
    apiClient: { discover: async () => ({ capabilities: [{ capability_id: "omni.generate", authorized: true,
      status: { availability: "degraded", lifecycle_state: "ready", accepts_requests: false, reason: "No Omni generation worker is loaded" } }] }) },
    makeIdentity: prefix => `${prefix}-${++counter}`, notify: () => {}, reportError: (_context, error) => errors.push(error),
    navigate: (...args) => navigation.push(args),
  })[family]();
  t.after(() => { mounted.dispose(); globalThis.document = prior.document; globalThis.Option = prior.Option; });
  await flush();
  const find = (label, node = panel) => node.tagName === "button" && node.textContent === label
    ? node : node.children.map(child => find(label, child)).find(Boolean);
  const control = label => { const result = find(label); assert.ok(result, `Missing ${label}; errors: ${errors}`); return result; };
  const click = async label => { const node = control(label); assert.equal(node.disabled, false, label); node.listeners.get("click")(); await flush(); };
  if (check) await click("Check request");
  if (generate) await click("Chat");
  return { panel, errors, calls, dryRunRequests, navigation, mounted, pending, projection, control, click,
    generationSignal: () => generationSignal, operationSignal: () => operationSignal,
    setStatus: callback => { status = callback; }, setResponse: value => { statusResponse = value; } };
}

test("Omni check leaves Chat unavailable when its selected worker is not loaded", async t => {
  const f = await fixture(t, { workerLoaded: false, generate: false });
  assert.equal(f.control("Chat").disabled, true);
  assert.match(f.panel.textContent, /Engine not loaded/);
  assert.match(f.panel.textContent, /Load this engine, then check the request again/);
  const findDetails = node => node.tagName === "details" && node.children[0]?.textContent === "Check details"
    ? node : node.children.map(findDetails).find(Boolean);
  assert.equal(Boolean(findDetails(f.panel).open), false);
  assert.deepEqual(f.calls, []);
  assert.deepEqual(f.errors, []);
});

test("Omni setup status links directly to Models", async t => {
  const f = await fixture(t, { runtimeReady: false, check: false, generate: false });
  const visit = node => node.tagName === "a" && node.textContent === "Set up in Models"
    ? node : node.children.map(visit).find(Boolean);
  const link = visit(f.panel);
  assert.ok(link);
  assert.equal(link.href, "#/models/install");
  assert.match(f.panel.textContent, /Set it up in Models if needed/);
  assert.deepEqual(f.errors, []);
});

test("Omni shows the checked worker variant separately from new-worker draft settings",async t=>{
  const f=await fixture(t,{engineIds:["ace_step"],family:"audio",check:false,generate:false,
    clientOverrides:{workerStatus:async()=>({worker_id:"worker-test",variant_id:"actual-status-variant",loaded:true})}});
  await f.click("Refresh worker status");
  assert.match(f.panel.textContent,/Worker variant: actual-status-variant\. Last checked: Loaded/);
  f.mounted.suspend();f.mounted.resume();await flush();
  assert.doesNotMatch(f.panel.textContent,/Worker variant: actual-status-variant/);
  assert.deepEqual(f.errors,[]);
});

test("YuE2 cancellation replaces a stale Loaded label with confirmed worker state", async t => {
  const pendingStatus = deferred();
  let statusReads = 0;
  const f = await fixture(t, { engineIds: ["yue2"], family: "audio", generate: false,
    clientOverrides: {
      cancel: async id => ({ operation: { capability_id: "omni.generate", operation_id: id,
        engine_id: "yue2", worker_id: "worker-test", state: "cancelled", revision: 2 } }),
      workerStatus: async id => { assert.equal(id, "worker-test"); statusReads++; return pendingStatus.promise; }
    }
  });
  await f.click("Create audio");
  await f.click("Cancel");
  assert.equal(statusReads, 1);
  assert.match(f.panel.textContent, /Selected worker is Checking/);
  assert.doesNotMatch(f.panel.textContent, /Selected worker is Loaded/);
  pendingStatus.resolve({ worker_id: "worker-test", state: "degraded", loaded: false, variant_id: "q8" });
  await flush();
  assert.match(f.panel.textContent, /Selected worker is Degraded/);
  assert.match(f.panel.textContent, /Last checked: Not loaded/);
  assert.equal(f.control("Create audio").disabled, true);
  assert.deepEqual(f.errors, []);
});

test('Omni named GPUs keep stable IDs and ACE prevents selecting a second GPU',async t=>{
  const gpu=id=>({id,name:id==='GPU-test3090'?'RTX 3090':'RTX 3060',vram_total_bytes:12*1073741824,vram_free_bytes:10*1073741824});
  const hardware={schema_version:1,host:{state:'available',freshness:'fresh',observed_at_ns:1,logical_cpu_count:8,
    ram_total_bytes:16*1073741824,ram_available_bytes:8*1073741824,process_count:1,disk_read_bytes_cumulative:0,disk_write_bytes_cumulative:0,network_receive_bytes_cumulative:0,network_send_bytes_cumulative:0,vram_used_bytes_by_device:{}},
    gpu:{state:'available',source:'nvidia-smi',scope:'visible_nvidia_devices',devices:[gpu('GPU-test3090'),gpu('GPU-test3060')],observed_at_ns:1,reason:null}};
  const calls=[];
  const f=await fixture(t,{engineIds:['ace_step'],family:'audio',check:false,generate:false,genericWorkerSupervision:true,
    applicationClient:{invoke:async(path)=>{calls.push(path);return hardware;}}});
  const find=(node,predicate)=>predicate(node)?node:node.children.map(child=>find(child,predicate)).find(Boolean);
  const overrideLabel=find(f.panel,node=>node.tagName==='label'&&node.textContent.includes("Override the engine's default placement"));
  const override=overrideLabel.querySelector('input');override.checked=true;override.listeners.get('change')();
  const first=find(f.panel,node=>node.getAttribute('aria-label')==='RTX 3090');
  const second=find(f.panel,node=>node.getAttribute('aria-label')==='RTX 3060');
  assert.ok(first);assert.ok(second);assert.equal(first.disabled,false);
  first.checked=true;first.listeners.get('change')();assert.equal(second.disabled,true);
  const exact=find(f.panel,node=>node.tagName==='input'&&node.value==='GPU-test3090');assert.ok(exact);
  first.checked=false;first.listeners.get('change')();assert.equal(second.disabled,false);
  exact.value='cuda:0';exact.listeners.get('input')();
  assert.match(f.panel.textContent,/Also selected: cuda:0/);
  const advanced=find(f.panel,node=>node.tagName==='details'&&node.textContent.startsWith('Device IDs (advanced)'));assert.equal(advanced.open,true);
  exact.value='GPU-test3090, GPU-test3060';exact.listeners.get('input')();assert.match(f.panel.textContent,/supports up to 1 GPU/);
  await f.click('Check worker start');assert.match(f.panel.textContent,/ACE-Step supports one GPU per worker/);
  assert.deepEqual(calls,['/resources?action=hardware']);assert.deepEqual(f.errors,[]);
});

test("Music engines open on generation and keep a chosen operation after resume", async t => {
  const f = await fixture(t, { engineIds: ["ace_step", "audio_lab", "moss_sfx"],
    family: "audio", check: false, generate: false });
  const field = label => {
    const visit = node => node.tagName === "label" && node.children[0]?.textContent === label
      ? node : node.children.map(visit).find(Boolean);
    const shell = visit(f.panel);
    assert.ok(shell, `Missing ${label}`);
    return shell.querySelector("select");
  };
  assert.equal(field("Engine").value, "ace_step");
  assert.equal(field("Operation").value, "generate");
  let engine = field("Engine");
  engine.value = "audio_lab";
  engine.listeners.get("change")();
  await flush();
  assert.equal(field("Operation").value, "generate");
  engine = field("Engine");
  engine.value = "moss_sfx";
  engine.listeners.get("change")();
  await flush();
  assert.equal(field("Operation").value, "sound_effect");
  engine = field("Engine");
  engine.value = "ace_step";
  engine.listeners.get("change")();
  await flush();
  const operation = field("Operation");
  operation.value = "cover";
  operation.listeners.get("change")();
  await flush();
  f.mounted.suspend();
  f.mounted.resume();
  await flush();
  assert.equal(field("Operation").value, "cover");
  assert.deepEqual(f.errors, []);
});

test("installed ACE selects its available core and offers worker controls", async t => {
  const f = await fixture(t, { engineIds: ["ace_step"], family: "audio", runtimeReady: false,
    genericWorkerSupervision: true, check: false, generate: false,
    schema: { properties: { prompt: { type: "string" }, bf16: { type: "boolean", default: true },
      lyrics: { type: "string" }, negative_prompt: { type: "string" },
      bpm: { type: "integer" }, cfg_scale: { type: "number" },
      duration_s: { type: "number" }, keyscale: { type: "string" },
      timesignature: { type: "string" } },
      required: [], streaming_supported: false } });
  const find = (node, predicate) => predicate(node) ? node : node.children.map(child => find(child, predicate)).find(Boolean);
  const variant = find(f.panel, node => node.tagName === "label" && node.children[0]?.textContent === "Variant")?.querySelector("select");
  assert.equal(variant?.value, "ace-1.5");
  assert.match(f.panel.textContent, /No worker running/);
  assert.ok(f.control("Open worker controls"));
  assert.doesNotMatch(f.panel.textContent, /Set up in Models/);
  const bf16 = find(f.panel, node => node.tagName === "label" && node.children[0]?.textContent === "Use BF16")?.querySelector("input");
  assert.equal(bf16?.checked, false, "FP32 remains the safe default until BF16 inference is qualified");
  assert.equal(find(f.panel, node => node.tagName === "label" && node.children[0]?.textContent === "BF16"), undefined,
    "The generation-only BF16 field is ineffective; precision belongs to worker Load");
  for (const label of ["Tempo (BPM)", "Prompt strength", "Length (seconds)", "Musical key", "Time signature"]) {
    assert.match(f.panel.textContent, new RegExp(label.replace(/[()]/g, "\\$&")));
  }
  const more = find(f.panel, node => node.tagName === "details" &&
    node.children[0]?.textContent === "More sound controls");
  assert.ok(more);
  assert.equal(Boolean(more.open), false);
  assert.match(more.textContent, /Tempo \(BPM\).*Prompt strength|Prompt strength.*Tempo \(BPM\)/);
  assert.match(more.textContent, /Avoid/);
  assert.doesNotMatch(more.textContent, /Length \(seconds\)|Lyrics/);
  more.open = true;
  more.listeners.get("toggle")();
  const tempo = find(more, node => node.tagName === "label" &&
    node.children[0]?.textContent === "Tempo (BPM)").querySelector("input");
  tempo.value = "120";
  tempo.listeners.get("input")();
  await f.click("Check request");
  assert.equal(Object.hasOwn(f.dryRunRequests[0], "bf16"), false);
  assert.equal(f.dryRunRequests[0].bpm, 120);
  assert.deepEqual(f.errors, []);
});

test("ACE shows the start path before load-only controls when no worker exists", async t => {
  const f = await fixture(t, { engineIds: ["ace_step"], family: "audio", runtimeReady: false,
    genericWorkerSupervision: true, noWorkers: true, check: false, generate: false });
  const find = (node, predicate) => predicate(node) ? node : node.children.map(child => find(child, predicate)).find(Boolean);
  const loadControls = find(f.panel, node => node.tagName === "section" && node.children[0]?.textContent === "Worker load options");
  assert.equal(loadControls?.hidden, true, "load-only controls stay out of the way until a worker exists");
  assert.match(f.panel.textContent, /No worker running\. Check the start settings below/);
  assert.ok(f.control("Start worker"));
  assert.deepEqual(f.errors, []);
});

test("Omni audio result opens its saved artifact and keeps raw details collapsed", async t => {
  const f = await fixture(t, { engineIds: ["ace_step"], family: "audio", generate: false });
  const artifactId = `sha256:${"c".repeat(64)}`;
  f.setStatus(() => f.projection("completed", 2));
  await f.click("Create audio");
  f.pending.resolve({ artifacts: [{ artifact_id: artifactId, media_type: "audio/wav",
    metadata: { duration_seconds: 5.12 } }] });
  await flush();
  await flush();
  assert.match(f.panel.textContent, /Audio created/);
  const details = (node) => node.tagName === "details" && node.children[0]?.textContent === "Result details"
    ? node : node.children.map(details).find(Boolean);
  assert.equal(Boolean(details(f.panel)?.open), false);
  await f.click("Open audio");
  assert.deepEqual(f.navigation, [["media", "player", { artifactId }]]);
  assert.deepEqual(f.errors, []);
});

test("Omni generation failure clears the stale ready plan and requires a new check", async t => {
  const f = await fixture(t, { engineIds: ["ace_step"], family: "audio", generate: false });
  assert.match(f.panel.textContent, /Ready to run/);
  await f.click("Create audio");
  f.pending.reject(new Error("Generic Omni private invocation failed"));
  await flush();
  await flush();
  assert.match(f.panel.textContent, /Generic Omni private invocation failed/);
  assert.doesNotMatch(f.panel.textContent, /Ready to run/);
  assert.equal(f.control("Create audio").disabled, true);
});

test("failed Omni generation reads the saved operation outcome", async t => {
  const f = await fixture(t);
  f.setStatus(() => ({ ...f.projection("indeterminate", 1), failure_code: "omni.private_outcome_unknown" }));
  f.pending.reject(Object.assign(new Error("Generic Omni private invocation failed"), {
    code: "omni.runtime_failed", requestId: "ui-request-test"
  }));
  await flush();
  await flush();
  assert.equal(f.calls.filter(row => row[0] === "status").length, 1);
  assert.match(f.panel.textContent, /Result not confirmed\. Recover before retrying/);
  assert.equal(f.control("Recover").disabled, false);
  const visit = (node, predicate) => predicate(node) ? node : node.children.map(child => visit(child, predicate)).find(Boolean);
  const actionFeedback = visit(f.panel, node => node.className === "creator-action-feedback");
  assert.match(actionFeedback.textContent, /Generic Omni private invocation failed/);
  assert.match(actionFeedback.textContent, /Recover before retrying/);
  assert.ok(f.control("View status"));
  const details = visit(f.panel, node => node.tagName === "details" && node.children[0]?.textContent === "Technical details");
  assert.equal(details.open ?? false, false);
  assert.match(details.textContent, /omni.runtime_failed/);
  assert.match(details.textContent, /ui-request-test/);
  assert.match(details.textContent, /omni.private_outcome_unknown/);
});

test("Omni puts the prompt first and preserves optional model JSON behind disclosure", async t => {
  const f = await fixture(t, { generate: false, check: false, schema: {
    properties: {
      max_new_tokens: { type: "integer" }, model_params: { type: "object", default: {} },
      temperature: { type: "number" }, text: { type: "string" }, top_p: { type: "number" },
      audio_artifact_id: { type: "string", description: "Optional audio input." }
    }, required: ["text"], streaming_supported: false
  } });
  const visit = (node, predicate) => predicate(node) ? node
    : node.children.map(child => visit(child, predicate)).find(Boolean);
  const form = visit(f.panel, node => node.tagName === "section" && node.className === "panel creator-form-panel");
  assert.ok(form);
  const labels = [];
  const collect = node => {
    if (node.className === "creator-field") labels.push(node.children[0]?.textContent ?? "");
    node.children.forEach(collect);
  };
  collect(form);
  assert.ok(labels.indexOf("Text or message *") < labels.indexOf("Maximum reply (tokens)"));
  assert.ok(labels.includes("Audio clip from Media"));
  const advanced = visit(form, node => node.tagName === "details" &&
    node.children[0]?.textContent === "Advanced model settings");
  assert.ok(advanced);
  assert.equal(Boolean(advanced.open), false);
  const textField = visit(form, node => node.tagName === "label" && node.children[0]?.textContent === "Text or message *")
    .querySelector("input,select,textarea");
  textField.value = "Describe this image.";
  textField.listeners.get("input")();
  const audioShell = visit(form, node => node.className === "creator-field" &&
    node.children[0]?.textContent === "Audio clip from Media");
  const audioField = visit(audioShell,node=>node.name==="audio_artifact_id");
  assert.equal(audioField.placeholder, "Paste copied ID");
  assert.match(audioShell.textContent, /Optional audio input.*Choose a saved item from Media/);
  audioField.value = `sha256:${"b".repeat(64)}`;
  audioField.listeners.get("input")();
  const options = visit(advanced, node => node.tagName === "label" &&
    node.children[0]?.textContent === "Model options (JSON)").querySelector("textarea");
  options.value = '{"repeat_penalty":1.2}';
  options.listeners.get("input")();
  advanced.open = true;
  advanced.listeners.get("toggle")();
  await f.click("Check request");
  assert.deepEqual(f.dryRunRequests[0].model_params, { repeat_penalty: 1.2 });
  assert.equal(f.dryRunRequests[0].text, "Describe this image.");
  assert.equal(f.dryRunRequests[0].audio_artifact_id, `sha256:${"b".repeat(64)}`);
  const redrawnAdvanced = visit(f.panel, node => node.tagName === "details" &&
    node.children[0]?.textContent === "Advanced model settings");
  assert.equal(redrawnAdvanced.open, true);
  assert.deepEqual(f.errors, []);
});

test("Omni status and cancellation remain usable during generation without aborting its request", async t => {
  const f = await fixture(t);
  const pendingPanel = f.panel.children[0];
  f.mounted.onProductState({ status: "ready", snapshot: { revision: 2 } });
  assert.equal(f.panel.children[0], pendingPanel);
  assert.equal(f.generationSignal().aborted, false);
  assert.equal(f.control("Cancel").disabled, false);
  assert.equal(f.control("Recover").disabled, true);
  assert.doesNotMatch(f.panel.textContent, /has no confirmed outcome/);
  await f.click("Cancel");
  assert.equal(f.calls.some(row => row[0] === "status"), false, "Cancel needs no separate refresh");
  assert.equal(f.generationSignal().aborted, false);
  assert.match(f.panel.textContent, /Cancelled/);
  assert.deepEqual(f.calls.find(row => row[0] === "cancel"), ["cancel", f.projection("cancelled", 2).operation_id, "minicpm_o"]);
  assert.equal(f.control("Cancel").disabled, true);
  assert.equal(f.control("Recover").disabled, true);
  f.setResponse(f.projection("indeterminate", 3));
  await f.click("Refresh status");
  await f.click("Recover");
  assert.match(f.panel.textContent, /Completed/);
  assert.equal(f.control("Recover").disabled, true);
  f.pending.resolve(f.projection("completed", 4));
  await flush();
  assert.deepEqual(f.errors, []);
});

test("Omni ignores stale operation responses and disposes the separate status request", async t => {
  const f = await fixture(t), oldStatus = deferred();
  f.setStatus(() => oldStatus.promise);
  await f.click("Refresh status");
  const signal = f.operationSignal();
  f.pending.resolve(f.projection("completed", 2));
  await flush();
  assert.equal(f.control("Chat").disabled, true);
  oldStatus.resolve(f.projection("reserved", 1));
  await flush();
  assert.match(f.panel.textContent, /Completed/);
  assert.equal(f.control("Cancel").disabled, true);
  assert.equal(f.control("Recover").disabled, true);
  assert.equal(f.generationSignal().aborted, false);
  f.mounted.dispose();
  assert.equal(signal.aborted, true);
  assert.deepEqual(f.errors, []);
});

test("Comfy can inspect and stop a confirmed startup without aborting or replaying Start", async t => {
  const prior = { document: globalThis.document, Option: globalThis.Option };
  globalThis.document = fakeDocument();
  globalThis.Option = class extends Node {
    constructor(label, value) { super("option"); this.textContent = label; this.value = value; }
  };
  const panel = new Node("main"), pending = deferred(), calls = [], errors = [];
  let configuration, startSignal, controlSignal, supervisors = [];
  let instanceReads = 0;
  const comfyClient = {
    instances: async () => { instanceReads += 1; return { instances: [] }; },
    catalogList: async () => ({ workflows: [], has_more: false, next_cursor: null }),
    planStart: async value => ({ configuration: value }),
    start: (value, { signal }) => { calls.push(["start", value.instance_id]); configuration = value; startSignal = signal; return pending.promise; },
    supervisorStatus: async ({ signal }) => { controlSignal = signal; return { supervisors }; },
    stop: async id => { calls.push(["stop", id]); return { cleanup_verified: true }; },
  };
  const mounted = createCreativeWorkspaceRenderers({
    panel: () => panel, comfyClient, omniClient: {}, ttsClient: {}, ttsLimits: {}, vmeClient: {},
    apiClient: { discover: async () => ({ capabilities: [] }) },
    makeIdentity: prefix => `${prefix}-fixture`, notify: () => {}, reportError: (_context, error) => errors.push(error),
  }).workflows();
  t.after(() => { mounted.dispose(); globalThis.document = prior.document; globalThis.Option = prior.Option; });
  const find = (label, node = panel) => node.tagName === "button" && node.textContent === label
    ? node : node.children.map(child => find(label, child)).find(Boolean);
  const control = label => { const value = find(label); assert.ok(value, `Missing ${label}; ${errors}`); return value; };
  const click = async label => { const value = control(label); assert.equal(value.disabled, false, label); value.listeners.get("click")(); await flush(); };
  await flush();
  await click("Check start");
  await click("Start Comfy");
  const pendingPanel = panel.children[0];
  mounted.onProductState({ status: "ready", snapshot: { revision: 2 } });
  assert.equal(panel.children[0], pendingPanel);
  assert.equal(startSignal.aborted, false);
  assert.equal(control("Stop selected").disabled, true);
  await click("Supervisor status");
  assert.equal(control("Stop selected").disabled, true, "unknown worker cannot be stopped ahead of its Start request");
  supervisors = [{ configuration: { ...configuration, instance_id: "another-worker" }, worker: { state: "process_live" } }];
  await click("Supervisor status");
  assert.equal(control("Stop selected").disabled, true, "another supervisor is not the pending worker");
  supervisors = [{ configuration, worker: { state: "process_live" } }];
  await click("Supervisor status");
  assert.match(panel.textContent, /comfy-ui-fixture: process_live/);
  assert.equal(startSignal.aborted, false);
  await click("Stop selected");
  assert.deepEqual(calls, [["start", "comfy-ui-fixture"], ["stop", "comfy-ui-fixture"]]);
  assert.equal(startSignal.aborted, false);
  assert.equal(instanceReads, 1, "Stop must not replace the pending Start request with a workspace reload");
  assert.equal(control("Stop selected").disabled, true);
  pending.resolve({ status: "ready", instance: { instance_id: configuration.instance_id } });
  await flush();
  await flush();
  assert.equal(control("Stop selected").disabled, true, "late Start response must refresh the actual stopped directory");
  mounted.dispose();
  assert.equal(controlSignal.aborted, true);
  assert.deepEqual(errors, []);
});

for (const state of ["completed", "failed", "cancelled"]) {
  test(`saved Comfy row follows selected ${state} status without changing another run`, async t => {
    const active = {operation_id:"comfy-ui-operation-test",generation:"test",state:"active",phase:"progress",jobs:[]};
    const other = {...active,operation_id:"other-saved-run"};
    const terminal = {...active,state,phase:state === "completed" ? "complete" : "fail"};
    const f = await workflowFixture(t, {
      history: async () => ({operations:[active,other],has_more:false,next_cursor:null}),
      status: async () => ({operation:terminal}),
    });
    await f.click("Browse runs");
    await f.click("comfy-ui-operation-test · Active");
    const selected = f.find(n => n.attributes.get("aria-label") === "Select run comfy-ui-operation-test");
    selected.checked = true; selected.listeners.get("change")();
    await f.click("Refresh status");
    assert.ok(f.control(`comfy-ui-operation-test · ${state[0].toUpperCase()+state.slice(1)}`));
    assert.equal(f.control("comfy-ui-operation-test · Active"),undefined);
    assert.ok(f.control("other-saved-run · Active"));
    const fresh = f.find(n => n.attributes.get("aria-label") === "Select run comfy-ui-operation-test");
    assert.equal(fresh.checked,false);
    assert.equal(fresh.disabled,true);
    assert.deepEqual(f.errors,[]);
  });
}

test("upstream wait completion keeps saved row active until outputs are collected", async t => {
  const active = {operation_id:"comfy-ui-operation-test",generation:"test",state:"active",phase:"progress",jobs:[]};
  const f = await workflowFixture(t, {
    history: async () => ({operations:[active],has_more:false,next_cursor:null}),
    wait: async () => ({operation:active,observation:{state:"completed"},reason:"terminal",refresh_required:true}),
  });
  await f.click("Browse runs"); await f.click("comfy-ui-operation-test · Active");
  await f.click("Wait for run");
  assert.ok(f.control("comfy-ui-operation-test · Active"));
  assert.equal(f.control("comfy-ui-operation-test · Completed"),undefined);
  assert.deepEqual(f.errors,[]);
});


for (const latent of [false, true]) test(`Omni result presentation respects current facts and latent kind ${latent}`, async t => {
  const f = await fixture(t, { engineIds: ["ace_step"], family: "audio", generate: false });
  const artifactId = `sha256:${"d".repeat(64)}`;
  f.setStatus(() => f.projection("completed", 2));
  await f.click("Create audio");
  f.pending.resolve({ artifacts: [{ artifact_id: artifactId,
    media_type: latent ? "application/x-pytorch-tensor" : "audio/wav", metadata: {} }],
    artifact_technical_facts: {[artifactId]: latent ? {} : {duration_seconds: 5}} });
  await flush(); await flush();
  if (latent) {
    assert.match(f.panel.textContent, /Output saved/);
    assert.doesNotMatch(f.panel.textContent, /Audio created|Open audio/);
    assert.deepEqual(f.navigation, []);
  } else {
    assert.match(f.panel.textContent, /5.00 s/);
    await f.click("Open audio");
    assert.deepEqual(f.navigation, [["media", "player", {artifactId}]]);
  }
  assert.deepEqual(f.errors, []);
});


test("VAE encoding is labelled as encoding rather than audio generation", async t => {
  const f = await fixture(t, {engineIds: ["audio_lab"], family: "audio", generate: false, check: false});
  const modes = f.panel.querySelectorAll("select").find(node => node.children.some(option => option.value === "vae_encode"));
  assert.ok(modes);
  modes.value = "vae_encode"; modes.listeners.get("change")();
  await flush(); await flush();
  await f.click("Check request");
  assert.equal(f.control("Encode audio").disabled, false);
  assert.deepEqual(f.errors, []);
});

for (const scored of [true, false]) test(`Ranked audio exposes exact candidate playback, scored=${scored}`, async t => {
  const f = await fixture(t, { engineIds: ["ace_step"], family: "audio", generate: false });
  const ids = ["e", "f"].map(letter => `sha256:${letter.repeat(64)}`);
  f.setStatus(() => f.projection("completed", 2));
  await f.click("Create audio");
  f.pending.resolve({mode:"generate_ranked", scoring_failed:!scored, candidates:ids.map((id,index) => ({
    candidate_index:2-index, rank:scored ? index+1 : null, score:scored ? .7-index*.2 : null,
    best:scored && index===0, score_failed:!scored,
    artifact:{artifact_id:id,media_type:"audio/wav"}, technical:{duration_seconds:10}
  }))});
  await flush(); await flush();
  assert.match(f.panel.textContent,/Saved audio candidates/);
  if (scored) assert.match(f.panel.textContent,/Top score.*0.700/s);
  else { assert.match(f.panel.textContent,/Scoring incomplete/); assert.doesNotMatch(f.panel.textContent,/Top score|0.000/); }
  await f.click("Open candidate 2"); await f.click("Open candidate 1");
  assert.deepEqual(f.navigation,ids.map(artifactId => ["media","player",{artifactId}]));
  assert.deepEqual(f.errors,[]);
});


for (const outcome of ["completed", "failed"]) test(`Omni worker load feedback clears after ${outcome}`, async t => {
  const load = deferred();
  let catalogReads = 0;
  const definition = JSON.parse(readFileSync(new URL("../../config/product/omni-engines.json", import.meta.url)))
    .engines.find(row => row.engine_id === "minicpm_o");
  const f = await fixture(t, {generate:false, check:false,
    schema:{properties:{text:{type:"string"},voice:{type:"string"}},required:["text"]}, clientOverrides:{
    loadWorker:()=>load.promise,
    catalog: async () => {
      catalogReads++;
      return { engines: [{ definition, component_status: "installed", runtime_ready: true,
        workers: [{ definition: {worker_id:"worker-test",capability_id:definition.runtime_capability_id,supports_load:true},
          state: catalogReads === 1 ? "ready" : "degraded" }] }] };
    }
  }});
  const find = node => node.tagName === "label" && node.children[0]?.textContent === "Worker confirmation"
    ? node : node.children.map(find).find(Boolean);
  const field = name => f.panel.querySelectorAll("input,textarea").find(node => node.name === name);
  for (const [name,value] of [["text","Keep this complete narration"],["voice","clear natural voice"]]) {
    const input=field(name); assert.ok(input,name); input.value=value; input.listeners.get("input")();
  }
  await f.click("Check request");
  const confirmation = find(f.panel).querySelector("input");
  confirmation.value = "load:worker-test"; confirmation.listeners.get("input")();
  await f.click("Load worker");
  const notices = () => f.panel.querySelectorAll("p").filter(n => n.getAttribute("aria-busy") === "true");
  assert.equal(notices().length, 1);
  assert.match(notices()[0].textContent, /Omni worker load in progress/i);
  assert.equal(notices()[0].getAttribute("role"), "status");
  assert.doesNotMatch(f.panel.textContent, /Review the settings, then check and run your request/);
  if (outcome === "completed") load.resolve({loaded:true});
  else load.reject(new Error("Load refused"));
  await flush(); await flush();
  assert.equal(notices().length, 0);
  if (outcome === "failed") assert.match(f.panel.textContent, /Load refused/);
  assert.equal(catalogReads, 2, "Success or uncertain failure reconciles once, without retrying the effect");
  assert.match(f.panel.textContent, /Degraded/);
  assert.equal(field("text").value,"Keep this complete narration");
  assert.equal(field("voice").value,"clear natural voice");
  assert.equal(f.control("Chat").disabled,true,"Worker reconciliation requires a fresh request check");
  await f.click("Check request");
  assert.deepEqual(f.dryRunRequests.at(-1),{text:"Keep this complete narration",voice:"clear natural voice"});
});


test("Omni streaming controls preserve the user's open panel through checks and edits", async t => {
  const f = await fixture(t, { generate: false, schema: {
    properties: {}, required: [], streaming_supported: true
  } });
  const find = node => node.tagName === "details" && node.children[0]?.textContent === "Streaming and request timeout"
    ? node : node.children.map(find).find(Boolean);
  let panel = find(f.panel);
  panel.open = true;
  panel.listeners.get("toggle")?.();
  await f.click("Check request");
  panel = find(f.panel);
  assert.equal(panel.open, true, "An opened panel must survive a request check");
  const timeout = panel.querySelectorAll("input").find(n => n.type === "number");
  timeout.value = "180";
  timeout.listeners.get("input")();
  await f.click("Check request");
  panel = find(f.panel);
  assert.equal(panel.open, true);
  assert.equal(String(panel.querySelectorAll("input").find(n => n.type === "number").value), "180");
  panel.open = false;
  panel.listeners.get("toggle")();
  await f.click("Check request");
  assert.equal(find(f.panel).open, false);
});


async function resourceWaitFixture(t) {
  const requests = [];
  let operation;
  const f = await fixture(t, {generate:false, schema:{
    properties:{text:{type:"string",default:"Original audio request"}},required:["text"],streaming_supported:false
  }, clientOverrides:{
    generate: async ({signal, ...request}) => {
      requests.push(structuredClone(request));
      operation = {capability_id:"omni.generate",operation_id:request.operationId,engine_id:request.engineId,
        revision:requests.length,state:"reserved",failure_code:"omni.resource_wait"};
      throw new Error("Waiting for system resources; no generation started.");
    },
    operation: async () => operation,
    cancel: async id => {
      assert.equal(id,operation.operation_id);
      operation = {...operation,revision:operation.revision+1,state:"cancelled",failure_code:"omni.cancelled_by_request"};
      return {operation};
    }
  }});
  await f.click("Chat"); await flush(); await flush();
  return {...f,requests,setOperation:value=>{operation={...operation,...value};}};
}

test("Omni resource retry reuses the exact saved request and keys without a fresh generation", async t => {
  const f = await resourceWaitFixture(t);
  assert.match(f.panel.textContent,/Waiting for system resources/);
  assert.doesNotMatch(f.panel.textContent,/Running.*omni.resource_wait/);
  assert.equal(f.control("Chat").disabled,true);
  await f.click("Retry saved request"); await flush(); await flush();
  assert.equal(f.requests.length,2);
  assert.deepEqual(f.requests[1],f.requests[0]);
  f.setOperation({state:"completed",revision:20,failure_code:null});
  await f.click("Refresh status");
  assert.equal(f.panel.querySelectorAll("button").some(n=>n.textContent==="Retry saved request"),false);
});

test("Omni resource retry refuses changed inputs and cancellation allows a fresh request", async t => {
  const f = await resourceWaitFixture(t);
  const label = f.panel.querySelectorAll("label").find(n=>n.children[0]?.textContent?.startsWith("Text"));
  const input = label.querySelector("textarea,input");
  input.value="Different audio request"; input.listeners.get("input")();
  assert.equal(f.control("Retry saved request").disabled,true);
  await f.click("Check request");
  assert.equal(f.control("Chat").disabled,true);
  assert.equal(f.control("Retry saved request").disabled,true);
  assert.equal(f.requests.length,1);
  await f.click("Cancel");
  await f.click("Check request"); await f.click("Chat"); await flush(); await flush();
  assert.equal(f.requests.length,2);
  assert.notEqual(f.requests[1].operationId,f.requests[0].operationId);
  assert.notEqual(f.requests[1].idempotencyKey,f.requests[0].idempotencyKey);
  assert.equal(f.requests[1].request.text,"Different audio request");
});


test("Omni lost acknowledgement and unavailable status cannot replace an unsettled request", async t => {
  const requests = [], statusIds = [];
  let settled = null;
  const f = await fixture(t, {generate:false, clientOverrides:{
    generate: async ({signal, ...request}) => {
      requests.push(structuredClone(request));
      throw new Error("Generation acknowledgement lost");
    },
    operation: async id => {
      statusIds.push(id);
      if (!settled) throw new Error("Status temporarily unavailable");
      return settled;
    }
  }});
  await f.click("Chat"); await flush(); await flush();
  const original = structuredClone(requests[0]);
  await f.click("Check request");
  assert.equal(f.control("Chat").disabled,true);
  // The click handler must also refuse a stale enabled control/event.
  f.control("Chat").listeners.get("click")(); await flush();
  assert.equal(requests.length,1);
  assert.deepEqual(requests[0],original);
  assert.match(f.panel.textContent,/Settle or cancel the saved request/);
  assert.equal(f.control("Retry saved request").disabled,false);
  settled = {capability_id:"omni.generate",operation_id:"other-request",engine_id:original.engineId,
    revision:2,state:"completed"};
  await f.click("Refresh status"); await f.click("Check request");
  assert.equal(f.control("Chat").disabled,true,"Unrelated terminal status cannot settle this request");
  assert.ok(statusIds.every(id=>id===original.operationId));
  settled = {...settled,operation_id:original.operationId};
  await f.click("Refresh status"); await f.click("Check request");
  assert.equal(f.control("Chat").disabled,false);
  await f.click("Chat"); await flush(); await flush();
  assert.equal(requests.length,2);
  assert.notEqual(requests[1].operationId,original.operationId);
  assert.notEqual(requests[1].idempotencyKey,original.idempotencyKey);
});

for (const accepted of [false, true]) {
  test(`Omni unknown original replay ${accepted ? "fences accepted work" : "starts missing work once"}`, async t => {
    const requests = [];
    let durable = null, effects = 0, failReplay = true;
    const f = await fixture(t, {generate:false, schema:{
      properties:{text:{type:"string",default:"Original request"}}, required:["text"], streaming_supported:false
    }, clientOverrides:{
      generate: async ({signal, ...request}) => {
        requests.push(structuredClone(request));
        if (requests.length === 1) {
          if (accepted) { durable = {capability_id:"omni.generate",operation_id:request.operationId,
            engine_id:request.engineId,state:"indeterminate",revision:1}; effects++; }
          throw new Error("Acknowledgement lost");
        }
        assert.deepEqual(request,requests[0],"Every retry preserves both identities and the full payload");
        if (failReplay) throw Object.assign(new Error("Runtime unavailable"),{code:"omni.worker_not_loaded"});
        if (accepted) throw Object.assign(new Error("Prior attempt remains indeterminate"),
          {code:"omni.indeterminate_prior_attempt",status:409});
        if (!durable) { effects++; durable = {capability_id:"omni.generate",operation_id:request.operationId,
          engine_id:request.engineId,state:"completed",revision:1}; }
        return {operation:durable};
      },
      operation: async id => {
        assert.equal(id,requests[0].operationId);
        if (requests.length < 3) throw Object.assign(new Error("Original not found"),{code:"omni.operation_not_found",status:404});
        return durable;
      }
    }});
    await f.click("Chat"); await flush(); await flush();
    await f.click("Check request");
    assert.equal(f.control("Chat").disabled,true);
    assert.equal(requests.length,1,"No automatic replay on failed status or check");
    assert.match(f.panel.textContent,/may start the original request/);
    assert.doesNotMatch(f.panel.textContent,/cancel this request before starting/);
    const input = f.panel.querySelectorAll("label").find(n=>n.children[0]?.textContent?.startsWith("Text")).querySelector("textarea,input");
    input.value="Changed request"; input.listeners.get("input")();
    assert.equal(f.control("Retry saved request").disabled,true);
    f.control("Retry saved request").listeners.get("click")(); await flush();
    assert.equal(requests.length,1,"A stale click cannot replay changed settings");
    input.value="Original request"; input.listeners.get("input")(); await f.click("Check request");
    await f.click("Retry saved request"); await flush(); await flush();
    assert.equal(requests.length,2);
    assert.equal(f.control("Chat").disabled,true,"A further error cannot discard the original");
    failReplay=false;
    await f.click("Retry saved request"); await flush(); await flush();
    assert.equal(requests.length,3);
    assert.equal(effects,1,"The original intent runs at most once");
    assert.ok(requests.every(request=>JSON.stringify(request)===JSON.stringify(requests[0])));
    await f.click("Check request");
    assert.equal(f.control("Chat").disabled,accepted,"An unsettled accepted original stays fenced");
    if (accepted) {
      assert.equal(f.control("Recover").disabled,false);
      assert.equal(f.panel.querySelectorAll("button").some(n=>n.textContent==="Retry saved request"),false);
      durable={...durable,state:"completed",revision:2}; await f.click("Refresh status");
      await f.click("Check request"); assert.equal(f.control("Chat").disabled,false);
    }
  });
}


test("failed Stop reconciles a retired worker once and retains the response error", async t => {
  let catalogReads = 0, stops = 0;
  const definition = JSON.parse(readFileSync(new URL("../../config/product/omni-engines.json", import.meta.url)))
    .engines.find(row => row.engine_id === "minicpm_o");
  const f = await fixture(t, {generate:false, check:false, clientOverrides:{
    stopWorker: async (id, options) => {
      stops++; assert.equal(id, "worker-test"); assert.equal(options.confirmation, "stop:worker-test");
      throw new Error("Stop response lost");
    },
    catalog: async () => ({engines:[{definition,component_status:"installed",runtime_ready:true,
      workers: ++catalogReads === 1 ? [{definition:{worker_id:"worker-test",
        capability_id:definition.runtime_capability_id,supports_hard_release:true},state:"ready"}] : []}]})
  }});
  const find = node => node.tagName === "label" && node.children[0]?.textContent === "Worker confirmation"
    ? node : node.children.map(find).find(Boolean);
  const confirmation = find(f.panel).querySelector("input");
  confirmation.value="stop:worker-test"; confirmation.listeners.get("input")();
  await f.click("Stop worker"); await flush(); await flush();
  assert.equal(stops,1); assert.equal(catalogReads,2);
  assert.match(f.panel.textContent,/Stop response lost/);
  assert.match(f.panel.textContent,/No worker running/);
  assert.equal(f.control("Stop worker").disabled,true);
});


test("explicit worker retry replaces the old warning with current progress", async t => {
  const retry = deferred();
  let catalogReads=0, loads=0;
  const definition=JSON.parse(readFileSync(new URL("../../config/product/omni-engines.json",import.meta.url)))
    .engines.find(row=>row.engine_id==="minicpm_o");
  const f=await fixture(t,{generate:false,check:false,clientOverrides:{
    loadWorker:()=>{ loads++; return loads===1 ? Promise.reject(new Error("Previous admission refused")) : retry.promise; },
    catalog:async()=>{ catalogReads++; return {engines:[{definition,component_status:"installed",runtime_ready:true,
      workers:[{definition:{worker_id:"worker-test",capability_id:definition.runtime_capability_id,supports_load:true},state:"ready"}]}]}; }
  }});
  const find=node=>node.tagName==="label" && node.children[0]?.textContent==="Worker confirmation"
    ? node : node.children.map(find).find(Boolean);
  const confirm=()=>{ const input=find(f.panel).querySelector("input"); input.value="load:worker-test"; input.listeners.get("input")(); };
  confirm(); await f.click("Load worker"); await flush(); await flush();
  assert.match(f.panel.textContent,/Previous admission refused/);
  assert.equal(loads,1);
  confirm(); await f.click("Load worker"); await flush();
  assert.doesNotMatch(f.panel.textContent,/Previous admission refused/);
  assert.match(f.panel.textContent,/Omni worker load in progress/i);
  assert.equal(loads,2);
  retry.reject(new Error("Current load failed")); await flush(); await flush();
  assert.match(f.panel.textContent,/Current load failed/);
  assert.doesNotMatch(f.panel.textContent,/Previous admission refused/);
  assert.equal(loads,2); assert.equal(catalogReads,3);
});


test("MiniMax lifecycle retry clears the old warning and retains the new failure", async t => {
  const retry=deferred(); let reads=0, unloads=0;
  const definition=JSON.parse(readFileSync(new URL("../../config/product/omni-engines.json",import.meta.url)))
    .engines.find(row=>row.engine_id==="minimax_music3");
  const f=await fixture(t,{engineIds:["minimax_music3"],family:"audio",generate:false,check:false,clientOverrides:{
    unloadMiniMax:({confirmation})=>{ assert.equal(confirmation,"unload:minimax_music3"); unloads++;
      return unloads===1 ? Promise.reject(new Error("Previous unload response lost")) : retry.promise; },
    catalog:async()=>{ reads++; return {engines:[{definition,component_status:"installed",runtime_ready:true,workers:[]}]}; }
  }});
  const confirm=()=>{ const label=f.panel.querySelectorAll("label").find(n=>n.children[0]?.textContent==="Unload confirmation");
    const input=label.querySelector("input"); input.value="unload:minimax_music3"; input.listeners.get("input")(); };
  confirm(); await f.click("Unload runtime"); await flush(); await flush();
  assert.match(f.panel.textContent,/Previous unload response lost/);
  confirm(); await f.click("Unload runtime"); await flush();
  assert.doesNotMatch(f.panel.textContent,/Previous unload response lost/);
  assert.match(f.panel.textContent,/MiniMax runtime unload in progress/i);
  retry.reject(new Error("Current cleanup uncertain")); await flush(); await flush();
  assert.match(f.panel.textContent,/Current cleanup uncertain/);
  assert.doesNotMatch(f.panel.textContent,/Previous unload response lost/);
  assert.equal(unloads,2); assert.equal(reads,3);
});

test("finish workspace keeps its draft, active submission and result across product updates", async t => {
  const {createFinishWorkspaceRenderer}=await import("../../src/agent_rocko/ui/finish-workspace.js");
  const {MEDIA_AUDIO_EFFECTS}=await import("../../src/agent_rocko/ui/media-process-client.js");
  const prior={document:globalThis.document,Option:globalThis.Option};
  globalThis.document=fakeDocument(); globalThis.document.createElementNS=(_ns,tag)=>new Node(tag);
  globalThis.Option=class extends Node {constructor(label,value){super("option");this.textContent=label;this.value=value;}};
  const panel=new Node("main"), errors=[], pending=deferred(); let catalogs=0, submits=0, signal;
  const source=`sha256:${"a".repeat(64)}`, output=`sha256:${"b".repeat(64)}`;
  const mount=createFinishWorkspaceRenderer({panel:()=>panel,selectedArtifactId:()=>"",
    effects:MEDIA_AUDIO_EFFECTS,limits:{maximumAudioEdits:64},makeIdentity:prefix=>`${prefix}-one`,
    notify:()=>{},reportError:(_context,error)=>errors.push(error),client:{
      audioCapabilities:async()=>{catalogs++;return {output_formats:{wav:true}};},
      finishCapabilities:async()=>{catalogs++;return {availability:{available:true},capability_matrix:{
        modes:["audio_finish","extract_audio"],containers:["wav"],audio_codecs:["pcm_s16le"],video_codecs:[]}};},
      analyzeFinish:async plan=>({plan:structuredClone(plan)}),
      submitFinish:request=>{submits++;signal=request.signal;assert.equal(request.plan.mode,"extract_audio");return pending.promise;}
    }})();
  t.after(()=>{mount.dispose();Object.assign(globalThis,prior);}); await flush();
  const control=label=>panel.querySelectorAll("button").find(n=>n.textContent===label);
  const click=async label=>{const n=control(label);assert.ok(n,label);assert.equal(n.disabled,false);n.listeners.get("click")();await flush();};
  const field=label=>[...panel.querySelectorAll("label"),...panel.querySelectorAll("div")].find(n=>n.className==="creator-field"&&n.children[0]?.textContent===label).querySelector("input,select");
  assert.deepEqual(errors,[]);
  assert.equal(control("Load waveform").disabled,true);assert.equal(control("Check edit").disabled,true);
  field("Source audio *").value=source;field("Source audio *").listeners.get("input")();
  assert.equal(control("Load waveform").disabled,false,"a selected source makes the next action usable without a remount");
  field("Source audio *").value="";field("Source audio *").listeners.get("input")();
  assert.equal(control("Load waveform").disabled,true);assert.equal(control("Check edit").disabled,true);
  field("Source audio *").value=source;field("Source audio *").listeners.get("input")();
  assert.equal(control("Load waveform").disabled,false);assert.equal(control("Check edit").disabled,false);
  await click("Finish & Convert");
  field("Primary media *").value=source;field("Primary media *").listeners.get("input")();
  field("Mode").value="extract_audio";field("Mode").listeners.get("change")();
  await click("Analyze finish"); await click("Finish media");
  const original=field("Primary media *");
  assert.equal(typeof mount.onProductState,"function","Product polling must not remount this independent workspace");
  mount.onProductState({status:"ready",updatedAtMs:1},{status:"ready",updatedAtMs:0},{displayChanged:true,snapshotChanged:true});
  assert.strictEqual(field("Primary media *"),original);
  assert.equal(original.value,source); assert.equal(signal.aborted,false); assert.equal(submits,1);assert.equal(catalogs,2);
  pending.resolve({operation:{operation_id:"media-finish-operation-one",state:"completed",final_receipt:{output_artifact_id:output}}});
  await flush(); await flush();
  mount.onProductState({status:"ready",updatedAtMs:2},{status:"ready",updatedAtMs:1},{displayChanged:true});
  assert.match(panel.textContent,/LATEST FINISH RESULT/);assert.ok(panel.textContent.includes(output));
  assert.equal(field("Mode").value,"extract_audio");assert.equal(submits,1);assert.equal(catalogs,2);assert.deepEqual(errors,[]);
});
