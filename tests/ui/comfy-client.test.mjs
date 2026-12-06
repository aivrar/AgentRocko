import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  ComfyClient,
  ComfyClientError
} from "../../src/agent_rocko/ui/comfy-client.js";

const PHASES = [
  "validate", "dry_run", "submit", "admit", "start", "progress", "persist", "verify",
  "review", "complete", "cancel", "fail", "recover", "drain", "unload", "cleanup"
];
const INSTANCE_ID = "comfyui.test";
const WORKFLOW_ID = "portrait-base";
const OPERATION_ID = "comfy-ui-operation-1";

test("bounded wait validates observed versus saved state and preserves cancellation", async () => {
  const controller = new AbortController();
  const calls = [];
  const base = { operation: operation(), observation: { state: "completed", progress_fraction: 1 },
    reason: "terminal", refresh_required: true, polls: 1, elapsed_seconds: 0.2 };
  let response = structuredClone(base);
  const client = new ComfyClient({ invoke: async (path, options) => { calls.push({ path, ...options }); return response; } });
  const result = await client.wait(OPERATION_ID, { timeoutSeconds: 10, pollIntervalSeconds: 2, signal: controller.signal });
  assert.equal(result.operation.state, "active");
  assert.equal(result.observation.state, "completed");
  assert.deepEqual(calls[0].body, { action: "wait", operation_id: OPERATION_ID, timeout_seconds: 10, poll_interval_seconds: 2 });
  assert.equal(calls[0].signal, controller.signal);
  assert.equal(calls[0].timeoutMs, 15000);
  for (const patch of [{ polls: 6 }, { reason: "timeout" }, { elapsed_seconds: NaN }, { refresh_required: "yes" },
    { operation: { ...operation(), operation_id: "other" } }, { observation: { state: "active", progress_fraction: 2 } }]) {
    response = { ...base, ...patch };
    await assert.rejects(client.wait(OPERATION_ID, { timeoutSeconds: 10 }), ComfyClientError);
  }
  response = { ...base, observation: { state: "active", progress_fraction: null }, reason: "timeout", refresh_required: false };
  assert.equal((await client.wait(OPERATION_ID)).reason, "timeout");
  assert.equal((await client.wait(OPERATION_ID, { timeoutSeconds: 600, pollIntervalSeconds: 0.5 })).reason, "timeout");
  assert.equal(calls.at(-1).timeoutMs, 605000);
  await assert.rejects(client.wait(OPERATION_ID, { timeoutSeconds: 601 }), RangeError);
  await assert.rejects(client.wait(OPERATION_ID, { pollIntervalSeconds: 0 }), RangeError);
});

test("saved Comfy run pages validate bounds and remain read-only", async () => {
  const calls = [];
  let response = { operations: [operation()], next_cursor: "comfy:next", refreshes_runtime: false };
  const client = new ComfyClient({ invoke: async (_path, { body }) => { calls.push(body); return response; } });
  assert.equal((await client.history({ limit: 1 })).operations[0].operation_id, OPERATION_ID);
  assert.deepEqual(calls[0], { action: "history", limit: 1 });
  response = { operations: [], next_cursor: null, refreshes_runtime: false };
  await client.history({ afterDocumentId: "comfy:next" });
  assert.equal(calls[1].after_document_id, "comfy:next");
  response = { operations: [operation(), operation()], next_cursor: null, refreshes_runtime: false };
  await assert.rejects(client.history({ limit: 1 }), ComfyClientError);
  await assert.rejects(client.history({ limit: 26 }), RangeError);
});
const SHA = "a".repeat(64);
const TOKEN = "b".repeat(64);
const ARTIFACT_ID = `sha256:${SHA}`;
const EPOCH_NS = 1_789_880_900_000_000_000;

test("queue observation validates exact owned scope and never claims effects", async () => {
  const calls = [];
  const base = { entries: [{ operation_id: OPERATION_ID, instance_id: INSTANCE_ID,
    worker_generation: 1, source_revision: 2, queue_state: "pending" }], snapshot_count: 1, mutates_runtime: false };
  let response = structuredClone(base);
  const client = new ComfyClient({ invoke: async (_path, { body }) => { calls.push(body); return response; } });
  assert.equal((await client.queueState([OPERATION_ID])).entries[0].queue_state, "pending");
  assert.deepEqual(calls[0], { action: "queue", operation_ids: [OPERATION_ID] });
  for (const patch of [{ entries: [] }, { mutates_runtime: true }, { snapshot_count: 2 },
    { entries: [{ ...base.entries[0], operation_id: "foreign-run" }] },
    { entries: [{ ...base.entries[0], prompt_id: "private-id" }] },
    { entries: [{ ...base.entries[0], queue_state: "made-up" }] }]) {
    response = { ...base, ...patch };
    await assert.rejects(client.queueState([OPERATION_ID]), ComfyClientError);
  }
  const count = calls.length;
  for (const invalid of [[], [OPERATION_ID, OPERATION_ID], Array.from({ length: 26 }, (_, n) => `run-${n}`)]) {
    await assert.rejects(client.queueState(invalid), TypeError);
    await assert.rejects(client.clearPending(invalid), TypeError);
  }
  assert.equal(calls.length, count);
});

test("pending removal preserves skipped and failed outcomes without false success", async () => {
  const calls = [];
  const skipped = { operation_id: OPERATION_ID, operation: operation(), error: null,
    cleared: false, reason: "started_before_delete" };
  let response = { results: [skipped] };
  const client = new ComfyClient({ invoke: async (_path, { body }) => { calls.push(body); return response; } });
  assert.equal((await client.clearPending([OPERATION_ID])).results[0].operation.state, "active");
  assert.deepEqual(calls[0], { action: "clear_pending", operation_ids: [OPERATION_ID] });
  for (const patch of [{ cleared: true }, { reason: "cleared", cleared: true },
    { reason: "failed" }, { operation_id: "foreign-run" }]) {
    response = { results: [{ ...skipped, ...patch }] };
    await assert.rejects(client.clearPending([OPERATION_ID]), ComfyClientError);
  }
  response = { results: [{ ...skipped, operation: operation({ state: "cancelled" }), cleared: true, reason: "cleared" }] };
  assert.equal((await client.clearPending([OPERATION_ID])).results[0].cleared, true);
  response = { results: [{ ...skipped, operation: null, reason: "failed",
    error: { code: "comfy.upstream_failed", message: "Reply lost", status: 502 } }] };
  assert.equal((await client.clearPending([OPERATION_ID])).results[0].error.status, 502);
});

test("batch cancellation keeps per-run failures and rejects mismatched identities", async () => {
  const calls = [];
  let response = { results: [{ operation_id: OPERATION_ID, operation: operation({ state: "cancelled" }), error: null },
    { operation_id: "other-run", operation: null, error: { code: "comfy.upstream_failed", message: "Exact cancellation refused", status: 502 } }] };
  const client = new ComfyClient({ invoke: async (_path, { body }) => { calls.push(body); return response; } });
  assert.equal((await client.cancelBatch([OPERATION_ID, "other-run"])).results[1].error.status, 502);
  assert.deepEqual(calls[0], { action: "cancel_batch", operation_ids: [OPERATION_ID, "other-run"] });
  await assert.rejects(client.cancelBatch([OPERATION_ID, OPERATION_ID]), TypeError);
  response = { results: response.results.slice().reverse() };
  await assert.rejects(client.cancelBatch([OPERATION_ID, "other-run"]), ComfyClientError);
  response = { results: [] };
  await assert.rejects(client.cancelBatch([OPERATION_ID]), ComfyClientError);
});

test("Comfy null optional projections retain typed client errors", async () => {
  const source = {kind: "huggingface_file", repository_id: "owner/vae", revision: "c".repeat(40), filename: "weights.safetensors", sha256: SHA};
  for (const response of [null, undefined]) {
    const client = new ComfyClient({invoke: async () => response});
    await assert.rejects(client.supervisorStatus(), ComfyClientError);
    await assert.rejects(client.modelAssets(), ComfyClientError);
    await assert.rejects(client.bindModel("vae", source, {dryRun: false}), ComfyClientError);
  }
  const client = new ComfyClient({invoke: async () => ({binding: null, status: "bound", verified: true, single_copy: true, loads_weights: false, downloads: false})});
  await assert.rejects(client.bindModel("vae", source, {dryRun: false}), ComfyClientError);
});

test("Comfy supervisor status accepts bounded worker inventory and legacy responses", async () => {
  const inventory = { workers: [{ instance_id: "comfyui.stopped", generation: 1, state: "stopped", has_process: true, cleanup_verified: true }], next_worker_id: null, has_more: false, revision: 2 };
  let response = { supervisors: [], worker_inventory: inventory };
  const client = new ComfyClient({ invoke: async () => response });
  assert.deepEqual(await client.supervisorStatus(), response);
  for (const corrupt of [
    v => { v.workers.push(structuredClone(v.workers[0])); },
    v => { v.workers[0].state = "invented"; },
    v => { v.workers[0].cleanup_verified = "true"; },
    v => { v.workers[0].generation = 0; },
    v => { v.workers = Array.from({length: 101}, () => v.workers[0]); },
    v => { v.next_worker_id = "unexpected"; },
    v => { v.has_more = true; },
    v => { v.revision = null; }
  ]) {
    const bad = structuredClone(inventory); corrupt(bad);
    response = { supervisors: [], worker_inventory: bad };
    await assert.rejects(client.supervisorStatus(), ComfyClientError);
  }
  response = { supervisors: [], worker_inventory: { workers: [], next_worker_id: "other-worker", has_more: true, revision: 3 } };
  assert.deepEqual(await client.supervisorStatus(), response);
  response = { supervisors: [], worker_inventory: { workers: [], next_worker_id: null, has_more: false, revision: null } };
  assert.deepEqual(await client.supervisorStatus(), response);
  response = { supervisors: [] };
  assert.deepEqual(await client.supervisorStatus(), response);
});

test("Comfy model-volume bindings and retention preserve exact identity", async () => {
  const source = { kind: "huggingface_file", repository_id: "owner/vae", revision: "c".repeat(40), filename: "weights.safetensors", sha256: SHA };
  const binding = { binding_id: TOKEN, category: "vae", name: `ar-hub/${TOKEN}/weights.safetensors`, source, size_bytes: 123, storage: {kind: "hub_pins", owner: SHA} };
  const assets = { categories: ["vae"], available: [{source, size_bytes: 123}], bindings: [{...binding, present: true}], has_more: false, loads_weights: false, downloads: false,
    retention: {present_bindings: 1, model_volume_bindings: 1, unique_retained_weight_bytes: 123, note: "Shared weights remain until unbound."} };
  let response = structuredClone(assets);
  const client = new ComfyClient({invoke: async () => response});
  assert.deepEqual(await client.modelAssets(), assets);
  for (const corrupt of [v => {v.bindings[0].storage.kind = "symlink";}, v => {v.bindings[0].storage.owner = "../other";},
    v => {v.retention.present_bindings = 0;}, v => {v.retention.model_volume_bindings = 0;}, v => {v.retention.unique_retained_weight_bytes = -1;}]) {
    response = structuredClone(assets); corrupt(response);
    await assert.rejects(client.modelAssets(), ComfyClientError);
  }
  const effect = {binding, status: "bound", verified: true, single_copy: true, loads_weights: false, downloads: false,
    retention: {binding_id: TOKEN, storage: "hub_pins", weight_bytes: 123, release_action: "model_unbind", notice: "Shared, not copied."}};
  response = structuredClone(effect);
  assert.deepEqual(await client.bindModel("vae", source, {dryRun: false}), effect);
  for (const corrupt of [v => {v.retention.binding_id = SHA;}, v => {v.retention.storage = "state";}, v => {v.retention.weight_bytes = 124;}, v => {v.retention.release_action = "delete";}]) {
    response = structuredClone(effect); corrupt(response);
    await assert.rejects(client.bindModel("vae", source, {dryRun: false}), ComfyClientError);
  }
});

test("shared model files preserve reviewed identity and reject untruthful effects", async () => {
  const source = { kind: "huggingface_file", repository_id: "owner/vae", revision: "c".repeat(40), filename: "weights.safetensors", sha256: SHA };
  const binding = { binding_id: TOKEN, category: "vae", name: `ar-hub/${TOKEN}/weights.safetensors`, source, size_bytes: 123 };
  const assets = { categories: ["checkpoints", "vae"], available: [{ source, size_bytes: 123 }], bindings: [{ ...binding, present: true }], has_more: false, loads_weights: false, downloads: false };
  const calls = [];
  let response = assets;
  const client = new ComfyClient({ invoke: async (_path, { body }) => { calls.push(body); return response; } });
  assert.deepEqual(await client.modelAssets(), assets);
  response = { binding, status: "planned", verified: false, single_copy: true, loads_weights: false, downloads: false };
  assert.deepEqual(await client.bindModel("vae", source), response);
  assert.equal(calls.at(-1).dry_run, true);
  response = { ...response, status: "bound", verified: true };
  assert.deepEqual(await client.bindModel("vae", source, { dryRun: false }), response);
  assert.equal(calls.at(-1).dry_run, false);
  const bound = structuredClone(response);
  for (const corrupt of [
    value => { value.binding.source.sha256 = "d".repeat(64); },
    value => { value.binding.category = "checkpoints"; },
    value => { value.binding.name = "../escape.safetensors"; },
    value => { value.verified = false; },
    value => { value.single_copy = false; },
    value => { value.loads_weights = true; },
  ]) {
    response = structuredClone(bound); corrupt(response);
    await assert.rejects(client.bindModel("vae", source, { dryRun: false }), ComfyClientError);
  }
  response = { binding_id: TOKEN, removed: true, loads_weights: false, downloads: false };
  assert.deepEqual(await client.unbindModel(TOKEN), response);
  response.binding_id = SHA;
  await assert.rejects(client.unbindModel(TOKEN), ComfyClientError);
  response = structuredClone(assets); response.available[0].source.filename = "../unsafe";
  await assert.rejects(client.modelAssets(), ComfyClientError);
});

test("direct downloaded models flow from inventory through review and publication", async () => {
  const source = { kind: "product_artifact", artifact_id: ARTIFACT_ID, filename: "direct.safetensors", sha256: SHA };
  const binding = { binding_id: TOKEN, category: "vae", name: `ar-hub/${TOKEN}/direct.safetensors`, source, size_bytes: 123 };
  let response = { categories: ["vae"], available: [{ source, size_bytes: 123 }], bindings: [], has_more: false, loads_weights: false, downloads: false };
  const calls = [];
  const client = new ComfyClient({ invoke: async (_path, { body }) => { calls.push(body); return response; } });
  assert.deepEqual((await client.modelAssets()).available[0].source, source);
  response = { binding, status: "planned", verified: false, single_copy: true, loads_weights: false, downloads: false };
  await client.bindModel("vae", source);
  assert.deepEqual(calls.at(-1).source, source);
  response = { ...response, status: "bound", verified: true };
  await client.bindModel("vae", source, { dryRun: false });
  assert.equal(calls.at(-1).dry_run, false);
  const count = calls.length;
  await assert.rejects(client.bindModel("vae", { ...source, artifact_id: `sha256:${TOKEN}` }), /artifact identity differs/);
  await assert.rejects(client.bindModel("vae", { ...source, filename: "../escape.safetensors" }), /filename is unsafe/);
  assert.equal(calls.length, count);
});

test("catalog Save accepts the installed server's detailed receipt without weakening validation", async () => {
  // Captured from the real native462 save: compact list fixtures missed this contract difference.
  const saved = JSON.parse(readFileSync(new URL("./fixtures/comfy-catalog-save-response.json", import.meta.url)));
  let response = structuredClone(saved);
  const client = new ComfyClient({ invoke: async () => response });
  const request = {
    workflowId: saved.workflow_id, name: saved.name, description: saved.description, tags: saved.tags,
    workflow: { "1": { class_type: "SaveImage", inputs: { filename_prefix: "qa-workflow462" } } },
    expectedRevision: 0, idempotencyKey: "catalog-save-response-test",
  };
  assert.deepEqual(await client.catalogSave(request), saved);
  response.analysis.class_types = [];
  await assert.rejects(client.catalogSave(request), ComfyClientError);
  response = structuredClone(saved);
  response.analysis.unexpected = true;
  await assert.rejects(client.catalogSave(request), ComfyClientError);
});

test("live node search retains multiline descriptions and repeated positional output types", async () => {
  const saved = JSON.parse(readFileSync(new URL("./fixtures/comfy-node-search-response.json", import.meta.url)));
  let response = structuredClone(saved);
  const client = new ComfyClient({ invoke: async () => response });
  const search = () => client.nodeSearch(saved.instance_id, saved.query, {
    includeSchema: saved.schema_included, exact: saved.exact, limit: saved.limit,
  });
  assert.deepEqual(await search(), saved);
  const split = response.nodes.find((node) => node.class_type === "OmniH3SplitAVLatent");
  assert.deepEqual(split.output_types, ["LATENT", "LATENT"]);
  split.output_names = ["latent", "latent"];
  assert.deepEqual((await search()).nodes.find((node) => node.class_type === split.class_type).output_names, ["latent", "latent"]);
  for (const corrupt of [
    (value) => { value.nodes[0].description = "bad\u0000text"; },
    (value) => { value.nodes[0].description = "x".repeat(1001); },
    (value) => { value.nodes[0].output_types = [42]; },
    (value) => { value.nodes[0].output_types = "LATENT"; },
    (value) => { value.nodes[0].unexpected = true; },
    (value) => { value.returned += 1; },
    (value) => { value.instance_id = "comfyui.another"; },
  ]) {
    response = structuredClone(saved);
    corrupt(response);
    await assert.rejects(search(), ComfyClientError);
  }
});

function instance() {
  return {
    instance_id: INSTANCE_ID,
    worker_id: "comfy.worker.test",
    host: "127.0.0.1",
    port: 18188,
    generation: 1,
    dedicated: true
  };
}

function catalogAnalysis({ detailed = false } = {}) {
  return {
    workflow_sha256: SHA,
    size_bytes: 128,
    node_count: 1,
    class_type_count: 1,
    model_reference_count: 0,
    live_catalog_used: false,
    loads_weights: false,
    ...(detailed ? { class_types: ["SaveImage"], model_references: [] } : {})
  };
}

function catalogEntry({ detailed = false, workflow = false, search = false } = {}) {
  return {
    schema_version: 1,
    workflow_id: WORKFLOW_ID,
    owner_id: "ui-user",
    name: "Portrait base",
    description: "Reusable portrait workflow",
    tags: ["portrait"],
    revision: 1,
    generation: "catalog-generation-1",
    change_token: TOKEN,
    workflow_artifact_id: ARTIFACT_ID,
    analysis: catalogAnalysis({ detailed }),
    created_at_ns: EPOCH_NS,
    updated_at_ns: EPOCH_NS + 1_000_000,
    durable: true,
    deleted: false,
    ...(workflow ? { workflow: { "1": { class_type: "SaveImage", inputs: {} } } } : {}),
    ...(search ? { matched_fields: ["name"], node_classes: ["SaveImage"] } : {})
  };
}

function workflowAnalysis() {
  return {
    schema_version: 1,
    workflow_sha256: SHA,
    size_bytes: 128,
    node_count: 1,
    class_types: ["SaveImage"],
    model_references: [],
    missing_node_types: [],
    blockers: [],
    warnings: [],
    live_catalog_used: false,
    valid: true,
    model_requirements: [],
    unclassified_weight_inputs: [],
    model_categories_checked: [],
    model_catalogs_live: false
  };
}

function operation({ state = "active" } = {}) {
  return {
    schema_version: 1,
    generation: "comfy-generation-1",
    operation_id: OPERATION_ID,
    owner_id: "ui-user",
    source_authority: "creator.comfy",
    source_revision: 1,
    mode: "job",
    state,
    phase: "progress",
    lifecycle: PHASES.map((phase, index) => ({
      phase,
      state: index < 5 ? "completed" : index === 5 ? "in_progress" : "pending",
      observed_at_ns: index <= 5 ? EPOCH_NS + index * 1_000_000 : null,
      reason_code: null
    })),
    jobs: [{
      schema_version: 1,
      job_id: "comfy-job-1",
      operation_id: OPERATION_ID,
      owner_id: "ui-user",
      source_authority: "creator.comfy",
      source_revision: 1,
      state: state === "cancelled" ? "cancelled" : "running",
      phase: "progress",
      attempt: 1,
      progress: { truth: "known", fraction: 0.5 },
      timeout_truth: "unknown",
      cancellation_truth: "known",
      cleanup_truth: "unknown",
      resource_request: {},
      output_artifact_ids: [],
      donor_provenance: {},
      failure: null,
      updated_at_ns: EPOCH_NS + 5_000_000
    }],
    idempotency_key: "comfy-ui-idempotency-1",
    donor_provenance: {},
    final_receipt: null,
    failure: null,
    created_at_ns: EPOCH_NS,
    updated_at_ns: EPOCH_NS + 5_000_000,
    event_cursor: 1
  };
}

test("ComfyClient exposes bounded instance, node, and model discovery with AbortSignal ownership", async () => {
  const calls = [];
  const abort = new AbortController();
  const applicationClient = {
    async invoke(path, options) {
      calls.push({ path, options });
      switch (options.body.action) {
        case "instances": return { instances: [instance()] };
        case "discover": return {
          instance: instance(),
          node_types: ["SaveImage"],
          node_type_count: 1,
          models: ["checkpoints", "vae"],
          system_stats: {},
          loads_weights: false
        };
        case "node_search": return {
          query: "Save",
          exact: false,
          schema_included: false,
          catalog_node_count: 1,
          matched_total: 1,
          returned: 1,
          limit: 10,
          has_more: false,
          nodes: [{
            class_type: "SaveImage",
            display_name: "Save Image",
            category: "image",
            description: "Save output",
            search_aliases: [],
            output_node: true,
            input_names: { required: ["images"] },
            output_types: [],
            output_names: []
          }],
          instance_id: INSTANCE_ID,
          instance_generation: 1,
          loads_weights: false,
          mutates_state: false
        };
        case "model_search": return {
          folder: "checkpoints",
          query: "base",
          catalog_model_count: 1,
          matched_total: 1,
          returned: 1,
          limit: 20,
          has_more: false,
          models: [{ name: "base.safetensors" }],
          instance_id: INSTANCE_ID,
          instance_generation: 1,
          loads_weights: false,
          mutates_state: false
        };
        default: throw new Error(`unexpected action ${options.body.action}`);
      }
    }
  };
  const client = new ComfyClient(applicationClient, { requestTimeoutMs: 4321 });

  await client.instances({ signal: abort.signal });
  await client.discover({ instanceId: INSTANCE_ID, signal: abort.signal });
  await client.nodeSearch(INSTANCE_ID, "Save", { limit: 10, signal: abort.signal });
  await client.modelSearch(INSTANCE_ID, "checkpoints", { query: "base", limit: 20, signal: abort.signal });

  assert.ok(calls.every(({ path }) => path === "/comfy/actions"));
  assert.ok(calls.every(({ options }) => options.method === "POST" && options.timeoutMs === 4321));
  assert.ok(calls.every(({ options }) => options.signal === abort.signal));
  assert.deepEqual(calls.map(({ options }) => options.body.action), ["instances", "discover", "node_search", "model_search"]);
});

test("ComfyClient preserves workflow catalog paging, search, detail, and no-effect materialization contracts", async () => {
  const calls = [];
  const applicationClient = {
    async invoke(path, options) {
      calls.push({ path, options });
      switch (options.body.action) {
        case "catalog_list": return { workflows: [catalogEntry()], next_cursor: WORKFLOW_ID, has_more: false };
        case "catalog_search": return {
          query: "portrait",
          tags: ["portrait"],
          workflows: [catalogEntry({ search: true })],
          returned_count: 1,
          scanned_count: 1,
          scan_limit: 100,
          graph_bytes_scanned: 128,
          search_text_bytes: 64,
          content_truncated: false,
          budget_exhausted: false,
          next_cursor: WORKFLOW_ID,
          has_more: false
        };
        case "catalog_get": return catalogEntry({ detailed: true, workflow: true });
        case "catalog_materialize": return {
          schema_version: 1,
          status: "materialized",
          source: {
            workflow_id: WORKFLOW_ID,
            owner_id: "ui-user",
            revision: 1,
            generation: "catalog-generation-1",
            change_token: TOKEN,
            workflow_artifact_id: ARTIFACT_ID,
            workflow_sha256: SHA
          },
          materialization_sha256: "c".repeat(64),
          resolved_bindings: [{
            selector: { kind: "alias", alias: "prompt" },
            node_id: "1",
            input: "text",
            value_kind: "string",
            value: "a portrait"
          }],
          workflow: { "1": { class_type: "SaveImage", inputs: {} } },
          analysis: {},
          static_valid: true,
          live_readiness: "unknown",
          effects: {
            submitted: false,
            catalog_mutated: false,
            artifact_written: false,
            recovery_intent_written: false,
            process_started: false,
            weights_loaded: false,
            network_used: false,
            h1_lease_acquired: false,
            h2_lease_acquired: false
          }
        };
        default: throw new Error(`unexpected action ${options.body.action}`);
      }
    }
  };
  const client = new ComfyClient(applicationClient);

  await client.catalogList({ limit: 10 });
  await client.catalogSearch({ query: "portrait", tags: ["portrait"], limit: 10 });
  await client.catalogGet(WORKFLOW_ID);
  await client.catalogMaterialize({
    workflowId: WORKFLOW_ID,
    expectedRevision: 1,
    expectedChangeToken: TOKEN,
    bindings: [{ selector: { kind: "alias", alias: "prompt" }, value: "a portrait" }]
  });

  assert.ok(calls.every(({ path }) => path === "/comfy/workflows"));
  assert.deepEqual(calls.map(({ options }) => options.body.action), ["catalog_list", "catalog_search", "catalog_get", "catalog_materialize"]);
  assert.deepEqual(calls.at(-1).options.body, {
    action: "catalog_materialize",
    workflow_id: WORKFLOW_ID,
    expected_revision: 1,
    expected_change_token: TOKEN,
    bindings: [{ selector: { kind: "alias", alias: "prompt" }, value: "a portrait" }]
  });
});

test("ComfyClient keeps analysis and symbolic compilation effect-free", async () => {
  const workflow = { "1": { class_type: "SaveImage", inputs: {} } };
  const calls = [];
  const client = new ComfyClient({
    async invoke(path, options) {
      calls.push({ path, options });
      if (options.body.action === "analyze") return {
        analysis: workflowAnalysis(),
        instance: null,
        execution_ready: false,
        live_error: null,
        loads_weights: false
      };
      return {
        workflow,
        report: {
          schema_version: 1,
          node_count: 1,
          connection_count: 0,
          output_nodes: ["save"],
          id_map: { save: "1" },
          defaults_applied: [],
          warnings: [],
          schema_source: "live:/object_info",
          loads_weights: false,
          executes_workflow: false
        },
        instance: instance(),
        loads_weights: false,
        submits_workflow: false
      };
    }
  });

  await client.analyze(workflow);
  await client.compile({ nodes: [{ key: "save", class: "SaveImage", params: {} }], connections: [] }, { instanceId: INSTANCE_ID });

  assert.deepEqual(calls.map(({ options }) => options.body.action), ["analyze", "compile"]);
  assert.equal(calls[0].options.body.require_live, false);
  assert.equal(calls[1].options.body.instance_id, INSTANCE_ID);
});

test("ComfyClient preserves normalized operation identity across submit, status, events, and cancel", async () => {
  const calls = [];
  const client = new ComfyClient({
    async invoke(path, options) {
      calls.push({ path, options });
      if (options.body.action === "events") return {
        event_page: {
          generation: "comfy-generation-1",
          operation_id: OPERATION_ID,
          after_cursor: 0,
          next_cursor: 0,
          has_more: false,
          events: [],
          replacement_snapshot: null
        }
      };
      return { operation: operation({ state: options.body.action === "cancel" ? "cancelled" : "active" }) };
    }
  }, { requestTimeoutMs: 2500, effectTimeoutMs: 9000 });
  const workflow = { "1": { class_type: "SaveImage", inputs: {} } };

  await client.submit({ workflow, operationId: OPERATION_ID, idempotencyKey: "comfy-ui-idempotency-1" });
  await client.status(OPERATION_ID, { refresh: false });
  await client.events(OPERATION_ID, { limit: 50 });
  await client.cancel(OPERATION_ID);

  assert.deepEqual(calls.map(({ options }) => options.body.action), ["submit", "status", "events", "cancel"]);
  assert.equal(calls[0].options.timeoutMs, 9000);
  assert.ok(calls.slice(1, 3).every(({ options }) => options.timeoutMs === 2500));
  assert.equal(calls[3].options.timeoutMs, 9000);
  assert.deepEqual(calls[2].options.body, { action: "events", operation_id: OPERATION_ID, after_cursor: 0, limit: 50 });
});

test("ComfyClient exposes exact supervisor and catalog mutation lifecycle contracts", async () => {
  const calls = [];
  const configuration = {
    instance_id: INSTANCE_ID,
    port: 18388,
    gpu_uuids: [],
    vram_budget_mb_by_gpu: {},
    cpu_memory_mb: 4096,
    vram_mode: "cpu",
    precision: "auto",
    preview_method: "auto",
    disable_pinned_memory: false
  };
  const applicationClient = {
    async invoke(path, options) {
      calls.push({ path, options });
      const { body } = options;
      switch (body.action) {
        case "supervisor_status": return {
          supervisors: [{ configuration, worker: null, ready: false, resource_lease_id: null }]
        };
        case "start": return body.dry_run ? {
          status: "planned",
          configuration,
          loads_weights: false,
          starts_process: false,
          requires_h2: false
        } : {
          status: "ready",
          instance: { ...instance(), instance_id: `comfyui.${INSTANCE_ID}`, worker_id: `comfyui.${INSTANCE_ID}`, port: 18388 }
        };
        case "stop": return {
          worker_id: `comfyui.${INSTANCE_ID}`,
          stopped: true,
          already_absent: true
        };
        case "stop_all": return {
          stopped_count: 1,
          receipts: [{ worker_id: `comfyui.${INSTANCE_ID}`, stopped: true, already_absent: true }]
        };
        case "catalog_save": return catalogEntry({ detailed: true });
        case "catalog_delete": return {
          workflow_id: WORKFLOW_ID,
          revision: 2,
          generation: "catalog-generation-2",
          change_token: "c".repeat(64),
          deleted: true,
          durable: true,
          updated_at_ns: EPOCH_NS + 2_000_000
        };
        case "catalog_events": return {
          workflow_id: WORKFLOW_ID,
          generation: "catalog-generation-2",
          next_revision: 1,
          has_more: false,
          events: [{
            workflow_id: WORKFLOW_ID,
            revision: 1,
            event_type: "saved",
            command_id: "catalog-save-command-1",
            change_token: TOKEN,
            changed_at_ns: EPOCH_NS + 1_000_000
          }]
        };
        default: throw new Error(`unexpected action ${body.action}`);
      }
    }
  };
  const client = new ComfyClient(applicationClient, { requestTimeoutMs: 2500, effectTimeoutMs: 9000 });

  await client.supervisorStatus();
  await client.planStart(configuration);
  await client.start(configuration);
  await client.stop(INSTANCE_ID);
  await client.stopAll({ confirmation: "stop-all-comfy" });
  await client.catalogSave({
    workflowId: WORKFLOW_ID,
    name: "Portrait base",
    description: "Reusable portrait workflow",
    tags: ["portrait"],
    workflow: { "1": { class_type: "SaveImage", inputs: {} } },
    expectedRevision: 0,
    idempotencyKey: "catalog-save-key-1"
  });
  await client.catalogDelete({
    workflowId: WORKFLOW_ID,
    expectedRevision: 1,
    idempotencyKey: "catalog-delete-key-1",
    confirmation: `delete:${WORKFLOW_ID}:1`
  });
  await client.catalogEvents(WORKFLOW_ID, { afterRevision: 0, limit: 100 });

  assert.deepEqual(calls.map(({ options }) => options.body.action), [
    "supervisor_status", "start", "start", "stop", "stop_all", "catalog_save", "catalog_delete", "catalog_events"
  ]);
  assert.equal(calls[1].options.body.dry_run, true);
  assert.equal(calls[2].options.body.dry_run, false);
  assert.equal(calls[2].options.timeoutMs, 660_000);
  assert.equal(calls[0].options.timeoutMs, 2500);
  assert.equal(calls[1].options.timeoutMs, 2500);
  assert.equal(calls[3].options.timeoutMs, 9000);
  assert.deepEqual(calls[6].options.body, {
    action: "catalog_delete",
    workflow_id: WORKFLOW_ID,
    expected_revision: 1,
    idempotency_key: "catalog-delete-key-1",
    confirmation: `delete:${WORKFLOW_ID}:1`
  });
});

test("Comfy launch review accepts reordered JSON keys and rejects changed settings", async () => {
  const configuration = {
    instance_id: INSTANCE_ID, port: 18388, gpu_uuids: ["GPU-z", "GPU-a"],
    vram_budget_mb_by_gpu: { "GPU-z": 2048, "GPU-a": 4096 }, cpu_memory_mb: 4096,
    vram_mode: "normal", precision: "auto", preview_method: "auto", disable_pinned_memory: false
  };
  let change = value => value;
  const client = new ComfyClient({ invoke: async () => ({
    status: "planned", loads_weights: false, starts_process: false, requires_h2: true,
    configuration: change(Object.fromEntries(Object.entries({
      ...configuration, vram_budget_mb_by_gpu: { "GPU-a": 4096, "GPU-z": 2048 }
    }).sort(([a], [b]) => a.localeCompare(b))))
  }) });
  const plan = await client.planStart(configuration);
  assert.deepEqual(plan.configuration, configuration);
  for (const changed of [
    { cpu_memory_mb: 8192 }, { port: 18389 }, { precision: "fp16" },
    { gpu_uuids: ["GPU-a", "GPU-z"] },
    { vram_budget_mb_by_gpu: { "GPU-a": 4096, "GPU-z": 4096 } }
  ]) {
    change = value => ({ ...value, ...changed });
    await assert.rejects(client.planStart(configuration), ComfyClientError);
  }
});

test("Comfy start binds the prefixed worker identity and reviewed placement", async () => {
  const configuration = { instance_id: "comfyui.test", port: 18388, gpu_uuids: [],
    vram_budget_mb_by_gpu: {}, cpu_memory_mb: 4096, vram_mode: "cpu", precision: "auto",
    preview_method: "auto", disable_pinned_memory: false };
  const started = { ...instance(), instance_id: "comfyui.comfyui.test",
    worker_id: "comfyui.comfyui.test", port: 18388 };
  let change = {};
  const client = new ComfyClient({ invoke: async () => ({ status: "ready", instance: { ...started, ...change } }) });
  assert.deepEqual((await client.start(configuration)).instance, started);
  for (const invalid of [{ instance_id: configuration.instance_id }, { worker_id: "comfyui.other" },
    { port: 18389 }, { dedicated: false }]) {
    change = invalid;
    await assert.rejects(client.start(configuration), ComfyClientError);
  }
});

test("ComfyClient rejects unsafe requests and fail-closes on response field drift", async () => {
  let invoked = 0;
  const client = new ComfyClient({
    async invoke() {
      invoked += 1;
      return { instances: [instance()], unexpected: true };
    }
  });

  await assert.rejects(client.instances(), ComfyClientError);
  await assert.rejects(client.modelSearch(INSTANCE_ID, "../models"), TypeError);
  await assert.rejects(client.nodeSearch(INSTANCE_ID, "Save", { limit: 201 }), RangeError);
  await assert.rejects(client.analyze({ "1": { class_type: "SaveImage", inputs: { cfg: Number.NaN } } }), TypeError);
  await assert.rejects(client.instances({ signal: {} }), TypeError);
  assert.equal(invoked, 1);
});

test("Comfy instance may not use the port this page was served from, whatever that port is", async () => {
  const client = new ComfyClient({ invoke: async () => ({ instances: [{ ...instance(), port: 10520 }] }) });
  const previous = Object.getOwnPropertyDescriptor(globalThis, "location");
  try {
    Object.defineProperty(globalThis, "location", { value: { port: "10520", protocol: "http:" }, configurable: true });
    await assert.rejects(client.instances(), ComfyClientError);
    Object.defineProperty(globalThis, "location", { value: { port: "10190", protocol: "http:" }, configurable: true });
    assert.equal((await client.instances()).instances[0].port, 10520);
  } finally {
    if (previous) Object.defineProperty(globalThis, "location", previous);
    else delete globalThis.location;
  }
});

test("Comfy accepts real stop timestamps while keeping identities and counters exact", async () => {
  const receipt = { worker_id: "comfyui.native", generation: 1, prior_state: "ready",
    final_state: "stopped", graceful_result: null, process_survivor_pid: null,
    listener_released: true, cleanup_verified: true, completed_at_ns: EPOCH_NS };
  let change = {};
  const client = new ComfyClient({ invoke: async () => ({ ...receipt, ...change }) });
  assert.deepEqual(await client.stop("native"), receipt);
  for (const value of [0, -1, 1.25, Infinity, NaN, String(EPOCH_NS)]) {
    change = { completed_at_ns: value };
    await assert.rejects(client.stop("native"), ComfyClientError);
  }
  change = { generation: EPOCH_NS };
  await assert.rejects(client.stop("native"), ComfyClientError);
  change = { worker_id: "comfyui.another" };
  await assert.rejects(client.stop("native"), ComfyClientError);
});

test("upstream history cleanup keeps skipped reasons and never claims a false removal", async () => {
  const calls = [];
  const done = operation({ state: "completed" });
  const kept = { operation_id: OPERATION_ID, operation: done, error: null, forgotten: false, reason: "cleanup_pending" };
  let response = { results: [kept] };
  const client = new ComfyClient({ invoke: async (_path, { body }) => { calls.push(body); return response; } });
  assert.equal((await client.forgetHistory([OPERATION_ID])).results[0].reason, "cleanup_pending");
  assert.deepEqual(calls[0], { action: "forget_history", operation_ids: [OPERATION_ID] });
  response = { results: [{ ...kept, forgotten: true, reason: "forgotten" }] };
  assert.equal((await client.forgetHistory([OPERATION_ID])).results[0].forgotten, true);
  for (const patch of [{ forgotten: true }, { reason: "cleared" }, { reason: "failed" }, { cleared: false }]) {
    response = { results: [{ ...kept, ...patch }] };
    await assert.rejects(client.forgetHistory([OPERATION_ID]), ComfyClientError);
  }
  response = { results: [{ operation_id: OPERATION_ID, operation: null, forgotten: false, reason: "failed",
    error: { code: "comfy.unreachable", message: "Comfy is unreachable", status: 502 } }] };
  assert.equal((await client.forgetHistory([OPERATION_ID])).results[0].error.status, 502);
  await assert.rejects(client.forgetHistory([]), TypeError);
});

test("model unloading validates the acknowledged request and instance", async () => {
  const calls = [];
  const acknowledged = { instance_id: INSTANCE_ID, worker_generation: 3, requested: { unload_models: true, free_memory: false },
    acknowledged: true, applied_by: "comfy_prompt_worker", mutates_runtime: true };
  let response = acknowledged;
  const client = new ComfyClient({ invoke: async (_path, { body }) => { calls.push(body); return response; } });
  assert.equal((await client.freeMemory({ instanceId: INSTANCE_ID, freeMemory: false })).acknowledged, true);
  assert.deepEqual(calls[0], { action: "free_memory", unload_models: true, free_memory: false, instance_id: INSTANCE_ID });
  for (const patch of [{ acknowledged: false }, { instance_id: "comfyui.other" }, { mutates_runtime: false },
    { requested: { unload_models: true, free_memory: true } }, { extra: 1 }]) {
    response = { ...acknowledged, ...patch };
    await assert.rejects(client.freeMemory({ instanceId: INSTANCE_ID, freeMemory: false }), ComfyClientError);
  }
  const count = calls.length;
  await assert.rejects(client.freeMemory({ unloadModels: false, freeMemory: false }), TypeError);
  await assert.rejects(client.freeMemory({ unloadModels: "yes" }), TypeError);
  assert.equal(calls.length, count);
});

test("Comfy start review accepts the live shared VRAM reserve and rejects invalid values", async () => {
  const configuration = { instance_id: "wan5b-test", port: 18388, gpu_uuids: ["GPU-a"],
    vram_budget_mb_by_gpu: { "GPU-a": 22528 }, cpu_memory_mb: 32768, vram_mode: "lowvram",
    precision: "auto", preview_method: "auto", disable_pinned_memory: false };
  let extra = { reserve_vram_gib: 2 };
  const client = new ComfyClient({ invoke: async () => ({ status: "planned", configuration,
    loads_weights: false, starts_process: false, requires_h2: true, ...extra }) });
  assert.equal((await client.planStart(configuration)).reserve_vram_gib, 2);
  for (const reserve of [0, 1.5]) {
    extra = { reserve_vram_gib: reserve };
    assert.equal((await client.planStart(configuration)).reserve_vram_gib, reserve);
  }
  for (const reserve of [-1, NaN, Infinity, "2", null]) {
    extra = { reserve_vram_gib: reserve };
    await assert.rejects(client.planStart(configuration), ComfyClientError);
  }
  extra = { reserve_vram_gib: 2, unexpected: true };
  await assert.rejects(client.planStart(configuration), ComfyClientError);
  extra = {};
  await client.planStart(configuration); // Older servers omit the informational field.
});


test("library audio and video bindings pass through without accepting paths or unknown selectors", async () => {
  const calls = [];
  const client = new ComfyClient({ invoke: async (_path, {body}) => { calls.push(body); return {operation: operation()}; } });
  for (const [class_type, input_name] of [["LoadAudio", "audio"], ["LoadVideo", "file"]]) {
    const inputArtifacts = [{artifact_id: ARTIFACT_ID, node_id: "1", input_name}];
    await client.submit({workflow: {"1": {class_type, inputs: {[input_name]: ARTIFACT_ID}}},
      operationId: OPERATION_ID, idempotencyKey: "media-binding", inputArtifacts});
    assert.deepEqual(calls.at(-1).input_artifacts, inputArtifacts);
  }
  const count = calls.length;
  for (const patch of [{input_name: "path"}, {artifact_id: "../audio.wav"}]) {
    await assert.rejects(client.submit({workflow: {"1": {class_type: "LoadAudio", inputs: {audio: ARTIFACT_ID}}},
      operationId: OPERATION_ID, idempotencyKey: "bad-binding",
      inputArtifacts: [{artifact_id: ARTIFACT_ID, node_id: "1", input_name: "audio", ...patch}]}));
  }
  assert.equal(calls.length, count);
});

test("model_bind uses longer bind timeout for verified publication while keeping dry-run short", async () => {
  const timeouts = [];
  const source = {
    kind: "huggingface_file",
    repository_id: "stabilityai/sdxl-turbo",
    revision: "a".repeat(40),
    filename: "sd_xl_turbo_1.0_fp16.safetensors",
    sha256: "b".repeat(64)
  };
  const bindingId = "c".repeat(64);
  const client = new ComfyClient({
    invoke: async (_path, { body, timeoutMs }) => {
      timeouts.push({ dryRun: body.dry_run, timeoutMs });
      return {
        binding: {
          binding_id: bindingId,
          category: "checkpoints",
          name: `ar-hub/${bindingId}/sd_xl_turbo_1.0_fp16.safetensors`,
          source,
          size_bytes: 6_617_000_000
        },
        status: body.dry_run ? "planned" : "bound",
        verified: !body.dry_run,
        single_copy: true,
        loads_weights: false,
        downloads: false
      };
    }
  });
  await client.bindModel("checkpoints", source, { dryRun: true });
  await client.bindModel("checkpoints", source, { dryRun: false });
  assert.deepEqual(timeouts, [
    { dryRun: true, timeoutMs: 30_000 },
    { dryRun: false, timeoutMs: 300_000 }
  ]);
});
