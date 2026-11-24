import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const appSource = readFileSync(new URL("../../src/agent_rocko/ui/app.js", import.meta.url), "utf8");
const renderer = appSource.slice(appSource.indexOf("function renderWorkActive() {"), appSource.indexOf("function capsuleDirectoryStatusText("));
const section = (after, next, more = true) => ({ page: { after_operation_id: after, next_operation_id: next, has_more: more }, operations: [] });
const settle = () => new Promise((resolve) => setImmediate(resolve));

function harness({ deferDetails = false } = {}) {
  const initial = section(null, "job-025");
  const requests = [];
  const detailRequests = [];
  const state = { snapshot: { operations: initial }, updatedAtMs: 10 };
  let rendered;
  let draws = 0;
  const reveals = [];
  const scope = {
    uiState: { productState: state }, AbortController, Date,
    operationsClient: {
      readInventory(options) {
        return new Promise((resolve, reject) => requests.push({ options, resolve, reject }));
      },
      async readOperation(id, options) {
        if (deferDetails) return new Promise((resolve) => detailRequests.push({ id, options, resolve }));
        return { snapshot: { operation_id: id, jobs: [] } };
      }
    },
    renderWorkActiveSnapshot(...args) { rendered = args; draws += 1; },
    elements: { workspacePanel: { querySelector(selector) {
      assert.equal(selector, ".operation-detail-panel");
      return { tabIndex: 0, focus(options) { assert.equal(options.preventScroll, true); },
        scrollIntoView(options) { assert.equal(options.block, "start"); reveals.push(rendered[0].operationId); } };
    } } }
  };
  const lifecycle = vm.runInNewContext(`${renderer}\nrenderWorkActive()`, scope);
  return { initial, requests, detailRequests, lifecycle, state, reveals, get draws() { return draws; },
    get inventory() { return rendered[4]; }, get detail() { return rendered[0]; },
    navigate(action) { return rendered[5](action); }, select(operation) { return rendered[1](operation); } };
}

test("inventory reuses initial state, commits only successful pages and ignores global first-page pulses", async () => {
  const h = harness();
  assert.equal(h.requests.length, 0);
  const first = h.navigate("next");
  await h.navigate("next");
  assert.equal(h.requests.length, 1);
  assert.equal(h.requests[0].options.afterOperationId, "job-025");
  assert.equal(h.requests[0].options.limit, 25);
  h.requests[0].resolve(section("job-025", "job-050"));
  await first;
  assert.equal(h.inventory.pageNumber, 2);
  h.select({ operation_id: "job-040", job_count: 1 });
  await settle();
  h.state.snapshot.operations = section(null, "changed-first-page");
  h.lifecycle.onProductState();
  assert.equal(h.inventory.section.page.next_operation_id, "job-050");
  assert.equal(h.detail.operationId, "job-040");
  const failed = h.navigate("next");
  h.requests[1].reject(new Error("network unavailable"));
  await failed;
  assert.equal(h.inventory.pageNumber, 2);
  assert.equal(h.inventory.history.length, 1);
  assert.equal(h.detail.operationId, "job-040");
  assert.equal(h.inventory.error.message, "network unavailable");
  const previous = h.navigate("previous");
  assert.equal(h.requests[2].options.afterOperationId, null);
  h.requests[2].resolve(h.initial);
  await previous;
  assert.equal(h.inventory.pageNumber, 1);
  assert.equal(h.inventory.error, null);
  assert.equal(h.detail.operationId, null);
  h.lifecycle.dispose();
});

test("opening detail reveals loading and its result without scrolling stale selection or background refresh", async () => {
  const h = harness();
  h.select({ operation_id: "job-010", job_count: 1 });
  h.select({ operation_id: "job-020", job_count: 1 });
  await settle();
  assert.deepEqual(h.reveals, ["job-010", "job-020", "job-020"]);
  h.state.snapshot.operations.operations = [{ operation_id: "job-020", job_count: 1 }];
  h.lifecycle.onProductState();
  await settle();
  assert.equal(h.reveals.length, 3);
  h.select({ operation_id: "job-bounded", job_count: 101 });
  assert.equal(h.reveals.at(-1), "job-bounded");
  h.lifecycle.dispose();
});

test("an aborted detail read cannot scroll after resume with the same selected task", async () => {
  const h = harness({ deferDetails: true });
  h.select({ operation_id: "job-010", job_count: 1 });
  h.lifecycle.suspend();
  assert.equal(h.detailRequests[0].options.signal.aborted, true);
  h.lifecycle.resume();
  assert.equal(h.detailRequests.length, 2);
  h.detailRequests[0].resolve({ snapshot: { operation_id: "job-010", jobs: [] } });
  await settle();
  assert.deepEqual(h.reveals, ["job-010"]);
  h.detailRequests[1].resolve({ snapshot: { operation_id: "job-010", jobs: [] } });
  await settle();
  assert.deepEqual(h.reveals, ["job-010"]);
  h.lifecycle.dispose();
});

test("A to B to A reselection cannot reveal the first A response", async () => {
  const h = harness({ deferDetails: true });
  for (const id of ["job-a", "job-b", "job-a"]) h.select({ operation_id: id, job_count: 1 });
  for (const request of h.detailRequests.slice(0, 2)) request.resolve({ snapshot: { operation_id: request.id, jobs: [] } });
  await settle();
  assert.deepEqual(h.reveals, ["job-a", "job-b", "job-a"]);
  h.detailRequests[2].resolve({ snapshot: { operation_id: "job-a", jobs: [] } });
  await settle();
  assert.deepEqual(h.reveals, ["job-a", "job-b", "job-a", "job-a"]);
  h.lifecycle.dispose();
});

test("inventory aborts on suspend/dispose and stale replies cannot replace the visible page", async () => {
  const h = harness();
  const pending = h.navigate("next");
  h.lifecycle.suspend();
  assert.equal(h.requests[0].options.signal.aborted, true);
  h.lifecycle.resume();
  assert.equal(h.inventory.loading, false);
  const resumed = h.navigate("next");
  h.requests[0].resolve(section("job-025", "stale"));
  await pending;
  assert.equal(h.inventory.section, h.initial);
  assert.equal(h.inventory.loading, true);
  h.requests[1].resolve(section("job-025", "job-050"));
  await resumed;
  const last = h.navigate("next");
  h.lifecycle.dispose();
  const draws = h.draws;
  assert.equal(h.requests[2].options.signal.aborted, true);
  h.requests[2].resolve(section("job-050", "job-075"));
  await last;
  assert.equal(h.draws, draws);
  assert.equal(h.inventory.pageNumber, 2);
});

test("paging retains one result page and bounded cursor history while First page remains reachable", async () => {
  const h = harness();
  for (let index = 0; index < 135; index += 1) {
    const pending = h.navigate("next");
    const request = h.requests.at(-1);
    request.resolve(section(request.options.afterOperationId, `job-${String(index + 26).padStart(4, "0")}`));
    await pending;
  }
  assert.equal(h.inventory.pageNumber, 136);
  assert.equal(h.inventory.history.length, 128);
  assert.equal(h.inventory.history.every((cursor) => cursor === null || typeof cursor === "string"), true);
  const first = h.navigate("first");
  assert.equal(h.requests.at(-1).options.afterOperationId, null);
  h.requests.at(-1).resolve(h.initial);
  await first;
  assert.equal(h.inventory.pageNumber, 1);
  assert.equal(h.inventory.history.length, 0);
  h.lifecycle.dispose();
});
