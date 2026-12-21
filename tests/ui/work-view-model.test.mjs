import assert from "node:assert/strict";
import test from "node:test";

import {
  WorkViewModelError,
  buildCapsuleHierarchy,
  capsuleDirectorySignature,
  isActiveOperationState,
  operationSectionSignature,
  validateCapsuleSummary,
  validateOperationSection,
  validateOperationSummary
} from "../../src/agent_rocko/ui/work-view-model.js";

function operation(overrides = {}) {
  return {
    schema_version: 1,
    generation: "generation-one",
    operation_id: "operation-one",
    source_authority: "tts-application",
    source_revision: 1,
    mode: "job",
    state: "active",
    phase: "progress",
    job_count: 2,
    failed_job_count: 0,
    output_artifact_count: 1,
    failure_code: null,
    created_at_ns: 1_700_000_000_000_000_000,
    updated_at_ns: 1_700_000_001_000_000_000,
    event_cursor: 4,
    ...overrides
  };
}

function operationSection(row = operation(), overrides = {}) {
  const rows = row === null ? [] : [row];
  const next = rows.at(-1)?.operation_id ?? null;
  return {
    provider_id: "product-operation-directory",
    page: {
      after_operation_id: null,
      next_operation_id: next,
      has_more: false,
      requested_limit: 25
    },
    operations: rows,
    omitted_item_count: 0,
    health: {
      provider_id: "product-operation-directory",
      state: "available",
      freshness: "fresh",
      completeness: "complete",
      observed_at_ns: 1_700_000_002_000_000_000,
      safe_error_code: null
    },
    watermark: {
      provider_id: "product-operation-directory",
      page: { after: null, next, has_more: false },
      generation: "directory-generation",
      revision: row?.source_revision ?? 0,
      sequence: null,
      change_token: null,
      items: rows.map((item) => ({
        item_id: item.operation_id,
        generation: item.generation,
        revision: item.source_revision,
        sequence: item.event_cursor,
        change_token: null
      }))
    },
    ...overrides
  };
}

function capsule(id, overrides = {}) {
  return {
    schema_version: 1,
    item_id: `capsule:${id}`,
    entity_kind: "capsule",
    capsule_id: id,
    capsule_kind: "sub_orchestrator",
    state: "active",
    revision: 1,
    parent_capsule_id: "rocko-master",
    isolation_level: "logical",
    project_count: 1,
    capability_count: 2,
    can_create_children: false,
    updated_at_ns: 1_700_000_003_000_000_000,
    ...overrides
  };
}

test("operation validation preserves bounded page truth and semantic state changes", () => {
  const active = operationSection();
  assert.equal(validateOperationSection(active, 25), active);
  assert.equal(isActiveOperationState("active"), true);
  assert.equal(isActiveOperationState("completed"), false);

  const completed = operationSection(operation({
    source_revision: 2,
    state: "completed",
    phase: "complete",
    event_cursor: 5
  }));
  assert.notEqual(operationSectionSignature(active), operationSectionSignature(completed));
  assert.equal(active.operations.length, completed.operations.length);
});

test("operation validation fails closed on malformed rows and crossed watermarks", () => {
  assert.throws(
    () => validateOperationSummary(operation({ state: "running" })),
    WorkViewModelError
  );
  assert.throws(
    () => validateOperationSummary(operation({ failed_job_count: 3 })),
    /exceeds job_count/
  );
  const crossed = operationSection();
  crossed.watermark.items[0].item_id = "operation-two";
  assert.throws(() => validateOperationSection(crossed, 25), /crossed item identity/);
});

test("operation pages expose continuation and omission bounds without inventing totals", () => {
  const row = operation();
  const partial = operationSection(row);
  partial.page.has_more = true;
  partial.watermark.page.has_more = true;
  partial.health.state = "partial";
  partial.health.safe_error_code = "operations.omitted";
  partial.health.completeness = "partial";
  partial.omitted_item_count = 24;
  assert.equal(validateOperationSection(partial, 25), partial);

  const availableOmitted = structuredClone(partial);
  availableOmitted.health.state = "available";
  availableOmitted.health.safe_error_code = null;
  assert.throws(() => validateOperationSection(availableOmitted, 25), /omissions/);

  const completeMore = structuredClone(partial);
  completeMore.health.completeness = "complete";
  assert.throws(() => validateOperationSection(completeMore, 25), /continuing/);

  const overflow = structuredClone(partial);
  overflow.omitted_item_count = 25;
  assert.throws(() => validateOperationSection(overflow, 25), /page bound/);
});

test("capsule hierarchy is deterministic and reports parents outside the loaded bound", () => {
  const master = capsule("rocko-master", {
    capsule_kind: "master_orchestrator",
    parent_capsule_id: null,
    can_create_children: true
  });
  const child = capsule("writer-one");
  const outside = capsule("detached-one", { parent_capsule_id: "not-loaded" });
  const hierarchy = buildCapsuleHierarchy([outside, child, master]);

  assert.deepEqual(
    hierarchy.map(({ capsule: item, depth, parentLoaded }) => [
      item.capsule_id,
      depth,
      parentLoaded
    ]),
    [
      ["rocko-master", 0, true],
      ["writer-one", 1, true],
      ["detached-one", 0, false]
    ]
  );
});

test("capsule validation and signatures cover displayed lifecycle and ownership fields", () => {
  const original = capsule("rocko-master", {
    capsule_kind: "master_orchestrator",
    parent_capsule_id: null,
    can_create_children: true
  });
  assert.equal(validateCapsuleSummary(original), original);
  const changed = capsule("rocko-master", {
    capsule_kind: "master_orchestrator",
    parent_capsule_id: null,
    can_create_children: true,
    state: "paused",
    revision: 2
  });
  assert.notEqual(capsuleDirectorySignature([original]), capsuleDirectorySignature([changed]));

  assert.throws(
    () => validateCapsuleSummary({ ...original, item_id: "capsule:someone-else" }),
    /differs from capsule_id/
  );
});

test("capsule hierarchy rejects duplicate identities and parent cycles", () => {
  const duplicate = capsule("duplicate");
  assert.throws(() => buildCapsuleHierarchy([duplicate, duplicate]), /not unique/);
  assert.throws(
    () => buildCapsuleHierarchy([
      capsule("cycle-a", { parent_capsule_id: "cycle-b" }),
      capsule("cycle-b", { parent_capsule_id: "cycle-a" })
    ]),
    /parent cycle/
  );
});
