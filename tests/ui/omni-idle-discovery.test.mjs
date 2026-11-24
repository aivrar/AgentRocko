import assert from "node:assert/strict";
import test from "node:test";
import { loadOmniWorkspaceData, omniGenerationAvailability } from "../../src/agent_rocko/ui/creative-workspaces.js";

const idleReason = "No generation worker is loaded. Schemas, saved operations and retained-result recovery remain available.";
const discovery = (state, overrides = {}, reason = idleReason) => ({ capabilities: [{
  capability_id: "omni.generate", authorized: true,
  status: { availability: "degraded", lifecycle_state: state, accepts_requests: true, reason },
  ...overrides
}] });

for (const state of ["not_installed", "installed", "ready"]) {
  test(`Omni ${state} idle runtime keeps catalog and setup discoverable without generation`, async () => {
    const calls = [];
    const catalog = { engines: [{ definition: { engine_id: "ace_step" } }] };
    const result = await loadOmniWorkspaceData({ discover: async () => discovery(state) }, {
      catalog: async () => { calls.push("catalog"); return catalog; },
      generate: () => { throw new Error("idle discovery must never generate"); }
    });
    assert.equal(result.availability.available, true);
    assert.equal(result.availability.state, state);
    assert.equal(result.catalog, catalog);
    assert.deepEqual(calls, ["catalog"]);
  });
}

test("idle wording never overrides missing authorization or a stopped/error state", () => {
  assert.throws(() => omniGenerationAvailability(discovery("ready", { authorized: false })), /No generation worker/);
  for (const state of ["stopped", "failed"]) {
    assert.throws(() => omniGenerationAvailability(discovery(state)), /No generation worker/);
  }
});

for (const reason of ["Worker idle; setup available.", "Aucun moteur charge.", null]) {
  test(`idle discovery uses lifecycle fields rather than reason wording: ${reason}`, async () => {
    const result = await loadOmniWorkspaceData({ discover: async () => discovery("ready", {}, reason) }, {
      catalog: async () => ({ engines: [] }),
      generate: () => { throw new Error("idle discovery must never generate"); }
    });
    assert.equal(result.availability.available, true);
    assert.equal(result.availability.state, "ready");
  });
}
