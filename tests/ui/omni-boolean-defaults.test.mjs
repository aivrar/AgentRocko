import test from "node:test";
import assert from "node:assert/strict";
import { schemaInitialValue, schemaInputValue } from "../../src/agent_rocko/ui/creative-workspaces.js";

test("optional schema booleans preserve omission, true and explicit false", () => {
  const schema = { type: "boolean" };
  assert.equal(schemaInitialValue(schema), "");
  assert.equal(schemaInputValue(schema, schemaInitialValue(schema)), null);
  assert.equal(schemaInputValue(schema, "false"), false);
  assert.equal(schemaInputValue(schema, "true"), true);
  assert.equal(schemaInputValue(schema, false), false);
  assert.equal(schemaInputValue(schema, undefined), null);
  assert.equal(schemaInitialValue({ ...schema, default: true }), true);
  assert.throws(() => schemaInputValue(schema, "no"));
});
