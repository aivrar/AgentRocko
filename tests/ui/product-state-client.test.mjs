import assert from "node:assert/strict";
import test from "node:test";

import {
  ProductStateClient,
  ProductStateClientError
} from "../../src/agent_rocko/ui/product-state-client.js";

function section(providerId = "orchestrator-graph", items = []) {
  return {
    provider_id: providerId,
    page: {
      after_item_id: null,
      next_item_id: items.length ? items[items.length - 1].item_id : null,
      requested_limit: 25,
      has_more: false
    },
    items,
    omitted_item_count: 0,
    health: {},
    watermark: {}
  };
}

function snapshot(providerId = "orchestrator-graph") {
  return {
    schema_version: 1,
    collection: {
      started_at_ns: 1,
      completed_at_ns: 2,
      cross_provider_atomic: false
    },
    health: {},
    operations: {
      provider_id: "product-operation-directory",
      page: {
        after_operation_id: null,
        next_operation_id: null,
        has_more: false,
        requested_limit: 25
      },
      operations: [],
      omitted_item_count: 0,
      health: {
        provider_id: "product-operation-directory",
        state: "available",
        freshness: "fresh",
        completeness: "complete",
        observed_at_ns: 1,
        safe_error_code: null
      },
      watermark: {
        provider_id: "product-operation-directory",
        page: { after: null, next: null, has_more: false },
        generation: "directory-generation",
        revision: 0,
        sequence: null,
        change_token: null,
        items: []
      }
    },
    artifacts: {
      provider_id: "product-artifact-store",
      page: { requested_limit: 25 },
      artifacts: []
    },
    supplemental: { [providerId]: section(providerId) },
    vector_watermark: { providers: [] }
  };
}

function operationSummary(overrides = {}) {
  return {
    schema_version: 1,
    generation: "operation-generation",
    operation_id: "operation-one",
    source_authority: "tts-application",
    source_revision: 1,
    mode: "job",
    state: "active",
    phase: "progress",
    job_count: 1,
    failed_job_count: 0,
    output_artifact_count: 0,
    failure_code: null,
    created_at_ns: 1,
    updated_at_ns: 2,
    event_cursor: 3,
    ...overrides
  };
}

function fakeScheduler() {
  return {
    starts: 0,
    suspends: 0,
    resumes: 0,
    disposals: 0,
    start() { this.starts += 1; },
    suspend() { this.suspends += 1; },
    resume() { this.resumes += 1; },
    dispose() { this.disposals += 1; }
  };
}

test("one scheduler reads only the targeted orchestrator provider", async () => {
  const paths = [];
  const schedulers = [];
  const applicationClient = {
    async invoke() { throw new Error("JSON fallback was not expected"); },
    async stream(path, options) {
      paths.push(path);
      options.onEvent({
        sequence: 1,
        eventType: "product_state.snapshot",
        data: snapshot()
      });
      return { result: {}, eventCount: 2 };
    }
  };
  const client = new ProductStateClient(applicationClient, {
    visibilitySource: null,
    schedulerFactory: () => {
      const scheduler = fakeScheduler();
      schedulers.push(scheduler);
      return scheduler;
    }
  });
  assert.equal(schedulers.length, 1);
  client.start();
  assert.equal(schedulers[0].starts, 1);
  const result = await client.refresh();
  assert.equal(result.supplemental["orchestrator-graph"].provider_id, "orchestrator-graph");
  const query = new URL(`http://local${paths[0]}`).searchParams;
  assert.equal(query.get("supplemental_provider"), "orchestrator-graph");
  assert.equal(query.get("supplemental_limit"), "25");
  assert.equal(client.state.transport, "finite-sse");
});

test("concurrent refresh callers share one in-flight replacement read", async () => {
  let resolveRead;
  let calls = 0;
  const applicationClient = {
    invoke() {
      calls += 1;
      return new Promise((resolve) => { resolveRead = resolve; });
    }
  };
  const client = new ProductStateClient(applicationClient, {
    preferStream: false,
    visibilitySource: null,
    schedulerFactory: () => fakeScheduler()
  });
  const first = client.refresh();
  const second = client.refresh();
  assert.equal(first, second);
  await Promise.resolve();
  assert.equal(calls, 1);
  resolveRead(snapshot());
  assert.equal(await first, await second);
  assert.equal(client.state.status, "ready");
});

test("cold startup gets a bounded longer read while warm refreshes stay responsive", async () => {
  const deadlines = [];
  const client = new ProductStateClient({
    async invoke(_path, options) {
      deadlines.push(options.timeoutMs);
      return snapshot();
    }
  }, { visibilitySource: null, schedulerFactory: () => fakeScheduler() });
  await client.refresh();
  await client.refresh();
  assert.deepEqual(deadlines, [15000, 5000]);
  client.dispose();
});

test("a targeted read rejects a response from another supplemental provider", async () => {
  const applicationClient = { invoke: async () => snapshot("optional-components") };
  const client = new ProductStateClient(applicationClient, {
    preferStream: false,
    visibilitySource: null,
    schedulerFactory: () => fakeScheduler()
  });
  await assert.rejects(
    client.refresh(),
    (error) => error instanceof ProductStateClientError &&
      error.code === "product_state.client_invalid_snapshot"
  );
});

test("malformed operation and capsule summaries fail closed before publication", async () => {
  const malformedOperation = snapshot();
  const row = operationSummary({ state: "running" });
  malformedOperation.operations.operations = [row];
  malformedOperation.operations.page.next_operation_id = row.operation_id;
  malformedOperation.operations.watermark.page.next = row.operation_id;
  malformedOperation.operations.watermark.revision = row.source_revision;
  malformedOperation.operations.watermark.items = [{
    item_id: row.operation_id,
    generation: row.generation,
    revision: row.source_revision,
    sequence: row.event_cursor,
    change_token: null
  }];
  const operationClient = new ProductStateClient(
    { invoke: async () => malformedOperation },
    {
      preferStream: false,
      visibilitySource: null,
      schedulerFactory: () => fakeScheduler()
    }
  );
  await assert.rejects(
    operationClient.refresh(),
    (error) => error instanceof ProductStateClientError &&
      error.code === "product_state.client_invalid_snapshot"
  );

  const malformedCapsule = snapshot();
  malformedCapsule.supplemental["orchestrator-graph"] = section(
    "orchestrator-graph",
    [{
      schema_version: 1,
      item_id: "capsule:crossed",
      entity_kind: "capsule",
      capsule_id: "rocko-master",
      capsule_kind: "master_orchestrator",
      state: "active",
      revision: 1,
      parent_capsule_id: null,
      isolation_level: "logical",
      project_count: 0,
      capability_count: 0,
      can_create_children: true,
      updated_at_ns: 2
    }]
  );
  const capsuleClient = new ProductStateClient(
    { invoke: async () => malformedCapsule },
    {
      preferStream: false,
      visibilitySource: null,
      schedulerFactory: () => fakeScheduler()
    }
  );
  await assert.rejects(
    capsuleClient.refresh(),
    (error) => error instanceof ProductStateClientError &&
      error.code === "product_state.client_invalid_snapshot"
  );
});

test("explicitly unavailable finite SSE falls back once to bounded JSON polling", async () => {
  let streamCalls = 0;
  let invokeCalls = 0;
  const applicationClient = {
    async stream() {
      streamCalls += 1;
      throw { status: 405, code: "capability.streaming_unsupported" };
    },
    async invoke() {
      invokeCalls += 1;
      return snapshot();
    }
  };
  const client = new ProductStateClient(applicationClient, {
    visibilitySource: null,
    schedulerFactory: () => fakeScheduler()
  });
  await client.refresh();
  await client.refresh();
  assert.equal(streamCalls, 1);
  assert.equal(invokeCalls, 2);
  assert.equal(client.state.transport, "json-poll");
});

test("retry publication retains the last error until replacement state succeeds", async () => {
  const initial = snapshot();
  initial.health.revision = 1;
  const replacement = snapshot();
  replacement.health.revision = 2;
  const failedRead = new Error("temporary product-state failure");
  let resolveRecovery;
  const recovery = new Promise((resolve) => { resolveRecovery = resolve; });
  let call = 0;
  const applicationClient = {
    invoke() {
      call += 1;
      if (call === 1) return Promise.resolve(initial);
      if (call === 2) return Promise.reject(failedRead);
      return recovery;
    }
  };
  const scheduler = fakeScheduler();
  const client = new ProductStateClient(applicationClient, {
    preferStream: false,
    visibilitySource: null,
    schedulerFactory: () => scheduler
  });

  await client.refresh();
  await assert.rejects(client.refresh(), failedRead);
  assert.equal(client.state.snapshot, initial);
  assert.equal(client.state.status, "error");
  assert.equal(client.state.error, failedRead);

  client.suspend();
  assert.equal(client.state.status, "suspended");
  assert.equal(client.state.error, failedRead);
  client.resume();
  assert.equal(scheduler.resumes, 1);

  const pendingRecovery = client.refresh();
  assert.equal(client.state.snapshot, initial);
  assert.equal(client.state.status, "refreshing");
  assert.equal(client.state.error, failedRead);

  resolveRecovery(replacement);
  assert.equal(await pendingRecovery, replacement);
  assert.equal(client.state.snapshot, replacement);
  assert.equal(client.state.status, "ready");
  assert.equal(client.state.error, null);
});

test("selector subscriptions are isolated and disposal aborts future use", async () => {
  let revision = 0;
  const applicationClient = {
    async invoke() {
      revision += 1;
      const value = snapshot();
      value.health.revision = revision;
      return value;
    }
  };
  const errors = [];
  const observed = [];
  const scheduler = fakeScheduler();
  const client = new ProductStateClient(applicationClient, {
    preferStream: false,
    visibilitySource: null,
    schedulerFactory: () => scheduler,
    onSubscriberError: (error) => errors.push(error.message)
  });
  client.subscribe(
    (state) => state.snapshot?.health.revision ?? 0,
    (value) => observed.push(value)
  );
  client.subscribe(
    (state) => state.status,
    () => { throw new Error("observer failed"); }
  );
  await client.refresh();
  await client.refresh();
  assert.deepEqual(observed, [0, 1, 2]);
  assert.ok(errors.length >= 1);
  assert.equal(client.dispose(), true);
  assert.equal(scheduler.disposals, 1);
  assert.throws(() => client.refresh(), /disposed/);
});
