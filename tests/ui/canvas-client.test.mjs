import assert from "node:assert/strict";
import test from "node:test";

import {
  CanvasClient,
  CanvasClientError
} from "../../src/agent_rocko/ui/canvas-client.js";

const GENERATION_A = "a".repeat(43);
const GENERATION_B = "b".repeat(43);

function changeToken(revision) {
  return String.fromCharCode(99 + revision).repeat(43);
}

function canvasSnapshot({
  revision = 1,
  generation = GENERATION_A,
  lifecycle = "active",
  nodes = [],
  edges = [],
  groups = []
} = {}) {
  return {
    schema_version: 1,
    generation,
    canvas_id: "canvas-1",
    owner_capsule_id: "rocko",
    session_id: "session-1",
    operation_id: null,
    project_id: null,
    name: "Primary workspace",
    lifecycle,
    revision,
    change_token: changeToken(revision),
    created_at_ns: 1,
    updated_at_ns: revision + 1,
    viewport: { x: 0, y: 0, zoom: 1 },
    nodes,
    edges,
    groups
  };
}

function summary(overrides = {}) {
  return {
    canvas_id: "canvas-1",
    owner_capsule_id: "rocko",
    session_id: "session-1",
    operation_id: null,
    project_id: null,
    name: "Primary workspace",
    lifecycle: "active",
    revision: 1,
    change_token: changeToken(1),
    updated_at_ns: 2,
    ...overrides
  };
}

function receipt(revision, commandId, overrides = {}) {
  return {
    canvas_id: "canvas-1",
    revision,
    change_token: changeToken(revision),
    lifecycle: "active",
    command_id: commandId,
    replayed: false,
    ...overrides
  };
}

function canvasEvent(revision = 2) {
  return {
    event_id: `canvas-1:${revision}`,
    canvas_id: "canvas-1",
    revision,
    command_id: `command-${revision}`,
    event_type: "canvas.changed",
    lifecycle: "active",
    changed_node_ids: [],
    changed_edge_ids: [],
    changed_group_ids: [],
    changes_truncated: false,
    created_at_ns: revision + 2
  };
}

function eventPage({
  generation = GENERATION_A,
  currentRevision = 2,
  afterRevision = 1,
  events = [canvasEvent(2)],
  hasMore = false,
  resyncRequired = false
} = {}) {
  return {
    generation,
    canvas_id: "canvas-1",
    current_revision: currentRevision,
    after_revision: afterRevision,
    oldest_available_revision: 1,
    events,
    next_after_revision: resyncRequired
      ? currentRevision
      : (events.length ? events[events.length - 1].revision : afterRevision),
    has_more: hasMore,
    resync_required: resyncRequired
  };
}

function noteNode(nodeId = "node-1") {
  return {
    schema_version: 1,
    node_id: nodeId,
    node_kind: "note",
    reference_id: null,
    reference_revision: null,
    label: "Note",
    annotation: "Bounded text",
    x: 0,
    y: 0,
    width: 320,
    height: 180,
    z_index: 0,
    provenance_labels: [],
    permission_labels: []
  };
}

test("directory responses stay inside owner/session scope and ordered cursors", async () => {
  const calls = [];
  const client = new CanvasClient({
    async invoke(path) {
      calls.push(path);
      return {
        generation: GENERATION_A,
        owner_capsule_id: "rocko",
        summaries: [summary()],
        next_after_canvas_id: null
      };
    }
  });
  const result = await client.directory({
    ownerCapsuleId: "rocko",
    sessionId: "session-1"
  });
  assert.equal(result.summaries.length, 1);
  const query = new URL(`http://local${calls[0]}`).searchParams;
  assert.equal(query.get("owner_capsule_id"), "rocko");
  assert.equal(query.get("session_id"), "session-1");

  const crossed = new CanvasClient({
    async invoke() {
      return {
        generation: GENERATION_A,
        owner_capsule_id: "rocko",
        summaries: [summary({ session_id: "session-other" })],
        next_after_canvas_id: null
      };
    }
  });
  await assert.rejects(
    crossed.directoryPage({ ownerCapsuleId: "rocko", sessionId: "session-1" }),
    (error) => error instanceof CanvasClientError &&
      error.code === "canvases.client_invalid_directory"
  );
});

test("snapshot validation rejects dangling graph references", async () => {
  const invalidEdge = {
    schema_version: 1,
    edge_id: "edge-1",
    source_node_id: "node-1",
    target_node_id: "node-missing",
    label: "",
    directed: true
  };
  const client = new CanvasClient({
    invoke: async () => canvasSnapshot({ nodes: [noteNode()], edges: [invalidEdge] })
  });
  await assert.rejects(
    client.snapshot("canvas-1"),
    (error) => error instanceof CanvasClientError &&
      error.code === "canvases.client_invalid_snapshot"
  );
});

test("apply validates and canonicalizes bounded presentation changes", async () => {
  let body;
  const client = new CanvasClient({
    async invoke(_path, options) {
      body = options.body;
      return receipt(2, "command-apply");
    }
  });
  await client.apply("canvas-1", {
    expectedRevision: 1,
    expectedChangeToken: changeToken(1),
    commandId: "command-apply",
    changes: {
      upsertNodes: [{
        ...noteNode(),
        provenance_labels: ["source:b", "source:a"]
      }],
      viewport: { x: 10, y: -5, zoom: 1.5 }
    }
  });
  assert.deepEqual(body.upsert_nodes[0].provenance_labels, ["source:a", "source:b"]);
  assert.deepEqual(body.viewport, { x: 10, y: -5, zoom: 1.5 });
  assert.throws(
    () => client.apply("canvas-1", {
      expectedRevision: 1,
      expectedChangeToken: changeToken(1),
      commandId: "command-invalid",
      changes: { viewport: { x: Infinity, y: 0, zoom: 1 } }
    }),
    /finite bound/
  );
  assert.throws(
    () => client.transition("canvas-1", {
      lifecycle: "deleted",
      expectedRevision: 1,
      expectedChangeToken: changeToken(1),
      commandId: "command-delete"
    }),
    /confirmation/
  );
});

test("event pages require contiguous revisions or an explicit resync", async () => {
  let response = eventPage();
  const client = new CanvasClient({ invoke: async () => response });
  const page = await client.events("canvas-1", {
    afterRevision: 1,
    expectedGeneration: GENERATION_A
  });
  assert.equal(page.events[0].revision, 2);

  response = eventPage({ events: [canvasEvent(3)], currentRevision: 3 });
  await assert.rejects(
    client.events("canvas-1", {
      afterRevision: 1,
      expectedGeneration: GENERATION_A
    }),
    (error) => error instanceof CanvasClientError &&
      error.code === "canvases.client_invalid_events"
  );

  response = eventPage({
    generation: GENERATION_B,
    currentRevision: 3,
    events: [],
    resyncRequired: true
  });
  const resync = await client.events("canvas-1", {
    afterRevision: 1,
    expectedGeneration: GENERATION_A
  });
  assert.equal(resync.resync_required, true);
});

test("document mutations are serialized and each write uses refreshed CAS state", async () => {
  let revision = 1;
  let releaseFirst;
  let activeWrites = 0;
  let maximumWrites = 0;
  const expectedRevisions = [];
  const firstGate = new Promise((resolve) => { releaseFirst = resolve; });
  const applicationClient = {
    async invoke(path, options = {}) {
      if (path.startsWith("/canvases?action=snapshot")) {
        return canvasSnapshot({ revision });
      }
      if (path === "/canvases/actions") {
        activeWrites += 1;
        maximumWrites = Math.max(maximumWrites, activeWrites);
        expectedRevisions.push(options.body.expected_revision);
        if (expectedRevisions.length === 1) await firstGate;
        revision += 1;
        activeWrites -= 1;
        return receipt(revision, options.body.command_id);
      }
      throw new Error(`unexpected path ${path}`);
    }
  };
  const canvas = new CanvasClient(applicationClient);
  const document = canvas.openDocument("canvas-1");
  await document.refresh();
  const first = document.apply({
    commandId: "command-first",
    changes: { viewport: { x: 1, y: 0, zoom: 1 } }
  });
  const second = document.apply({
    commandId: "command-second",
    changes: { viewport: { x: 2, y: 0, zoom: 1 } }
  });
  await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(expectedRevisions, [1]);
  releaseFirst();
  await Promise.all([first, second]);
  assert.deepEqual(expectedRevisions, [1, 2]);
  assert.equal(maximumWrites, 1);
  assert.equal(document.snapshotState.revision, 3);
});

test("the Canvas document mutation queue fails closed at its configured bound", async () => {
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  let revision = 1;
  const canvas = new CanvasClient({
    async invoke(path, options = {}) {
      if (path.startsWith("/canvases?action=snapshot")) {
        return canvasSnapshot({ revision });
      }
      await gate;
      revision += 1;
      return receipt(revision, options.body.command_id);
    }
  });
  const document = canvas.openDocument("canvas-1", { maxMutationQueue: 1 });
  await document.refresh();
  const first = document.apply({
    commandId: "command-held",
    changes: { viewport: { x: 1, y: 1, zoom: 1 } }
  });
  assert.throws(
    () => document.apply({
      commandId: "command-overflow",
      changes: { viewport: { x: 2, y: 2, zoom: 1 } }
    }),
    (error) => error instanceof CanvasClientError &&
      error.code === "canvases.client_mutation_queue_full"
  );
  release();
  await first;
});

test("document change checks replace state on a generation resync", async () => {
  let generation = GENERATION_A;
  let revision = 1;
  const applicationClient = {
    async invoke(path) {
      if (path.startsWith("/canvases?action=snapshot")) {
        return canvasSnapshot({ generation, revision });
      }
      if (path.startsWith("/canvases?action=events")) {
        generation = GENERATION_B;
        revision = 2;
        return eventPage({
          generation,
          currentRevision: revision,
          events: [],
          resyncRequired: true
        });
      }
      throw new Error(`unexpected path ${path}`);
    }
  };
  const canvas = new CanvasClient(applicationClient);
  const document = canvas.openDocument("canvas-1");
  await document.refresh();
  const updated = await document.checkForChanges();
  assert.equal(updated.generation, GENERATION_B);
  assert.equal(updated.revision, 2);
});

test("refresh cleans up owned controller on concurrency limit and sequential apply works with maxMutationQueue=1", async () => {
  let releaseBlocker;
  const blockerGate = new Promise((resolve) => { releaseBlocker = resolve; });
  let revision = 1;
  let firstCall = true;
  const applicationClient = {
    async invoke(path, options) {
      if (path.startsWith("/canvases?action=snapshot")) {
        if (firstCall) {
          firstCall = false;
          await blockerGate;
        }
        return canvasSnapshot({ revision });
      }
      if (path.startsWith("/canvases/actions")) {
        revision += 1;
        return receipt(revision, options.body.command_id);
      }
      throw new Error(`unexpected path ${path}`);
    }
  };
  const canvas = new CanvasClient(applicationClient, { maxActiveRequests: 1 });
  const blocker = canvas.snapshot("canvas-1");
  const document = canvas.openDocument("canvas-1", { maxMutationQueue: 1 });
  const ac = new AbortController();
  await assert.rejects(
    () => document.refresh({ signal: ac.signal }),
    (error) => error instanceof CanvasClientError && error.code === "canvases.client_concurrency_limit"
  );
  assert.equal(document._activeControllers.size, 0);
  releaseBlocker();
  await blocker;
  await document.refresh();
  await document.apply({ commandId: "seq-1", changes: { viewport: { x: 1, y: 1, zoom: 1 } } });
  await document.apply({ commandId: "seq-2", changes: { viewport: { x: 2, y: 2, zoom: 1 } } });
  assert.equal(document._queuedMutations, 0);
  assert.equal(document._activeControllers.size, 0);
});
