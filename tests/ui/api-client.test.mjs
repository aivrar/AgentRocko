import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";

import {
  ApiClient,
  ApiClientError,
  validateCapabilityCatalog,
  validateContractManifest,
  validateExamples
} from "../../src/agent_rocko/ui/api-client.js";

test("accepts the published example catalog and rejects incompatible versions and overflow", () => {
  const catalog = JSON.parse(readFileSync(new URL("../../config/product/api-examples-v1.json", import.meta.url), "utf8"));
  const schema = JSON.parse(readFileSync(new URL("../../contracts/product/api-examples-v1.schema.json", import.meta.url), "utf8"));
  assert.equal(catalog.schema_version, schema.properties.schema_version.const);
  assert.equal(validateExamples(catalog), catalog);
  assert(catalog.examples.some(item => item.id === "orchestrator-saved-assignment"));
  for (const version of ["1.0.0", "1", true, 2]) {
    assert.throws(() => validateExamples({ ...catalog, schema_version: version }), ApiClientError);
  }
  assert.throws(() => validateExamples({ ...catalog,
    examples: Array(schema.properties.examples.maxItems + 1).fill(catalog.examples[0]) }), ApiClientError);
});

function status(id) {
  return {
    capability_id: id,
    availability: "available",
    lifecycle_state: "ready",
    confidence_grade: "verified",
    accepts_requests: true,
    reason: null,
    build_id: null,
    instance_ids: [],
    observed_at_unix_ns: null,
    expires_at_unix_ns: null,
    partial: false
  };
}

function capability(id = "capabilities.discover") {
  return {
    schema_version: 1,
    api_version: "v1",
    capability_id: id,
    summary: "One exact capability.",
    routes: [{ method: "GET", path: "/api/v1/capabilities" }],
    required_scopes: ["capabilities:read"],
    execution_boundaries: ["in_process"],
    operation_modes: ["immediate"],
    remote_policy: "authenticated",
    request_max_bytes: 65536,
    response_max_bytes: 4194304,
    emits_events: false,
    supports_cancellation: false,
    supports_idempotency: false,
    supports_dry_run: false,
    status: status(id),
    authorized: true
  };
}

test("discovers one bounded sorted capability catalog and forwards abort ownership", async () => {
  const calls = [];
  const response = { schema_version: 1, api_version: "v1", capabilities: [capability()] };
  const client = new ApiClient({
    async invoke(path, options) {
      calls.push({ path, options });
      return response;
    }
  });
  const controller = new AbortController();
  assert.equal(await client.discover({ signal: controller.signal }), response);
  assert.equal(calls[0].path, "/capabilities?include_unavailable=true");
  assert.equal(calls[0].options.signal, controller.signal);
});

test("rejects duplicate or unsorted capability identities", () => {
  assert.throws(
    () => validateCapabilityCatalog({
      schema_version: 1,
      api_version: "v1",
      capabilities: [capability("z.last"), capability("a.first")]
    }),
    ApiClientError
  );
});

test("accepts the exact degraded availability state and rejects the obsolete partial alias", () => {
  const degraded = capability("media.audio");
  degraded.status.availability = "degraded";
  degraded.status.lifecycle_state = "blocked";
  degraded.status.confidence_grade = "qualified_with_limits";
  assert.equal(validateCapabilityCatalog({
    schema_version: 1,
    api_version: "v1",
    capabilities: [degraded]
  }).capabilities[0], degraded);

  const obsolete = capability("media.audio");
  obsolete.status.availability = "partial";
  assert.throws(
    () => validateCapabilityCatalog({
      schema_version: 1,
      api_version: "v1",
      capabilities: [obsolete]
    }),
    /capability status is invalid/
  );
});

test("validates the bounded generated contract manifest", () => {
  const descriptor = {
    document_id: "agent-rocko-openapi-v1.json",
    media_type: "application/json",
    size_bytes: 10,
    sha256: "a".repeat(64)
  };
  const manifest = {
    schema_version: 1,
    api_version: "v1",
    product_id: "agent-rocko",
    package_version: "1.0.0",
    openapi: descriptor,
    examples: { ...descriptor, document_id: "api-examples-v1.json" },
    schemas: [{ ...descriptor, schema_id: "artifact-range.schema.json" }]
  };
  assert.equal(validateContractManifest(manifest), manifest);
});

test("reads OpenAPI and examples through the unified contract route", async () => {
  const calls = [];
  const client = new ApiClient({
    async invoke(path) {
      calls.push(path);
      if (path.endsWith("openapi")) return { openapi: "3.1.0", info: {}, paths: {} };
      return { schema_version: 1, api_version: "v1", product_id: "agent-rocko", examples: [] };
    }
  });
  await client.openApi();
  await client.examples();
  assert.deepEqual(calls, ["/contracts?action=openapi", "/contracts?action=examples"]);
});

test("accepts bounded guidance when an exact example is unavailable", () => {
  const response = { schema_version: 1, api_version: "v1", product_id: "agent-rocko", examples: [],
    available_examples: [{ id: "comfy-workflow-wait", capability_id: "comfy.workflows", action: "wait" }],
    available_example_count: 1, guidance: "Use the supplied tool schema." };
  assert.equal(validateExamples(response), response);
});
