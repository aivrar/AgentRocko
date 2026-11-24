import assert from "node:assert/strict";
import test from "node:test";
import { promotionReadinessSummary } from "../../src/agent_rocko/ui/self-build-readiness.js";

const result = (compatible, blockers = []) => ({source_candidate_qualified: true,
  ready_for_installed_promotion: false, retained_data_admission: {compatible, blockers}});

test("source compatibility never presents a candidate as installed or fully ready", () => {
  const text = promotionReadinessSummary(result(true));
  assert.match(text, /Source review passed/);
  assert.match(text, /Declared memory formats/);
  assert.match(text, /Apply changes and restart after guardian compatibility checks/);
});

test("specific retained-data and recovery blockers are visible", () => {
  const text = promotionReadinessSummary(result(false, [
    {format: "capsule_memory.document", reason: "candidate_cannot_read_retained", versions: [1, 5]},
    {format: "capsule_memory.document", reason: "recovery_cannot_read_candidate_writes", versions: [6]}]));
  assert.match(text, /Handoff blocked/);
  assert.match(text, /retained versions 1, 5/);
  assert.match(text, /recovery build cannot read new versions 6/);
});

test("missing or malformed responses cannot show success", () => {
  assert.throws(() => promotionReadinessSummary({}), /Invalid/);
  assert.throws(() => promotionReadinessSummary({...result(true), retained_data_admission: null}), /Missing/);
  assert.match(promotionReadinessSummary(result(false, [{reason: "invalid_candidate_declaration"}])), /valid format declaration/);
});
