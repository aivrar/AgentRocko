import assert from "node:assert/strict";
import test from "node:test";
import { validateSanitizedLogResponse } from "../../src/agent_rocko/ui/operations-view-model.js";

test("partial activity logs retain valid records and explicit incompleteness", () => {
  const response = { state: "partial", skipped_records: 2, content_included: false, records: [{
    event_id: `log-${"a".repeat(32)}`, occurred_at: "2026-09-05T12:00:00Z",
    occurred_at_ns: 1_788_609_600_000_000_000, level: "INFO", event_type: "test.completed",
    component: "test.reader", correlation: {}, outcome: null, duration_ms: null,
    redactions: [], truncated: false, content_included: false
  }] };
  assert.equal(validateSanitizedLogResponse(response), response);
  assert.throws(() => validateSanitizedLogResponse(response, { eventType: "other.event" }));
  assert.throws(() => validateSanitizedLogResponse({ ...response, leaked_message: "private" }));
  assert.throws(() => validateSanitizedLogResponse({ ...response, records: [{ ...response.records[0], message: "private" }] }));
});

test("partial log counts cannot be absent, lossy, negative, or coerced", () => {
  const response = { state: "partial", records: [], content_included: false };
  assert.throws(() => validateSanitizedLogResponse(response));
  for (const skipped_records of [0, -1, 0.5, true, null, "1", undefined, NaN, Infinity, Number.MAX_SAFE_INTEGER + 1, 1e99]) {
    assert.throws(() => validateSanitizedLogResponse({ ...response, skipped_records }), String(skipped_records));
  }
  assert.doesNotThrow(() => validateSanitizedLogResponse({ ...response, skipped_records: 1 }));
});

test("complete and unavailable log responses remain compatible and cannot hide skips", () => {
  for (const state of ["available", "unavailable"]) {
    const response = { state, records: [], content_included: false };
    assert.equal(validateSanitizedLogResponse(response), response);
    assert.doesNotThrow(() => validateSanitizedLogResponse({ ...response, skipped_records: 0 }));
    assert.throws(() => validateSanitizedLogResponse({ ...response, skipped_records: 1 }));
  }
});
