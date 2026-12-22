import assert from "node:assert/strict";
import test from "node:test";

import {
  OperationsViewModelError,
  operationReadSignature,
  projectOperationProgress,
  supplementalSnapshotSignature,
  validateHostResources,
  validateOperationReadResult,
  validateOperationsSupplementalSnapshot,
  validateOrchestratorInboxResponse,
  validateProductOperationSnapshot,
  validateSanitizedLogResponse
} from "../../src/agent_rocko/ui/operations-view-model.js";

const PHASES = [
  "validate", "dry_run", "submit", "admit", "start", "progress",
  "persist", "verify", "review", "complete", "cancel", "fail",
  "recover", "drain", "unload", "cleanup"
];

function job(overrides = {}) {
  return {
    schema_version: 1,
    job_id: "job-one",
    operation_id: "operation-one",
    owner_id: "rocko-master",
    source_authority: "harness",
    source_revision: 2,
    state: "running",
    phase: "progress",
    attempt: 1,
    progress: { truth: "known", fraction: 0.5 },
    timeout_truth: "unknown",
    cancellation_truth: "known",
    cleanup_truth: "not_applicable",
    resource_request: { cpu_millicores: 500 },
    output_artifact_ids: [],
    donor_provenance: { donor: "tq" },
    failure: null,
    updated_at_ns: 1_700_000_002_000_000_000,
    ...overrides
  };
}

test("nested suspended job remains incomplete and has unknown progress", () => {
  const value = operation({ jobs: [job({ state: "waiting_children", phase: "progress",
    progress: { truth: "unknown", fraction: null } })] });
  assert.doesNotThrow(() => validateProductOperationSnapshot(value));
  assert.equal(value.jobs[0].state, "waiting_children");
  assert.equal(value.jobs[0].progress.fraction, null);
});

function operation(overrides = {}) {
  return {
    schema_version: 1,
    generation: "generation-one",
    operation_id: "operation-one",
    owner_id: "rocko-master",
    source_authority: "harness",
    source_revision: 2,
    mode: "job",
    state: "active",
    phase: "progress",
    lifecycle: PHASES.map((phase) => ({
      phase,
      state: phase === "progress" ? "in_progress" : "pending",
      observed_at_ns: phase === "progress" ? 1_700_000_001_000_000_000 : null,
      reason_code: null
    })),
    jobs: [job()],
    idempotency_key: "request-one",
    donor_provenance: { donor: "tq" },
    final_receipt: null,
    failure: null,
    created_at_ns: 1_700_000_000_000_000_000,
    updated_at_ns: 1_700_000_002_000_000_000,
    event_cursor: 1,
    ...overrides
  };
}

function event(overrides = {}) {
  return {
    schema_version: 1,
    generation: "generation-one",
    event_id: "event-one",
    operation_id: "operation-one",
    job_id: "job-one",
    cursor: 1,
    event_type: "operation.progress",
    phase: "progress",
    occurred_at_ns: 1_700_000_001_000_000_000,
    causation_id: null,
    correlation_id: "correlation-one",
    payload: { progress: 0.5 },
    source_authority: "harness_event_store",
    source_event_hash: "a".repeat(64),
    ...overrides
  };
}

function operationRead(overrides = {}) {
  return {
    snapshot: operation(),
    event_page: {
      generation: "generation-one",
      operation_id: "operation-one",
      after_cursor: 0,
      next_cursor: 1,
      has_more: false,
      events: [event()],
      replacement_snapshot: null
    },
    ...overrides
  };
}

function supplemental(providerId, item, itemWatermark, watermarkOverrides = {}) {
  return {
    schema_version: 1,
    collection_started_at_ns: 10,
    collection_completed_at_ns: 11,
    section: {
      provider_id: providerId,
      page: {
        after_item_id: null,
        next_item_id: item.item_id,
        requested_limit: 25,
        has_more: false
      },
      items: [item],
      omitted_item_count: 0,
      health: {
        provider_id: providerId,
        state: "available",
        freshness: "fresh",
        completeness: "complete",
        observed_at_ns: 10,
        safe_error_code: null
      },
      watermark: {
        provider_id: providerId,
        page: { after: null, next: item.item_id, has_more: false },
        generation: null,
        revision: null,
        sequence: null,
        change_token: null,
        items: [{ item_id: item.item_id, ...itemWatermark }],
        ...watermarkOverrides
      }
    }
  };
}

test("full operation, lifecycle, jobs, and continuous event pages validate exactly", () => {
  const value = operationRead();
  assert.equal(validateOperationReadResult(value, {
    operationId: "operation-one",
    afterCursor: 0,
    limit: 100
  }), value);
  assert.deepEqual(projectOperationProgress(value.snapshot.jobs[0]), {
    kind: "determinate",
    fraction: 0.5,
    percent: 50
  });
  assert.equal(typeof operationReadSignature(value, {
    operationId: "operation-one",
    afterCursor: 0,
    limit: 100
  }), "string");
});

test("operation validation rejects noncanonical lifecycle, crossed jobs, and unsafe progress truth", () => {
  const wrongOrder = operation();
  [wrongOrder.lifecycle[0], wrongOrder.lifecycle[1]] = [wrongOrder.lifecycle[1], wrongOrder.lifecycle[0]];
  assert.throws(() => validateProductOperationSnapshot(wrongOrder), /phase order/);

  const crossed = operation({ jobs: [job({ operation_id: "operation-two" })] });
  assert.throws(() => validateProductOperationSnapshot(crossed), /crossed operation identity/);

  const unknownWithFraction = operation({
    jobs: [job({ progress: { truth: "unknown", fraction: 0.5 } })]
  });
  assert.throws(() => validateProductOperationSnapshot(unknownWithFraction), /inconsistent/);
});

test("generation replacement is explicit and cannot masquerade as an ordinary page", () => {
  const replacement = operationRead();
  replacement.event_page = {
    generation: "generation-one",
    operation_id: "operation-one",
    after_cursor: 0,
    next_cursor: 0,
    has_more: true,
    events: [],
    replacement_snapshot: operation()
  };
  assert.equal(validateOperationReadResult(replacement, {
    operationId: "operation-one",
    afterCursor: 20,
    limit: 50,
    generation: "generation-old"
  }), replacement);
  replacement.event_page.events = [event()];
  replacement.event_page.next_cursor = 1;
  assert.throws(
    () => validateOperationReadResult(replacement, {
      operationId: "operation-one",
      afterCursor: 20,
      limit: 50,
      generation: "generation-old"
    }),
    /reset semantics/
  );
});

test("all Operations supplemental item types retain source-specific watermark truth", () => {
  const token = `private-worker:sha256:${"a".repeat(64)}`;
  const worker = supplemental("private-workers", {
    schema_version: 1,
    item_id: "worker-one",
    entity_kind: "private_worker",
    worker_id: "worker-one",
    component_id: "tts-engine",
    capability_id: "tts.synthesize",
    operation_id: "operation-one",
    state: "ready",
    generation: 2,
    updated_at_ns: 12,
    warm_policy: "on_demand",
    supports_load: true,
    supports_unload: true,
    supports_cancel: true,
    cleanup_verified: false,
    has_failure: false
  }, { generation: null, revision: 2, sequence: null, change_token: token }, {
    revision: 8
  });
  assert.equal(validateOperationsSupplementalSnapshot(worker, {
    providerId: "private-workers", limit: 25
  }), worker);

  const componentToken = `optional-component:sha256:${"b".repeat(64)}`;
  const components = supplemental("optional-components", {
    schema_version: 1,
    item_id: "component:codex-cli",
    entity_kind: "optional_component",
    component_id: "codex-cli",
    component_kind: "component",
    state: "installed",
    installed: true,
    update_available: false,
    has_failure: false,
    shared_dependency_group_count: 1
  }, { generation: null, revision: 3, sequence: null, change_token: componentToken }, {
    revision: 3,
    change_token: `optional-components:sha256:${"c".repeat(64)}`
  });
  assert.equal(validateOperationsSupplementalSnapshot(components, {
    providerId: "optional-components", limit: 25
  }), components);

  const routeToken = `model-routes:sha256:${"d".repeat(64)}`;
  const routes = supplemental("model-routes", {
    schema_version: 1,
    item_id: "model-route:worker",
    entity_kind: "model_route",
    role: "worker",
    provider_id: "local.vllm",
    model: "rocko-model",
    privacy: "local_only",
    remote_endpoint: false
  }, { generation: null, revision: null, sequence: null, change_token: routeToken }, {
    change_token: routeToken
  });
  assert.equal(validateOperationsSupplementalSnapshot(routes, {
    providerId: "model-routes", limit: 25
  }), routes);

  const resources = supplemental("global-resources", {
    schema_version: 1,
    item_id: "resource-broker",
    entity_kind: "resource_broker",
    broker_id: "global-broker",
    revision: 4,
    active_count: 1,
    cleanup_required_count: 0,
    active_process_count: 1,
    active_activity_count: 0,
    provider_quota_count: 2,
    provider_quota_reservation_count: 1
  }, { generation: null, revision: 4, sequence: null, change_token: null }, {
    generation: "global-resource-provider:one",
    revision: 4
  });
  assert.equal(validateOperationsSupplementalSnapshot(resources, {
    providerId: "global-resources", limit: 25
  }), resources);
  assert.equal(typeof supplementalSnapshotSignature(resources), "string");
});

test("supplemental validation fails closed on crossed provider, cursor, and item watermarks", () => {
  const token = `model-routes:sha256:${"e".repeat(64)}`;
  const value = supplemental("model-routes", {
    schema_version: 1,
    item_id: "model-route:reviewer",
    entity_kind: "model_route",
    role: "reviewer",
    provider_id: "reviewer.local",
    model: "reviewer",
    privacy: "local_only",
    remote_endpoint: false
  }, { generation: null, revision: null, sequence: null, change_token: token }, {
    change_token: token
  });
  value.section.watermark.provider_id = "private-workers";
  assert.throws(() => validateOperationsSupplementalSnapshot(value, {
    providerId: "model-routes", limit: 25
  }), /crossed provider/);

  const cursor = structuredClone(value);
  cursor.section.watermark.provider_id = "model-routes";
  cursor.section.watermark.page.next = "model-route:worker";
  assert.throws(() => validateOperationsSupplementalSnapshot(cursor, {
    providerId: "model-routes", limit: 25
  }), /crossed page cursor/);

  const watermark = structuredClone(value);
  watermark.section.watermark.provider_id = "model-routes";
  watermark.section.watermark.items[0].item_id = "model-route:worker";
  assert.throws(() => validateOperationsSupplementalSnapshot(watermark, {
    providerId: "model-routes", limit: 25
  }), /crossed item identity/);
});

test("host resources preserve available and explicitly unavailable shapes", () => {
  const available = {
    state: "available",
    freshness: "fresh",
    observed_at_ns: 1_700_000_000_000_000_000,
    logical_cpu_count: 16,
    ram_total_bytes: 64_000,
    ram_available_bytes: 32_000,
    process_count: 100,
    disk_read_bytes_cumulative: 10,
    disk_write_bytes_cumulative: 20,
    network_receive_bytes_cumulative: 30,
    network_send_bytes_cumulative: 40,
    vram_used_bytes_by_device: { "gpu-0000:01:00.0": 1024 }
  };
  assert.equal(validateHostResources(available), available);
  assert.deepEqual(validateHostResources({ state: "unavailable", freshness: "unknown" }), {
    state: "unavailable", freshness: "unknown"
  });
  const liveAvailable = { ...available, linux_distro: "linbox-Agent_Rocko", state_filesystem_free_bytes: 500_000_000 };
  assert.equal(validateHostResources(liveAvailable), liveAvailable);
  const liveUnavailable = { state: "unavailable", freshness: "unknown", linux_distro: null, state_filesystem_free_bytes: null };
  assert.equal(validateHostResources(liveUnavailable), liveUnavailable);
  assert.throws(
    () => validateHostResources({ ...available, unexpected_key: 1 }),
    /fields are invalid/
  );
  assert.throws(
    () => validateHostResources({ ...available, ram_available_bytes: 65_000 }),
    /exceeds total RAM/
  );
});

test("sanitized logs require exact content-free records and honor requested filters", () => {
  const response = {
    state: "available",
    content_included: false,
    records: [{
      event_id: `log-${"a".repeat(32)}`,
      occurred_at: "2026-08-30T12:00:00Z",
      occurred_at_ns: 1_700_000_000_000_000_000,
      level: "INFO",
      event_type: "operation.completed",
      component: "agent_rocko",
      correlation: { operation_id: "operation-one" },
      outcome: "success",
      duration_ms: 12.5,
      redactions: ["/details/token"],
      truncated: false,
      content_included: false
    }]
  };
  assert.equal(validateSanitizedLogResponse(response, {
    limit: 10, eventType: "operation.completed"
  }), response);
  response.records[0].content_included = true;
  assert.throws(() => validateSanitizedLogResponse(response, {
    limit: 10, eventType: "operation.completed"
  }), /content-free/);
  assert.throws(
    () => validateSanitizedLogResponse({
      state: "unavailable", records: [{}], content_included: false
    }, { limit: 10 }),
    /unavailable logs/
  );
});

test("Inbox validation enforces recipient, chronology, byte bounds, and exclusive continuation", () => {
  const message = (sequence, id) => ({
    schema_version: 1,
    message_id: id,
    sender_agent_id: "rocko-master",
    recipient_agent_id: "writer-one",
    message_type: "status",
    visibility: "private",
    state: "delivered",
    sequence,
    created_at_ms: 1_700_000_000_000 + sequence,
    deadline_at_ms: null,
    payload: { status: "ready" },
    artifact_refs: []
  });
  const inbox = {
    schema_version: 1,
    capsule_id: "writer-one",
    mailbox_revision: 9,
    next_sequence: 12,
    page: {
      before_sequence: 10,
      next_before_sequence: 7,
      has_older: true,
      requested_limit: 2
    },
    messages: [message(7, "message-seven"), message(8, "message-eight")]
  };
  assert.equal(validateOrchestratorInboxResponse(inbox, {
    capsuleId: "writer-one", beforeSequence: 10, limit: 2
  }), inbox);

  const crossed = structuredClone(inbox);
  crossed.messages[0].recipient_agent_id = "someone-else";
  assert.throws(() => validateOrchestratorInboxResponse(crossed, {
    capsuleId: "writer-one", beforeSequence: 10, limit: 2
  }), /crossed recipient/);

  const reversed = structuredClone(inbox);
  reversed.messages.reverse();
  reversed.page.next_before_sequence = 8;
  assert.throws(() => validateOrchestratorInboxResponse(reversed, {
    capsuleId: "writer-one", beforeSequence: 10, limit: 2
  }), /strictly chronological/);
});

test("exact response fields reject accidental content or control-plane expansion", () => {
  assert.throws(
    () => validateProductOperationSnapshot({ ...operation(), pause: true }),
    OperationsViewModelError
  );
  assert.throws(
    () => validateSanitizedLogResponse({
      state: "unavailable", records: [], content_included: false, raw_log_path: "secret"
    }),
    /fields are invalid/
  );
});
