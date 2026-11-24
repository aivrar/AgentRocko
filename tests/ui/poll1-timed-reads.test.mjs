// poll1: a timed read of the page carries the poll marker, the same read for a person's action does not. The capsule
// directory's continuation pages after a timed product-state refresh; the Logs page's auto refresh. (The workflow
// panel's 5 s timer: workflow-panel.test.mjs.) The clients forward the marker to the page transport only when asked.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

import { ProductStateClient } from "../../src/agent_rocko/ui/product-state-client.js";
import { OrchestratorClient } from "../../src/agent_rocko/ui/orchestrator-client.js";
import { OperationsClient } from "../../src/agent_rocko/ui/operations-client.js";

const UI = new URL("../../src/agent_rocko/ui/", import.meta.url);
const source = (name) => readFileSync(new URL(name, UI), "utf8");

function snapshot() {
  const section = { provider_id: "orchestrator-graph", items: [], omitted_item_count: 0, health: {}, watermark: {},
    page: { after_item_id: null, next_item_id: null, requested_limit: 25, has_more: false } };
  return { schema_version: 1, collection: { started_at_ns: 1, completed_at_ns: 2, cross_provider_atomic: false },
    health: {},
    operations: { provider_id: "product-operation-directory",
      page: { after_operation_id: null, next_operation_id: null, has_more: false, requested_limit: 25 },
      operations: [], omitted_item_count: 0,
      health: { provider_id: "product-operation-directory", state: "available", freshness: "fresh",
        completeness: "complete", observed_at_ns: 1, safe_error_code: null },
      watermark: { provider_id: "product-operation-directory", page: { after: null, next: null, has_more: false },
        generation: "directory-generation", revision: 0, sequence: null, change_token: null, items: [] } },
    artifacts: { provider_id: "product-artifact-store", page: { requested_limit: 25 }, artifacts: [] },
    supplemental: { "orchestrator-graph": section }, vector_watermark: { providers: [] } };
}

test("continuation pages are of the same kind as the product-state read that caused them", async () => {
  const asked = [];
  const starts = [];
  let timer = null;
  const applicationClient = {
    async invoke(path, options) { asked.push({ path, poll: options.poll }); throw new Error("not read here"); },
    async stream(path, options) {
      asked.push({ path, poll: options.poll });
      options.onEvent({ sequence: 1, eventType: "product_state.snapshot", data: snapshot() });
      return { result: {}, eventCount: 2 };
    }
  };
  const client = new ProductStateClient(applicationClient, { visibilitySource: null, schedulerFactory: (task) => {
    timer = task;
    return { start(options) { starts.push(options); }, suspend() {}, resume() {}, dispose() {} };
  } });
  // The start: the scheduler's first run at once, the timer's own task, so the start's read and its pages are marked
  // (as the scheduler's first read was before poll1).
  client.start();
  assert.deepEqual(starts, [{ immediate: true }]);
  await timer();
  assert.equal(client.state.polled, true);
  // A refresh started by a click, with no timed read in flight: unmarked, and so are its pages.
  await client.refresh();
  assert.equal(client.state.polled, false);
  assert.deepEqual(asked.map((one) => one.poll), [true, false]);
  asked.length = 0;
  await client.readSupplementalPage("orchestrator-graph", { afterItemId: "a", limit: 99, poll: true }).catch(() => {});
  await client.readSupplementalPage("orchestrator-graph", { afterItemId: "a", limit: 99 }).catch(() => {});
  assert.deepEqual(asked.map((one) => one.poll), [true, false]);
  assert.equal(asked[0].path, asked[1].path);
  // A poll and a click for the same page at the same time are two requests, never one shared.
  asked.length = 0;
  await Promise.all([
    client.readSupplementalPage("orchestrator-graph", { afterItemId: "b", limit: 99, poll: true }).catch(() => {}),
    client.readSupplementalPage("orchestrator-graph", { afterItemId: "b", limit: 99 }).catch(() => {})]);
  assert.deepEqual(asked.map((one) => one.poll).sort(), [false, true]);
  client.dispose();

  // app.js: the subscriber passes the published flag; the directory passes it to every continuation page.
  const app = source("app.js");
  const declaration = (name) => {
    const at = new RegExp(`^(?:async )?function ${name}\\(`, "m").exec(app).index;
    return app.slice(at, app.indexOf("\n}", at) + 2);
  };
  assert.match(app, /refreshCapsuleDirectory\(state\.snapshot, \{ poll: state\.polled === true \}\)/);
  assert.match(app, /refreshCapsuleDirectory\(uiState\.productState\.snapshot\)\.catch/,
    "the settings-recovery fallback reads the directory with no marker");
  const pages = [];
  const page = { items: [{ entity_kind: "capsule", capsule_id: "b", capsule_kind: "sub_orchestrator" }],
    page: { has_more: false, next_item_id: "b" }, omitted_item_count: 0,
    health: { state: "available", freshness: "fresh" }, watermark: { generation: "g", revision: 1, change_token: "x" } };
  const uiState = { capsules: [], capsuleNames: new Map(), selectedCapsuleId: null, masterCapsuleId: null,
    capsuleDirectory: { status: "idle", error: false, truncated: false } };
  const directory = vm.runInNewContext(["isOrchestratorCapsule", "capsuleDirectorySourceToken", "refreshCapsuleNames",
    "refreshCapsuleDirectory"].map(declaration).join("\n") + "\nrefreshCapsuleDirectory", {
    runtime: { capsuleRefreshEpoch: 0, capsuleDirectoryToken: null, disposed: false }, uiState,
    WORK_VIEW_LIMITS: { maxCapsules: 256, maxCapsuleContinuationPages: 8 },
    capsuleDirectoryDisplaySignature: () => JSON.stringify(uiState), capsuleDirectoryRouteVisible: () => false,
    refreshCapsuleDirectoryWorkspace() {}, async readAuthorizedCapsuleNames() { return new Map(); },
    productStateClient: { async readSupplementalPage(provider, options) {
      pages.push(options.poll);
      return { section: page };
    } } });
  const first = { items: [{ entity_kind: "capsule", capsule_id: "a", capsule_kind: "sub_orchestrator" }],
    page: { has_more: true, next_item_id: "a" }, omitted_item_count: 0,
    health: { state: "available", freshness: "fresh" }, watermark: { generation: "g", revision: 1, change_token: "x" } };
  await directory({ supplemental: { "orchestrator-graph": first } }, { poll: true });
  uiState.capsuleDirectory = { status: "idle", error: false, truncated: false };
  await directory({ supplemental: { "orchestrator-graph": { ...first, watermark: { ...first.watermark, revision: 2 } } } });
  assert.deepEqual(pages, [true, false]);
});

test("the Logs page's auto refresh is marked and its Refresh, opening and older rows are not", async () => {
  const asked = [];
  const client = new OperationsClient({ async invoke(path, options) {
    asked.push({ path, poll: options.poll });
    throw new Error("not read here");
  } });
  await client.searchLogs({ span: "24h", store: "main" }, { action: "records", poll: true }).catch(() => {});
  await client.searchLogs({ span: "24h", store: "main" }, { action: "records" }).catch(() => {});
  assert.deepEqual(asked.map((one) => one.poll), [true, false]);
  // work-operations-workspaces.js: quietRefresh is the timer's only task and the one call that asks for the marker.
  const page = source("work-operations-workspaces.js");
  assert.equal((page.match(/quietRefresh/g) || []).length, 2, "declared once, given to the timer once");
  assert.match(page, /new RecursivePollScheduler\(quietRefresh, \{/);
  const calls = page.split("deps.operationsClient.searchLogs(").slice(1).map((call) => call.slice(0, call.indexOf("})") + 2));
  assert.equal(calls.length, 5);
  const quiet = page.slice(page.indexOf("async function quietRefresh"), page.indexOf("new RecursivePollScheduler(quietRefresh"));
  assert.match(quiet, /searchLogs\(\s*state\.applied, \{ action, limit: LOG_DASHBOARD_LIMITS\.rows, signal, poll: true \}\)/);
  // poll2: Evaluate's and Respond's reload (a timed snapshot, the tab's return) pass their poll on; the Logs page's
  // search and older rows never ask for the marker.
  assert.equal(calls.filter((call) => /poll/.test(call)).length, 3, "the auto refresh and the two timed reloads");
  assert.deepEqual(calls.filter((call) => !/poll/.test(call)).map((call) => /\.\.\.options/.test(call)), [false, true]);
});

test("the workflow reads forward the marker only when asked", async () => {
  const asked = [];
  const client = new OrchestratorClient({ async invoke(path, options) {
    asked.push({ path, poll: options.poll });
    throw new Error("not read here");
  } });
  for (const read of ["readWorkflow", "readCampaign", "readWorkflowBuilds"]) {
    await client[read]("owner", "flow:1", { poll: true }).catch(() => {});
    await client[read]("owner", "flow:1").catch(() => {});
  }
  assert.deepEqual(asked.map((one) => one.poll), [true, false, true, false, true, false]);
});
