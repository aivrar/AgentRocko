import assert from "node:assert/strict";
import test from "node:test";

import {
  MAX_HOT_WORKSPACES,
  MAX_WORKSPACE_HANDLES,
  WorkspaceCapacityError,
  WorkspaceRegistry,
  WorkspaceStaleResultError,
  canonicalWorkspaceKey
} from "../../src/agent_rocko/ui/workspace-registry.js";


const TOKEN = "A".repeat(43);

function capsule(capsuleId) {
  return Object.freeze({
    capsuleId,
    sessionId: `session-${capsuleId}`,
    capsuleKind: "sub_orchestrator",
    status: "active",
    revision: 1,
    name: capsuleId,
    projectIds: Object.freeze([])
  });
}

class FakeOrchestratorClient {
  async resolveCapsule(capsuleId) {
    return capsule(capsuleId);
  }
}

function summary({
  canvasId,
  capsuleId = "rocko",
  sessionId = "session-rocko",
  operationId = null,
  projectId = null,
  lifecycle = "active",
  revision = 1,
  updatedAt = revision
}) {
  return {
    canvas_id: canvasId,
    owner_capsule_id: capsuleId,
    session_id: sessionId,
    operation_id: operationId,
    project_id: projectId,
    name: canvasId,
    lifecycle,
    revision,
    change_token: TOKEN,
    updated_at_ns: updatedAt
  };
}

function snapshot(row, revision = row.revision) {
  return {
    schema_version: 1,
    generation: TOKEN,
    canvas_id: row.canvas_id,
    owner_capsule_id: row.owner_capsule_id,
    session_id: row.session_id,
    operation_id: row.operation_id,
    project_id: row.project_id,
    name: row.name,
    lifecycle: row.lifecycle,
    revision,
    change_token: TOKEN,
    created_at_ns: 1,
    updated_at_ns: revision,
    viewport: { x: 0, y: 0, zoom: 1 },
    nodes: [],
    edges: [],
    groups: []
  };
}

class FakeCanvasApplicationClient {
  constructor(rows = [], orchestratorSessions = {}) {
    this.rows = rows;
    this.orchestratorSessions = orchestratorSessions;
    this.calls = [];
    this.createBodies = [];
    this.eventPage = null;
    this.pendingDirectory = null;
  }

  async invoke(path, options) {
    this.calls.push({ path, options });
    const url = new URL(path, "http://agent-rocko.local");
    if (url.pathname === "/orchestrators") {
      const capsuleId = url.searchParams.get("capsule_id");
      return {
        capsule: {
          capsule_id: capsuleId,
          session: {
            schema_version: 1,
            service_id: "agent_rocko",
            build_id: "durable-v1",
            instance_id: "orchestrator-fabric",
            session_id: this.orchestratorSessions[capsuleId]
          },
          capsule_kind: "sub_orchestrator",
          status: "active",
          revision: 1,
          name: capsuleId,
          project_ids: []
        },
        mailbox: {}
      };
    }
    if (path === "/canvases/actions") {
      this.createBodies.push(structuredClone(options.body));
      const canvasId = `canvas-${options.body.command_id.slice(-32)}`;
      let row = this.rows.find((item) => item.canvas_id === canvasId);
      if (!row) {
        row = summary({
          canvasId,
          capsuleId: options.body.owner_capsule_id,
          sessionId: options.body.session_id,
          operationId: options.body.operation_id,
          projectId: options.body.project_id
        });
        this.rows.push(row);
      }
      return {
        canvas_id: canvasId,
        revision: row.revision,
        change_token: TOKEN,
        lifecycle: "active",
        command_id: options.body.command_id,
        replayed: this.createBodies.length > 1
      };
    }
    const action = url.searchParams.get("action");
    if (action === "directory") {
      if (this.pendingDirectory) return this.pendingDirectory.promise;
      const owner = url.searchParams.get("owner_capsule_id");
      const sessionId = url.searchParams.get("session_id");
      const after = url.searchParams.get("after_canvas_id") || "";
      const limit = Number(url.searchParams.get("limit"));
      const eligible = this.rows
        .filter(
          (item) =>
            item.owner_capsule_id === owner &&
            item.session_id === sessionId &&
            item.canvas_id > after
        )
        .sort((left, right) => left.canvas_id.localeCompare(right.canvas_id));
      const selected = eligible.slice(0, limit);
      return {
        generation: TOKEN,
        owner_capsule_id: owner,
        summaries: structuredClone(selected),
        next_after_canvas_id:
          eligible.length > limit ? selected[selected.length - 1].canvas_id : null
      };
    }
    if (action === "snapshot") {
      const canvasId = url.searchParams.get("canvas_id");
      const row = this.rows.find((item) => item.canvas_id === canvasId);
      if (!row) throw new Error("missing Canvas");
      return structuredClone(snapshot(row));
    }
    if (action === "events") {
      if (this.eventPage) return structuredClone(this.eventPage);
      const canvasId = url.searchParams.get("canvas_id");
      const afterRevision = Number(url.searchParams.get("after_revision"));
      return {
        generation: TOKEN,
        canvas_id: canvasId,
        current_revision: afterRevision,
        after_revision: afterRevision,
        oldest_available_revision: afterRevision,
        events: [],
        next_after_revision: afterRevision,
        has_more: false,
        resync_required: false
      };
    }
    throw new Error(`unexpected path ${path}`);
  }
}

function deferred() {
  let resolve;
  const promise = new Promise((complete) => {
    resolve = complete;
  });
  return { promise, resolve };
}

function registry(applicationClient, options = {}) {
  return new WorkspaceRegistry({
    applicationClient,
    orchestratorClient: new FakeOrchestratorClient(),
    ...options
  });
}


test("canonical key is collision-safe and distinguishes every nullable scope", () => {
  const base = {
    capsuleId: "rocko",
    sessionId: "session-rocko",
    operationId: null,
    projectId: null
  };
  assert.notEqual(
    canonicalWorkspaceKey(base),
    canonicalWorkspaceKey({ ...base, operationId: "operation-1" })
  );
  assert.notEqual(
    canonicalWorkspaceKey({ ...base, capsuleId: "a/b", sessionId: "c" }),
    canonicalWorkspaceKey({ ...base, capsuleId: "a", sessionId: "b/c" })
  );
});


test("workspace selection rejects unknown fields and over-bound scope before I/O", async () => {
  const applicationClient = new FakeCanvasApplicationClient();
  const workspaces = registry(applicationClient);
  await assert.rejects(
    workspaces.open({ capsuleId: "rocko", typoProject: "project-1" }),
    /workspace selection fields are invalid/
  );
  await assert.rejects(
    workspaces.open({ capsuleId: "rocko", projectId: "p".repeat(257) }),
    /project_id must be a bounded opaque identifier/
  );
  assert.equal(applicationClient.calls.length, 0);
});


test("registry limits are exactly 256 lightweight handles and four hot workspaces", () => {
  assert.equal(MAX_WORKSPACE_HANDLES, 256);
  assert.equal(MAX_HOT_WORKSPACES, 4);
  const applicationClient = new FakeCanvasApplicationClient();
  assert.throws(
    () => registry(applicationClient, { maxHandles: 257 }),
    /maxHandles must be within \[1, 256\]/
  );
  assert.throws(
    () => registry(applicationClient, { maxHot: 5 }),
    /maxHot must be within \[1, 4\]/
  );
});


test("registry resolves the authoritative orchestrator session through the real clients", async () => {
  const row = summary({
    canvasId: "canvas-authority-session",
    sessionId: "session-from-orchestrator-authority"
  });
  const applicationClient = new FakeCanvasApplicationClient(
    [row],
    { rocko: "session-from-orchestrator-authority" }
  );
  const workspaces = new WorkspaceRegistry({ applicationClient });

  const handle = await workspaces.activate({ capsuleId: "rocko" });

  assert.equal(handle.identity.sessionId, "session-from-orchestrator-authority");
  assert.equal(handle.canvasId, "canvas-authority-session");
  assert.match(applicationClient.calls[0].path, /^\/orchestrators\?/);
  assert.doesNotMatch(applicationClient.calls[0].path, /ui-/);
});


test("selects only the exact scope and deterministically prefers newest active state", async () => {
  const applicationClient = new FakeCanvasApplicationClient([
    summary({ canvasId: "canvas-old", updatedAt: 10 }),
    summary({ canvasId: "canvas-new", updatedAt: 20 }),
    summary({ canvasId: "canvas-project", projectId: "project-1", updatedAt: 30 }),
    summary({ canvasId: "canvas-archived", lifecycle: "archived", updatedAt: 40 })
  ]);
  const workspaces = registry(applicationClient);
  const handle = await workspaces.activate({ capsuleId: "rocko" });

  assert.equal(handle.identity.sessionId, "session-rocko");
  assert.equal(handle.canvasId, "canvas-new");
  assert.equal(handle.snapshot.canvas_id, "canvas-new");
  assert.equal(handle.state, "ready");
  assert.equal(applicationClient.createBodies.length, 0);
});


test("an explicitly requested Canvas must match every nullable workspace scope", async () => {
  const applicationClient = new FakeCanvasApplicationClient([
    summary({ canvasId: "canvas-operation", operationId: "operation-1" }),
    summary({ canvasId: "canvas-project", projectId: "project-1" })
  ]);
  const workspaces = registry(applicationClient);

  await assert.rejects(
    workspaces.activate(
      { capsuleId: "rocko", operationId: "operation-2" },
      { canvasId: "canvas-operation", createDefault: false }
    ),
    (error) => error?.code === "workspace.canvas_not_found"
  );
  await assert.rejects(
    workspaces.activate(
      { capsuleId: "rocko", projectId: "project-2" },
      { canvasId: "canvas-project", createDefault: false }
    ),
    (error) => error?.code === "workspace.canvas_not_found"
  );
});


test("a malformed directory summary fails closed before default creation", async () => {
  const malformed = summary({ canvasId: "canvas-malformed" });
  delete malformed.project_id;
  const applicationClient = new FakeCanvasApplicationClient([malformed]);
  const workspaces = registry(applicationClient);

  await assert.rejects(
    workspaces.activate({ capsuleId: "rocko" }),
    (error) =>
      error?.code === "workspace.invalid_response" ||
      error?.code === "canvases.client_invalid_directory"
  );
  assert.equal(applicationClient.createBodies.length, 0);
  assert.equal(workspaces.activeHandle, null);
});


test("lazy default creation is deterministic across registries and includes tombstone epoch", async () => {
  const deleted = summary({
    canvasId: "canvas-deleted",
    lifecycle: "deleted",
    revision: 8,
    updatedAt: 8
  });
  const applicationClient = new FakeCanvasApplicationClient([deleted]);
  const first = registry(applicationClient);
  const second = registry(applicationClient);

  const [left, right] = await Promise.all([
    first.activate({ capsuleId: "rocko" }),
    second.activate({ capsuleId: "rocko" })
  ]);

  assert.equal(applicationClient.createBodies.length, 2);
  assert.equal(
    applicationClient.createBodies[0].command_id,
    applicationClient.createBodies[1].command_id
  );
  assert.match(applicationClient.createBodies[0].command_id, /^ws-default-v1-[0-9a-f]{64}$/);
  assert.equal(left.canvasId, right.canvasId);
  assert.equal(applicationClient.createBodies[0].session_id, "session-rocko");
  assert.notEqual(applicationClient.createBodies[0].session_id.slice(0, 3), "ui-");
});


test("event invalidation replaces the snapshot while a no-change page does not", async () => {
  const row = summary({ canvasId: "canvas-one", revision: 1 });
  const applicationClient = new FakeCanvasApplicationClient([row]);
  const workspaces = registry(applicationClient);
  const handle = await workspaces.activate({ capsuleId: "rocko" });
  const initialSnapshot = handle.snapshot;

  await workspaces.sync(handle);
  assert.equal(handle.snapshot, initialSnapshot);

  row.revision = 2;
  applicationClient.eventPage = {
    generation: TOKEN,
    canvas_id: "canvas-one",
    current_revision: 2,
    after_revision: 1,
    oldest_available_revision: 1,
    events: [{
      event_id: "event-2",
      canvas_id: "canvas-one",
      revision: 2,
      command_id: "command-2",
      event_type: "canvas.changed",
      lifecycle: "active",
      changed_node_ids: [],
      changed_edge_ids: [],
      changed_group_ids: [],
      changes_truncated: false,
      created_at_ns: 2
    }],
    next_after_revision: 2,
    has_more: false,
    resync_required: false
  };
  await workspaces.sync(handle);
  assert.equal(handle.snapshot.revision, 2);
  assert.notEqual(handle.snapshot, initialSnapshot);
});


test("hot LRU evicts only clean state and fails honestly when every candidate is pinned", async () => {
  const rows = ["a", "b", "c"].map((id) =>
    summary({ canvasId: `canvas-${id}`, capsuleId: id, sessionId: `session-${id}` })
  );
  const applicationClient = new FakeCanvasApplicationClient(rows);
  const workspaces = registry(applicationClient, { maxHot: 2 });
  const a = await workspaces.activate({ capsuleId: "a" });
  const releaseA = workspaces.pin(a);
  const b = await workspaces.activate({ capsuleId: "b" });
  workspaces.setDirty(b, true);

  await assert.rejects(
    workspaces.activate({ capsuleId: "c" }),
    (error) => error instanceof WorkspaceCapacityError && /all hot/.test(error.message)
  );
  releaseA();
  const c = await workspaces.activate({ capsuleId: "c" });
  assert.equal(c.hot, true);
  assert.equal(a.hot, false);
  assert.equal(a.snapshot, null);
  assert.equal(b.hot, true);
  assert.equal(workspaces.hotSize, 2);
  assert.ok(
    applicationClient.createBodies.every((body) => body.action === "create"),
    "browser eviction must never archive or delete durable Canvas state"
  );
});


test("a failed switch leaves the prior workspace active and does not leak a hot handle", async () => {
  const applicationClient = new FakeCanvasApplicationClient([
    summary({ canvasId: "canvas-a", capsuleId: "a", sessionId: "session-a" })
  ]);
  const workspaces = registry(applicationClient);
  const a = await workspaces.activate({ capsuleId: "a" });
  const originalInvoke = applicationClient.invoke.bind(applicationClient);
  applicationClient.invoke = async (path, options) => {
    const url = new URL(path, "http://agent-rocko.local");
    if (
      url.searchParams.get("action") === "directory" &&
      url.searchParams.get("owner_capsule_id") === "b"
    ) {
      throw new Error("simulated directory failure");
    }
    return originalInvoke(path, options);
  };

  await assert.rejects(workspaces.activate({ capsuleId: "b" }), /simulated directory failure/);

  assert.equal(workspaces.activeHandle, a);
  assert.equal(a.active, true);
  assert.equal(a.hot, true);
  assert.equal(a.state, "ready");
  assert.equal(workspaces.hotSize, 1);
  const b = workspaces.handles().find((handle) => handle.identity.capsuleId === "b");
  assert.equal(b.active, false);
  assert.equal(b.hot, false);
  assert.equal(b.state, "cold");
});


test("a newer workspace selection rejects a late completion from an older selection", async () => {
  const applicationClient = new FakeCanvasApplicationClient([
    summary({ canvasId: "canvas-b", capsuleId: "b", sessionId: "session-b" })
  ]);
  const workspaces = registry(applicationClient);
  const a = await workspaces.open({ capsuleId: "a" });
  const b = await workspaces.open({ capsuleId: "b" });
  const wait = deferred();
  applicationClient.pendingDirectory = wait;
  const older = workspaces.activate(a, { createDefault: false });
  await Promise.resolve();
  applicationClient.pendingDirectory = null;

  const selected = await workspaces.activate(b);
  wait.resolve({
    generation: TOKEN,
    owner_capsule_id: "a",
    summaries: [],
    next_after_canvas_id: null
  });

  await assert.rejects(
    older,
    (error) => error instanceof WorkspaceStaleResultError
  );
  assert.equal(workspaces.activeHandle, selected);
  assert.equal(selected.identity.capsuleId, "b");
  assert.equal(a.active, false);
  assert.equal(a.hot, false);
});


test("suspension owns cleanup and epoch guards reject late results", async () => {
  const applicationClient = new FakeCanvasApplicationClient([]);
  const workspaces = registry(applicationClient);
  const handle = await workspaces.open({ capsuleId: "rocko" });
  const wait = deferred();
  applicationClient.pendingDirectory = wait;
  let disposed = 0;
  const releaseResource = workspaces.ownResource(handle, () => {
    disposed += 1;
  });

  const activation = workspaces.activate(handle, { createDefault: false });
  await Promise.resolve();
  workspaces.suspend(handle);
  wait.resolve({
    generation: TOKEN,
    owner_capsule_id: "rocko",
    summaries: [],
    next_after_canvas_id: null
  });

  await assert.rejects(
    activation,
    (error) => error instanceof WorkspaceStaleResultError
  );
  assert.equal(disposed, 1);
  releaseResource();
  assert.equal(disposed, 1);
  assert.equal(handle.state, "suspended");
  assert.equal(workspaces.activeHandle, null);
});


test("forced registry disposal clears every handle and is idempotent", async () => {
  const applicationClient = new FakeCanvasApplicationClient([
    summary({ canvasId: "canvas-one" })
  ]);
  const workspaces = registry(applicationClient);
  const handle = await workspaces.activate({ capsuleId: "rocko" });
  workspaces.setDirty(handle, true);
  workspaces.pin(handle);

  workspaces.disposeAll();
  workspaces.disposeAll();
  assert.equal(workspaces.size, 0);
  assert.equal(handle.state, "disposed");
  assert.equal(handle.snapshot, null);
});
