import assert from "node:assert/strict";
import test from "node:test";
import { PackAcquisitionController } from "../../src/agent_rocko/ui/pack-acquisition.js";
const flush = () => new Promise(resolve => setImmediate(resolve));
function fixture({ dispatch = true, storage = null } = {}) {
  const calls = []; let resolve, reject, signal;
  const options = { operationId: "download-1", review: { review_sha256: "a".repeat(64) } };
  const client = {
    acquirePack(options) {
      calls.push("acquire"); signal = options.signal;
      return new Promise((yes, no) => {
        resolve = yes; reject = no;
        signal.addEventListener("abort", () => no(new Error("browser aborted")), { once: true });
        if (dispatch) options.onRequest({ requestId: "request-1", sessionId: "session-1" });
      });
    },
    async cancelPackRequest(identity) { calls.push(identity); return { state: "signalled", request_id: identity.requestId }; },
    async packAcquisitionProgress() { return { state: "inactive" }; }
  };
  const controller = new PackAcquisitionController(client, { storage });
  return { controller, client, options, calls, resolve: value => resolve(value), reject: error => reject(error), signal: () => signal };
}
test("exact cancellation retains the original response and waits for cleanup", async () => {
  const f = fixture(); const work = f.controller.start(f.options).catch(error => error);
  await f.controller.cancel();
  assert.deepEqual(f.calls, ["acquire", { requestId: "request-1", sessionId: "session-1" }]);
  assert.equal(f.signal().aborted, false); assert.equal(f.controller.phase, "cancelling");
  await assert.rejects(f.controller.start(f.options), /previous download/);
  f.reject(Object.assign(new Error("cancelled"), { code: "components.cancelled" })); await work;
  assert.equal(f.controller.pending, null); assert.equal(f.controller.phase, "cancelled");
});
test("predispatch cancellation proves no server effect and never sends a control request", async () => {
  const f = fixture({ dispatch: false }); const work = f.controller.start(f.options).catch(error => error);
  await f.controller.cancel(); await work;
  assert.deepEqual(f.calls, ["acquire"]); assert.equal(f.controller.pending, null);
});
for (const state of ["completed", "cancelled", "failed"]) test(`lost response reconciles only exact terminal cleanup: ${state}`, async () => {
  const f = fixture(); const work = f.controller.start(f.options).catch(error => error);
  f.reject(new Error("connection lost")); await work;
  await f.controller.reconcile(); assert.ok(f.controller.pending);
  f.client.packAcquisitionProgress = async () => ({ state, cleanup_complete: false });
  await f.controller.reconcile(); assert.ok(f.controller.pending);
  f.client.packAcquisitionProgress = async () => ({ state, cleanup_complete: true });
  await f.controller.reconcile(); assert.equal(f.controller.pending, null);
  assert.equal(f.controller.phase, state); assert.deepEqual(f.calls, ["acquire"]);
});
test("navigation and reload preserve only identities, without starting or approving another job", async () => {
  const values = new Map(); const storage = { getItem: key => values.get(key), setItem: (key, value) => values.set(key, value), removeItem: key => values.delete(key) };
  const f = fixture({ storage }); const work = f.controller.start({ ...f.options, acceptedLicenses: { private: "value" }, confirmed: true }).catch(error => error);
  const saved = [...values.values()][0]; assert.doesNotMatch(saved, /confirmed|Licenses|private/);
  const recovered = new PackAcquisitionController(f.client, { storage });
  assert.deepEqual(recovered.pending, f.controller.pending);
  await recovered.reconcile(); assert.equal(recovered.phase, "unconfirmed");
  await assert.rejects(recovered.start(f.options), /previous download/);
  f.resolve({ verified: true }); await work;
  assert.equal(values.size, 0);
});
test("a terminal read cancels only the original transport and cannot overwrite a newer outcome", async () => {
  const f = fixture(); const work = f.controller.start(f.options).catch(error => error);
  f.client.packAcquisitionProgress = async () => ({ state: "completed", cleanup_complete: true });
  await f.controller.reconcile(); await work;
  assert.equal(f.signal().aborted, true); assert.equal(f.controller.phase, "completed");
  assert.equal(f.controller.error, null); assert.equal(f.controller.pending, null);
});
test("a cancel reply arriving after success does not turn completed work into cancelled work", async () => {
  const f = fixture(); let acknowledge;
  f.client.cancelPackRequest = () => new Promise(resolve => { acknowledge = resolve; });
  const work = f.controller.start(f.options); const cancel = f.controller.cancel(); await flush();
  f.resolve({ verified: true }); await work; acknowledge({ state: "signalled" }); await cancel;
  assert.equal(f.controller.phase, "completed"); assert.equal(f.controller.pending, null);
});
