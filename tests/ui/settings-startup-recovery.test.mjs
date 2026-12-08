import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const source = readFileSync(new URL("../../src/agent_rocko/ui/app.js", import.meta.url), "utf8");
function declaration(name) {
  const match = new RegExp(`^(?:async )?function ${name}\\(`, "m").exec(source);
  assert.ok(match, `missing function ${name}`);
  const end = source.indexOf("\n}", match.index);
  assert.ok(end > match.index);
  return source.slice(match.index, end + 2);
}
const runtimeStart = source.indexOf("const runtime = {");
assert.ok(runtimeStart >= 0);
const runtimeSource = source.slice(runtimeStart, source.indexOf("\n};", runtimeStart) + 3);
const names = [
  "activeWorkspaceNeedsSettingsProjection", "maybeRecoverStartupSettings",
  "refreshSettings", "refreshSettingsAfterMutation", "initializeSettings",
  "writeSettingsChanges", "handleProductState", "settingsConnectionNotice",
  "initializeServerClients", "maybeDiscoverStartupOrchestrator", "waitingForStartupSettingsRecovery", "resumeBrowserFoundation"
];
const executable = `${runtimeSource}\n${names.map(declaration).join("\n")}\n({runtime, ${names.join(", ")}})`;
const settle = () => new Promise((resolve) => setImmediate(resolve));
const timeout = () => Object.assign(new Error("timed out"), { code: "ui.request_timeout" });
const abort = () => Object.assign(new Error("aborted"), { name: "AbortError", code: "ui.request_timeout" });
const snapshot = (id = "current") => ({ id, scope_revisions: { "user:user": 1 } });
const ready = () => ({ status: "ready", snapshot: {}, error: null, updatedAtMs: 1 });
function deferred() {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}
function harness(notice = null, storage = {}) {
  let now = 1000;
  const reads = [], migrations = [], writes = [], reports = [], draws = [], applied = [], feedback = [], starts = [], directories = [];
  const uiState = {
    route: { workspaceId: "welcome", tabId: "general" },
    settingsReady: false, settingsSnapshot: null, settingsError: null,
    settingsSaving: false, productState: { snapshot: null, status: "idle", error: null },
    capsuleDirectory: { status: "idle" }
  };
  const scope = {
    performance: { now: () => now },
    document: { hidden: false },
    productStateClient: { start() { starts.push("product"); }, resume() { starts.push("resume"); } },
    runtimeUpdateMonitor: { resume() {} },
    applicationClient: { startupNotice: notice },
    initializeOrchestratorSelection() { starts.push("orchestrators"); },
    uiState, Error, SETTINGS_SCOPES: ["app:agent-rocko", "user:user"],
    USER_SETTINGS_SCOPE: "user:user", localStorage: storage,
    settingsClient: {
      readEffective(options) { const d = deferred(); reads.push({ ...d, options }); return d.promise; },
      migrateLegacyPreferences(options) { const d = deferred(); migrations.push({ ...d, options }); return d.promise; },
      apply(options) { const d = deferred(); writes.push({ ...d, options }); return d.promise; }
    },
    applySettingsSnapshot(value, options) {
      applied.push(value);
      uiState.settingsSnapshot = value;
      uiState.settingsReady = true;
      uiState.settingsError = null;
      if (options.rerender) draws.push({ applied: value });
    },
    reportBrowserError(...args) { reports.push(args); },
    rerenderCurrentWorkspace(options) { draws.push(options); },
    recordFeedback(value) { feedback.push(value); },
    currentWorkspaceFocusKey() { return "settings.retry"; },
    browserCommandId() { return "test-command"; },
    productStateDisplaySignature(state) { return state?.status; },
    updateServiceState() {}, updateProductTimestamp() {},
    async refreshCapsuleDirectory(snapshot) { directories.push(snapshot); }, invokeActiveMountHook() { return false; },
    element(tag, className, text = "") {
      return { tag, className, textContent: text, children: [], dataset: {}, listeners: {},
        append(...children) { this.children.push(...children); },
        addEventListener(name, listener) { this.listeners[name] = listener; }
      };
    }
  };
  const api = vm.runInNewContext(executable, scope);
  return { ...api, uiState, reads, migrations, writes, reports, draws, applied, feedback, starts, directories,
    advance(ms) { now += ms; },
    hide(value) { scope.document.hidden = value; },
    pulse(state = ready()) { api.handleProductState(state, uiState.productState); }
  };
}

test("transient startup timeouts recover on paced readiness pulses without writes or overlapping reads", async () => {
  const h = harness();
  const initializing = h.initializeServerClients();
  h.migrations[0].reject(timeout());
  await initializing;
  h.pulse();
  h.reads[0].reject(timeout());
  await settle(); await settle();
  h.advance(9999); h.pulse();
  assert.equal(h.reads.length, 1);
  h.advance(1); h.hide(true); h.pulse();
  assert.equal(h.reads.length, 1);
  h.hide(false); h.pulse(); h.pulse();
  assert.equal(h.reads.length, 2);
  h.reads[1].resolve(snapshot("automatic-recovery"));
  await settle(); await settle();
  h.advance(60000); h.pulse();
  assert.equal(h.reads.length, 2);
  assert.equal(h.uiState.settingsSnapshot.id, "automatic-recovery");
  assertReadOnly(h);
});

test("startup recovery exhausts after three automatic reads and retains manual retry", async () => {
  const h = harness();
  const initializing = h.initializeServerClients();
  h.migrations[0].reject(timeout());
  await initializing;
  for (let attempt = 0; attempt < 3; attempt += 1) {
    h.advance(10000); h.pulse(); h.pulse();
    assert.equal(h.reads.length, attempt + 1);
    h.reads[attempt].reject(timeout());
    await settle(); await settle();
  }
  h.advance(60000); h.pulse();
  assert.equal(h.reads.length, 3);
  assert.equal(h.runtime.settingsRecoveryNextAtMs, null);
  const retry = h.settingsConnectionNotice().children.at(-1).listeners.click();
  h.reads[3].resolve(snapshot("manual"));
  await retry;
  assert.equal(h.uiState.settingsSnapshot.id, "manual");
  assertReadOnly(h);
});
async function failedStartup(h, error = timeout()) {
  const initializing = h.initializeSettings();
  assert.equal(h.migrations.length, 1);
  h.migrations[0].reject(new Error("legacy migration unavailable"));
  await settle();
  assert.equal(h.reads.length, 1);
  h.reads[0].reject(error);
  await initializing;
  await settle();
}

test("initial settings finish before automatic streams, discovery or visibility refresh", async () => {
  const h = harness();
  const pending = h.initializeServerClients();
  h.resumeBrowserFoundation();
  assert.equal(h.migrations.length, 1);
  assert.equal(h.reads.length, 0);
  assert.deepEqual(h.starts, []);
  h.migrations[0].resolve({ snapshot: snapshot("initial") });
  await pending;
  assert.equal(h.uiState.settingsReady, true);
  // Discovery starts with the status stream; it does not wait for the first status read.
  assert.deepEqual(h.starts, ["product", "orchestrators"]);
  h.pulse();
  assert.deepEqual(h.starts, ["product", "orchestrators"]);
  h.resumeBrowserFoundation();
  assert.deepEqual(h.starts, ["product", "orchestrators", "resume"]);
  assert.equal(h.reads.length, 1);
  h.reads[0].resolve(snapshot());
  await settle();
});

test("initial settings timeout does not queue a duplicate before product readiness", async () => {
  const h = harness();
  const pending = h.initializeServerClients();
  h.migrations[0].reject(timeout());
  await settle();
  assert.equal(h.reads.length, 0);
  await pending;
  assert.deepEqual(h.starts, ["product"]);
  h.pulse(); h.pulse();
  assert.deepEqual(h.starts, ["product"]);
  assert.equal(h.directories.length, 0);
  assert.equal(h.reads.length, 1);
  h.reads[0].resolve(snapshot("recovered"));
  await settle();
  assert.equal(h.uiState.settingsReady, true);
  assert.deepEqual(h.starts, ["product", "orchestrators"]);
  assert.equal(h.directories.length, 1);
});

test("exhausted settings recovery resumes discovery without another automatic settings read", async () => {
  const h = harness();
  const pending = h.initializeServerClients();
  h.migrations[0].reject(timeout());
  await pending;
  h.pulse();
  assert.deepEqual(h.starts, ["product"]);
  assert.equal(h.directories.length, 0);
  h.reads[0].reject(timeout());
  await settle(); await settle();
  assert.deepEqual(h.starts, ["product", "orchestrators"]);
  assert.equal(h.directories.length, 1);
  h.pulse();
  assert.equal(h.reads.length, 1);
});

test("disposal during settings recovery does not release deferred background reads", async () => {
  const h = harness();
  const pending = h.initializeServerClients();
  h.migrations[0].reject(timeout());
  await pending;
  h.pulse();
  h.runtime.disposed = true;
  h.reads[0].resolve(snapshot());
  await settle(); await settle();
  assert.deepEqual(h.starts, ["product"]);
  assert.equal(h.directories.length, 0);
});

test("disposal during settings initialization does not start background clients", async () => {
  const h = harness();
  const pending = h.initializeServerClients();
  h.runtime.disposed = true;
  h.migrations[0].resolve({ snapshot: snapshot() });
  await pending;
  assert.deepEqual(h.starts, []);
  assert.equal(h.runtime.serverClientsStarted, false);
});

for (const status of ["ready", "error"]) {
  test(`orchestrator discovery starts without waiting for status ${status} and runs once`, async () => {
    const h = harness();
    const pending = h.initializeServerClients();
    h.migrations[0].resolve({ snapshot: snapshot() });
    await pending;
    assert.deepEqual(h.starts, ["product", "orchestrators"]);
    h.pulse({ status: "loading", snapshot: null, error: null });
    h.pulse({ status: "suspended", snapshot: null, error: null });
    assert.deepEqual(h.starts, ["product", "orchestrators"]);
    h.pulse({ status, snapshot: status === "ready" ? {} : null, error: status === "error" ? timeout() : null });
    h.pulse(); h.pulse();
    assert.deepEqual(h.starts, ["product", "orchestrators"]);
  });
}

test("disposal while the first status read is pending cannot start discovery again", async () => {
  const h = harness();
  const pending = h.initializeServerClients();
  h.migrations[0].resolve({ snapshot: snapshot() });
  await pending;
  assert.deepEqual(h.starts, ["product", "orchestrators"]);
  h.runtime.disposed = true;
  h.pulse();
  assert.deepEqual(h.starts, ["product", "orchestrators"]);
  // The disposed guard holds even if the single-discovery latch were clear.
  h.runtime.orchestratorDiscoveryStarted = false;
  h.maybeDiscoverStartupOrchestrator();
  h.pulse();
  assert.deepEqual(h.starts, ["product", "orchestrators"]);
});
function assertReadOnly(h) {
  assert.equal(h.migrations.length, 1);
  assert.equal(h.writes.length, 0);
  for (const read of h.reads) {
    assert.deepEqual(Array.from(read.options.scopes), ["app:agent-rocko", "user:user"]);
    assert.equal(read.options.limit, 100);
  }
  assert.deepEqual(h.feedback, []);
}

for (const order of ["ready-first", "timeout-first"]) {
  test(`startup recovery handles ${order} and repeated readiness`, async () => {
    const h = harness();
    if (order === "ready-first") h.pulse();
    await failedStartup(h);
    if (order === "timeout-first") {
      assert.equal(h.reads.length, 1);
      h.pulse();
    }
    assert.equal(h.reads.length, 2);
    assert.equal(h.runtime.settingsInitializationFinished, true);
    h.pulse(); h.pulse();
    assert.equal(h.reads.length, 2);
    const automatic = h.runtime.settingsRefreshPromise;
    assert.equal(h.runtime.settingsRefreshRerender, false);
    assert.equal(h.refreshSettings(), automatic);
    assert.equal(h.runtime.settingsRefreshRerender, true);
    assert.equal(h.reads.length, 2);
    const panel = h.settingsConnectionNotice();
    assert.equal(panel.children[1].textContent, "Reconnecting settings");
    const button = panel.children.at(-1);
    assert.equal(button.disabled, true);
    assert.equal(button.dataset.focusKey, "settings.retry");
    h.reads[1].resolve(snapshot());
    await automatic; await settle();
    assert.equal(h.uiState.settingsReady, true);
    assert.equal(h.settingsConnectionNotice(), null);
    h.pulse();
    assert.equal(h.reads.length, 2);
    assertReadOnly(h);
  });
}

test("migration remains pending until settled, and successful initialization needs no recovery", async () => {
  const h = harness();
  const initializing = h.initializeSettings();
  h.pulse(); h.pulse();
  assert.equal(h.reads.length, 0);
  h.migrations[0].resolve({ snapshot: snapshot("migrated") });
  await initializing;
  h.pulse();
  assert.equal(h.uiState.settingsSnapshot.id, "migrated");
  assert.equal(h.reads.length, 0);
  assert.equal(h.runtime.settingsRecoveryAttempted, false);
  // Having been ready excludes subsequent connection failures from startup recovery.
  h.uiState.settingsReady = false;
  h.uiState.settingsError = timeout();
  h.pulse();
  assert.equal(h.reads.length, 0);
  assertReadOnly(h);
});

for (const outcome of ["timeout", "success", "auth"]) {
  test(`readiness during a manual read is reconsidered after ${outcome}`, async () => {
    const h = harness();
    await failedStartup(h);
    const manual = h.refreshSettings();
    const handled = manual.catch(() => {});
    assert.equal(h.refreshSettings({ rerender: false }), manual);
    h.pulse(); h.pulse();
    await settle();
    assert.equal(h.reads.length, 2);
    assert.equal(h.runtime.settingsRecoveryAttempted, false);
    if (outcome === "success") h.reads[1].resolve(snapshot());
    else h.reads[1].reject(outcome === "timeout" ? timeout() : Object.assign(new Error("auth"), { code: "ui.unauthorized" }));
    await handled; await settle();
    assert.equal(h.reads.length, outcome === "timeout" ? 3 : 2);
    if (outcome === "timeout") {
      const automatic = h.runtime.settingsRefreshPromise;
      h.reads[2].reject(timeout());
      await automatic.catch(() => {});
    }
    await settle(); await settle();
    h.pulse();
    assert.equal(h.reads.length, outcome === "timeout" ? 3 : 2);
    assertReadOnly(h);
  });
}

test("manual cancellation consumes recovery despite a retained startup timeout", async () => {
  const h = harness();
  await failedStartup(h);
  const oldError = h.uiState.settingsError;
  const manual = h.refreshSettings();
  const cancelled = assert.rejects(manual, { name: "AbortError" });
  h.pulse();
  assert.equal(h.reads.length, 2);
  assert.equal(h.runtime.settingsRecoveryAttempted, false);
  const reports = h.reports.length, draws = h.draws.length;
  h.reads[1].reject(abort());
  await cancelled; await settle();
  assert.equal(h.runtime.settingsRecoveryAttempted, true);
  assert.equal(h.runtime.settingsRefreshPromise, null);
  assert.equal(h.uiState.settingsError, oldError);
  assert.equal(h.reports.length, reports);
  assert.equal(h.draws.length, draws);
  for (let i = 0; i < 3; i += 1) { h.pulse(); await settle(); }
  assert.equal(h.reads.length, 2);
  const button = h.settingsConnectionNotice().children.at(-1);
  assert.equal(button.disabled, false);
  const retry = button.listeners.click();
  assert.equal(h.reads.length, 3);
  h.reads[2].resolve(snapshot("manual-after-abort"));
  await retry; await settle();
  assert.equal(h.uiState.settingsSnapshot.id, "manual-after-abort");
  assert.equal(h.uiState.settingsError, null);
  assert.equal(h.draws.at(-1).focusKey, "settings.retry");
  assert.equal(h.runtime.settingsRecoveryAttempted, true);
  assertReadOnly(h);
});

for (const boundary of ["epoch", "disposed"]) {
  test(`${boundary} read cancellation does not consume recovery`, async () => {
    const h = harness();
    await failedStartup(h);
    const oldError = h.uiState.settingsError;
    const manual = h.refreshSettings();
    const cancelled = assert.rejects(manual, { name: "AbortError" });
    if (boundary === "epoch") h.runtime.settingsMutationEpoch += 1;
    else h.runtime.disposed = true;
    const reports = h.reports.length, draws = h.draws.length;
    h.reads[1].reject(abort());
    await cancelled; await settle();
    assert.equal(h.runtime.settingsRecoveryAttempted, false);
    assert.equal(h.uiState.settingsError, oldError);
    assert.equal(h.reports.length, reports);
    assert.equal(h.draws.length, draws);
    assert.equal(h.reads.length, 2);
  });
}

for (const workspaceId of ["chat", "create"]) {
  for (const outcome of ["success", "timeout"]) {
    test(`background recovery on stable ${workspaceId} avoids remounts after ${outcome}`, async () => {
      const h = harness();
      h.uiState.route.workspaceId = workspaceId;
      await failedStartup(h);
      const product = ready();
      h.uiState.productState = product;
      const draws = h.draws.length;
      h.pulse(product);
      assert.equal(h.reads.length, 2);
      assert.equal(h.runtime.settingsRefreshRerender, false);
      assert.equal(h.draws.length, draws);
      const automatic = h.runtime.settingsRefreshPromise;
      h.pulse(product);
      if (outcome === "success") h.reads[1].resolve(snapshot("background"));
      else h.reads[1].reject(timeout());
      await automatic.catch(() => {}); await settle();
      h.pulse(product); await settle();
      assert.equal(h.draws.length, draws);
      assert.equal(h.reads.length, 2);
      assert.equal(h.runtime.settingsRecoveryAttempted, true);
      if (outcome === "success") {
        assert.equal(h.applied.length, 1);
        assert.equal(h.uiState.settingsSnapshot.id, "background");
        assert.equal(h.uiState.settingsReady, true);
      } else {
        assert.equal(h.applied.length, 0);
        assert.equal(h.uiState.settingsError.code, "ui.request_timeout");
      }
      assertReadOnly(h);
    });
  }
}

for (const workspaceId of ["chat", "create"]) {
  for (const outcome of ["success", "timeout"]) {
    test(`Welcome recovery settling after navigation to ${workspaceId} avoids remounts on ${outcome}`, async () => {
      const h = harness();
      await failedStartup(h);
      const product = ready();
      h.uiState.productState = product;
      const beforeStart = h.draws.length;
      h.pulse(product);
      assert.equal(h.reads.length, 2);
      assert.equal(h.draws.length, beforeStart + 1);
      assert.equal(h.settingsConnectionNotice().children.at(-1).disabled, true);
      const automatic = h.runtime.settingsRefreshPromise;
      assert.notEqual(automatic, null);
      assert.equal(h.runtime.settingsRefreshRerender, false);

      h.uiState.route.workspaceId = workspaceId;
      const draws = h.draws.length;
      h.pulse(product);
      const value = snapshot("recovered-after-navigation");
      const error = timeout();
      if (outcome === "success") h.reads[1].resolve(value);
      else h.reads[1].reject(error);
      await automatic.catch(() => {});
      await settle();
      h.pulse(product);
      await settle();

      assert.equal(h.draws.length, draws);
      assert.equal(h.uiState.route.workspaceId, workspaceId);
      assert.equal(h.runtime.settingsRefreshPromise, null);
      assert.equal(h.runtime.settingsRecoveryAttempted, true);
      assert.equal(h.reads.length, 2);
      if (outcome === "success") {
        assert.equal(h.applied.length, 1);
        assert.equal(h.applied[0], value);
        assert.equal(h.uiState.settingsSnapshot, value);
        assert.equal(h.uiState.settingsReady, true);
        assert.equal(h.uiState.settingsError, null);
      } else {
        assert.equal(h.applied.length, 0);
        assert.equal(h.uiState.settingsReady, false);
        assert.equal(h.uiState.settingsError, error);
        assert.equal(h.reports.at(-1)[0], "settings read");
        assert.equal(h.reports.at(-1)[1], error);
      }
      assertReadOnly(h);
    });
  }
}

test("automatic budget stays exhausted while manual retries and focus restoration remain usable", async () => {
  const h = harness();
  await failedStartup(h);
  h.pulse();
  const automatic = h.runtime.settingsRefreshPromise;
  h.reads[1].reject(timeout());
  await automatic.catch(() => {}); await settle();
  for (let i = 0; i < 3; i += 1) { h.pulse(); await settle(); }
  assert.equal(h.reads.length, 2);
  assert.equal(h.runtime.settingsRecoveryAttempted, true);
  for (let i = 0; i < 2; i += 1) {
    const button = h.settingsConnectionNotice().children.at(-1);
    assert.equal(button.disabled, false);
    assert.equal(button.textContent, "Retry Settings");
    const click = button.listeners.click();
    assert.equal(h.settingsConnectionNotice().children.at(-1).disabled, true);
    if (i === 0) h.reads.at(-1).reject(timeout());
    else h.reads.at(-1).resolve(snapshot("manual"));
    await click; await settle();
    assert.equal(h.draws.at(-1).focusKey, "settings.retry");
  }
  assert.equal(h.reads.length, 4);
  assert.equal(h.uiState.settingsSnapshot.id, "manual");
  assertReadOnly(h);
});

for (const error of [
  new Error("offline"),
  Object.assign(new Error("auth"), { code: "ui.unauthorized" }),
  Object.assign(new Error("schema"), { code: "ui.schema_invalid" }),
  abort()
]) {
  test(`initial read failure ${error.name}/${error.message} does not recover automatically`, async () => {
    const h = harness();
    h.pulse();
    await failedStartup(h, error);
    h.pulse(); await settle();
    assert.equal(h.reads.length, 1);
    assert.equal(h.runtime.settingsRecoveryAttempted, error.name === "AbortError");
    if (error.name === "AbortError") {
      assert.equal(h.uiState.settingsError, null);
      assert.equal(h.reports.length, 1); // The non-abort migration failure only.
      assert.equal(h.draws.length, 1); // Product State's initial ready display only.
    } else assert.equal(h.uiState.settingsError, error);
  });
}

test("migration abort produces no fallback, error display, or recovery", async () => {
  const h = harness();
  h.pulse();
  const before = h.draws.length;
  const initializing = h.initializeSettings();
  h.migrations[0].reject(abort());
  await initializing;
  h.pulse(); await settle();
  assert.equal(h.reads.length, 0);
  assert.equal(h.uiState.settingsError, null);
  assert.equal(h.reports.length, 0);
  assert.equal(h.draws.length, before);
  assert.equal(h.runtime.settingsRecoveryAttempted, false);
});

test("Product State requires ready status, a snapshot, and no error", async () => {
  const h = harness();
  await failedStartup(h);
  for (const state of [
    { ...ready(), status: "loading" },
    { ...ready(), snapshot: null },
    { ...ready(), error: new Error("unavailable") }
  ]) { h.pulse(state); assert.equal(h.reads.length, 1); }
  h.uiState.settingsSaving = true;
  h.pulse();
  assert.equal(h.reads.length, 1);
  assert.equal(h.runtime.settingsRecoveryAttempted, false);
  h.uiState.settingsSaving = false;
  h.pulse();
  assert.equal(h.reads.length, 2);
  h.reads[1].resolve(snapshot());
  await h.runtime.settingsRefreshPromise;
});

for (const outcome of ["success", "failure"]) {
  test(`disposed automatic read ignores ${outcome}`, async () => {
    const h = harness();
    await failedStartup(h);
    h.pulse();
    const automatic = h.runtime.settingsRefreshPromise;
    const oldError = h.uiState.settingsError;
    const reports = h.reports.length, draws = h.draws.length;
    h.runtime.disposed = true;
    if (outcome === "success") h.reads[1].resolve(snapshot("late"));
    else h.reads[1].reject(timeout());
    await automatic.catch(() => {}); await settle();
    assert.equal(h.applied.length, 0);
    assert.equal(h.uiState.settingsError, oldError);
    assert.equal(h.reports.length, reports);
    assert.equal(h.draws.length, draws);
    h.pulse();
    assert.equal(h.reads.length, 2);
  });
}

test("disposal before readiness prevents automatic recovery", async () => {
  const h = harness();
  await failedStartup(h);
  h.runtime.disposed = true;
  h.pulse(); await settle();
  assert.equal(h.reads.length, 1);
  assert.equal(h.runtime.settingsRecoveryAttempted, false);
});

for (const boundary of ["epoch", "disposed"]) {
  for (const stage of ["read", "migration", "fallback"]) {
    for (const outcome of ["success", "failure"]) {
      test(`${boundary} guards stale ${stage} ${outcome}`, async () => {
        const h = harness();
        let pending, request;
        if (stage === "read") {
          pending = h.refreshSettings();
          request = h.reads[0];
        } else {
          pending = h.initializeSettings();
          request = h.migrations[0];
          if (stage === "fallback") {
            request.reject(new Error("legacy migration unavailable"));
            await settle();
            request = h.reads[0];
          }
        }
        const handled = pending.catch(() => {});
        if (boundary === "epoch") h.runtime.settingsMutationEpoch += 1;
        else h.runtime.disposed = true;
        const newer = snapshot("newer");
        const newerError = new Error("newer state");
        h.uiState.settingsSnapshot = newer;
        h.uiState.settingsReady = true;
        h.uiState.settingsError = newerError;
        const reports = h.reports.length, draws = h.draws.length;
        if (outcome === "success") request.resolve(stage === "migration" ? { snapshot: snapshot("old") } : snapshot("old"));
        else request.reject(timeout());
        await handled; await settle();
        assert.equal(h.uiState.settingsSnapshot, newer);
        assert.equal(h.uiState.settingsError, newerError);
        assert.equal(h.uiState.settingsReady, true);
        assert.equal(h.applied.length, 0);
        assert.equal(h.reports.length, reports);
        assert.equal(h.draws.length, draws);
        assert.equal(h.reads.length, stage === "migration" ? 0 : 1);
      });
    }
  }
}

test("a real mutation supersedes an older read and retains its authoritative refresh", async () => {
  const h = harness();
  const initializing = h.initializeSettings();
  h.migrations[0].resolve({ snapshot: snapshot("initial") });
  await initializing;
  const older = h.refreshSettings();
  const handled = older.catch(() => {});
  const saving = h.writeSettingsChanges([{ key: "example", value: true }], "Saved");
  assert.equal(h.writes.length, 1);
  assert.equal(h.uiState.settingsSaving, true);
  h.pulse();
  h.writes[0].resolve({});
  await settle();
  assert.equal(h.reads.length, 1);
  h.reads[0].reject(timeout());
  await handled; await settle();
  assert.equal(h.uiState.settingsError, null);
  assert.equal(h.reads.length, 2);
  h.reads[1].resolve(snapshot("after-write"));
  assert.equal(await saving, true);
  assert.equal(h.uiState.settingsSnapshot.id, "after-write");
  assert.equal(h.uiState.settingsSaving, false);
  assert.equal(h.runtime.settingsRecoveryAttempted, false);
  assert.equal(h.migrations.length, 1);
  assert.equal(h.writes.length, 1);
  assert.deepEqual(h.feedback, ["Saved"]);
});

test("the same waiting checkout is announced once until a healthy launch clears it", () => {
  const values = new Map();
  const storage = { getItem: key => values.get(key), setItem: (key, value) => values.set(key, value),
    removeItem: key => values.delete(key) };
  const message = "Running the installed version. Merge the changes to app.js.";
  const first = harness(message, storage);
  first.pulse(); first.pulse();
  assert.deepEqual(first.feedback, [message]);
  const reopened = harness(message, storage);
  reopened.pulse();
  assert.deepEqual(reopened.feedback, []);
  harness(null, storage).pulse();
  const again = harness(message, storage);
  again.pulse();
  assert.deepEqual(again.feedback, [message]);
});
