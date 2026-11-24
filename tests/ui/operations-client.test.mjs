import assert from "node:assert/strict";
import test from "node:test";

import {
  OPERATIONS_CLIENT_LIMITS,
  OperationsClient,
  OperationsClientError
} from "../../src/agent_rocko/ui/operations-client.js";

const PHASES = [
  "validate", "dry_run", "submit", "admit", "start", "progress",
  "persist", "verify", "review", "complete", "cancel", "fail",
  "recover", "drain", "unload", "cleanup"
];

test("harness capacity validates bounds and deletion policy and preserves cancellation", async () => {
  const payload = { schema_version: 1,
    graph: { events: 2, max_events: 1000000, capsules: 2, max_capsules: 2048, archived_capsules: 0,
      pressure: "normal", automatic_deletion: false, archived_capsules_count_toward_limit: true, full_history_verification: true },
    artifacts: { reserved_bytes: 12, max_bytes: 2147483648, reserved_files: 3, max_files: 100000,
      metadata_max_bytes: 33554432, journal_max_bytes: 1048576, pressure: "normal", automatic_deletion: false, accounting: "conservative_reservations" } };
  const controller = new AbortController();
  const client = new OperationsClient({ async invoke(path, options) {
    assert.equal(path, "/orchestrators?action=storage");
    assert.equal(options.signal, controller.signal);
    return payload;
  } });
  assert.deepEqual(await client.readHarnessStorage({ signal: controller.signal }), { graph: payload.graph, artifacts: payload.artifacts });
  payload.artifacts.automatic_deletion = true;
  await assert.rejects(client.readHarnessStorage({ signal: controller.signal }), /Harness storage response is invalid/);
  payload.artifacts.automatic_deletion = false;
  payload.graph.events = -1;
  await assert.rejects(client.readHarnessStorage({ signal: controller.signal }), /Harness storage response is invalid/);
});

test("telemetry capacity is bounded and cannot claim automatic deletion", async () => {
  const storage = {database_bytes: 1024, max_database_bytes: 2147483648,
    active_segment_bytes: 1024, max_segment_bytes: 134217728,
    segment_count: 2, max_segments: 8, max_events: 100000,
    active_events_upper_bound: 100, capacity_pressure: "normal",
    retention_mode: "bounded_segments_preserve_history", automatic_deletion: false,
    event_limit_scope: "per_segment", next_append_may_roll_over: false};
  const calls = [];
  const client = new OperationsClient({async invoke(path, options) {
    calls.push([path, options]); return {schema_version: 1, storage};
  }});
  const result = await client.readTelemetryStorage();
  assert.deepEqual(result, storage);
  assert.equal(calls[0][0], "/observability?action=storage");
  storage.automatic_deletion = true;
  await assert.rejects(client.readTelemetryStorage(), /Telemetry storage response is invalid/);
  storage.automatic_deletion = false;
  storage.segment_count = 999;
  await assert.rejects(client.readTelemetryStorage(), /Telemetry storage response is invalid/);
});

function operationRead() {
  const snapshot = {
    schema_version: 1,
    generation: "generation-one",
    operation_id: "operation-one",
    owner_id: "rocko-master",
    source_authority: "harness",
    source_revision: 1,
    mode: "job",
    state: "active",
    phase: "progress",
    lifecycle: PHASES.map((phase) => ({
      phase, state: phase === "progress" ? "in_progress" : "pending",
      observed_at_ns: null, reason_code: null
    })),
    jobs: [],
    idempotency_key: null,
    donor_provenance: {},
    final_receipt: null,
    failure: null,
    created_at_ns: 1,
    updated_at_ns: 2,
    event_cursor: 0
  };
  return {
    snapshot,
    event_page: {
      generation: snapshot.generation,
      operation_id: snapshot.operation_id,
      after_cursor: 0,
      next_cursor: 0,
      has_more: false,
      events: [],
      replacement_snapshot: null
    }
  };
}

function emptySupplemental() {
  return {
    schema_version: 1,
    collection_started_at_ns: 1,
    collection_completed_at_ns: 2,
    section: {
      provider_id: "optional-components",
      page: {
        after_item_id: null,
        next_item_id: null,
        requested_limit: 25,
        has_more: false
      },
      items: [],
      omitted_item_count: 0,
      health: {
        provider_id: "optional-components",
        state: "available",
        freshness: "fresh",
        completeness: "complete",
        observed_at_ns: 1,
        safe_error_code: null
      },
      watermark: {
        provider_id: "optional-components",
        page: { after: null, next: null, has_more: false },
        generation: null,
        revision: null,
        sequence: null,
        change_token: "optional-components:configured-off",
        items: []
      }
    }
  };
}

function emptyInbox() {
  return {
    schema_version: 1,
    capsule_id: "writer-one",
    mailbox_revision: 0,
    next_sequence: 1,
    page: {
      before_sequence: null,
      next_before_sequence: null,
      has_older: false,
      requested_limit: 50
    },
    messages: []
  };
}

test("OperationsClient issues only finite bounded reads and preserves AbortSignal ownership", async () => {
  const calls = [];
  const responses = [
    operationRead(),
    emptySupplemental(),
    { state: "available", records: [], content_included: false },
    { state: "unavailable", freshness: "unknown" },
    emptyInbox()
  ];
  const applicationClient = {
    async invoke(path, options) {
      calls.push({ path, options });
      return responses.shift();
    }
  };
  const abort = new AbortController();
  const client = new OperationsClient(applicationClient, { requestTimeoutMs: 4321 });
  await client.readOperation("operation-one", { signal: abort.signal });
  await client.readSupplemental("optional-components", { signal: abort.signal });
  await client.readLogs({ signal: abort.signal });
  await client.readHostResources({ signal: abort.signal });
  await client.readInbox("writer-one", { signal: abort.signal });

  assert.deepEqual(calls.map(({ path }) => path), [
    "/operations/operation-one?after_cursor=0&limit=100",
    "/product/state/supplemental?provider_id=optional-components&limit=25",
    "/observability?action=logs&limit=50&include_archives=false",
    "/resources?action=host",
    "/orchestrators?action=inbox&capsule_id=writer-one&limit=50"
  ]);
  assert.ok(calls.every(({ options }) => options.timeoutMs === 4321));
  assert.ok(calls.every(({ options }) => options.signal === abort.signal));
  assert.ok(calls.every(({ options }) => !("method" in options)));
});

test("operation and Inbox paths percent-encode identities and carry explicit continuation", async () => {
  const calls = [];
  const applicationClient = {
    async invoke(path) {
      calls.push(path);
      if (path.startsWith("/operations/")) {
        const result = operationRead();
        result.snapshot.operation_id = "operation:one";
        result.event_page.operation_id = "operation:one";
        result.snapshot.generation = "generation-two";
        result.event_page.generation = "generation-two";
        return result;
      }
      const result = emptyInbox();
      result.page.before_sequence = 20;
      return result;
    }
  };
  const client = new OperationsClient(applicationClient);
  await client.readOperation("operation:one", { generation: "generation-two" });
  await client.readInbox("writer-one", { beforeSequence: 20 });
  assert.equal(calls[0], "/operations/operation%3Aone?after_cursor=0&limit=100&generation=generation-two");
  assert.equal(calls[1], "/orchestrators?action=inbox&capsule_id=writer-one&limit=50&before_sequence=20");
});

test("client request bounds fail before invoking the application client", async () => {
  let calls = 0;
  const client = new OperationsClient({ async invoke() { calls += 1; return {}; } });
  await assert.rejects(client.readOperation("operation-one", {
    limit: OPERATIONS_CLIENT_LIMITS.maximumOperationEvents + 1
  }), RangeError);
  await assert.rejects(client.readSupplemental("orchestrator-graph"), TypeError);
  await assert.rejects(client.readLogs({ limit: OPERATIONS_CLIENT_LIMITS.maximumLogs + 1 }), RangeError);
  await assert.rejects(client.readInbox("writer-one", { beforeSequence: 0 }), RangeError);
  await assert.rejects(client.readHostResources({ signal: {} }), TypeError);
  assert.equal(calls, 0);
});

test("response contract failures are wrapped without hiding the validator cause", async () => {
  const client = new OperationsClient({
    async invoke() {
      return { state: "available", records: [], content_included: true };
    }
  });
  await assert.rejects(
    client.readLogs(),
    (error) => error instanceof OperationsClientError &&
      error.code === "operations.client_invalid_response" &&
      error.cause?.name === "OperationsViewModelError"
  );
});

test("transport failures remain authoritative and are not retried or stored", async () => {
  const failure = new Error("transport unavailable");
  let calls = 0;
  const client = new OperationsClient({
    async invoke() { calls += 1; throw failure; }
  });
  await assert.rejects(client.readHostResources(), failure);
  await assert.rejects(client.readHostResources(), failure);
  assert.equal(calls, 2);
});
