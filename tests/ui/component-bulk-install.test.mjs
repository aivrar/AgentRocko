import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import { PackAcquisitionController } from "../../src/agent_rocko/ui/pack-acquisition.js";

const source = readFileSync(new URL("../../src/agent_rocko/ui/app.js", import.meta.url), "utf8");
function declaration(name) {
  const start = source.indexOf(`function ${name}(`);
  assert.ok(start >= 0, name);
  return source.slice(start, source.indexOf("\n}", start) + 2);
}
const executable = ["emptyComponentManagement", "bulkInstallEligible", "pendingComponentInstallation", "renderModelsInstall"].map(declaration).join("\n") + "\nrenderModelsInstall()";
const settle = () => new Promise((resolve) => setImmediate(resolve));
const plain = (value) => JSON.parse(JSON.stringify(value));
function fixture({ sharedState = {}, storage = null, deferInstall = false, ignoreInstallAbort = false, commandIds = ["test-operation"] } = {}) {
  const offer = (id, status = "absent", lifecycle = "component_pack") => ({
    id, installed_status: status, installability: { status: "ready", lifecycle }
  });
  let state, actions, pending, renders = 0, commandIndex = 0;
  const calls = [];
  const snapshot = { state_revision: 1, offers: [offer("tts.a"), offer("tts.b", "failed"),
    offer("already", "installed"), offer("native", "absent", "native_archive"),
    { ...offer("blocked"), installability: { lifecycle: "component_pack", status: "blocked" } }] };
  const client = {
    async firstRun() { return snapshot; }, async capabilities() { return {}; },
    async setupList() { return {jobs: client.jobs || []}; },
    async startSetup(options) {
      calls.push(["setup", options]);
      const job={job_id:"component-setup-"+"a".repeat(40),component_ids:options.review.component_plan.selected_components,state:"queued",active:true,revision:1};
      client.jobs=[job];return job;
    },
    async setupAction(action, options) { calls.push([action,options]); client.jobs=[]; return {job_id:options.job_id}; },
    async reviewPack(ids, options) {
      calls.push(["review", plain(ids), plain(options)]);
      return { component_plan: { selected_components: [...ids], plan_digest: `sha256:${"c".repeat(64)}` }, required_license_acceptances: { license: "a".repeat(64) }, review_sha256: "b".repeat(64) };
    },
    acquirePack(options) {
      calls.push(["acquire", options]);
      return new Promise((resolve, reject) => { pending = { resolve, reject }; options.signal.addEventListener("abort", () => reject(new Error("aborted"))); });
    },
    async packInstallationStatus(options) {
      calls.push(["status", options]);
      return { operation_id: options.operationId, plan_digest: options.planDigest, phase: client.phase || "preparing", steps_completed: 0, steps_total: 1 };
    },
    async installPack(options) {
      calls.push(["install", options]);
      if (deferInstall) return new Promise((resolve, reject) => {
        pending = { resolve, reject };
        if (!ignoreInstallAbort) options.signal.addEventListener("abort", () => reject(new Error("lost response")));
      });
      for (const id of options.review.component_plan.selected_components) snapshot.offers.find((o) => o.id === id).installed_status = "installed";
      return { state: "committed" };
    }
  };
  const view = vm.runInNewContext(executable, {
    uiState: sharedState, sessionStorage: storage, componentsClient: client, AbortController, performance, Error,
    packAcquisition: new PackAcquisitionController(client, { storage }),
    renderModelsInstallSnapshot(s, a) { state = s; actions = a; renders += 1; },
    componentMatchesFilters: () => true,
    currentWorkspaceFocusKey: () => null, restoreWorkspaceFocus() {},
    recordFeedback() {}, browserCommandId: () => commandIds[commandIndex++] ?? "test-operation",
    requestAnimationFrame() {}, setTimeout, clearTimeout, elements: { workspacePanel: {} }
  });
  return { view, calls, client, get renders() { return renders; }, get state() { return state; }, get actions() { return actions; }, get pending() { return pending; } };
}

test("selected installation uses one exact bundle, invalidates approvals on change and installs only its reviewed packages", async () => {
  const h = fixture(); await settle();
  h.actions.selectBulk(["tts.b", "tts.a", "tts.a", "already", "native", "blocked", "missing"]);
  assert.deepEqual(plain(h.state.bulkIds), ["tts.a", "tts.b"]);
  h.actions.setConfirmExpensive(true);
  await h.actions.reviewInstall();
  assert.deepEqual(h.calls[0].slice(0, 2), ["review", ["tts.a", "tts.b"]]);
  assert.deepEqual(h.calls[0][2].repairComponents, ["tts.b"]);
  assert.equal(h.calls[0][2].confirmExpensive, true);
  h.actions.setLicenseAccepted("license", true); h.actions.setConfirmed(true);
  const downloading = h.actions.acquire();
  h.actions.selectBulk([]); h.actions.setFilter("search", "other");
  assert.deepEqual(plain(h.state.bulkIds), ["tts.a", "tts.b"]);
  assert.equal(h.calls.length, 2);
  h.pending.resolve({ verified: true }); await downloading;
  assert.equal(h.state.management.confirmed, false);
  await h.actions.install(); assert.equal(h.calls.length, 2);
  h.actions.setConfirmed(true); await h.actions.install();
  assert.equal(h.calls.length, 3);
  assert.deepEqual(plain(h.calls[2][1].review.component_plan.selected_components), ["tts.a", "tts.b"]);
  assert.deepEqual(plain(h.state.bulkIds), []);
  assert.equal(h.state.management.review, null);
  assert.equal(h.state.value.offers.find((o) => o.id === "native").installed_status, "absent");
  h.view.dispose();
});

test("selection changes discard the old review and cancellation cannot advance to installation", async () => {
  const h = fixture(); await settle();
  h.actions.selectBulk(["tts.a", "tts.b"]); await h.actions.reviewInstall();
  h.actions.setLicenseAccepted("license", true); h.actions.setConfirmed(true);
  h.actions.selectBulk(["tts.b"]);
  assert.equal(h.state.management.review, null);
  assert.equal(h.state.management.confirmed, false);
  assert.deepEqual(plain(h.state.management.acceptedLicenses), {});
  await h.actions.reviewInstall();
  h.actions.setLicenseAccepted("license", true); h.actions.setConfirmed(true);
  const downloading = h.actions.acquire(); h.actions.cancel(); await downloading;
  assert.match(h.state.management.error.message, /cancellation/);
  assert.equal(h.state.management.acquisition, null);
  assert.equal(h.state.management.confirmed, false);
  assert.equal(h.calls.some(([action]) => action === "install"), false);
  h.view.dispose();
});

test("editing the timeout keeps the pending click mounted and uses the clamped value without renewing approval", async () => {
  const h = fixture(); await settle();
  h.actions.selectBulk(["tts.a"]); await h.actions.reviewInstall();
  h.actions.setLicenseAccepted("license", true); h.actions.setConfirmed(true);
  // In the real browser, timeout change fires on blur during Download's click.
  // A render here replaces that button before its click handler can run.
  const mounted = h.renders;
  assert.equal(h.state.management.timeoutSeconds, 1795);
  assert.equal(h.actions.setTimeoutSeconds(1800), 1795);
  assert.equal(h.renders, mounted);
  const downloading = h.actions.acquire();
  assert.equal(h.calls.at(-1)[0], "acquire");
  assert.equal(h.calls.at(-1)[1].timeoutSeconds, 1795);
  h.pending.resolve({ verified: true }); await downloading;
  assert.equal(h.state.management.confirmed, false);
  await h.actions.install();
  assert.equal(h.calls.some(([action]) => action === "install"), false);
  h.view.dispose();
});


test("installed pack repair reviews only that pack and requires fresh approval before acquisition", async () => {
  const h = fixture(); await settle();
  h.actions.select("already");
  h.actions.selectBulk(["tts.a", "tts.b"]);
  h.actions.setConfirmed(true); h.actions.setLicenseAccepted("license", true);
  await h.actions.reviewRepair();
  assert.deepEqual(h.calls[0].slice(0, 2), ["review", ["already"]]);
  assert.deepEqual(h.calls[0][2].repairComponents, ["already"]);
  assert.equal(h.state.management.confirmed, false);
  assert.deepEqual(plain(h.state.management.acceptedLicenses), {});
  await h.actions.acquire(); await h.actions.install();
  assert.equal(h.calls.length, 1);
  h.actions.setLicenseAccepted("license", true); h.actions.setConfirmed(true);
  const downloading = h.actions.acquire();
  h.pending.resolve({ verified: true }); await downloading;
  assert.equal(h.state.management.confirmed, false);
  await h.actions.install(); assert.equal(h.calls.length, 2);
  h.actions.setConfirmed(true); await h.actions.install();
  assert.equal(h.calls.length, 3);
  assert.deepEqual(plain(h.calls[2][1].review.component_plan.selected_components), ["already"]);
  assert.equal(h.state.value.offers.find((o) => o.id === "tts.a").installed_status, "absent");
  h.view.dispose();
});

test("pack repair refuses absent and native selections and drops its review when selection changes", async () => {
  const h = fixture(); await settle();
  for (const id of ["tts.a", "native"]) {
    h.actions.select(id); await h.actions.reviewRepair();
  }
  assert.deepEqual(h.calls, []);
  h.actions.select("already"); await h.actions.reviewRepair();
  h.actions.setLicenseAccepted("license", true); h.actions.setConfirmed(true);
  h.actions.select("tts.b");
  assert.equal(h.state.management.review, null);
  assert.equal(h.state.management.confirmed, false);
  await h.actions.acquire(); await h.actions.install();
  assert.equal(h.calls.length, 1);
  h.view.dispose();
});


test("hiding installation clears approval and preserves one operation until its journal completes", async () => {
  const h = fixture({ deferInstall: true }); await settle();
  await h.actions.reviewInstall();
  h.actions.setLicenseAccepted("license", true); h.actions.setConfirmed(true);
  const installing = h.actions.install();
  assert.equal(h.state.management.confirmed, false);
  h.view.suspend(); await installing;
  h.view.resume(); await settle(); await settle();
  assert.equal(h.state.installationStatus.phase, "preparing");
  h.actions.setConfirmed(true); await h.actions.install(); await h.actions.recover();
  assert.equal(h.calls.filter(([kind]) => kind === "install").length, 1);
  assert.equal(h.calls.find(([kind]) => kind === "status")[1].operationId, "test-operation");
  h.client.phase = "completed";
  await h.actions.reconcileInstallation();
  assert.equal(h.state.pendingInstallation, null);
  assert.equal(h.state.management.confirmed, false);
  assert.equal(h.state.management.review, null);
  assert.match(h.state.installationNotice, /no installation was repeated/);
  h.view.dispose();
});

test("navigation and reload retain identifiers without retaining approval; unknown status never retries", async () => {
  const values = new Map();
  const storage = { getItem: key => values.get(key), setItem: (key,value) => values.set(key,value), removeItem: key => values.delete(key) };
  const first = fixture({ storage, deferInstall: true }); await settle();
  await first.actions.reviewInstall();
  first.actions.setLicenseAccepted("license", true); first.actions.setConfirmed(true);
  const installing = first.actions.install(); first.view.dispose(); await installing;
  assert.equal(values.size, 1);
  assert.deepEqual(Object.keys(JSON.parse([...values.values()][0])).sort(), ["operationId", "planDigest"]);
  const second = fixture({ storage }); second.client.phase = "unknown";
  await settle(); await settle();
  assert.equal(second.state.pendingInstallation.operationId, "test-operation");
  assert.equal(second.state.management.confirmed, false);
  second.actions.setConfirmed(true); await second.actions.reviewInstall(); await second.actions.install();
  assert.deepEqual(second.calls.map(([kind]) => kind), ["status"]);
  second.client.phase = "rolled_back";
  await second.actions.reconcileInstallation();
  assert.equal(values.size, 0);
  assert.match(second.state.installationNotice, /rolled back/);
  second.view.dispose();
});


test("a blocked storage removal cannot resurrect a reconciled install during navigation", async () => {
  const sharedState = {};
  const storage = { getItem: () => JSON.stringify({operationId:"old-install", planDigest:`sha256:${"c".repeat(64)}`}),
    setItem() { throw new Error("storage blocked"); }, removeItem() { throw new Error("storage blocked"); } };
  const first = fixture({ sharedState, storage }); first.client.phase = "completed";
  await settle(); await settle();
  assert.equal(first.state.pendingInstallation, null);
  first.view.dispose();
  const second = fixture({ sharedState, storage }); await settle(); await settle();
  assert.equal(second.state.pendingInstallation, null);
  assert.deepEqual(second.calls, []);
  second.view.dispose();
});

test("new installation clears old status and a late success cannot hide its pending identity", async () => {
  const h = fixture({ deferInstall: true, ignoreInstallAbort: true, commandIds: ["install-a", "install-b"] });
  await settle();
  await h.actions.reviewInstall();
  h.actions.setLicenseAccepted("license", true); h.actions.setConfirmed(true);
  const first = h.actions.install(); const firstReply = h.pending;
  h.client.phase = "completed";
  await h.actions.reconcileInstallation();
  assert.equal(h.state.installationStatus.operation_id, "install-a");
  assert.match(h.state.installationNotice, /completed/);
  await h.actions.reviewInstall();
  h.actions.setLicenseAccepted("license", true); h.actions.setConfirmed(true);
  const second = h.actions.install(); const secondReply = h.pending;
  assert.equal(h.state.pendingInstallation.operationId, "install-b");
  assert.equal(h.state.installationStatus, null);
  assert.equal(h.state.installationNotice, null);
  assert.equal(h.state.installationError, null);
  firstReply.resolve({ state: "committed" }); await first;
  assert.equal(h.state.pendingInstallation.operationId, "install-b");
  const count = h.calls.filter(([kind]) => kind === "install").length;
  await h.actions.install();
  assert.equal(h.calls.filter(([kind]) => kind === "install").length, count);
  secondReply.resolve({ state: "committed" }); await second;
  assert.equal(h.state.pendingInstallation, null);
  h.view.dispose();
});


test("reviewed background setup survives leaving the page and requires explicit cancel", async () => {
  const h=fixture(); await settle();
  h.actions.selectBulk(["tts.a"]); await h.actions.reviewInstall();
  await h.actions.startSetup(); assert.equal(h.calls.some(([name])=>name==="setup"),false);
  h.actions.setLicenseAccepted("license",true); h.actions.setConfirmed(true);
  await h.actions.startSetup();
  const effect=h.calls.find(([name])=>name==="setup");
  assert.deepEqual(plain(effect[1].acceptedLicenses), {license:"a".repeat(64)});
  assert.equal(h.state.management.confirmed,false);
  assert.equal(h.state.setupJobs.length,1);
  h.view.suspend();h.view.dispose();
  assert.equal(h.calls.some(([name])=>name==="setup_cancel"),false);
  const next=fixture(); await settle(); next.client.jobs=h.client.jobs;
  await next.actions.refreshSetups();assert.equal(next.state.setupJobs.length,1);
  await next.actions.cancelSetup(next.state.setupJobs[0]);
  assert.equal(next.calls.at(-1)[0],"setup_cancel");
  next.view.dispose();
});
